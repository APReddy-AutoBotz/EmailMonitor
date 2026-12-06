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

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from emailmonitor.fetching.egress import europe_pmc_transport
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
        self._transport = transport or europe_pmc_transport(config.egress_proxy)
        self._now = now
        self._clock = clock
        self._throttle = SourceThrottle(
            EUROPE_PMC_MIN_INTERVAL_SECONDS, max_concurrent=1, clock=clock
        )
        self._gateway: EuropePmcLiveGateway | None = None
        self.parser = SpoolParser(Path(config.parser_spool))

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
            )
            self._gateway = current
        return current
