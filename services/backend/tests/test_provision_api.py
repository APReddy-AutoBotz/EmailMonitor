"""WP-7.2: `provision api` binds every active tenant without hand edits (document 100)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from emailmonitor.runtime import provision
from emailmonitor.runtime.production_api import ProductionAPI
from test_production_identity import SECRET, api_document

A, B, C = (UUID(int=n) for n in (1, 2, 3))
IDENTITY = api_document()["identity"]


class Result:
    def __init__(self, rows: list[tuple[UUID, str, UUID]]) -> None:
        self.rows = rows

    def all(self) -> list[tuple[UUID, str, UUID]]:
        return self.rows


class Engine:
    """Answers only the active-principal query, as PostgreSQL would."""

    def __init__(self, rows: list[tuple[UUID, str, UUID]]) -> None:
        self.rows = rows
        self.statements: list[str] = []

    def begin(self) -> Engine:
        return self

    def __enter__(self) -> Engine:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, statement: Any, *args: object) -> Result:
        self.statements.append(str(statement))
        assert str(statement) == provision.ACTIVE_PRINCIPALS
        return Result(self.rows)


def secrets(tmp_path: Path) -> Path:
    out = tmp_path / "secrets"
    out.mkdir()
    for name, login in (
        ("api_runtime_database_url", "em_api"),
        ("api_authentication_database_url", "em_auth"),
    ):
        (out / name).write_text(
            f"postgresql+pg8000://{login}:synthetic@postgres:5432/emailmonitor\n", "ascii"
        )
    return out


def rows(*organizations: UUID) -> list[tuple[UUID, str, UUID]]:
    return [(org, kind, uuid4()) for org in organizations for kind in ("publisher", "worker")]


def read(out: Path) -> ProductionAPI:
    return ProductionAPI.model_validate_json((out / "api.json").read_text("utf-8"))


def run(engine: Engine, out: Path, **options: Any) -> dict[str, object]:
    settings: dict[str, Any] = {
        "identity": None,
        "public_origin": None,
        "live_sources": [],
        "approval": None,
        "scheduler": False,
        "mail_reading": False,
    }
    settings.update(options)
    return provision.provision_api(engine, out, **settings)


def test_first_run_binds_every_active_tenant_and_needs_an_identity(tmp_path: Path) -> None:
    out = secrets(tmp_path)
    engine = Engine(rows(A, B))
    with pytest.raises(provision.Refused, match="identity_required"):
        run(engine, out)
    result = run(engine, out, identity=IDENTITY, public_origin="https://app.example.test")
    assert result == {
        "tenants": [str(A), str(B)],
        "scheduler": False,
        "mail_reading": False,
        "metrics": False,
        "decision_provider": False,
        "unsubscribe_origin": None,
        "microsoft_mail": False,
        "google_mail": False,
        "sending": False,
        "written": ["api.json"],
    }
    api = read(out)
    assert [entry.organization for entry in api.bindings.tenants] == [A, B]
    by_org = {org: {} for org in (A, B)}  # type: dict[UUID, dict[str, UUID]]
    for org, kind, principal in engine.rows:
        by_org[org][kind] = principal
    for entry in api.bindings.tenants:
        assert (entry.worker, entry.publisher) == (
            by_org[entry.organization]["worker"],
            by_org[entry.organization]["publisher"],
        )
    assert api.public_origin == "https://app.example.test"
    assert not (out / "api.json.previous").exists()
    assert (out / "api.json").stat().st_mode & 0o777 == 0o600
    assert SECRET not in json.dumps(result)


def test_rerun_adds_a_tenant_keeps_identity_and_origin_and_keeps_the_previous_file(
    tmp_path: Path,
) -> None:
    out = secrets(tmp_path)
    run(Engine(rows(A)), out, identity=IDENTITY, public_origin="https://app.example.test")
    first = (out / "api.json").read_text("utf-8")
    (out / "metrics_token").write_text("t" * 40, "ascii")
    (out / "mailbox_master_key").write_text("ab" * 32, "ascii")
    result = run(Engine(rows(A, C)), out, scheduler=True, mail_reading=True)
    assert result["tenants"] == [str(A), str(C)]
    assert result["metrics"] is True and result["scheduler"] is True
    api = read(out)
    assert api.identity == ProductionAPI.model_validate_json(first).identity
    assert api.public_origin == "https://app.example.test"
    assert api.metrics_token == "/run/secrets/metrics_token"
    assert (api.mailbox_master_key, api.mail_reading) == ("/run/secrets/mailbox_master_key", True)
    assert (out / "api.json.previous").read_text("utf-8") == first
    assert (out / "api.json.previous").stat().st_mode & 0o777 == 0o600
    assert not (out / "api.json.new").exists()
    # Microsoft 365 mail (document 106) needs the mailbox key, which exists by now.
    assert run(Engine(rows(A, C)), out, microsoft_mail=True)["microsoft_mail"] is True
    assert read(out).microsoft_mail is True
    # Sending through those mailboxes needs Microsoft 365 mail switched on in the same run.
    with pytest.raises(provision.Refused, match="oauth_mail_required"):
        run(Engine(rows(A, C)), out, sending=True)
    sent = run(Engine(rows(A, C)), out, microsoft_mail=True, sending=True)
    assert sent["sending"] is True and read(out).sending is True
    # Gmail (decision D5) alone also allows sending.
    gmail = run(Engine(rows(A, C)), out, google_mail=True, sending=True)
    assert (gmail["google_mail"], gmail["microsoft_mail"], gmail["sending"]) == (True, False, True)
    # A switch left out of a run is off again.
    run(Engine(rows(A, C)), out, unsubscribe_origin="https://unsubscribe.example.test")
    assert read(out).unsubscribe_origin == "https://unsubscribe.example.test"
    run(Engine(rows(A, C)), out)
    assert read(out).microsoft_mail is False
    assert read(out).sending is False
    assert read(out).google_mail is False
    assert (read(out).scheduler, read(out).mail_reading) == (False, False)
    assert read(out).unsubscribe_origin is None


def test_tenants_without_both_principals_are_left_out_and_none_is_refused(
    tmp_path: Path,
) -> None:
    out = secrets(tmp_path)
    only_worker = [(C, "worker", uuid4())]
    run(Engine(rows(A) + only_worker), out, identity=IDENTITY)
    assert [entry.organization for entry in read(out).bindings.tenants] == [A]
    before = (out / "api.json").read_text("utf-8")
    with pytest.raises(provision.Refused, match="no_active_tenants"):
        run(Engine(only_worker), out)
    with pytest.raises(provision.Refused, match="principals_ambiguous"):
        run(Engine(rows(A) + [(A, "worker", uuid4())]), out)
    assert (out / "api.json").read_text("utf-8") == before


def test_decision_provider_needs_its_key_file_and_this_runs_switch(tmp_path: Path) -> None:
    out = secrets(tmp_path)
    with pytest.raises(provision.Refused, match="decision_key_missing"):
        run(Engine(rows(A)), out, identity=IDENTITY, decision_provider=True)
    assert not (out / "api.json").exists()
    (out / "openrouter_api_key").write_text("sk-or-synthetic-0123456789", "ascii")
    result = run(
        Engine(rows(A)), out, identity=IDENTITY, decision_provider=True, decision_cost_cap=2.5
    )
    assert result["decision_provider"] is True
    api = read(out)
    assert api.decision_provider_key == "/run/secrets/openrouter_api_key"
    assert api.decision_daily_cost_cap == 2.5
    assert "sk-or-synthetic" not in (out / "api.json").read_text("utf-8")
    # The key file alone does not switch it on: a run without the switch is off.
    run(Engine(rows(A)), out)
    assert read(out).decision_provider_key is None
    assert read(out).decision_daily_cost_cap == 1.0
    with pytest.raises(Exception, match="decision_daily_cost_cap"):
        run(Engine(rows(A)), out, decision_cost_cap=0.0)


def test_symlinked_api_json_is_refused(tmp_path: Path) -> None:
    out = secrets(tmp_path)
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("{}", "utf-8")
    (out / "api.json").symlink_to(elsewhere)
    with pytest.raises(provision.Refused, match="api_json_invalid"):
        run(Engine(rows(A)), out, identity=IDENTITY)
    assert elsewhere.read_text("utf-8") == "{}"


def test_cli_api_command_needs_the_admin_url(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert provision.main(["api", "--secrets", str(tmp_path / "out")]) == 2
    assert json.loads(capsys.readouterr().out) == {"refused": "admin_url_file_required"}
