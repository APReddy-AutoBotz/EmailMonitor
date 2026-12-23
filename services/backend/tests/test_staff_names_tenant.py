"""Staff names, and who sent each email (migration 0069, document 117).

Two tenants, made-up names, a fake sender. Nothing is sent.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from api_client import APIClient
from emailmonitor.organizations.roles import Capability
from emailmonitor.results.service import last_emailed
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import _client, _p
from test_live_source_fences_tenant import caller
from test_recent_contact_tenant import ready_company
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def signed_in(scenario: Scenario, role: str) -> tuple[APIClient, dict[str, str]]:
    client = _client(scenario)
    return client, {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(client, role)}


def names(client: APIClient, org: UUID) -> dict[str, str | None]:
    return {row["identity_id"]: row["name"] for row in client.get(_p(org, "/people")).json()}


def test_a_company_names_its_own_people(scenario: Scenario) -> None:
    org, other = scenario.organizations
    ids = {role: str(identity) for role, identity in scenario.identities.items()}
    owner, ow = signed_in(scenario, "owner")
    admin, ad = signed_in(scenario, "admin")
    viewer, vi = signed_in(scenario, "viewer")
    owner_b, ob = signed_in(scenario, "owner_b")

    def put(client: APIClient, headers: dict[str, str], who: str, name: Any, revision: int) -> Any:
        path = _p(org, f"/people/{who}/name")
        return client.post(
            path, json={"expected_revision": revision, "name": name}, headers=headers
        )

    with owner, admin, viewer, owner_b:
        before = names(owner, org)
        assert set(before) == {ids[role] for role in ids if role != "owner_b"}
        assert set(before.values()) == {None}

        done = put(owner, ow, ids["operator"], "  Test Person One ", 0)
        assert done.status_code == 200, done.text
        assert (done.json()["name"], done.json()["name_revision"]) == ("Test Person One", 1)
        assert put(admin, ad, ids["operator"], "Test Person 1", 1).json()["name_revision"] == 2
        assert put(owner, ow, ids["operator"], "Late change", 1).status_code == 409
        assert put(owner, ow, ids["operator"], "Late change", 0).status_code == 409

        # Everyone sees the names; without an owner or admin role you change only your own.
        assert put(viewer, vi, ids["viewer"], "Test Viewer", 0).status_code == 200
        assert put(viewer, vi, ids["operator"], "Renamed", 2).status_code == 404
        assert names(viewer, org)[ids["operator"]] == "Test Person 1"
        assert names(viewer, org)[ids["viewer"]] == "Test Viewer"

        # Scripts that need joiners work; names with hidden characters do not.
        assert put(owner, ow, ids["owner"], "क्\u200dष", 0).status_code == 200
        for bad in ("", "   ", "x" * 81, "A\nB", "A\u202eB", "A\u200bB", 5):
            assert put(owner, ow, ids["admin"], bad, 0).status_code == 422, repr(bad)

        # A name can be taken away again.
        assert put(owner, ow, ids["owner"], None, 1).json()["name"] is None

        # The other company sees no names and cannot set any, nor can ours name its people.
        assert owner_b.get(_p(org, "/people")).status_code == 404
        assert put(owner_b, ob, ids["operator"], "Intruder", 2).status_code == 404
        assert names(owner_b, other) == {ids["owner_b"]: None}
        assert put(owner, ow, ids["owner_b"], "Stranger", 0).status_code == 404
        assert put(owner, ow, str(uuid4()), "Nobody", 0).status_code == 404
        events = owner.get(_p(org, "/audit?limit=100")).json()["items"]
        assert sum(event["action"] == "member_name.changed" for event in events) == 5


def test_the_database_keeps_the_same_rule(scenario: Scenario) -> None:
    org, other = scenario.organizations
    owner_id, admin_id = scenario.identities["owner"], scenario.identities["admin"]
    ours, _ = caller(scenario, 0)
    theirs, _ = caller(scenario, 1)
    insert = text("""INSERT INTO emailmonitor.member_names
