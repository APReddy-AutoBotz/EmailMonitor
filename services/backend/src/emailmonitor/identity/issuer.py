"""Generic OIDC issuer adapter for the production profile (owner decision D8, WP-1.5c).

The owner's own OAuth client (Google today) is used through standard OIDC only:

* **Discovery.** ``<issuer>/.well-known/openid-configuration`` is read once at start.
  Its ``issuer`` must equal the configured issuer exactly, and the authorization,
  token and JWKS endpoints must be HTTPS URLs on the configured identity hosts.
* **Keys.** RSA signing keys (at least 2048 bits) from the issuer's JWKS URI. An
  unknown key id triggers at most one refresh per minute (key rotation), never a
  request per sign-in attempt.
* **Exchange.** Authorization code with PKCE and the confidential client secret
  (``client_secret_post``), HTTPS to the token endpoint only, no redirects, bounded
  reply. Only ``id_token`` is read from the reply; access and refresh tokens are
  ignored and never stored.

Every request goes through an :class:`IdentityHttp` port; the production
implementation tunnels through the deployment's egress proxy
(:mod:`emailmonitor.identity.egress_http`). The client secret is never logged,
echoed in an exception or included in ``repr``. Issuer replies are untrusted data.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol
from urllib.parse import urlencode, urlsplit

MAX_DOCUMENT_BYTES = 65_536
MAX_KEYS = 10
KEY_REFRESH_SECONDS = 60.0
KEY_MAX_AGE_SECONDS = 3600.0
_HOST = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_KID = re.compile(r"^[\x21-\x7e]{1,200}$")


class IssuerDenied(Exception):
    """Fixed, sanitized issuer failure. Never carries tokens, secrets or replies."""


@dataclass(frozen=True)
class HttpReply:
    status: int
    media_type: str
    body: bytes


class IdentityHttp(Protocol):
    def request(
        self,
        method: Literal["GET", "POST"],
        url: str,
        *,
        form: Mapping[str, str] | None = None,
        max_bytes: int = MAX_DOCUMENT_BYTES,
    ) -> HttpReply: ...


def identity_host(value: str) -> str:
    if type(value) is not str or len(value) > 253 or not _HOST.fullmatch(value):
        raise IssuerDenied("identity_host_denied")
    return value


def https_url(value: object, hosts: frozenset[str], *, allow_query: bool = False) -> str:
    """Exact HTTPS URL on an approved identity host, default port, no credentials."""
    if type(value) is not str or not 1 <= len(value) <= 2048:
        raise IssuerDenied("identity_endpoint_denied")
    if any(c.isspace() for c in value) or "\\" in value:
        raise IssuerDenied("identity_endpoint_denied")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise IssuerDenied("identity_endpoint_denied") from None
    if (
        parsed.scheme != "https"
        or parsed.hostname not in hosts
        or parsed.netloc != parsed.hostname
        or port is not None
        or parsed.username
        or parsed.password
        or parsed.fragment
        or (parsed.query and not allow_query)
    ):
        raise IssuerDenied("identity_endpoint_denied")
    return value


def _json(reply: HttpReply, reason: str) -> dict[str, object]:
    if reply.status != 200 or reply.media_type != "application/json":
        raise IssuerDenied(reason)
    if len(reply.body) > MAX_DOCUMENT_BYTES:
        raise IssuerDenied(reason)
    try:
        document = json.loads(reply.body.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise IssuerDenied(reason) from None
    if not isinstance(document, dict):
        raise IssuerDenied(reason)
    return document


@dataclass(frozen=True)
class IssuerEndpoints:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


def discover(http: IdentityHttp, issuer: str, hosts: frozenset[str]) -> IssuerEndpoints:
    """Read and pin the issuer's discovery document."""
    issuer = https_url(issuer, hosts)
    if urlsplit(issuer).path not in ("", "/"):
        raise IssuerDenied("identity_issuer_denied")
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    document = _json(http.request("GET", url), "identity_discovery_denied")
    if document.get("issuer") != issuer:
        raise IssuerDenied("identity_issuer_mismatch")
    algorithms = document.get("id_token_signing_alg_values_supported")
    if not isinstance(algorithms, list) or "RS256" not in algorithms:
        raise IssuerDenied("identity_algorithm_denied")
    return IssuerEndpoints(
        issuer=issuer,
        authorization_endpoint=https_url(document.get("authorization_endpoint"), hosts),
        token_endpoint=https_url(document.get("token_endpoint"), hosts),
        jwks_uri=https_url(document.get("jwks_uri"), hosts),
    )


