"""WP-1.5b: closed production service configuration (document 96 section 3.1).

The test runtime models are unchanged (``test_service_config.py`` pins their schema);
these tests cover the separate production model, the ``Settings`` live-source field,
the production queue namespace and entrypoint selection. No network is opened.
"""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock
from uuid import UUID

import pytest
from emailmonitor.config import Settings
from emailmonitor.jobs.queues import owned_queues, phase_queue
from emailmonitor.runtime import entrypoint
from emailmonitor.runtime.production_config import ProductionServiceConfig, production_queue
from emailmonitor.runtime.publisher import PublisherError
from emailmonitor.runtime.service_config import ServiceRuntimeConfig
from pydantic import ValidationError

ORGANIZATION = UUID("6d1f2a8e-7c3b-4e59-9a10-2b4c6d8e0f12")
OTHER = UUID("0b9e8d7c-6a5f-4e3d-8c2b-1a0f9e8d7c6b")
PRINCIPAL = UUID("3c5e7a9b-1d2f-4a6c-8e0b-2d4f6a8c0e1a")
DATABASE = "postgresql+pg8000://emailmonitor_worker_login:synthetic-pass@postgres:5432/emailmonitor"
BROKER = "pyamqp://emailmonitor_service:synthetic-pass@rabbitmq:5672/emailmonitor"


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Configuration validation must not open network connections")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)


def document(kind: str = "worker", /, **changes: object) -> dict[str, Any]:
    body: dict[str, Any] = {
        "environment": "production",
        "profile": "production-service",
        "database_url": DATABASE,
        "broker_url": BROKER,
        "internal_network_plaintext": True,
        "queue": "em-" + ORGANIZATION.hex,
        "organization": str(ORGANIZATION),
        "process": {"kind": kind, "principal": str(PRINCIPAL)},
    }
    for key, value in changes.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    return body


def parse(body: dict[str, Any]) -> ProductionServiceConfig:
    return ProductionServiceConfig.model_validate_json(json.dumps(body))


# --------------------------------------------------------------------- model


@pytest.mark.parametrize("kind", ["worker", "publisher"])
def test_valid_production_document(kind: str) -> None:
    config = parse(document(kind))
    assert config.queue == production_queue(ORGANIZATION)
    assert config.process.kind == kind and config.lease_seconds == 30
    assert config.live_sources == frozenset() and config.live_approval_reference is None
    settings = config.settings()
    assert settings.environment == "production"
    assert settings.fixture_mode is False and settings.identity_stub is False
    assert "synthetic-pass" not in repr(config) and "postgres:" not in repr(config)
    assert ProductionServiceConfig.model_config == {
        "extra": "forbid",
        "frozen": True,
        "strict": True,
    }


def test_default_broker_vhost_is_accepted() -> None:
    base = BROKER.rsplit("/", 1)[0]
    assert parse(document(broker_url=base + "//")).queue
    with pytest.raises(ValidationError):
        parse(document(broker_url=base + "///"))


def test_live_source_with_approval_reaches_settings() -> None:
    config = parse(
        document(
            live_sources=["europe-pmc"],
            live_approval_reference="owner-decision-2026-11-19",
            egress_proxy="http://egress-proxy:3128",
            parser_spool="/run/em-parse-spool",
        )
    )
    assert config.egress_proxy == "http://egress-proxy:3128"
    assert config.parser_spool == "/run/em-parse-spool"
    publisher = parse(
        document(
            "publisher",
            live_sources=["europe-pmc"],
            live_approval_reference="owner-decision-2026-11-19",
        )
    )
    assert publisher.egress_proxy is None and publisher.parser_spool is None
    settings = config.settings()
    assert settings.live_sources == frozenset({"europe-pmc"})
    assert settings.live_approval_reference == "owner-decision-2026-11-19"
    assert settings.live_sources_enabled is False


