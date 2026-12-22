"""WP-1.5d-3: the production worker's live Europe PMC composition (no network).

The gateway, its throttle and the proxy transport are shared by every execution
event of the worker process; the approval is renewed before it expires; a source
stopped by a 401 or 403 stays stopped; the parser is the shared-volume spool.
"""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from emailmonitor.fetching.egress import EgressProxyTransport
from emailmonitor.fetching.europepmc import EuropePmcRequest
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.parsing.jats_spool import SpoolParser
from emailmonitor.progress.execution import ExecutionDispatcher
from emailmonitor.runtime.live_worker import LiveWorkerComposition
from emailmonitor.runtime.production_config import ProductionServiceConfig
from emailmonitor.sources.europepmc_live import TransportReply
from emailmonitor.sources.openaccess import PmcIdentifier
from emailmonitor.sources.policy import Operation

ORGANIZATION = UUID("6d1f2a8e-7c3b-4e59-9a10-2b4c6d8e0f12")
PRINCIPAL = UUID("3c5e7a9b-1d2f-4a6c-8e0b-2d4f6a8c0e1a")
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Composition must not open network connections")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)


def config(**changes: Any) -> ProductionServiceConfig:
    body: dict[str, Any] = {
        "environment": "production",
        "profile": "production-service",
        "database_url": "postgresql+pg8000://emailmonitor_worker_login:synthetic-pass@postgres:5432/emailmonitor",
        "broker_url": "pyamqp://emailmonitor_service:synthetic-pass@rabbitmq:5672/emailmonitor",
        "internal_network_plaintext": True,
        "queue": "em-" + ORGANIZATION.hex,
        "organization": str(ORGANIZATION),
        "process": {"kind": "worker", "principal": str(PRINCIPAL)},
        "live_sources": ["europe-pmc"],
        "live_approval_reference": "owner-decision-2026-11-19",
        "egress_proxy": "http://egress-proxy:3128",
        "parser_spool": "/run/em-parse-spool",
    }
    body.update(changes)
    import json

    return ProductionServiceConfig.model_validate_json(json.dumps(body))


class Transport:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.calls = 0

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        self.calls += 1
        return TransportReply(self.status, "text/plain", b"", 1)


class Now:
    def __init__(self) -> None:
        self.value = NOW

    def __call__(self) -> datetime:
        return self.value


def test_default_transport_is_the_compose_egress_proxy() -> None:
    live = LiveWorkerComposition(config(), now=lambda: NOW)
    assert isinstance(live._transport, EgressProxyTransport)
    assert isinstance(live.parser, SpoolParser)
    assert str(live.parser.requests) == "/run/em-parse-spool/requests"


def test_one_gateway_and_throttle_until_the_approval_needs_renewal() -> None:
    now = Now()
    transport = Transport()
    live = LiveWorkerComposition(config(), transport=transport, now=now)
    first = live.gateway()
    assert live.gateway() is first
    assert first.approval_valid_until == NOW + timedelta(days=1)
    now.value = NOW + timedelta(hours=22, minutes=59)
    assert live.gateway() is first
    now.value = NOW + timedelta(hours=23)
    renewed = live.gateway()
    assert renewed is not first
    assert renewed._throttle is first._throttle and renewed._transport is transport
    assert renewed.approval_valid_until == now.value + timedelta(days=1)


def test_a_stopped_source_stays_stopped() -> None:
    now = Now()
    live = LiveWorkerComposition(config(), transport=Transport(status=403), now=now)
    gateway = live.gateway()
    request = EuropePmcRequest(pmcid=PmcIdentifier(value="PMC10293847"))
    with pytest.raises(FetchDenied):
        gateway.fetch(request)
    assert gateway.stopped
    now.value = NOW + timedelta(days=2)  # even past renewal
    assert live.gateway() is gateway
    with pytest.raises(FetchDenied, match="europe_pmc_source_stopped"):
        live.gateway().fetch(request)


def test_needs_the_full_live_configuration() -> None:
    plain = config(
        live_sources=[], live_approval_reference=None, egress_proxy=None, parser_spool=None
    )
    with pytest.raises(FetchDenied, match="live_worker_unconfigured"):
        LiveWorkerComposition(plain, transport=Transport())


def test_worker_executor_routes_live_work_to_the_shared_gateway_and_spool() -> None:
    from types import SimpleNamespace

    from emailmonitor.runtime.worker import ServiceWorker

    live = LiveWorkerComposition(config(), transport=Transport(), now=lambda: NOW)
    owner = SimpleNamespace(live=live, channel=None)
    progress = SimpleNamespace(settings=config().settings(), database=object(), token=object())
    dispatcher = ServiceWorker.executor(owner, progress)  # type: ignore[arg-type]
    assert isinstance(dispatcher, ExecutionDispatcher) and dispatcher.live is not None
    assert dispatcher.live.gateway is live.gateway() and dispatcher.live.parser is live.parser