def _pem(jwk: dict[str, object]) -> str | None:
    """PEM for one RSA signing key, or None for keys this adapter does not use."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
    from jwt.algorithms import RSAAlgorithm

    if jwk.get("kty") != "RSA" or jwk.get("use", "sig") != "sig":
        return None
    if jwk.get("alg", "RS256") != "RS256":
        return None
    try:
        key = RSAAlgorithm.from_jwk(json.dumps(jwk))
    except Exception:
        raise IssuerDenied("identity_keys_denied") from None
    if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
        raise IssuerDenied("identity_keys_denied")
    return key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


@dataclass
class JwksKeys(Mapping[str, str]):
    """Issuer signing keys by key id, refreshed on rotation, rate-limited."""

    http: IdentityHttp
    jwks_uri: str
    clock: Callable[[], float] = time.monotonic
    _keys: dict[str, str] = field(default_factory=dict, init=False)
    _fetched_at: float | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def refresh(self) -> None:
        document = _json(self.http.request("GET", self.jwks_uri), "identity_keys_denied")
        entries = document.get("keys")
        if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_KEYS:
            raise IssuerDenied("identity_keys_denied")
        keys: dict[str, str] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise IssuerDenied("identity_keys_denied")
            kid = entry.get("kid")
            if type(kid) is not str or not _KID.fullmatch(kid) or kid in keys:
                raise IssuerDenied("identity_keys_denied")
            pem = _pem(entry)
            if pem is not None:
                keys[kid] = pem
        if not keys:
            raise IssuerDenied("identity_keys_denied")
        self._keys = keys
        self._fetched_at = self.clock()

    def __getitem__(self, kid: str) -> str:
        with self._lock:
            age = None if self._fetched_at is None else self.clock() - self._fetched_at
            stale = age is None or age >= KEY_MAX_AGE_SECONDS
            if stale or (kid not in self._keys and age is not None and age >= KEY_REFRESH_SECONDS):
                self.refresh()
            return self._keys[kid]

    def __iter__(self) -> Iterator[str]:
        return iter(dict(self._keys))

    def __len__(self) -> int:
        return len(self._keys)


@dataclass(frozen=True)
class ConfidentialExchange:
    """Authorization code + PKCE exchange with the confidential client secret."""

    http: IdentityHttp = field(repr=False)
    token_endpoint: str
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str = ""

    def exchange(self, code: str, verifier: str, redirect_uri: str) -> str:
        from emailmonitor.identity.oidc import AuthenticationDenied

        try:
            if (
                redirect_uri != self.redirect_uri
                or type(code) is not str
                or not 1 <= len(code) <= 4096
                or type(verifier) is not str
                or not 1 <= len(verifier) <= 256
            ):
                raise AuthenticationDenied()
            reply = self.http.request(
                "POST",
                self.token_endpoint,
                form={
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": verifier,
                    "redirect_uri": redirect_uri,
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                },
            )
            document = _json(reply, "identity_exchange_denied")
            token = document.get("id_token")
            if type(token) is not str or not 1 <= len(token) <= 32_768:
                raise AuthenticationDenied()
            return token
        except Exception:
            # Fixed failure: never the reply, the code or the client secret.
            raise AuthenticationDenied() from None


def form_body(form: Mapping[str, str]) -> bytes:
    body = urlencode(dict(form)).encode("ascii")
    if len(body) > 16_384:
        raise IssuerDenied("identity_request_too_large")
    return body