@pytest.mark.parametrize(
    "changes",
    [
        # the test runtime's loopback values are not production values
        {"database_url": DATABASE.replace("@postgres:", "@127.0.0.1:")},
        {"broker_url": BROKER.replace("@rabbitmq:", "@127.0.0.1:")},
        {"database_url": DATABASE.replace("@postgres:", "@localhost:")},
        # unknown or attacker-chosen hosts, ports, drivers, options
        {"database_url": DATABASE.replace("@postgres:", "@db.example.org:")},
        {"database_url": DATABASE.replace("@postgres:", "@rabbitmq:")},
        {"broker_url": BROKER.replace("@rabbitmq:", "@postgres:")},
        {"database_url": DATABASE.replace(":5432/", ":5433/")},
        {"broker_url": BROKER.replace(":5672/", ":5671/")},
        {"database_url": DATABASE.replace("postgresql+pg8000", "postgresql+psycopg")},
        {"broker_url": BROKER.replace("pyamqp", "amqps")},
        {"database_url": DATABASE + "?sslmode=disable"},
        {"database_url": DATABASE + "#x"},
        {"broker_url": BROKER + ";x"},
        {"database_url": DATABASE.replace("emailmonitor_worker_login:synthetic-pass@", "")},
        {"database_url": DATABASE.replace(":synthetic-pass@", "@")},
        {"broker_url": BROKER.replace("emailmonitor_service:synthetic-pass@", "")},
        {"database_url": DATABASE.replace("/emailmonitor", "/")},
        {"database_url": DATABASE.replace("/emailmonitor", "/a/b")},
        {"database_url": DATABASE.replace("@postgres", "@x@postgres")},
        {"database_url": " " + DATABASE},
        {"database_url": "postgresql+pg8000://u:p@[::1]:5432/emailmonitor"},
        # tenant queue
        {"queue": "em-fixture-" + ORGANIZATION.hex},
        {"queue": "em-" + OTHER.hex},
        {"queue": "em-" + ORGANIZATION.hex.upper()},
        {"organization": str(UUID(int=0)), "queue": "em-" + UUID(int=0).hex},
        # explicit plaintext acknowledgement, closed profile and environment
        {"internal_network_plaintext": False},
        {"internal_network_plaintext": None},
        {"profile": "authored-html-service-reference"},
        {"profile": None},
        {"environment": "test"},
        # test-only flags and unknown keys are not accepted
        {"identity_stub": True},
        {"fixture_mode": True},
        {"live_sources_enabled": True},
        {"egress_proxy": "http://egress-proxy:3128"},
        # live sources: closed set, approval reference required both ways
        {"live_sources": ["openalex"], "live_approval_reference": "x"},
        {"live_sources": ["europe-pmc"]},
        {"live_approval_reference": "owner-decision-2026-11-19"},
        {"live_sources": ["europe-pmc"], "live_approval_reference": "has spaces"},
        # live work needs exactly the Compose proxy and the parser spool (WP-1.5d-3)
        {"parser_spool": "/run/em-parse-spool"},
        {
            "live_sources": ["europe-pmc"],
            "live_approval_reference": "owner-decision-2026-11-19",
        },
        {
            "live_sources": ["europe-pmc"],
            "live_approval_reference": "owner-decision-2026-11-19",
            "egress_proxy": "http://egress-proxy:3128",
        },
        {
            "live_sources": ["europe-pmc"],
            "live_approval_reference": "owner-decision-2026-11-19",
            "parser_spool": "/run/em-parse-spool",
        },
        {
            "process": {"kind": "publisher", "principal": str(PRINCIPAL)},
            "live_sources": ["europe-pmc"],
            "live_approval_reference": "owner-decision-2026-11-19",
            "egress_proxy": "http://egress-proxy:3128",
            "parser_spool": "/run/em-parse-spool",
        },
        {
            "live_sources": ["europe-pmc"],
            "live_approval_reference": "owner-decision-2026-11-19",
            "egress_proxy": "http://attacker.example:3128",
            "parser_spool": "/run/em-parse-spool",
        },
        {
            "live_sources": ["europe-pmc"],
            "live_approval_reference": "owner-decision-2026-11-19",
            "egress_proxy": "http://egress-proxy:3128",
            "parser_spool": "/tmp/spool",
        },
        {"lease_seconds": 121},
        {"process": {"kind": "worker", "principal": str(UUID(int=0))}},
    ],
)
def test_production_model_refuses(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        parse(document("worker", **changes))


def test_refusal_does_not_echo_credentials() -> None:
    with pytest.raises(ValidationError) as caught:
        parse(document(database_url=DATABASE.replace("@postgres:", "@127.0.0.1:")))
    assert "synthetic-pass" not in str(caught.value)


def test_test_runtime_model_still_refuses_production_values() -> None:
    body = document()
    with pytest.raises(ValidationError):
        ServiceRuntimeConfig.model_validate_json(json.dumps(body))
    test_like = {
        key: body[key] for key in ("database_url", "broker_url", "organization", "process")
    }
    test_like.update(environment="test", queue="em-fixture-" + ORGANIZATION.hex)
    with pytest.raises(ValidationError):
        ServiceRuntimeConfig.model_validate_json(json.dumps(test_like))


# ------------------------------------------------------------------ settings


@pytest.mark.parametrize("environment", ["test", "development"])
def test_live_sources_need_production(environment: str) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(
            {
                "environment": environment,
                "live_sources": frozenset({"europe-pmc"}),
                "live_approval_reference": "owner-decision-2026-11-19",
            }
        )


def test_live_sources_never_come_from_the_process_environment() -> None:
    for env in (
        {"EMAILMONITOR_LIVE_SOURCES": "true"},
        {"EMAILMONITOR_LIVE_APPROVAL_REFERENCE": "true"},
        {"EMAILMONITOR_LIVE_SOURCES_ENABLED": "true"},
    ):
        with pytest.raises(ValueError):
            Settings.from_environment(env)
    assert Settings.from_environment({}).live_sources == frozenset()


# -------------------------------------------------------------------- queues


def test_production_queue_namespace_routes_phases() -> None:
    namespace = production_queue(ORGANIZATION)
    assert owned_queues(namespace) == (
        namespace,
        namespace + "-fixture-io",
        namespace + "-parse",
        namespace + "-export",
    )
    for bad in ("em-" + ORGANIZATION.hex[:-1], "em-" + ORGANIZATION.hex + "0", "em-xyz", "em-"):
        with pytest.raises(ValueError):
            phase_queue(bad, "parse")
    assert phase_queue("em-fixture-" + ORGANIZATION.hex, "export").endswith("-export")


# ---------------------------------------------------------------- entrypoint


def write(tmp_path: Path, body: dict[str, Any] | bytes) -> Path:
    path = tmp_path / "service.json"
    path.write_bytes(body if isinstance(body, bytes) else json.dumps(body).encode())
    return path


def test_entrypoint_selects_the_model_by_environment(tmp_path: Path) -> None:
    production = entrypoint.load_config(write(tmp_path, document()))
    assert type(production) is ProductionServiceConfig
    test_body = {
        "environment": "test",
        "database_url": "postgresql+pg8000://service:synthetic@127.0.0.1:5432/disposable",
        "broker_url": "pyamqp://service:synthetic@127.0.0.1:5672/disposable",
        "queue": "em-fixture-" + ORGANIZATION.hex,
        "organization": str(ORGANIZATION),
        "process": {"kind": "worker", "principal": str(PRINCIPAL)},
    }
    assert type(entrypoint.load_config(write(tmp_path, test_body))) is ServiceRuntimeConfig


@pytest.mark.parametrize(
    "body",
    [
        b'{"environment":"development"}',
        b'{"environment":"Production"}',
        b'{"environment":["production"]}',
        b'["production"]',
        b"not json",
        b"[" * 20_000,
        b"{}",
    ],
)
def test_entrypoint_refuses_unknown_environments(tmp_path: Path, body: bytes) -> None:
    with pytest.raises(ValueError, match="Bounded explicit service configuration required"):
        entrypoint.load_config(write(tmp_path, body[:16_384]))


def test_invalid_production_api_document_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, {"environment": "production"})
    monkeypatch.setattr(sys, "argv", ["service", "api", "--config", str(path)])
    assert entrypoint.main() == 1
    assert capsys.readouterr() == ("", "service_runtime_failed\n")


