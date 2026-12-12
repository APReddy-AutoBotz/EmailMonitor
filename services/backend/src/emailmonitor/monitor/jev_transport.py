"""Jev over the egress proxy, with provider limits and a cost cap (WP-5.2b).

``decisions.JevProvider`` turns one reply into a typed request and reads the typed
answer. This module supplies its ``post``: one HTTPS POST to the OpenRouter
Decisions endpoint through the deployment's egress proxy, with the deployment's
key. It adds what a live call needs and nothing more:

* status codes become short ``ProviderError`` codes: the provider's own text is
  never stored, logged or shown;
* at most one retry, and only for a server error or a broken connection, after a
  short pause. A 4xx answer, including 429, is never retried: the message is left
  as a provider error, so ``decide-pending`` picks it up on a later run, which
  respects the provider's limits;
* the reply must be one JSON object of at most 256 KiB;
* the key comes from a secret file, is checked for shape, and appears in no repr,
  log line or error.

Nothing here is switched on. ``jev_from_environment`` returns ``None`` unless
``EM_JEV_ENABLED`` is exactly ``true`` and a key file exists, and no deployment
calls it until the owner approves the data flow (document 93 section 10, D3;
document 103). Each tenant must also switch the provider on and acknowledge the
notice in its own decision settings.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from emailmonitor.fetching.safety import FetchDenied, SafeURL, classify_url
from emailmonitor.monitor.decisions import JEV_ENDPOINT, JEV_MODEL, JevProvider, Post, ProviderError
from emailmonitor.sources.europepmc_live import TransportReply

JEV_HOST = "openrouter.ai"
MAX_REPLY_BYTES = 256 * 1024
RETRY_PAUSE_SECONDS = 2.0
DEFAULT_KEY_FILE = Path("/run/secrets/openrouter_api_key")
# A tenant's spend on external decisions per UTC day, in the provider's currency
# (US dollars at OpenRouter). Reaching it sends further replies to a person.
DEFAULT_DAILY_COST_CAP = 1.0
_KEY = re.compile(r"[\x21-\x7e]{8,512}")

STATUS_CODES: dict[int, str] = {
    400: "request_rejected",
    401: "auth_failed",
    402: "payment_required",
    403: "auth_failed",
    404: "endpoint_missing",
    408: "provider_timeout",
    413: "request_too_large",
    422: "request_rejected",
    429: "rate_limited",
}


class JsonPoster(Protocol):
    """The one call this module needs from the egress transport."""

    def post_json(
        self, url: SafeURL, body: bytes, authorization: str, max_bytes: int
    ) -> TransportReply: ...


@dataclass(frozen=True)
class JevKey:
    value: str = field(repr=False)

    def __post_init__(self) -> None:
        if not _KEY.fullmatch(self.value):
            raise ValueError("A printable provider key of 8 to 512 characters is required")

    def __str__(self) -> str:
        return "JevKey(****)"


def status_code(status: int) -> str:
    if status in STATUS_CODES:
        return STATUS_CODES[status]
    if 500 <= status <= 599:
        return "provider_unavailable"
    return "unexpected_status"


def jev_post(
    transport: JsonPoster,
    key: JevKey,
    *,
    sleep: Callable[[float], None] = time.sleep,
    retries: int = 1,
) -> Post:
    """A ``Post`` for ``JevProvider`` over ``transport``."""
    url = classify_url(JEV_ENDPOINT, frozenset({JEV_HOST}))
    authorization = "Bearer " + key.value
    if not 0 <= retries <= 1:
        raise ValueError("At most one retry")

    def post(request: dict[str, Any]) -> Mapping[str, Any]:
        body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        attempt = 0
        while True:
            try:
                reply = transport.post_json(url, body, authorization, MAX_REPLY_BYTES)
            except FetchDenied as error:
                code = "provider_timeout" if "deadline" in str(error) else "provider_unreachable"
                if str(error) in ("egress_body_too_large",):
                    raise ProviderError("reply_too_large") from None
                if attempt < retries and code in ("provider_unreachable", "provider_timeout"):
                    attempt += 1
                    sleep(RETRY_PAUSE_SECONDS)
                    continue
                raise ProviderError(code) from None
            if reply.status_code == 200:
                break
            code = status_code(reply.status_code)
            if attempt < retries and code == "provider_unavailable":
                attempt += 1
                sleep(
                    min(RETRY_PAUSE_SECONDS * 4, reply.retry_after_seconds or RETRY_PAUSE_SECONDS)
                )
                continue
            raise ProviderError(code)
        try:
            parsed = json.loads(reply.body)
        except (ValueError, UnicodeDecodeError):
            raise ProviderError("invalid_answer") from None
        if not isinstance(parsed, dict):
            raise ProviderError("invalid_answer")
        return parsed

    return post


@dataclass(frozen=True)
class JevSetup:
    """What a deployment needs to offer Jev to its tenants."""

    key: JevKey = field(repr=False)
    model: str = JEV_MODEL
    daily_cost_cap: float = DEFAULT_DAILY_COST_CAP

    def provider(self, transport: JsonPoster) -> JevProvider:
        return JevProvider(post=jev_post(transport, self.key), model=self.model)


def load_jev_key(path: Path) -> JevKey:
    """The OpenRouter key from its secret file: one line, no symbolic link."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
        raise ValueError("Decision provider key file required")
    try:
        return JevKey(path.read_text(encoding="ascii").strip())
    except (UnicodeError, ValueError):
        raise ValueError("Decision provider key file invalid") from None


def jev_from_environment(
    environ: Mapping[str, str], read: Callable[[Path], str] = Path.read_text
) -> JevSetup | None:
    """``None`` (off) unless explicitly switched on with a readable key file."""
    if environ.get("EM_JEV_ENABLED") != "true":
        return None
    path = Path(environ.get("EM_JEV_KEY_FILE", str(DEFAULT_KEY_FILE)))
    try:
        key = JevKey(read(path).strip())
    except (OSError, ValueError, UnicodeError):
        raise ValueError("EM_JEV_ENABLED is true but the key file is missing or invalid") from None
    cap_text = environ.get("EM_JEV_DAILY_COST_CAP", str(DEFAULT_DAILY_COST_CAP))
    try:
        cap = float(cap_text)
    except ValueError:
        raise ValueError("EM_JEV_DAILY_COST_CAP must be a number") from None
    if not 0 < cap <= 100:
        raise ValueError("EM_JEV_DAILY_COST_CAP must be above 0 and at most 100")
    model = environ.get("EM_JEV_MODEL", JEV_MODEL)
    if not re.fullmatch(r"[a-z0-9._-]{1,64}/[a-z0-9._-]{1,64}", model):
        raise ValueError("EM_JEV_MODEL must look like vendor/model")
    return JevSetup(key=key, model=model, daily_cost_cap=cap)
