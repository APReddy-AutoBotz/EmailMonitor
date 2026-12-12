"""Publisher host policy (WP-2.4, NR-F06): approval, robots.txt, throttle and stop rules.

Fixture-only building block for the publisher landing-page / PDF path. Nothing here
opens a connection: robots.txt and pages come through an injected ``Fetch`` callable,
so production can pass the egress-proxy transport and tests pass fixtures.

A publisher URL is admitted only when every check holds:

1. ``https`` on the default port, exact host (no IP literal, no wildcard);
2. the host is approved for *this* tenant (request by a member, approval by an owner
   or admin of the same tenant; revocation is final for that approval);
3. the host is in the egress proxy allow list (the proxy refuses anything else, and
   the policy refuses it first, so an unapproved host is never fetched);
4. the host has not been stopped for this run (401/403, a second 429, a challenge
   page, or a redirect to an identity/login page such as idp.nature.com stops the host
   with no retry; owner decision D2, 2026-12-06);
5. robots.txt allows the path for the product token (fetched once per host and cached
   for at most 24 hours; a missing robots.txt allows, an unreachable or forbidden one
   disallows everything, see RFC 9309 section 2.3.1);
6. the per-host interval has passed: 2 s by default, never below ``Crawl-delay``.

The User-Agent names the product and the operator's contact, which must be configured;
none is invented.
"""

from __future__ import annotations

import ipaddress
import re
import time
import urllib.robotparser
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Literal, Protocol
from urllib.parse import urlsplit
from uuid import UUID

from emailmonitor.reach.provider_hosts import SERVICE_ONLY_HOSTS

PRODUCT_TOKEN: Final = "AuthorRelay"
DEFAULT_INTERVAL_SECONDS: Final = 2.0
MAX_CRAWL_DELAY_SECONDS: Final = 60.0
ROBOTS_TTL_SECONDS: Final = 24 * 3600.0
MAX_ROBOTS_BYTES: Final = 500 * 1024
MAX_RETRY_AFTER_SECONDS: Final = 120.0
APPROVER_ROLES: Final = frozenset({"owner", "admin"})
REQUESTER_ROLES: Final = frozenset({"owner", "admin", "operator", "data_steward"})
HOST: Final = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
CONTACT: Final = re.compile(
    r"^(mailto:[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}|https://[A-Za-z0-9.-]{1,253}(/[\x21-\x7e]{0,200})?)$"
)
# Interstitials that ask for a human: never solved, never retried.
CHALLENGE_MARKERS: Final = (
    "cf-chl-",
    "challenge-platform",
    "cf-turnstile",
    "just a moment...",
    "attention required! | cloudflare",
    "g-recaptcha",
    "h-captcha",
    "hcaptcha.com",
    "captcha-delivery.com",
    "please verify you are a human",
    "are you a robot",
    "_incapsula_resource",
    "perimeterx",
    "px-captcha",
    "ddos protection by",
)

# A redirect to sign-in is a stop rule (D2): never followed, never retried.
IDENTITY_HOST_LABELS: Final = frozenset(
    {"idp", "login", "signin", "sso", "auth", "accounts", "account", "shibboleth", "wayf"}
)
IDENTITY_PATH: Final = re.compile(
    r"/(login|log-in|signin|sign-in|sso|saml2?|oauth2?|openid|authorize|idp|shibboleth|"
    r"wayf|cas/login|auth)(/|$|\?)",
    re.I,
)

type Fetch = Callable[[str], "FetchResult"]


@dataclass(frozen=True)
class FetchResult:
    status: int
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)


class Refusal(StrEnum):
    URL_SHAPE = "url_shape"
    HOST_NOT_APPROVED = "host_not_approved"
    HOST_NOT_IN_PROXY_ALLOWLIST = "host_not_in_proxy_allowlist"
    HOST_STOPPED = "host_stopped"
    ROBOTS_DISALLOWED = "robots_disallowed"


class HostPolicyError(ValueError):
    pass


def normalise_host(host: str) -> str:
    value = _exact_host(host)
    if value in SERVICE_ONLY_HOSTS:
        raise HostPolicyError("A service host, not a publisher host")
    return value


def _exact_host(host: str) -> str:
    value = host.strip().lower().rstrip(".")
    try:
        ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        pass
    else:
        raise HostPolicyError("IP literals are not publisher hosts")
    if not HOST.fullmatch(value):
        raise HostPolicyError("Exact host name required")
    return value


