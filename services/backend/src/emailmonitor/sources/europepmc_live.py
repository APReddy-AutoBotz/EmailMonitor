"""Europe PMC live connector (OA-027): owner-approved source, disabled by default.

Owner decision 2026-11-19 approved Europe PMC as the first live Open Access source
(document 19). This module is the connector half of that path. It contains **no
network code**: every request goes through an injected :class:`ProtectedTransport`,
which must be the shared protected egress layer (DNS pinning, TLS, no off-host
redirects, byte/time ceilings; documents 33, 50 and 90). No production transport
exists in this repository yet, so nothing here can reach the network on its own.

Rules enforced here, independent of the transport:

* Only URLs produced by the typed planners are requested, and each must pass
  :func:`classify_url` with the Europe PMC host set (exact search grammar).
  Response bodies are untrusted data: links inside them are never requested.
* A valid, unexpired approval record is required at construction and before
  every request; the approved limits (at most 3 requests open at once, at least
  1 s between request starts for Europe PMC) are applied by a per-source throttle.
* Owner decision 2026-12-05: concurrency falls back to 1 for the rest of the run
  on any 429/503, or when the median time to first byte of the latest 20 requests
  is more than 50 % above the median of the run's first 20 requests.
* 429/503 put the source into back-off for at least the policy interval (or the
  provider's ``Retry-After``, capped); nothing is retried inside the connector.
  401/403 stop the source for the rest of the run: no retries, no other identity.
* Size, media type and SHA-256 are checked before parsing.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import ClassVar, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from emailmonitor.fetching.europepmc import (
    HOSTS,
    MAX_BYTES,
    EuropePmcBoundary,
    EuropePmcRequest,
    EuropePmcResponse,
)
from emailmonitor.fetching.safety import FetchDenied, SafeURL, classify_url
from emailmonitor.sources.europepmc_core import CoreRecord, parse_core_records
from emailmonitor.sources.europepmc_search import (
    MAX_PAYLOAD_BYTES,
    EuropePmcHit,
    EuropePmcSearchPage,
    EuropePmcSearchRequest,
    doi_lookup_request,
    parse_search_response,
)
from emailmonitor.sources.policy import Operation

MAX_BACKOFF_SECONDS = 3600.0
# Longest back-off a run may wait out instead of stopping (WP-1.5a). Waiting honours
# the provider's Retry-After; nothing is requested before the back-off ends.
MAX_BACKOFF_WAIT_SECONDS = 300.0
# Source-level refusals: the run cannot continue with this source.
SOURCE_STOP_REASONS = frozenset(
    {
        f"{prefix}_{reason}"
        for prefix in ("europe_pmc", "pmc_cloud")
        for reason in ("backoff_active", "source_stopped", "access_refused")
    }
)
# Owner-delegated decision 2026-11-21 (document 19): Europe PMC publishes no
# per-second figure; third-party guides cite about 10 requests/s (unverified).
# One request at a time, at most one per second, is a tenth of that figure.
EUROPE_PMC_MIN_INTERVAL_SECONDS = 1.0
# Owner decision 2026-12-05 (document 19): up to 3 requests open at once, request
# starts still at most one per second, with an automatic fall-back to 1.
EUROPE_PMC_MAX_CONCURRENCY = 3
FALLBACK_WINDOW_REQUESTS = 20
FALLBACK_TTFB_RATIO = 1.5


class LiveApiLimits(BaseModel):
    """Limits for an approved documented API. Separate from the fixture-policy
    ``Limits`` (5 s floor), which stays unchanged for every other source."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    max_concurrent_requests: int = Field(ge=1, le=EUROPE_PMC_MAX_CONCURRENCY)
    min_request_interval_seconds: float = Field(
        ge=EUROPE_PMC_MIN_INTERVAL_SECONDS, le=86400, allow_inf_nan=False
    )
    max_articles_per_job: int = Field(ge=1, le=500)


