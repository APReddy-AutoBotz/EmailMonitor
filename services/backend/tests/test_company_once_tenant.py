"""The company check that runs once per query (migration 0071, document 123).

Two tenants. The rule must be as strict as the one per row that it replaces.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from emailmonitor.organizations.roles import Capability
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_live_source_fences_tenant import caller
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

TABLES = ("campaign_recipients", "inbound_messages", "reply_decisions", "attention_items")
SEEN = text("SELECT organization_id FROM emailmonitor.campaign_recipients")
READ = Capability.READ_ORGANIZATION


def test_each_company_sees_only_its_own_rows(scenario: Scenario) -> None:
    ours_id, theirs_id = scenario.organizations
    admin = create_engine(scenario.admin_url)
    with admin.begin() as c:
        c.execute(text("SET LOCAL session_replication_role=replica"))
        for org in (ours_id, theirs_id):
            c.execute(
                text(
                    "INSERT INTO emailmonitor.campaign_recipients(organization_id,campaign_id,"
                    "association_id,batch_id,address,state) "
                    "VALUES(:org,:id,:id,:id,'synthetic@example.org','pending')"
                ),
                {"org": org, "id": uuid4()},
            )
    ours, _ = caller(scenario, 0)
    theirs, _ = caller(scenario, 1)

    def switch(c: object, name: str, value: str) -> None:
        c.execute(  # type: ignore[attr-defined]
            text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value}
        )

    for book, own in ((ours, ours_id), (theirs, theirs_id)):
        with book.database.tenant(book.token, own, READ) as (c, _):
            assert set(c.scalars(SEEN)) == {own}

    with ours.database.tenant(ours.token, ours_id, READ) as (c, _):
        # Naming the other company, no company or nonsense shows nothing.
        for wrong in (str(theirs_id), str(UUID(int=0)), "", "nonsense"):
            switch(c, "emailmonitor.organization_id", wrong)
            assert c.scalars(SEEN).all() == [], wrong
        switch(c, "emailmonitor.organization_id", str(ours_id))
        assert set(c.scalars(SEEN)) == {ours_id}
        # Without a valid session there is nothing to see either.
        switch(c, "emailmonitor.session_hash", "0" * 64)
        assert c.scalars(SEEN).all() == []

    # A closed company's data disappears for its members at once.
    with admin.begin() as c:
        c.execute(text("SET LOCAL session_replication_role=replica"))
        c.execute(
            text("UPDATE emailmonitor.organizations SET status='suspended' WHERE id=:id"),
            {"id": ours_id},
        )
        c.execute(text("SET LOCAL session_replication_role=origin"))
        c.execute(
            text(
                "SELECT set_config('emailmonitor.session_hash',(SELECT token_hash FROM "
                "emailmonitor.sessions WHERE identity_id=:who LIMIT 1),true),"
                "set_config('emailmonitor.organization_id',:org,true)"
            ),
            {"who": scenario.identities["owner"], "org": str(ours_id)},
        )
        assert c.scalar(text("SELECT emailmonitor.allowed_tenant()")) is None
    admin.dispose()


def test_writing_is_still_checked_per_row(scenario: Scenario) -> None:
    ours_id, theirs_id = scenario.organizations
    ours, _ = caller(scenario, 0)
    with (
        pytest.raises(DBAPIError),
        ours.database.tenant(ours.token, ours_id, Capability.RUN_CAMPAIGNS) as (c, _),
    ):
        c.execute(
            text(
                "INSERT INTO emailmonitor.campaign_recipients(organization_id,campaign_id,"
                "association_id,batch_id,address,state) "
                "VALUES(:org,:id,:id,:id,'synthetic@example.org','pending')"
            ),
            {"org": theirs_id, "id": uuid4()},
        )
    admin = create_engine(scenario.admin_url)
    with admin.begin() as c:
        rules = c.execute(
            text(
                "SELECT tablename,qual,with_check FROM pg_policies WHERE schemaname='emailmonitor' "
                "AND tablename=ANY(:tables) AND roles='{emailmonitor_runtime}'"
            ),
            {"tables": list(TABLES)},
        ).all()
    admin.dispose()
    assert {row.tablename for row in rules} == set(TABLES)
    for row in rules:
        assert "allowed_tenant()" in row.qual
        assert row.with_check == "emailmonitor.tenant_allowed(organization_id)"
