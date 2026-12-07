"""Live Europe PMC composition for the production worker (WP-1.5d-3).

Built only when the worker configuration names the live source, its approval
reference, the Compose egress proxy and the parser spool. One gateway, one
throttle and one proxy transport are shared by every execution event of the
process, so the one-request-per-second floor holds across jobs (the worker runs
one task at a time). A source stopped by a 401 or 403 stays stopped until the
process restarts. The SQL fences still decide, per tenant and per job, whether
live work may run at all.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from emailmonitor.fetching.egress import RequestTiming, europe_pmc_transport
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.parsing.jats_spool import SpoolParser
from emailmonitor.runtime.production_config import ProductionServiceConfig
from emailmonitor.sources.europepmc_live import (
    EUROPE_PMC_MIN_INTERVAL_SECONDS,
    EuropePmcLiveGateway,
    LiveApiLimits,
    LiveSourceApproval,
    ProtectedTransport,
    SourceThrottle,
)

APPROVAL_VALIDITY = timedelta(days=1)
RENEW_BEFORE = timedelta(hours=1)
MAX_ARTICLES_PER_JOB = 500
# One live attempt: at most one request and one parse (WP-1.5d-6).
LIVE_LEASE_SECONDS = 120
# WP-1.5d-7 (owner decision 2026-12-07, "wait longer per request"): in the
# confirmation run Europe PMC took 10-33 s to its first byte and 4 of 10 requests
# got none within 45 s. A request may now take 70 s. The isolated parse of the
# largest article so far took well under a second, so it gets 20 s.
REQUEST_DEADLINE_SECONDS = 70.0
PARSER_WAIT_SECONDS = 20.0
# After a 429 or 503 the source pauses at least BACKOFF_SECONDS, and the next
# request waits that pause out inside its attempt instead of failing at once.
BACKOFF_SECONDS = 10.0
# Throttle wait, SQL claim and commits, and the spool round trip.
ATTEMPT_MARGIN_SECONDS = 19.0
if (
    REQUEST_DEADLINE_SECONDS
    + PARSER_WAIT_SECONDS
    + BACKOFF_SECONDS
    + ATTEMPT_MARGIN_SECONDS
    + EUROPE_PMC_MIN_INTERVAL_SECONDS
    > LIVE_LEASE_SECONDS
):  # pragma: no cover - fixed constants
    raise RuntimeError("Live attempt budget exceeds the execution lease")
# Closed vocabulary for diagnostics: reason codes are short snake_case words.
_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")


def _emit(record: dict[str, object]) -> None:
    print(json.dumps(record, sort_keys=True, separators=(",", ":")), file=sys.stderr, flush=True)


def log_request(timing: RequestTiming) -> None:
    _emit({"event": "live_request", **asdict(timing)})


def log_failed_attempt(error: BaseException) -> None:
    reason = str(error) if isinstance(error, FetchDenied) else ""
    _emit(
        {
            "event": "live_attempt_failed",
            "error": type(error).__name__,
            "reason": reason if _REASON.fullmatch(reason) else None,
        }
    )


class LiveWorkerComposition:
    def __init__(
        self,
        config: ProductionServiceConfig,
        *,
        transport: ProtectedTransport | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            "europe-pmc" not in config.live_sources
            or config.live_approval_reference is None
            or config.egress_proxy is None
            or config.parser_spool is None
        ):
            raise FetchDenied("live_worker_unconfigured")
        self._reference = config.live_approval_reference
        self.lease_seconds = LIVE_LEASE_SECONDS
        self._transport = transport or europe_pmc_transport(
            config.egress_proxy,
            log_request,
            deadline_seconds=REQUEST_DEADLINE_SECONDS,
        )
        self._now = now
        self._clock = clock
        self._throttle = SourceThrottle(
            EUROPE_PMC_MIN_INTERVAL_SECONDS, max_concurrent=1, clock=clock
        )
        self._gateway: EuropePmcLiveGateway | None = None
        self.parser = SpoolParser(Path(config.parser_spool), timeout_seconds=PARSER_WAIT_SECONDS)

    def _approval(self, now: datetime) -> LiveSourceApproval:
        return LiveSourceApproval(
            source="europe_pmc",
            purpose="academic_contact_research",
            permission_reference=self._reference,
            valid_until=now + APPROVAL_VALIDITY,
            limits=LiveApiLimits(
                max_concurrent_requests=1,
                min_request_interval_seconds=EUROPE_PMC_MIN_INTERVAL_SECONDS,
                max_articles_per_job=MAX_ARTICLES_PER_JOB,
            ),
        )

    def gateway(self) -> EuropePmcLiveGateway:
        current = self._gateway
        if current is not None and current.stopped:
            # Kept, not renewed: every request through it refuses with
            # europe_pmc_source_stopped, which the durable path records.
            return current
        now = self._now()
        if current is None or current.approval_valid_until - now <= RENEW_BEFORE:
            current = EuropePmcLiveGateway(
                self._approval(now),
                self._transport,
                throttle=self._throttle,
                now=self._now,
                clock=self._clock,
                backoff_wait_seconds=BACKOFF_SECONDS,
                min_backoff_seconds=BACKOFF_SECONDS,
            )
            self._gateway = current
        return current
