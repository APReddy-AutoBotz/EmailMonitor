"""Scheduled saved searches (document 107, WP-3.2; migration 0053), two tenants.

A due saved search gets the same draft job "run now" creates, made by that tenant's
scheduler principal; planning, approval and start stay a person's. A run happens once
per due time. The scheduler cannot create, rename, reschedule or archive a saved
search, run one that is not due, or reach another tenant's.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from emailmonitor.jobs.scheduler import plan, run_tick
from emailmonitor.jobs.schedules import due_items
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.organizations.roles import Capability
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_html_extraction_tenant import approved
from test_saved_searches_tenant import _client, _path, _search
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

SCHEDULER = "urn:emailmonitor:scheduler"


def test_due_saved_search_gets_one_draft_job_from_the_tenant_scheduler(
    scenario: Scenario,
) -> None:
    approved(scenario)
    a, b = scenario.organizations
    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        for org in (a, b):
            c.execute(text("SELECT emailmonitor.provision_scheduler(:org)"), {"org": org})
        robots = {
            UUID(row[0]): row[1]
            for row in c.execute(
                text("SELECT subject,id FROM emailmonitor.identities WHERE issuer=:issuer"),
                {"issuer": SCHEDULER},
            )
        }

    def age(saved: str) -> None:
        with engine.begin() as c:  # test-only: make the saved search due now
            c.execute(text("SET LOCAL session_replication_role = replica"))
            c.execute(
                text("""UPDATE emailmonitor.saved_searches
SET next_run_at=now()-interval '1 minute' WHERE id=:id"""),
                {"id": saved},
            )

    def row(saved: str) -> dict[str, Any]:
        with engine.begin() as c:
            return dict(
                c.execute(
                    text("""SELECT last_job_id,next_run_at,row_version,schedule,name
FROM emailmonitor.saved_searches WHERE id=:id"""),
                    {"id": saved},
                )
                .mappings()
                .one()
            )

    foundation = scenario.foundation
    runner = foundation.scheduler_runner(SETTINGS)
    assert runner.run_saved_search is not None

    def tick() -> dict[str, int]:
        mine = [
            item for item in due_items(foundation.authentication) if item.organization in (a, b)
        ]
        return run_tick(runner, plan(mine, datetime.now(UTC), 50, 5))

    with _client(scenario) as operator, _client(scenario) as owner:
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        scenario.login(owner, "owner")
        body = {"name": "Cardiology daily", "request": _search(), "schedule": "daily"}
        created = operator.post(_path(a), json=body, headers=op)
        assert created.status_code == 201, created.text
        saved = str(created.json()["id"])
        unscheduled = operator.post(
            _path(a), json={**body, "name": "By hand", "schedule": "none"}, headers=op
        ).json()

        # Not due yet; then due once, and run as A's scheduler.
        assert tick() == {}
        age(saved)
        assert tick() == {"draft_created": 1}
        after = row(saved)
        assert after["row_version"] == 2 and after["last_job_id"] is not None
        assert after["next_run_at"] > datetime.now(UTC)
        assert tick() == {}
        job = owner.get(f"/api/v1/organizations/{a}/jobs/{after['last_job_id']}")
        assert job.status_code == 200, job.text
        assert job.json()["state"] == "draft"  # a person plans, approves and starts it
        # A saved search without a schedule is never due.
        assert row(str(unscheduled["id"]))["last_job_id"] is None

    with engine.begin() as c:
        made_by: UUID = c.execute(
            text("SELECT created_by FROM emailmonitor.jobs WHERE id=:id"),
            {"id": after["last_job_id"]},
        ).scalar_one()
        assert made_by == robots[a]
        ran: int = c.execute(
            text("""SELECT count(*) FROM emailmonitor.audit_events
WHERE organization_id=:o AND action='schedule.ran' AND actor_id=:actor AND resource_id=:id"""),
            {"o": a, "actor": robots[a], "id": saved},
        ).scalar_one()
        assert ran == 1

    # The scheduler cannot change the saved search, run it before it is due, or reach B.
    with runner.session(a) as session:
        with pytest.raises(DBAPIError, match="SAVED_SEARCH_SCHEDULE_REQUIRED"):
            with foundation.database.tenant(session, a, Capability.RUN_SAVED_SEARCH) as (c, _):
                c.execute(
                    text("UPDATE emailmonitor.saved_searches SET schedule='weekly' WHERE id=:id"),
                    {"id": saved},
                )
        with pytest.raises(DBAPIError, match="SAVED_SEARCH_SCHEDULE_REQUIRED"):
            with foundation.database.tenant(session, a, Capability.RUN_SAVED_SEARCH) as (c, _):
                c.execute(
                    text("""UPDATE emailmonitor.saved_searches SET last_run_at=now(),
last_job_id=:job WHERE id=:id"""),
                    {"id": saved, "job": after["last_job_id"]},
                )
        with pytest.raises(DBAPIError, match="SAVED_SEARCH_ROLE_REQUIRED"):
            with foundation.database.tenant(session, a, Capability.RUN_SAVED_SEARCH) as (c, ctx):
                c.execute(
                    text("""INSERT INTO emailmonitor.saved_searches(id,organization_id,name,
request,schedule,state,created_by,next_run_at) SELECT gen_random_uuid(),organization_id,
'Robot',request,'daily','active',:actor,now() FROM emailmonitor.saved_searches WHERE id=:id"""),
                    {"id": saved, "actor": ctx.identity_id},
                )
        with pytest.raises(AuthorizationDenied):
            with foundation.database.tenant(session, b, Capability.RUN_SAVED_SEARCH):
                pass
    assert row(saved)["schedule"] == "daily" and row(saved)["name"] == "Cardiology daily"
    engine.dispose()
