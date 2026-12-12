"""The Manager role (document 109; migration 0057) with two tenants.

A manager reads like every member, approves a draft campaign without changing anything
else in it, sets up the manager digest and reads the usage statement. A manager cannot
prepare or dispatch campaigns, manage members or mailboxes, work the attention queue or
export, and a manager of tenant B can do nothing in tenant A. Everything is synthetic.
"""

from __future__ import annotations

import dataclasses
from email.message import EmailMessage
from typing import Any
from uuid import UUID, uuid4

import pytest
from emailmonitor.identity.foundation import COOKIE
from emailmonitor.organizations.roles import ROLE_CAPABILITIES, Capability, Role
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import Clock, _client, _p, sender_details
from test_decisions_tenant import _ready_mailbox
from test_results_tenant import prepared
from test_tenant_foundation import ISSUER, ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def test_manager_capabilities_are_exactly_reading_approving_digest_and_usage() -> None:
    assert ROLE_CAPABILITIES[Role.MANAGER] == {
        Capability.READ_ORGANIZATION,
        Capability.APPROVE_CAMPAIGNS,
        Capability.MANAGE_DIGEST,
        Capability.READ_BILLING,
    }
    # Approving stays with owner, admin and manager; operators prepare but never approve.
    approvers = {
        role for role, caps in ROLE_CAPABILITIES.items() if Capability.APPROVE_CAMPAIGNS in caps
    }
    assert approvers == {Role.OWNER, Role.ADMIN, Role.MANAGER}
    assert Capability.EXPORT_RESULTS not in ROLE_CAPABILITIES[Role.MANAGER]
    assert Capability.MANAGE_MAILBOXES not in ROLE_CAPABILITIES[Role.MANAGER]


def _identity(engine: Any, label: str, scenario: Scenario) -> UUID:
    identity = uuid4()
    with engine.begin() as c:
        c.execute(
            text("INSERT INTO emailmonitor.identities(id,issuer,subject) VALUES(:id,:iss,:sub)"),
            {"id": identity, "iss": ISSUER, "sub": str(identity)},
        )
    scenario.identities[label] = identity
    return identity