def test_live_attempt_fits_inside_its_lease() -> None:
    # WP-1.5d-6: the lease is not renewed while an item runs, so one request and
    # one isolated parse must end inside it (the first live run had a 30 s lease,
    # a 60 s request deadline and a 60 s parser wait).
    from emailmonitor.runtime import live_worker
    from emailmonitor.sources.europepmc_live import EUROPE_PMC_MIN_INTERVAL_SECONDS

    composed = LiveWorkerComposition(config())
    transport = composed._transport
    assert isinstance(transport, EgressProxyTransport)
    # Document 98 WP3 (decision L2): 180 s, with 60 s for the landing-page step.
    assert composed.lease_seconds == live_worker.LIVE_LEASE_SECONDS == 180
    assert transport.deadline_seconds == live_worker.REQUEST_DEADLINE_SECONDS
    assert composed.parser.timeout_seconds == live_worker.PARSER_WAIT_SECONDS
    assert (
        transport.deadline_seconds
        + composed.parser.timeout_seconds
        + live_worker.BACKOFF_SECONDS
        + live_worker.ATTEMPT_MARGIN_SECONDS
        + EUROPE_PMC_MIN_INTERVAL_SECONDS
        + live_worker.LANDING_SECONDS
        <= composed.lease_seconds
    )
    assert composed.landing is None  # no operator contact configured
    # The fixture worker's configured lease is unchanged; live uses its own.
    assert config().lease_seconds == 30
    assert transport.on_timing is live_worker.log_request


def test_live_diagnostics_carry_no_url_query_or_body(capsys: pytest.CaptureFixture[str]) -> None:
    import json

    from emailmonitor.fetching.egress import RequestTiming
    from emailmonitor.runtime.live_worker import log_failed_attempt, log_request

    log_request(
        RequestTiming(
            operation="full_text",
            host="www.ebi.ac.uk",
            reused_connection=True,
            reconnected=False,
            connect_ms=0,
            tls_ms=0,
            ttfb_ms=31000,
            body_ms=200,
            total_ms=31250,
            status=200,
            response_bytes=91796,
            outcome="ok",
        )
    )
    log_failed_attempt(FetchDenied("egress_deadline_exceeded"))
    log_failed_attempt(ValueError("https://www.ebi.ac.uk/x?query=secret someone@example.org"))
    log_failed_attempt(FetchDenied("Not a reason code: https://example.org"))
    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert lines[0]["event"] == "live_request" and lines[0]["ttfb_ms"] == 31000
    assert lines[1] == {
        "event": "live_attempt_failed",
        "error": "FetchDenied",
        "reason": "egress_deadline_exceeded",
    }
    assert lines[2] == {"event": "live_attempt_failed", "error": "ValueError", "reason": None}
    assert lines[3]["reason"] is None
    rendered = json.dumps(lines)
    assert "query" not in rendered and "@" not in rendered and "http" not in rendered


@pytest.mark.parametrize("fails", [False, True])
def test_worker_runs_live_events_with_the_live_lease(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fails: bool
) -> None:
    import json
    from types import SimpleNamespace
    from uuid import uuid4

    from emailmonitor.runtime import worker as worker_module

    seen: list[int] = []

    def execute(progress: object, organization: UUID, body: object, **kw: Any) -> bool:
        seen.append(kw["seconds"])
        if fails:
            raise FetchDenied("egress_deadline_exceeded")
        return True

    monkeypatch.setattr(worker_module, "execute", execute)
    monkeypatch.setattr(worker_module, "Progress", lambda *a: object())
    service: Any = object.__new__(worker_module.ServiceWorker)
    service.closed = False
    service.config = config()
    service.database = None
    service.settings = None
    service.live = SimpleNamespace(lease_seconds=120)
    body = {
        "organization_id": str(ORGANIZATION),
        "job_id": str(uuid4()),
        "event_id": str(uuid4()),
        "item_id": str(uuid4()),
        "generation": 1,
    }
    if fails:
        with pytest.raises(FetchDenied):
            service.execute(body)
        line = json.loads(capsys.readouterr().err.strip())
        assert line == {
            "event": "live_attempt_failed",
            "error": "FetchDenied",
            "reason": "egress_deadline_exceeded",
        }
    else:
        assert service.execute(body) is True
    assert seen == [120]


def test_live_gateway_waits_out_a_short_backoff_after_503() -> None:
    # WP-1.5d-7: a 503 pauses the source for BACKOFF_SECONDS; the next request
    # waits inside its attempt (counted in the budget) instead of failing at once.
    from emailmonitor.runtime import live_worker

    clock = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    class XmlTransport(Transport):
        def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
            self.calls += 1
            return TransportReply(self.status, "application/xml", b"<article/>", 1)

    transport = XmlTransport(503)
    composed = LiveWorkerComposition(
        config(), transport=transport, now=Now(), clock=lambda: clock[0]
    )
    gateway = composed.gateway()
    gateway._sleep = sleep
    request = EuropePmcRequest(pmcid=PmcIdentifier(value="PMC1234567"))
    with pytest.raises(FetchDenied, match="europe_pmc_rate_limited"):
        gateway.fetch(request)
    transport.status = 200
    gateway.fetch(request)
    assert transport.calls == 2
    assert gateway.backoff_waits == 1
    assert gateway.backoff_waited_seconds == pytest.approx(live_worker.BACKOFF_SECONDS)