(organization_id,identity_id,name,updated_by)
VALUES(:org,:who,'Test Name',:actor)""")
    read = Capability.READ_ORGANIZATION
    with (
        pytest.raises(DBAPIError, match="MEMBER_NAME_ACTOR_REQUIRED"),
        ours.database.tenant(ours.token, org, read) as (c, _),
    ):
        c.execute(insert, {"org": org, "who": admin_id, "actor": admin_id})
    with ours.database.tenant(ours.token, org, read) as (c, ctx):
        assert ctx.identity_id == owner_id
        c.execute(insert, {"org": org, "who": admin_id, "actor": owner_id})
    values = {"org": org, "who": owner_id, "actor": scenario.identities["owner_b"]}
    with (
        pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"),
        theirs.database.tenant(theirs.token, other, read) as (c, _),
    ):
        c.execute(insert, values)
    count = text("SELECT count(*) FROM emailmonitor.member_names")
    with theirs.database.tenant(theirs.token, other, read) as (c, _):
        assert c.execute(count).scalar_one() == 0
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        ours.database.tenant(ours.token, org, read) as (c, _),
    ):
        c.execute(text("DELETE FROM emailmonitor.member_names"))


def test_each_sent_email_records_who_sent_it(scenario: Scenario) -> None:
    company, owner, ow, alpha, beta, template = ready_company(scenario)
    operator, op = company.client("operator")
    with owner, operator:
        one = company.campaign(owner, ow, "One", alpha, template)
        assert owner.get(one + "/recipients").json()[0]["sent_by"] is None
        assert operator.post(one + "/send-next", headers=op).json()["outcome"] == "sent"
        sent = operator.get(one + "/recipients").json()[0]
        assert sent["sent_by"] == str(scenario.identities["operator"])

        # A skipped author was not emailed by anyone.
        two = company.campaign(owner, ow, "Two", beta, template)
        assert owner.post(two + "/send-next", headers=ow).json()["outcome"] == "skipped_recent"
        assert owner.get(two + "/recipients").json()[0]["sent_by"] is None

    # The session decides, whatever the statement says.
    with owner:
        off = {"expected_revision": 0, "days": 0}
        assert owner.post(_p(company.org, "/recontact-rule"), json=off, headers=ow).is_success
        three = company.campaign(owner, ow, "Three", beta, template)
    book = company.results
    with book.database.tenant(book.token, company.org, Capability.RUN_CAMPAIGNS) as (c, _):
        recorded: UUID = c.execute(
            text("""UPDATE emailmonitor.campaign_recipients SET state='sent',outcome='sent',
message_id='<x@journal.example>',sent_at=now(),sent_by=:forged WHERE campaign_id=:id
RETURNING sent_by"""),
            {"id": three.rpartition("/")[2], "forged": scenario.identities["viewer"]},
        ).scalar_one()
        assert recorded == scenario.identities["owner"]


def test_contacts_show_who_in_the_company_emailed_an_author(scenario: Scenario) -> None:
    company, owner, ow, alpha, beta, template = ready_company(scenario)
    operator, op = company.client("operator")
    owner_b, _ = company.client("owner_b")
    ids = scenario.identities

    def listed(client: APIClient, org: UUID) -> Any:
        page = client.get(_p(org, "/contacts?state=accepted&state=needs_review&state=unmatched"))
        assert page.status_code == 200, page.text
        return page.json()

    with owner, operator, owner_b:
        assert listed(owner, company.org)["last_emailed"] == []
        one = company.campaign(owner, ow, "From Alpha", alpha, template)
        assert listed(owner, company.org)["last_emailed"] == []
        assert operator.post(one + "/send-next", headers=op).json()["outcome"] == "sent"

        page = listed(owner, company.org)
        same = {
            item["association_id"]
            for item in page["items"]
            if (item["normalized_address"] or item["raw_address"]).lower() == company.address
        }
        assert {row["association_id"] for row in page["last_emailed"]} == same
        row = page["last_emailed"][0]
        assert (row["campaign"], row["journal"]) == ("From Alpha", "Alpha")
        assert (row["sent_by"], row["sent_by_name"]) == (str(ids["operator"]), None)
        assert row["sent_at"].startswith("2026-12-10T12:00:00")

        # A name given later shows on earlier emails, and the latest email wins.
        name = {"expected_revision": 0, "name": "Test Sender"}
        path = _p(company.org, f"/people/{ids['operator']}/name")
        assert owner.post(path, json=name, headers=ow).status_code == 200
        assert listed(owner, company.org)["last_emailed"][0]["sent_by_name"] == "Test Sender"
        company.clock.now += timedelta(days=31)
        two = company.campaign(owner, ow, "From Beta", beta, template)
        assert owner.post(two + "/send-next", headers=ow).json()["outcome"] == "sent"
        row = listed(operator, company.org)["last_emailed"][0]
        assert (row["journal"], row["sent_by"]) == ("Beta", str(ids["owner"]))

        # The other company cannot open the list, and learns nothing about the same address.
        assert owner_b.get(_p(company.org, "/contacts")).status_code == 404
    book_b, _ = caller(scenario, 1)
    other = scenario.organizations[1]
    with book_b.database.tenant(book_b.token, other, Capability.READ_ORGANIZATION) as (c, _):
        assert last_emailed(c, other, [company.contact]) == ()
        assert last_emailed(c, company.org, [company.contact]) == ()