def user_agent(contact: str | None, version: str = "0.1") -> str:
    """Honest User-Agent; the operator's contact is configuration, never generated."""
    if contact is None or not CONTACT.fullmatch(contact):
        raise HostPolicyError("Configured operator contact (mailto: or https://) required")
    return f"{PRODUCT_TOKEN}/{version} (academic contact research; +{contact})"


@dataclass
class HostApproval:
    organization: UUID
    host: str
    requested_by: UUID
    state: Literal["requested", "approved", "revoked"] = "requested"
    approved_by: UUID | None = None
    approval_reference: str | None = None


class HostApprovals:
    """Per-tenant approved publisher hosts. Keys always include the tenant."""

    def __init__(self) -> None:
        self._rows: dict[tuple[UUID, str], HostApproval] = {}

    def request(self, organization: UUID, host: str, actor: UUID, role: str) -> HostApproval:
        if role not in REQUESTER_ROLES:
            raise HostPolicyError("Role may not request a host")
        key = (organization, normalise_host(host))
        current = self._rows.get(key)
        if current is not None and current.state != "revoked":
            return current
        row = HostApproval(organization, key[1], actor)
        self._rows[key] = row
        return row

    def approve(
        self, organization: UUID, host: str, actor: UUID, role: str, reference: str
    ) -> HostApproval:
        if role not in APPROVER_ROLES:
            raise HostPolicyError("Owner or admin approval required")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", reference):
            raise HostPolicyError("Approval reference required")
        row = self._rows.get((organization, normalise_host(host)))
        if row is None or row.state != "requested":
            raise HostPolicyError("Only a pending request of this tenant can be approved")
        row.state, row.approved_by, row.approval_reference = "approved", actor, reference
        return row

    def revoke(self, organization: UUID, host: str, role: str) -> None:
        if role not in APPROVER_ROLES:
            raise HostPolicyError("Owner or admin required")
        row = self._rows.get((organization, normalise_host(host)))
        if row is not None:
            row.state = "revoked"

    def approved(self, organization: UUID, host: str) -> bool:
        row = self._rows.get((organization, host))
        return row is not None and row.state == "approved"


def load_proxy_allowlist(lines: Iterable[str]) -> frozenset[str]:
    hosts = set()
    for line in lines:
        entry = line.strip()
        if entry and not entry.startswith("#"):
            hosts.add(_exact_host(entry))
    # Service hosts (Jev, Microsoft 365) share the proxy list but are never pages.
    return frozenset(hosts - SERVICE_ONLY_HOSTS)


@dataclass
class _Robots:
    parser: urllib.robotparser.RobotFileParser | None
    allow_all: bool
    fetched_at: float

    def allowed(self, url: str) -> bool:
        if self.parser is None:
            return self.allow_all
        return self.parser.can_fetch(PRODUCT_TOKEN, url)

    def crawl_delay(self) -> float:
        if self.parser is None:
            return 0.0
        delay = self.parser.crawl_delay(PRODUCT_TOKEN)
        return min(float(delay), MAX_CRAWL_DELAY_SECONDS) if delay is not None else 0.0


@dataclass(frozen=True)
class Admission:
    admitted: bool
    refusal: Refusal | None = None
    wait_seconds: float = 0.0


@dataclass
class _HostState:
    stopped: str | None = None
    rate_limited: int = 0
    last_request: float | None = None


class Approvals(Protocol):
    """``HostApprovals`` in memory, or one tenant's approved hosts read from SQL."""

    def approved(self, organization: UUID, host: str) -> bool: ...