class LiveSourceApproval(BaseModel):
    """In-memory form of the owner's approval for one live source.

    The durable, tenant-scoped policy record is the persistence slice's job; this
    record carries the same bounded fields so the connector cannot run without them.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    source: Literal["europe_pmc", "pmc_cloud"]
    purpose: Literal["academic_contact_research"]
    permission_reference: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    valid_until: datetime
    limits: LiveApiLimits
    # Owner decision 2026-11-21: raw full text is never retained (0 hours); only
    # evidence excerpts and digests survive parsing.
    raw_retention_hours: Literal[0] = 0

    @field_validator("valid_until")
    @classmethod
    def aware_expiry(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Expiry must include a timezone")
        return value.astimezone(UTC)

    def require_valid(self, now: datetime) -> None:
        if not now < self.valid_until <= now + timedelta(days=365):
            raise FetchDenied("live_source_approval_invalid")


@dataclass(frozen=True)
class TransportReply:
    """What the protected transport hands back. Headers are pre-reduced to the
    one value the connector may act on; nothing else from the response is trusted."""

    status_code: int
    media_type: str
    body: bytes
    elapsed_ms: int
    retry_after_seconds: float | None = None
    # Time to first response byte, when the transport measures it.
    ttfb_ms: int | None = None


class ProtectedTransport(Protocol):
    """Port to the shared protected egress layer. Connectors never open sockets."""

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply: ...


class SourceThrottle:
    """At most ``max_concurrent`` requests open and a minimum interval between
    request starts, per source.

    The interval floor can be raised per source, never lowered below the approved
    minimum. The concurrency limit can only go down during a run (``fall_back``).
    Process-local. The cross-worker, cross-tenant fair throttle is EM-013; until it
    exists a deployment must run one live worker per source.
    """

    def __init__(
        self,
        min_interval_seconds: float,
        *,
        max_concurrent: int = 1,
        floor_seconds: float = EUROPE_PMC_MIN_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if (
            not math.isfinite(min_interval_seconds)
            or floor_seconds < EUROPE_PMC_MIN_INTERVAL_SECONDS
            or min_interval_seconds < floor_seconds
        ):
            raise FetchDenied("throttle_interval_below_policy_floor")
        if type(max_concurrent) is not int or not 1 <= max_concurrent <= EUROPE_PMC_MAX_CONCURRENCY:
            raise FetchDenied("throttle_concurrency_denied")
        self._interval = min_interval_seconds
        self._clock = clock
        self._sleep = sleep
        self._start_lock = threading.Lock()
        self._open = threading.Condition()
        self._active = 0
        self._max = max_concurrent
        self._limit = max_concurrent
        self._fallback_reason: str | None = None
        self._last_start: float | None = None

    @property
    def interval(self) -> float:
        return self._interval

    @property
    def max_concurrent(self) -> int:
        return self._max

    @property
    def sleep(self) -> Callable[[float], None]:
        return self._sleep

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def fallback_reason(self) -> str | None:
        return self._fallback_reason

    def fall_back(self, reason: str) -> bool:
        """Lower the limit to 1 for the rest of the run. Returns True the first time."""
        with self._open:
            if self._limit == 1:
                return False
            self._limit = 1
            self._fallback_reason = reason
            return True

    @contextmanager
    def slot(self) -> Iterator[None]:
        with self._open:
            while self._active >= self._limit:
                self._open.wait()
            self._active += 1
        try:
            with self._start_lock:
                if self._last_start is not None:
                    wait = self._last_start + self._interval - self._clock()
                    if wait > 0:
                        self._sleep(wait)
                self._last_start = self._clock()
            yield
        finally:
            with self._open:
                self._active -= 1
                self._open.notify_all()


class TtfbWatch:
    """Fall-back rule on time to first byte (owner decision 2026-12-05).

    The baseline is the median of the run's first ``window`` observed requests.
    After that, once ``window`` further requests are observed, the median of the
    latest ``window`` is compared with the baseline on every request.
    """

    def __init__(
        self, window: int = FALLBACK_WINDOW_REQUESTS, ratio: float = FALLBACK_TTFB_RATIO
    ) -> None:
        self._window = window
        self._ratio = ratio
        self._lock = threading.Lock()
        self._samples: list[int] = []
        self.baseline_ms: float | None = None
        self.latest_median_ms: float | None = None

    def observe(self, ttfb_ms: int) -> bool:
        """Record one sample; True when the rule says fall back."""
        with self._lock:
            self._samples.append(max(0, int(ttfb_ms)))
            n = len(self._samples)
            if n == self._window:
                self.baseline_ms = _median(self._samples)
            if self.baseline_ms is None or n < 2 * self._window:
                return False
            self.latest_median_ms = _median(self._samples[-self._window :])
            return self.latest_median_ms > self._ratio * self.baseline_ms


def _median(values: list[int]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


class EuropePmcLiveGateway:
    """Search and full-text gateway with the same interface as the fixture gateways."""

    # The source this gateway's approval must name, its reason-code prefix and hosts.
    # ``pmc_cloud.PmcCloudGateway`` applies the same rules to another approved source.
    source: ClassVar[Literal["europe_pmc", "pmc_cloud"]] = "europe_pmc"
    hosts: ClassVar[frozenset[str]] = HOSTS

    def __init__(
        self,
        approval: LiveSourceApproval,
        transport: ProtectedTransport | None,
        *,
        throttle: SourceThrottle | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        backoff_wait_seconds: float = 0.0,
        min_backoff_seconds: float = 0.0,
    ) -> None:
        if type(approval) is not LiveSourceApproval or approval.source != self.source:
            raise FetchDenied("live_source_approval_invalid")
        approval.require_valid(now())
        if transport is None:
            raise FetchDenied("live_transport_unavailable")
        self._approval = approval
        self._transport = transport
        self._throttle = throttle or SourceThrottle(
            approval.limits.min_request_interval_seconds,
            max_concurrent=approval.limits.max_concurrent_requests,
            clock=clock,
        )
        if self._throttle.interval < approval.limits.min_request_interval_seconds:
            raise FetchDenied("throttle_interval_below_policy_floor")
        if self._throttle.max_concurrent > approval.limits.max_concurrent_requests:
            raise FetchDenied("throttle_concurrency_denied")
        if not 0.0 <= backoff_wait_seconds <= MAX_BACKOFF_WAIT_SECONDS:
            raise FetchDenied("backoff_wait_out_of_bounds")
        if not 0.0 <= min_backoff_seconds <= MAX_BACKOFF_SECONDS:
            raise FetchDenied("backoff_out_of_bounds")
        # A 429 or 503 pauses the source for at least this long (and never less
        # than the throttle interval), even without a Retry-After header.
        self._min_backoff = float(min_backoff_seconds)
        self._now = now
        self._clock = clock
        self._sleep = sleep
        self._backoff_wait = float(backoff_wait_seconds)
        self.backoff_waits = 0
        self.backoff_waited_seconds = 0.0
        self._state = threading.Lock()
        self._stopped = False
        self._backoff_until: float | None = None
        self._boundary = EuropePmcBoundary()
        self._ttfb = TtfbWatch()
        self.fallback_after_requests: int | None = None
        self.requests_made = 0

    @property
    def stopped(self) -> bool:
        """True after a 401 or 403: the source stays stopped for this process."""
        return self._stopped

    @property
    def approval_valid_until(self) -> datetime:
        return self._approval.valid_until

    @property
    def concurrency(self) -> dict[str, object]:
        """Counts-only view of the concurrency rule for run reports."""
        return {
            "configured": self._throttle.max_concurrent,
            "final": self._throttle.limit,
            "fallback_reason": self._throttle.fallback_reason,
            "fallback_after_requests": self.fallback_after_requests,
            "ttfb_baseline_median_ms": self._ttfb.baseline_ms,
            "ttfb_latest_median_ms": self._ttfb.latest_median_ms,
        }

    def _fall_back(self, reason: str) -> None:
        if self._throttle.fall_back(reason):
            with self._state:
                self.fallback_after_requests = self.requests_made

    # ---------------------------------------------------------------- transport

    def _get(self, url: str, operation: Operation, max_bytes: int) -> TransportReply:
        if self._stopped:
            raise FetchDenied(f"{self.source}_source_stopped")
        self._wait_for_backoff()
        self._approval.require_valid(self._now())
        safe = classify_url(url, self.hosts)
        with self._throttle.slot():
            # Re-checked inside the slot: another request may have stopped the
            # source or started a back-off while this one waited.
            if self._stopped:
                raise FetchDenied(f"{self.source}_source_stopped")
            if self._backoff_until is not None and self._clock() < self._backoff_until:
                raise FetchDenied(f"{self.source}_backoff_active")
            with self._state:
                self.requests_made += 1
            reply = self._transport.get(safe, operation, max_bytes)
        if type(reply) is not TransportReply:
            raise FetchDenied("transport_reply_invalid")
        if len(reply.body) > max_bytes:
            raise FetchDenied(f"{self.source}_payload_too_large")
        if reply.status_code in (429, 503):
            self._fall_back(f"http_{reply.status_code}")
            with self._state:
                self._backoff_until = self._clock() + self._backoff_seconds(
                    reply.retry_after_seconds
                )
            raise FetchDenied(f"{self.source}_rate_limited")
        if reply.status_code in (401, 403):
            self._stopped = True
            raise FetchDenied(f"{self.source}_access_refused")
        ttfb = reply.ttfb_ms if reply.ttfb_ms is not None else reply.elapsed_ms
        if reply.status_code == 200 and self._ttfb.observe(ttfb):
            self._fall_back("ttfb_median_rise")
        return reply

    def _wait_for_backoff(self) -> None:
        """Wait out an active back-off if it ends within the configured wait (0 by
        default: refuse at once). A longer back-off refuses, and the run stops."""
        while True:
            with self._state:
                until = self._backoff_until
            left = 0.0 if until is None else until - self._clock()
            if left <= 0:
                return
            if left > self._backoff_wait:
                raise FetchDenied(f"{self.source}_backoff_active")
            with self._state:
                self.backoff_waits += 1
                self.backoff_waited_seconds += left
            self._sleep(left)
            if self._stopped:
                raise FetchDenied(f"{self.source}_source_stopped")

    def _backoff_seconds(self, retry_after: float | None) -> float:
        floor = max(self._throttle.interval, self._min_backoff)
        if retry_after is None or not math.isfinite(retry_after) or retry_after < floor:
            return floor
        return min(retry_after, MAX_BACKOFF_SECONDS)

    # ------------------------------------------------------------------ search

    def search(self, request: EuropePmcSearchRequest) -> EuropePmcSearchPage:
        reply = self._get(request.plan_url(), Operation.SEARCH, MAX_PAYLOAD_BYTES)
        if reply.status_code != 200:
            raise FetchDenied(f"europe_pmc_http_{reply.status_code}")
        if "json" not in reply.media_type.lower():
            raise FetchDenied("invalid_media_type_not_json")
        return parse_search_response(reply.body)

    def search_at(self, url: str) -> tuple[EuropePmcSearchPage, str]:
        """A planned search URL (durable live path, WP-1.5d): the parsed page and the
        SHA-256 of the exact response bytes. The URL must pass the exact search
        grammar (``classify_url``); response links are never requested."""
        reply = self._get(url, Operation.SEARCH, MAX_PAYLOAD_BYTES)
        if reply.status_code != 200:
            raise FetchDenied(f"europe_pmc_http_{reply.status_code}")
        if "json" not in reply.media_type.lower():
            raise FetchDenied("invalid_media_type_not_json")
        return parse_search_response(reply.body), hashlib.sha256(reply.body).hexdigest()

    def search_core(self, request: EuropePmcSearchRequest) -> tuple[CoreRecord, ...]:
        """``resultType=core`` search (WP-1.5a experiment): author lists with
        affiliation text. Same throttle, back-off and stop rules as every request."""
        if request.result_type != "core":
            raise FetchDenied("core_search_required")
        reply = self._get(request.plan_url(), Operation.SEARCH, MAX_PAYLOAD_BYTES)
        if reply.status_code != 200:
            raise FetchDenied(f"europe_pmc_http_{reply.status_code}")
        if "json" not in reply.media_type.lower():
            raise FetchDenied("invalid_media_type_not_json")
        return parse_core_records(reply.body)

    def resolve_doi(self, doi: str) -> EuropePmcHit | None:
        page = self.search(doi_lookup_request(doi))
        return page.hits[0] if page.hits else None

    # --------------------------------------------------------------- full text

    def fetch(self, request: EuropePmcRequest) -> EuropePmcResponse:
        reply = self._get(request.url, Operation.XML, MAX_BYTES)
        if reply.status_code == 404:
            # Europe PMC answers 404 when it holds no open-access full text.
            raise FetchDenied("europe_pmc_full_text_not_found")
        response = EuropePmcResponse(
            request=request,
            status_code=reply.status_code,
            media_type=reply.media_type,
            body=reply.body,
            content_digest=hashlib.sha256(reply.body).hexdigest(),
            elapsed_ms=min(max(reply.elapsed_ms, 0), 300_000),
        )
        self._boundary.require_response(response)
        return response
