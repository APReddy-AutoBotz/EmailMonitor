"""``provision live-source`` (document 126): allow live reading for one company only."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from emailmonitor.runtime import provision
from emailmonitor.runtime.production_api import ProductionAPI
from emailmonitor.runtime.production_config import ProductionServiceConfig, production_queue
from sqlalchemy import create_engine, text
from test_production_identity import SECRET
from test_provision_api import IDENTITY, read, secrets
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

NAMES = ("worker.json", "publisher.json", "api.json")


def service(org: UUID, kind: str) -> str:
    return ProductionServiceConfig.model_validate(
        {
            "environment": "production",
            "profile": "production-service",
            "database_url": f"postgresql+pg8000://em_{kind}_{org.hex[:8]}:synthetic"
            "@postgres:5432/emailmonitor",
            "broker_url": "pyamqp://em_broker:synthetic@rabbitmq:5672//",
            "internal_network_plaintext": True,
            "queue": production_queue(org),
            "organization": org,
            "process": {"kind": kind, "principal": uuid4()},
            "lease_seconds": 30 if kind == "worker" else 5,
        }
    ).model_dump_json()


def installation(folder: Path, org: UUID) -> Path:
    """The three files of a finished installation without a live source."""
    out = secrets(folder)
    for kind in ("worker", "publisher"):
        (out / f"{kind}.json").write_text(service(org, kind), encoding="utf-8")
    tenants = [{"organization": org, "worker": uuid4(), "publisher": uuid4()}]
    api = provision.api_document(
        out,
        tenants,
        identity=IDENTITY,
        public_origin="https://localhost:8443",
        scheduler=True,
        mail_reading=False,
        live={},
    )
    (out / "api.json").write_text(api.model_dump_json(), encoding="utf-8")
    return out


def files(out: Path) -> dict[str, str]:
    return {name: (out / name).read_text(encoding="utf-8") for name in NAMES}


def allowed(admin: Any) -> list[tuple[UUID, str]]:
    with admin.connect() as c:
        return [
            (row.organization_id, row.approval_reference)
            for row in c.execute(
                text(
                    "SELECT organization_id,approval_reference FROM "
                    "emailmonitor.tenant_live_sources WHERE organization_id=ANY(:orgs)"
                ),
                {"orgs": ORGS},
            )
        ]


ORGS: list[UUID] = []


def test_one_company_is_allowed_and_nothing_else_changes(
    scenario: Scenario, tmp_path: Path
) -> None:
    ours, theirs = scenario.organizations
    ORGS[:] = [ours, theirs]
    out = installation(tmp_path, ours)
    before = files(out)
    admin = create_engine(scenario.admin_url)

    for reference, cloud, reason in (
        (None, None, "live_approval_reference_required"),
        ("two words", None, "approval_reference_invalid"),
        ("owner-ok", "two words", "approval_reference_invalid"),
    ):
        with pytest.raises(provision.Refused, match=reason):
            provision.provision_live_source(admin, out, None, reference, cloud)
    with pytest.raises(provision.Refused, match="organization_mismatch"):
        provision.provision_live_source(admin, out, theirs, "owner-ok")
    assert files(out) == before and allowed(admin) == []

    result = provision.provision_live_source(admin, out, None, "owner-ok")
    assert result == {
        "organization": str(ours),
        "live_source": "enabled",
        "pmc_cloud": False,
        "written": sorted(NAMES),
    }
    assert allowed(admin) == [(ours, "owner-ok")]
    live = {"live_sources", "live_approval_reference", "egress_proxy", "parser_spool"}
    for name, old in before.items():
        # Compared as settings: a set of host names has no order in the file.
        model: Any = ProductionAPI if name == "api.json" else ProductionServiceConfig
        new, was = model.model_validate_json(files(out)[name]), model.model_validate_json(old)
        changed = {key for key in model.model_fields if getattr(new, key) != getattr(was, key)}
        assert changed <= live and new.live_sources == {"europe-pmc"}
        assert (out / f"{name}.previous").read_text(encoding="utf-8") == old
        assert (out / name).stat().st_mode & 0o777 == 0o600
    # The sign-in secret and the scheduler survive the rewrite.
    assert SECRET in files(out)["api.json"] and read(out).scheduler

    # Reading still needs a source policy approved in the app; this approves none.
    with admin.connect() as c:
        policies = c.scalar(
            text(
                "SELECT count(*) FROM emailmonitor.source_policies "
                "WHERE organization_id=:org AND source_id='europe-pmc-live'"
            ),
            {"org": ours},
        )
    assert policies == 0

    # Again: nothing changes, and the first approval stays on record.
    after = files(out)
    again = provision.provision_live_source(admin, out, ours, "another-ref")
    assert again["live_source"] == "already_enabled" and again["written"] == []
    assert files(out) == after and allowed(admin) == [(ours, "owner-ok")]

    # The faster reading can be allowed later; it changes the worker only.
    faster = provision.provision_live_source(admin, out, ours, "owner-ok", "cloud-ok")
    assert faster["pmc_cloud"] and faster["written"] == ["worker.json"]
    worker = ProductionServiceConfig.model_validate_json(files(out)["worker.json"])
    assert worker.pmc_cloud_approval_reference == "cloud-ok"
    ProductionAPI.model_validate_json(files(out)["api.json"])
    admin.dispose()


def test_revoked_and_closed_stay_off(scenario: Scenario, tmp_path: Path) -> None:
    ours, theirs = scenario.organizations
    admin = create_engine(scenario.admin_url)
    out = installation(tmp_path, ours)
    provision.provision_live_source(admin, out, None, "owner-ok")
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.tenant_live_sources SET revoked_at=statement_timestamp() "
                "WHERE organization_id=:org"
            ),
            {"org": ours},
        )
        c.execute(text("SET LOCAL session_replication_role=replica"))
        c.execute(
            text("UPDATE emailmonitor.organizations SET status='suspended' WHERE id=:org"),
            {"org": theirs},
        )
    with pytest.raises(provision.Refused, match="tenant_live_source_revoked"):
        provision.provision_live_source(admin, out, None, "owner-ok")
    (tmp_path / "b").mkdir()
    closed = installation(tmp_path / "b", theirs)
    before = files(closed)
    with pytest.raises(provision.Refused, match="organization_not_active"):
        provision.provision_live_source(admin, closed, None, "owner-ok")
    assert files(closed) == before
    (closed / "worker.json").unlink()
    with pytest.raises(provision.Refused, match="worker_json_missing"):
        provision.provision_live_source(admin, closed, None, "owner-ok")
    admin.dispose()
