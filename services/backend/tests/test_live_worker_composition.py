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
