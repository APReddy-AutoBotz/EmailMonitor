"""Scheduled manager digest (document 107, WP-6.2; migration 0052), two tenants.

Saving enabled digest settings keeps one digest schedule in step. The scheduler sends
each completed period once, as the tenant's scheduler principal, through the same
code as "send now": seed recipients only, never twice, never another tenant's digest.
It cannot change digest settings or send to an address the settings do not name.
Everything is synthetic; the sender is a list in the test.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from uuid import UUID, uuid4

import pytest
from emailmonitor.jobs.scheduler import plan, run_tick
from emailmonitor.jobs.schedules import due_items
from emailmonitor.monitor.digest import next_digest
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.secrets import SecretBox
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import Clock
from test_decisions_tenant import _client, _p, _ready_mailbox
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

SCHEDULER = "urn:emailmonitor:scheduler"


def test_next_digest_is_the_end_of_the_current_period() -> None:
    at = datetime(2026, 12, 10, 12, 30, tzinfo=UTC)
    assert next_digest("hourly", 7, at) == datetime(2026, 12, 10, 13, 0, tzinfo=UTC)
    assert next_digest("daily", 7, at) == datetime(2026, 12, 11, 7, 0, tzinfo=UTC)
    assert next_digest("daily", 13, at) == datetime(2026, 12, 10, 13, 0, tzinfo=UTC)


def test_scheduler_sends_each_period_once_as_the_tenant_scheduler(scenario: Scenario) -> None:
    a, b = scenario.organizations
    clock = Clock()
    # A day ahead of the wall clock, on the hour: the database compares next_due_at
    # with its own now(), so a fixed date here would fall due once that date passes.
    clock.now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    sent: list[EmailMessage] = []
    parts: dict[str, Any] = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "reach_clock": clock,
        "mail_source": lambda mailbox: [],
        "mail_sender": lambda mailbox, message: sent.append(message),
    }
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

    def age(org: UUID) -> None:
        with engine.begin() as c:  # test-only: make the schedule due now
            c.execute(text("SET LOCAL session_replication_role = replica"))
            c.execute(
                text("""UPDATE emailmonitor.schedules SET next_due_at=now()-interval '1 minute'
WHERE organization_id=:org AND kind='digest' AND enabled"""),
                {"org": org},
            )

    def digest_rows(org: UUID) -> list[tuple[Any, ...]]:
        with engine.begin() as c:
            return [
                tuple(row)
                for row in c.execute(
                    text("""SELECT mailbox_id,every,enabled,next_due_at,revision
FROM emailmonitor.schedules WHERE organization_id=:org AND kind='digest' ORDER BY created_at"""),
                    {"org": org},
                )
            ]

    foundation = dataclasses.replace(scenario.foundation, **parts)
    runner = foundation.scheduler_runner()
    assert runner.send_digest is not None

    def tick() -> dict[str, int]:
        mine = [
            item for item in due_items(foundation.authentication) if item.organization in (a, b)
        ]
        return run_tick(runner, plan(mine, datetime.now(UTC), 50, 5))

    with _client(scenario, **parts) as owner, _client(scenario, **parts) as owner_b:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        mailbox = _ready_mailbox(owner, ow, a)
        owner.post(_p(a, "/seed-addresses"), json={"address": "seed@x.example"}, headers=ow)
        owner.post(_p(a, "/seed-addresses"), json={"address": "other@x.example"}, headers=ow)
        path = _p(a, "/digest-settings")
        settings = {
            "expected_revision": 0,
            "enabled": True,
            "frequency": "hourly",
            "mailbox_id": mailbox,
            "recipients": ["seed@x.example", "boss@x.example"],
        }
        assert owner.post(path, json=settings, headers=ow).status_code == 200
        (row,) = digest_rows(a)
        assert (str(row[0]), row[1], row[2], row[4]) == (mailbox, "hourly", True, 1)
        assert row[3] == next_digest("hourly", 7, clock.now)
        assert owner.get(_p(a, "/schedules")).json() == []  # inbox schedules only
        assert digest_rows(b) == []

        # Nothing is due yet; then tenant A's digest is, and goes once.
        assert tick() == {}
        age(a)
        assert tick() == {"sent": 1}
        assert [str(m["To"]) for m in sent] == ["seed@x.example"]
        assert tick() == {}
        age(a)
        assert tick() == {"already_sent": 1} and len(sent) == 1

        # Switching the digest off switches the schedule off.
        assert (
            owner.post(
                path, json={**settings, "enabled": False, "expected_revision": 1}, headers=ow
            ).status_code
            == 200
        )
        assert [r[2] for r in digest_rows(a)] == [False]
        age(a)
        assert tick() == {}
        # Tenant B has no digest; its owner cannot read or change A's.
        assert owner_b.get(_p(a, "/digest-settings")).status_code == 404
        assert owner_b.post(_p(b, "/digest/send-now"), headers=ob).status_code == 409

    with engine.begin() as c:
        logged = c.execute(
            text(
                "SELECT recipient,sent_by FROM emailmonitor.digest_sends WHERE organization_id=:o"
            ),
            {"o": a},
        ).all()
        assert [(str(r[0]), r[1]) for r in logged] == [("seed@x.example", robots[a])]
        ran: int = c.execute(
            text("""SELECT count(*) FROM emailmonitor.audit_events
WHERE organization_id=:o AND action='schedule.ran' AND actor_id=:actor"""),
            {"o": a, "actor": robots[a]},
        ).scalar_one()
        assert ran == 2

    # The scheduler cannot change settings, nor send to an address the settings omit.
    owner_on = dataclasses.replace(scenario.foundation, **parts)
    with _client(scenario, **parts) as owner:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        on = {**settings, "enabled": True, "expected_revision": 2}
        assert owner.post(_p(a, "/digest-settings"), json=on, headers=ow).status_code == 200
    with runner.session(a) as session:
        with pytest.raises(DBAPIError, match="DIGEST_ROLE_REQUIRED"):
            with owner_on.database.tenant(session, a, Capability.SEND_DIGEST) as (c, _):
                c.execute(
                    text("""UPDATE emailmonitor.digest_settings SET hour_utc=8
WHERE organization_id=:o"""),
                    {"o": a},
                )
        with pytest.raises(DBAPIError, match="DIGEST_SCHEDULE_REQUIRED"):
            with owner_on.database.tenant(session, a, Capability.SEND_DIGEST) as (c, ctx):
                c.execute(
                    text("""INSERT INTO emailmonitor.digest_sends(id,organization_id,period_start,
period_end,recipient,message_id,sent_by) VALUES(:id,:o,now()-interval '2 hours',
now()-interval '1 hour','other@x.example','<x@y.example>',:actor)"""),
                    {"id": uuid4(), "o": a, "actor": ctx.identity_id},
                )
        # Nor can it touch tenant B.
        with pytest.raises(AuthorizationDenied):
            with owner_on.database.tenant(session, b, Capability.SEND_DIGEST):
                pass
    engine.dispose()
