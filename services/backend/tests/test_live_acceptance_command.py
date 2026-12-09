"""WP-1.5d-4: argument and configuration refusals of the live acceptance command."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from emailmonitor.jobs.models import JobRequest
from emailmonitor.runtime import live_acceptance
from emailmonitor.runtime.provision import Refused
from emailmonitor.sources.policy import PolicyProposal

ORG = UUID("6d1f2a8e-7c3b-4e59-9a10-2b4c6d8e0f12")
PRINCIPAL = UUID("3c5e7a9b-1d2f-4a6c-8e0b-2d4f6a8c0e1a")
PUBLISHER = UUID("0b9e8d7c-6a5f-4e3d-8c2b-1a0f9e8d7c6b")


def service(kind: str, principal: UUID, **changes: object) -> dict[str, object]:
    body: dict[str, object] = {
        "environment": "production",
        "profile": "production-service",
        "database_url": "postgresql+pg8000://em_worker_1:synthetic-pass@postgres:5432/emailmonitor",
        "broker_url": "pyamqp://em_broker:synthetic-pass@rabbitmq:5672//",
        "internal_network_plaintext": True,
        "queue": "em-" + ORG.hex,
        "organization": str(ORG),
        "process": {"kind": kind, "principal": str(principal)},
        "live_sources": ["europe-pmc"],
        "live_approval_reference": "owner-decision-2026-11-19",
    }
    if kind == "worker":
        body.update(egress_proxy="http://egress-proxy:3128", parser_spool="/run/em-parse-spool")
    body.update(changes)
    return {key: value for key, value in body.items() if value is not None}


def write(folder: Path, worker: dict[str, object], publisher: dict[str, object]) -> None:
    (folder / "worker.json").write_text(json.dumps(worker))
    (folder / "publisher.json").write_text(json.dumps(publisher))


def test_policy_and_job_shapes_are_the_closed_live_ones() -> None:
    policy = PolicyProposal.model_validate(
        live_acceptance.live_policy("owner-decision-2026-11-19", 5, datetime.now(UTC))
    )
    assert policy.execution_mode == "live" and policy.retention.excerpt_days == 30
    assert policy.limits.max_articles_per_job == 5
    request = JobRequest.model_validate(live_acceptance.job_request("asthma", 5))
    assert request.options.max_articles == 5 and request.options.max_search_pages == 1


def test_loads_a_live_worker_and_its_publisher(tmp_path: Path) -> None:
    write(tmp_path, service("worker", PRINCIPAL), service("publisher", PUBLISHER))
    worker, publisher = live_acceptance.load_configs(tmp_path)
    assert worker.organization == publisher.organization == ORG


def test_refuses_a_worker_that_is_not_live(tmp_path: Path) -> None:
    plain: dict[str, object] = {
        "live_sources": [],
        "live_approval_reference": None,
        "egress_proxy": None,
        "parser_spool": None,
    }
    write(
        tmp_path,
        service("worker", PRINCIPAL, **plain),
        service("publisher", PUBLISHER, live_sources=[], live_approval_reference=None),
    )
    with pytest.raises(Refused, match="worker_not_live"):
        live_acceptance.load_configs(tmp_path)


def test_refuses_two_publishers(tmp_path: Path) -> None:
    write(tmp_path, service("publisher", PRINCIPAL), service("publisher", PUBLISHER))
    with pytest.raises(Refused, match="service_configs_invalid"):
        live_acceptance.load_configs(tmp_path)


@pytest.mark.parametrize(
    "arguments",
    [
        ["--query", "asthma", "--max-articles", "26"],
        ["--query", "asthma", "--max-articles", "0"],
        ["--query", "asthma", "--timeout-seconds", "10"],
        ["--query", "asthma AND FIRST_PDATE:[2000 TO 2001]"],
        ["--query", " "],
        ["--query", "x", "--publisher-host", "https://bg.copernicus.org/"],
        ["--query", "x", "--publisher-host", "bg.copernicus.org"],
        [
            "--query",
            "x",
            "--publisher-host",
            "bg.copernicus.org",
            "--host-approval-reference",
            "a b",
        ],
        ["--query", "x", "--host-approval-reference", "owner-approved"],
    ],
)
def test_refuses_out_of_bounds_arguments_before_any_connection(
    tmp_path: Path, arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = live_acceptance.main(
        ["--admin-url-file", str(tmp_path / "absent"), "--secrets", str(tmp_path), *arguments]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().out)["refused"].endswith(
        ("bounds", "invalid", "without_host")
    )