class PublisherHostPolicy:
    """Decides, per tenant and host, whether and when a publisher URL may be fetched."""

    def __init__(
        self,
        approvals: Approvals,
        proxy_allowlist: frozenset[str],
        fetch: Fetch,
        *,
        clock: Callable[[], float] = time.monotonic,
        default_interval: float = DEFAULT_INTERVAL_SECONDS,
    ) -> None:
        if default_interval < DEFAULT_INTERVAL_SECONDS:
            raise HostPolicyError("Interval below the 2 s default is not allowed")
        self.approvals = approvals
        self.proxy_allowlist = proxy_allowlist
        self._fetch = fetch
        self._clock = clock
        self.default_interval = default_interval
        self._robots: dict[str, _Robots] = {}
        self._hosts: dict[tuple[UUID, str], _HostState] = {}
        self.requests: dict[str, int] = {}

    def _state(self, organization: UUID, host: str) -> _HostState:
        return self._hosts.setdefault((organization, host), _HostState())

    def _get(self, url: str) -> FetchResult:
        host = urlsplit(url).hostname or ""
        self.requests[host] = self.requests.get(host, 0) + 1
        return self._fetch(url)

    def _robots_for(self, host: str) -> _Robots:
        now = self._clock()
        cached = self._robots.get(host)
        if cached is not None and now - cached.fetched_at < ROBOTS_TTL_SECONDS:
            return cached
        result = self._get(f"https://{host}/robots.txt")
        if 200 <= result.status < 300:
            parser = urllib.robotparser.RobotFileParser()
            text = result.body[:MAX_ROBOTS_BYTES].decode("utf-8", errors="replace")
            parser.parse(text.splitlines())
            robots = _Robots(parser, False, now)
        else:
            # 404/410: no rules, crawling allowed. 401/403, other 4xx, 5xx: disallow all.
            robots = _Robots(None, result.status in (404, 410), now)
        self._robots[host] = robots
        return robots

    def interval(self, host: str) -> float:
        robots = self._robots.get(host)
        delay = robots.crawl_delay() if robots is not None else 0.0
        return max(self.default_interval, delay)

    def admit(self, organization: UUID, url: str) -> Admission:
        parts = urlsplit(url)
        try:
            host = normalise_host(parts.hostname or "")
        except HostPolicyError:
            return Admission(False, Refusal.URL_SHAPE)
        if parts.scheme != "https" or parts.port not in (None, 443) or parts.username:
            return Admission(False, Refusal.URL_SHAPE)
        if not self.approvals.approved(organization, host):
            return Admission(False, Refusal.HOST_NOT_APPROVED)
        if host not in self.proxy_allowlist:
            return Admission(False, Refusal.HOST_NOT_IN_PROXY_ALLOWLIST)
        state = self._state(organization, host)
        if state.stopped is not None:
            return Admission(False, Refusal.HOST_STOPPED)
        if not self._robots_for(host).allowed(url):
            return Admission(False, Refusal.ROBOTS_DISALLOWED)
        wait = 0.0
        if state.last_request is not None:
            wait = max(0.0, state.last_request + self.interval(host) - self._clock())
        return Admission(True, None, wait)

    def fetch(
        self, organization: UUID, url: str, sleep: Callable[[float], None] = time.sleep
    ) -> FetchResult | Admission:
        """Admit, wait for the host interval, fetch once, then apply the stop rules."""
        admission = self.admit(organization, url)
        if not admission.admitted:
            return admission
        if admission.wait_seconds > 0:
            sleep(admission.wait_seconds)
        host = normalise_host(urlsplit(url).hostname or "")
        state = self._state(organization, host)
        state.last_request = self._clock()
        result = self._get(url)
        self.observe(organization, host, result)
        return result

    def observe(self, organization: UUID, host: str, result: FetchResult) -> None:
        state = self._state(organization, host)
        if result.status in (401, 403):
            state.stopped = f"http_{result.status}"
        elif is_identity_redirect(result):
            state.stopped = "identity_redirect"
        elif is_challenge(result):
            state.stopped = "challenge_page"
        elif result.status == 429:
            # One 429 pushes the next request back by Retry-After; a second one
            # before any success stops the host.
            state.rate_limited += 1
            if state.rate_limited >= 2:
                state.stopped = "repeated_429"
            elif state.last_request is not None:
                state.last_request += _retry_after(result.headers)
        elif 200 <= result.status < 300:
            state.rate_limited = 0

    def stopped(self, organization: UUID, host: str) -> str | None:
        return self._state(organization, normalise_host(host)).stopped


def _retry_after(headers: dict[str, str]) -> float:
    value = {k.lower(): v for k, v in headers.items()}.get("retry-after", "")
    seconds = float(value) if value.strip().isdigit() else 30.0
    return min(max(seconds, DEFAULT_INTERVAL_SECONDS), MAX_RETRY_AFTER_SECONDS)


def is_challenge(result: FetchResult) -> bool:
    if result.headers and any(
        k.lower() == "cf-mitigated" and v.lower() == "challenge" for k, v in result.headers.items()
    ):
        return True
    sample = result.body[:65_536].decode("utf-8", errors="replace").lower()
    return any(marker in sample for marker in CHALLENGE_MARKERS)


def is_identity_redirect(result: FetchResult) -> bool:
    """A 3xx whose Location is a sign-in / identity page (for example idp.nature.com)."""
    if not 300 <= result.status < 400:
        return False
    location = {k.lower(): v for k, v in result.headers.items()}.get("location", "")
    parts = urlsplit(location.strip())
    host = (parts.hostname or "").lower()
    if host and host.split(".")[0] in IDENTITY_HOST_LABELS:
        return True
    return bool(IDENTITY_PATH.search(parts.path or ""))