def test_manager_approves_and_runs_the_digest_but_nothing_else(scenario: Scenario) -> None:
    a, b = scenario.organizations
    engine = create_engine(scenario.admin_url)
    manager = _identity(engine, "manager", scenario)
    manager_b = _identity(engine, "manager_b", scenario)
    with engine.begin() as c:
        c.execute(
            text("INSERT INTO emailmonitor.memberships VALUES(:org,:id,'manager','active',1)"),
            {"org": b, "id": manager_b},
        )

    results, job = prepared(scenario)
    contacts = results.contacts(a, Filters(job_id=job), limit=50).items
    assert contacts
    sent: list[EmailMessage] = []
    parts: dict[str, Any] = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": Clock(),
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as boss,
        _client(scenario, **parts) as boss_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        # The owner makes the new person a manager through the ordinary members route.
        added = owner.post(
            _p(a, "/members"), json={"identity_id": str(manager), "role": "manager"}, headers=ow
        )
        assert added.status_code == 201, added.text
        mg = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(boss, "manager")}
        mb = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(boss_b, "manager_b")}

        mailbox = _ready_mailbox(owner, ow, a)
        template = operator.post(
            _p(a, "/templates"),
            json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
            headers=op,
        ).json()
        body = {
            "name": "Seed test",
            "template_id": template["id"],
            "mailbox_id": mailbox,
            "recipients": [
                {"batch_id": str(x.batch_id), "association_id": str(x.association_id)}
                for x in contacts
            ],
            "window_start": 9,
            "window_end": 17,
        }

        # A manager reads, but cannot prepare a campaign, manage mailboxes or members.
        assert boss.get(_p(a, "/campaigns")).status_code == 200
        assert boss.get(_p(a, "/reply-dashboard")).status_code == 200
        assert boss.post(_p(a, "/campaigns"), json=body, headers=mg).status_code == 404
        assert boss.post(_p(a, "/journals"), json={"name": "X"}, headers=mg).status_code == 404
        assert (
            boss.post(
                _p(a, f"/mailboxes/{mailbox}/secret"),
                json={"secret": "x", "expected_revision": 3},
                headers=mg,
            ).status_code
            == 404
        )
        assert (
            boss.post(
                _p(a, "/members"),
                json={"identity_id": str(scenario.identities["owner_b"]), "role": "viewer"},
                headers=mg,
            ).status_code
            == 404
        )
        assert boss.get(_p(a, "/attention")).status_code == 200

        created = operator.post(_p(a, "/campaigns"), json=body, headers=op)
        assert created.status_code == 201, created.text
        path = _p(a, f"/campaigns/{created.json()['id']}")

        # Tenant B's manager sees nothing of tenant A and cannot approve its campaign.
        assert boss_b.get(_p(a, "/campaigns")).status_code == 404
        assert (
            boss_b.post(path + "/approve", json={"expected_revision": 1}, headers=mb).status_code
            == 404
        )

        # A manager cannot dispatch, but approves; the approval names the manager.
        assert boss.post(path + "/send-next", headers=mg).status_code == 404
        sender_details(owner, a, ow)
        approved = boss.post(path + "/approve", json={"expected_revision": 1}, headers=mg)
        assert approved.status_code == 200, approved.text
        assert approved.json()["state"] == "approved"
        # Pausing or cancelling an approved campaign stays with the people who run it.
        assert (
            boss.post(path + "/pause", json={"expected_revision": 2}, headers=mg).status_code == 404
        )
        assert sent == []

        # The digest settings and the usage statement are a manager's to use.
        settings = {
            "expected_revision": 0,
            "enabled": True,
            "frequency": "daily",
            "mailbox_id": mailbox,
            "recipients": ["boss@x.example"],
        }
        saved = boss.post(_p(a, "/digest-settings"), json=settings, headers=mg)
        assert saved.status_code == 200, saved.text
        assert boss.get(_p(a, "/usage-statement")).status_code == 200
        assert boss_b.get(_p(a, "/usage-statement")).status_code == 404
        token = str(boss.cookies[COOKIE])

    with engine.begin() as c:
        approver: object = c.execute(
            text("SELECT approved_by FROM emailmonitor.campaigns WHERE organization_id=:o"),
            {"o": a},
        ).scalar_one()
        assert approver == manager
        schedule = c.execute(
            text("""SELECT kind,enabled,updated_by FROM emailmonitor.schedules
WHERE organization_id=:o AND kind='digest'"""),
            {"o": a},
        ).one()
        assert tuple(schedule) == ("digest", True, manager)

    # Under the routes, the database holds the same line: a manager's own session can
    # neither approve while changing the campaign, nor write anything else.
    database = dataclasses.replace(scenario.foundation, **parts).database
    with pytest.raises(DBAPIError, match="CAMPAIGN_ROLE_REQUIRED"):
        with database.tenant(token, a, Capability.APPROVE_CAMPAIGNS) as (c, _):
            c.execute(
                text("""UPDATE emailmonitor.campaigns SET name='Renamed'
WHERE organization_id=:o"""),
                {"o": a},
            )
    with pytest.raises(DBAPIError, match="CAMPAIGN_ROLE_REQUIRED"):
        with database.tenant(token, a, Capability.APPROVE_CAMPAIGNS) as (c, ctx):
            c.execute(
                text("""INSERT INTO emailmonitor.suppressions(organization_id,address,reason,
added_by) VALUES(:o,'someone@x.example','manual',:actor)"""),
                {"o": a, "actor": ctx.identity_id},
            )
    with pytest.raises(DBAPIError, match="SCHEDULE_ROLE_REQUIRED"):
        with database.tenant(token, a, Capability.MANAGE_DIGEST) as (c, ctx):
            c.execute(
                text("""INSERT INTO emailmonitor.schedules(organization_id,id,kind,mailbox_id,every,
enabled,next_due_at,created_by,updated_by) VALUES(:o,:id,'inbox_check',:m,'10_minutes',true,
now(),:actor,:actor)"""),
                {"o": a, "id": uuid4(), "m": UUID(mailbox), "actor": ctx.identity_id},
            )
    engine.dispose()