CONTACT = "operator@synthetic-operator.example"
PUBLISHER = "journal.synthetic-publisher.example"


def test_landing_pages_compose_with_the_operator_contact_only() -> None:
    from emailmonitor.runtime import live_worker
    from emailmonitor.sources.scholarly_live import ScholarlySource

    composed = LiveWorkerComposition(config(operator_contact=CONTACT, publisher_hosts=[PUBLISHER]))
    landing = composed.landing
    assert landing is not None
    assert landing.proxy_allowlist == frozenset({PUBLISHER})
    assert landing.max_pace_wait_seconds == live_worker.PAGE_PACE_WAIT_SECONDS
    crossref = landing.crossref
    assert crossref.config.source is ScholarlySource.CROSSREF
    assert crossref.config.contact_email is not None
    assert crossref.config.contact_email.get_secret_value() == CONTACT
    transport = crossref._transport
    assert isinstance(transport, EgressProxyTransport)
    assert transport.allowed_hosts == frozenset({"api.crossref.org"})
    assert transport.deadline_seconds == live_worker.CROSSREF_DEADLINE_SECONDS
    assert transport.user_agent.startswith("AuthorRelay/") and CONTACT in transport.user_agent
    policy = landing.policy_for(ORGANIZATION, frozenset({PUBLISHER}))
    assert policy.proxy_allowlist == frozenset({PUBLISHER})
    # The contact never appears in a repr of the configuration.
    assert CONTACT not in repr(config(operator_contact=CONTACT))
    # The dispatcher hands the landing step to the live journey.
    from types import SimpleNamespace

    from emailmonitor.runtime.worker import ServiceWorker

    owner = SimpleNamespace(live=composed, channel=None)
    progress = SimpleNamespace(settings=config().settings(), database=object(), token=object())
    dispatcher = ServiceWorker.executor(owner, progress)  # type: ignore[arg-type]
    assert dispatcher.live is not None and dispatcher.live.landing is landing


@pytest.mark.parametrize(
    "changes",
    [
        {"operator_contact": "not-an-address"},
        {"operator_contact": "mailto:" + CONTACT},
        {"publisher_hosts": [PUBLISHER]},  # hosts without a contact
        {"operator_contact": CONTACT, "publisher_hosts": ["Journal.Example"]},
        {"operator_contact": CONTACT, "publisher_hosts": ["*.example.org"]},
    ],
)
def test_landing_configuration_is_refused_when_malformed(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        config(**changes)


def test_operator_contact_needs_a_live_worker() -> None:
    with pytest.raises(ValueError):
        config(
            operator_contact=CONTACT,
            live_sources=[],
            live_approval_reference=None,
            egress_proxy=None,
            parser_spool=None,
        )


def test_pmc_cloud_gateway_needs_its_own_approval_and_stops_alone() -> None:
    assert LiveWorkerComposition(config(), now=lambda: NOW).cloud() is None
    search, cloud = Transport(), Transport(status=403)
    live = LiveWorkerComposition(
        config(pmc_cloud_approval_reference="owner-decision-2026-12-22"),
        transport=search,
        cloud_transport=cloud,
        now=lambda: NOW,
    )
    gateway = live.cloud()
    assert gateway is not None and live.cloud() is gateway
    assert gateway._throttle is not live.gateway()._throttle
    request = EuropePmcRequest(pmcid=PmcIdentifier(value="PMC10293847"))
    with pytest.raises(FetchDenied, match="pmc_cloud_access_refused"):
        gateway.fetch(request)
    assert live.cloud() is gateway and gateway.stopped and not live.gateway().stopped
    assert (cloud.calls, search.calls) == (1, 0)
    built = LiveWorkerComposition(
        config(pmc_cloud_approval_reference="owner-decision-2026-12-22"), now=lambda: NOW
    )
    assert isinstance(built._cloud_transport, EgressProxyTransport)
    assert built._cloud_transport.allowed_hosts == {"pmc-oa-opendata.s3.amazonaws.com"}


def test_pmc_cloud_approval_needs_a_live_worker() -> None:
    with pytest.raises(ValueError, match="PMC Cloud Service needs a live worker"):
        config(
            live_sources=[],
            live_approval_reference=None,
            egress_proxy=None,
            parser_spool=None,
            pmc_cloud_approval_reference="owner-decision-2026-12-22",
        )
