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
from typing import TYPE_CHECKING, Literal

from emailmonitor.fetching.egress import RequestTiming, europe_pmc_transport, pmc_cloud_transport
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
from emailmonitor.sources.pmc_cloud import PmcCloudGateway

if TYPE_CHECKING:
    from emailmonitor.config import Settings
    from emailmonitor.extraction.citation_meta import PageObservation
    from emailmonitor.progress.landing import LandingPages

APPROVAL_VALIDITY = timedelta(days=1)
RENEW_BEFORE = timedelta(hours=1)
MAX_ARTICLES_PER_JOB = 500
# One live attempt: at most one request and one parse (WP-1.5d-6), plus, since
# document 98 WP3 (decision L2), the landing-page step: one Crossref lookup,
# robots.txt and the page, and one page parse.
LIVE_LEASE_SECONDS = 180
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
# Landing-page step budget (document 98 section 3.2): Crossref 20 s; robots.txt
# and the page 12.5 s each (25 s together); the page parse 10 s; a per-host pace
# wait longer than 5 s is not waited out: the page is refused for this attempt.
CROSSREF_DEADLINE_SECONDS = 20.0
CROSSREF_MIN_INTERVAL_SECONDS = 1.0
CROSSREF_DAILY_BUDGET = 10_000
PAGE_REQUEST_DEADLINE_SECONDS = 12.5
PAGE_PARSER_WAIT_SECONDS = 10.0
PAGE_PACE_WAIT_SECONDS = 5.0
LANDING_SECONDS = (
    CROSSREF_DEADLINE_SECONDS
    + 2 * PAGE_REQUEST_DEADLINE_SECONDS
    + PAGE_PARSER_WAIT_SECONDS
    + PAGE_PACE_WAIT_SECONDS
)
if (
    REQUEST_DEADLINE_SECONDS
    + PARSER_WAIT_SECONDS
    + BACKOFF_SECONDS
    + ATTEMPT_MARGIN_SECONDS
    + EUROPE_PMC_MIN_INTERVAL_SECONDS
    + LANDING_SECONDS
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
        cloud_transport: ProtectedTransport | None = None,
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
        # Document 113: the PMC Cloud Service has its own approval, pace, back-off and
        # stop switch, so trouble at one source never hides behind the other.
        self._cloud_reference = config.pmc_cloud_approval_reference
        self._cloud_transport = (
            None
            if self._cloud_reference is None
            else cloud_transport
            or pmc_cloud_transport(
                config.egress_proxy, log_request, deadline_seconds=REQUEST_DEADLINE_SECONDS
            )
        )
        self._cloud_throttle = SourceThrottle(
            EUROPE_PMC_MIN_INTERVAL_SECONDS, max_concurrent=1, clock=clock
        )
        self._cloud: PmcCloudGateway | None = None
        self.parser = SpoolParser(Path(config.parser_spool), timeout_seconds=PARSER_WAIT_SECONDS)
        self.landing = (
            landing_pages(config, clock=clock) if config.operator_contact is not None else None
        )

    def _approval(
        self,
        now: datetime,
        reference: str,
        source: Literal["europe_pmc", "pmc_cloud"] = "europe_pmc",
    ) -> LiveSourceApproval:
        return LiveSourceApproval(
            source=source,
            purpose="academic_contact_research",
            permission_reference=reference,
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
                self._approval(now, self._reference),
                self._transport,
                throttle=self._throttle,
                now=self._now,
                clock=self._clock,
                backoff_wait_seconds=BACKOFF_SECONDS,
                min_backoff_seconds=BACKOFF_SECONDS,
            )
            self._gateway = current
        return current

    def cloud(self) -> PmcCloudGateway | None:
        """The PMC Cloud Service gateway, or None when its approval is not configured."""
        if self._cloud_reference is None:
            return None
        current = self._cloud
        if current is not None and current.stopped:
            return current
        now = self._now()
        if current is None or current.approval_valid_until - now <= RENEW_BEFORE:
            current = PmcCloudGateway(
                self._approval(now, self._cloud_reference, "pmc_cloud"),
                self._cloud_transport,
                throttle=self._cloud_throttle,
                now=self._now,
                clock=self._clock,
                backoff_wait_seconds=BACKOFF_SECONDS,
                min_backoff_seconds=BACKOFF_SECONDS,
            )
            self._cloud = current
        return current


def landing_pages(
    config: ProductionServiceConfig, *, clock: Callable[[], float] = time.monotonic
) -> LandingPages:
    """The landing-page step for this tenant's live worker (document 98 WP3).

    Built only with the operator contact (decision L1) from the secret configuration.
    Crossref and the publisher pages go through the same egress proxy; the proxy
    allow list still decides which hosts exist at all.
    """
    from pydantic import SecretStr

    from emailmonitor.fetching.egress import scholarly_transport
    from emailmonitor.fetching.publisher_gateway import publisher_gateway
    from emailmonitor.fetching.publisher_policy import user_agent
    from emailmonitor.parsing.page_protocol import PageExpectation
    from emailmonitor.progress.landing import LandingPages
    from emailmonitor.sources.scholarly_live import Crossref, ScholarlyConfig, ScholarlySource

    contact = config.operator_contact
    if contact is None or config.egress_proxy is None or config.parser_spool is None:
        raise FetchDenied("landing_pages_unconfigured")
    mailto = f"mailto:{contact}"
    crossref = Crossref(
        ScholarlyConfig(
            source=ScholarlySource.CROSSREF,
            daily_budget=CROSSREF_DAILY_BUDGET,
            min_interval_seconds=CROSSREF_MIN_INTERVAL_SECONDS,
            contact_email=SecretStr(contact),
        ),
        scholarly_transport(
            config.egress_proxy,
            "api.crossref.org",
            log_request,
            deadline_seconds=CROSSREF_DEADLINE_SECONDS,
            user_agent=user_agent(mailto),
        ),
        clock=clock,
    )
    proxy = config.egress_proxy
    pages = SpoolParser(Path(config.parser_spool), timeout_seconds=PAGE_PARSER_WAIT_SECONDS)

    def parse(settings: Settings, data: bytes, expected: PageExpectation) -> PageObservation:
        return pages.page(settings, data, expected)

    return LandingPages(
        crossref=crossref,
        policy_for=lambda org, hosts: publisher_gateway(
            org,
            hosts,
            config.publisher_hosts,
            mailto,
            proxy,
            on_timing=log_request,
            deadline_seconds=PAGE_REQUEST_DEADLINE_SECONDS,
        ),
        proxy_allowlist=config.publisher_hosts,
        parser=parse,
        max_pace_wait_seconds=PAGE_PACE_WAIT_SECONDS,
    )
