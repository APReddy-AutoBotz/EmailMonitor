"""What a restore changes in the data (document 120), on the real schema and two tenants."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("selfhost_ops", ROOT / "scripts/selfhost/ops.py")
assert spec is not None and spec.loader is not None
ops = importlib.util.module_from_spec(spec)
sys.modules["selfhost_ops"] = ops
spec.loader.exec_module(ops)


def body(script: str) -> str:
    """The script without BEGIN and COMMIT: the test keeps its own transaction."""
    return str(script).removeprefix("BEGIN;").removesuffix("COMMIT;")


@pytest.mark.skipif(
    "EM_TEST_ADMIN_DATABASE_URL" not in os.environ, reason="Disposable PostgreSQL not available"
)
def test_a_restore_reconnects_logins_and_pauses_only_approved_campaigns() -> None:
    engine = create_engine(os.environ["EM_TEST_ADMIN_DATABASE_URL"], hide_parameters=True)
    organizations = [uuid4(), uuid4()]
    with engine.connect() as c, c.begin() as transaction:
        # Synthetic rows only, all rolled back below.
        c.execute(text("SET LOCAL session_replication_role=replica"))
        c.execute(text("DELETE FROM emailmonitor.service_principals"))
        logins = [f"em_worker_{uuid4().hex[:8]}" for _ in range(3)]
        for login in logins[:2]:
            c.exec_driver_sql(f"CREATE ROLE {login} LOGIN IN ROLE emailmonitor_worker")
        numbers = [
            int(c.scalar(text("SELECT oid::bigint FROM pg_roles WHERE rolname=:n"), {"n": n}) or 0)
            for n in logins[:2]
        ]
        # The first two hold each other's number: the overlap a new cluster can bring.
        # The third belongs to a login that no longer exists.
        principals: list[tuple[str, int, UUID, bool]] = [
            (logins[0], numbers[1], organizations[0], True),
            (logins[1], numbers[0], organizations[1], True),
            (logins[2], 4242, organizations[1], False),
        ]
        for login, number, org, active in principals:
            c.execute(
                text(
                    "INSERT INTO emailmonitor.service_principals"
                    "(id,organization_id,login_oid,login_name,kind,active) "
                    "VALUES(:id,:org,CAST(CAST(:oid AS text) AS oid),:name,'worker',:active)"
                ),
                {"id": uuid4(), "org": org, "oid": number, "name": login, "active": active},
            )
        states = ("draft", "approved", "paused", "completed", "cancelled")
        for org in organizations:
            for state in states:
                c.execute(
                    text(
                        "INSERT INTO emailmonitor.campaigns(id,organization_id,name,template_id,"
                        "template_version,mailbox_id,state,daily_cap,min_gap_seconds,window_start,"
                        "window_end,time_zone,created_by,approved_by,approved_at) VALUES(:id,:org,"
                        ":state,:id,1,:id,:state,10,60,9,17,'Asia/Kolkata',:id,:id,now())"
                    ),
                    {"id": uuid4(), "org": org, "state": state},
                )
        assert c.execute(text(ops.UNBOUND)).scalar_one() == 2

        c.exec_driver_sql(body(ops.REBIND))
        assert c.execute(text(ops.UNBOUND)).scalar_one() == 0
        found = c.execute(
            text("SELECT login_name,login_oid::bigint FROM emailmonitor.service_principals")
        ).all()
        bound: dict[Any, Any] = {name: number for name, number in found}
        assert [bound[login] for login in logins[:2]] == numbers
        assert bound[logins[2]] > 4_000_000_000

        c.exec_driver_sql(body(ops.PAUSE))
        after = c.execute(
            text(
                "SELECT name,state,row_version FROM emailmonitor.campaigns "
                "WHERE organization_id=ANY(:orgs)"
            ),
            {"orgs": organizations},
        ).all()
        assert len(after) == 2 * len(states)
        for row in after:
            changed = row.name == "approved"
            assert row.state == ("paused" if changed else row.name)
            assert row.row_version == (2 if changed else 1)
        # A login of the wrong kind is refused, not used.
        c.exec_driver_sql(f"REVOKE emailmonitor_worker FROM {logins[0]}")
        assert c.execute(text(ops.UNBOUND)).scalar_one() == 1
        transaction.rollback()
    engine.dispose()