@pytest.mark.parametrize("command", ["worker", "publish-once", "check", "api"])
@pytest.mark.parametrize(
    "body",
    [
        b'{"environment":"production","profile":"production-service"}',
        json.dumps(document(database_url=DATABASE.replace("@postgres:", "@127.0.0.1:"))).encode(),
        json.dumps(document(queue="em-fixture-" + ORGANIZATION.hex)).encode(),
    ],
)
def test_production_refusal_precedes_execution_imports_in_fresh_process(
    tmp_path: Path, command: str, body: bytes
) -> None:
    from test_service_entrypoint_imports import REFUSAL_PROBE, SOURCE, run_refusal_probe

    config = write(tmp_path, body)
    result = run_refusal_probe(
        tmp_path,
        [sys.executable, "-I", "-B", "-c", REFUSAL_PROBE, str(SOURCE), str(config), command],
    )
    assert (result.returncode, result.stdout, result.stderr) == (
        1,
        b"",
        b"service_runtime_failed\n",
    )


# -------------------------------------------------------------------- worker


def test_production_worker_uses_production_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from emailmonitor.runtime import worker as worker_module

    database = MagicMock(organization=ORGANIZATION)
    monkeypatch.setattr(worker_module, "ServiceDatabase", Mock(return_value=database))
    service = worker_module.ServiceWorker(parse(document()))
    try:
        assert service.settings.environment == "production"
        assert service.settings.fixture_mode is False
        assert service.application.conf.task_default_queue == "em-" + ORGANIZATION.hex
    finally:
        service.close()


def test_production_worker_refuses_another_tenants_login(monkeypatch: pytest.MonkeyPatch) -> None:
    from emailmonitor.runtime import worker as worker_module

    database = MagicMock(organization=OTHER)
    monkeypatch.setattr(worker_module, "ServiceDatabase", Mock(return_value=database))
    with pytest.raises(ValueError, match="Registered service tenant must match queue tenant"):
        worker_module.ServiceWorker(parse(document()))


def test_production_publisher_refuses_another_tenants_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from emailmonitor.runtime import service_publisher

    database = MagicMock(organization=OTHER)
    monkeypatch.setattr(service_publisher, "ServiceDatabase", Mock(return_value=database))
    connection = Mock()
    monkeypatch.setattr(service_publisher, "Connection", connection)
    with pytest.raises(PublisherError, match="Service publication failed"):
        service_publisher.publish_service_once(parse(document("publisher")))
    connection.assert_not_called()
    database.engine.begin.assert_not_called()
