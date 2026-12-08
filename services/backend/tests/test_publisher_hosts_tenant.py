"""WP-2.4 follow-up: per-tenant publisher host approvals in SQL (migration 0032).

Against disposable PostgreSQL with two tenants. Synthetic hosts only; nothing is
fetched and the egress proxy allow list is not read or changed.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from api_client import APIClient
from emailmonitor.api import create_app
from emailmonitor.identity.foundation import COOKIE
from emailmonitor.organizations.roles import Capability
from emailmonitor.sources.publisher_hosts import approved_hosts
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

HOST = "journal.synthetic-publisher.example"


def _client(s: Scenario) -> APIClient:
    return APIClient(
        create_app(SETTINGS.model_copy(update={"identity_stub": True}), s.foundation),
        base_url=ORIGIN,
    )


def _path(organization: UUID, suffix: str = "") -> str:
    return f"/api/v1/organizations/{organization}/publisher-hosts{suffix}"


def test_hosts_are_requested_approved_and_revoked_per_tenant(scenario: Scenario) -> None:
    a, b = scenario.organizations
    with (
        _client(scenario) as operator,
        _client(scenario) as admin,
        _client(scenario) as viewer,
        _client(scenario) as owner_b,
    ):
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        ad = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(admin, "admin")}
        vw = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(viewer, "viewer")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}

        requested = operator.post(
            _path(a), json={"host": "Journal.Synthetic-Publisher.Example."}, headers=op
        )
        assert requested.status_code == 201, requested.text
        row = requested.json()
        assert (row["host"], row["state"], row["row_version"]) == (HOST, "requested", 1)
        again = operator.post(_path(a), json={"host": HOST}, headers=op)
        assert again.status_code == 201 and again.json()["id"] == row["id"]

        for bad in ("10.0.0.1", "*.example.org", "https://x.example.org/", "localhost"):
            assert operator.post(_path(a), json={"host": bad}, headers=op).status_code == 422
        assert viewer.post(_path(a), json={"host": HOST}, headers=vw).status_code == 404

        approve = _path(a, f"/{row['id']}/approve")
        body = {"reference": "owner-d2-2026-12-06", "expected_revision": 1}
        assert operator.post(approve, json=body, headers=op).status_code == 404
        # Tenant B: not a member of A, and A's row is invisible under B's own path.
        assert owner_b.post(approve, json=body, headers=ob).status_code == 404
        assert owner_b.get(_path(a)).status_code == 404
        hidden = owner_b.post(_path(b, f"/{row['id']}/approve"), json=body, headers=ob)
        assert hidden.status_code == 404
        assert owner_b.get(_path(b)).json() == []

        stale = admin.post(approve, json={**body, "expected_revision": 2}, headers=ad)
        assert stale.status_code == 409
        approved = admin.post(approve, json=body, headers=ad)
        assert approved.status_code == 200, approved.text
        assert approved.json()["state"] == "approved" and approved.json()["row_version"] == 2
        assert (
            admin.post(approve, json={**body, "expected_revision": 2}, headers=ad).status_code
            == 409
        )
        assert [h["host"] for h in viewer.get(_path(a)).json()] == [HOST]

        with scenario.foundation.database.tenant(
            str(viewer.cookies[COOKIE]), a, Capability.READ_ORGANIZATION
        ) as (c, _):
            assert approved_hosts(c, a) == frozenset({HOST})
        with scenario.foundation.database.tenant(
            str(owner_b.cookies[COOKIE]), b, Capability.READ_ORGANIZATION
        ) as (c, _):
            assert approved_hosts(c, b) == frozenset()
            assert approved_hosts(c, a) == frozenset()

        revoke = _path(a, f"/{row['id']}/revoke")
        assert operator.post(revoke, json={"expected_revision": 2}, headers=op).status_code == 404
        revoked = admin.post(revoke, json={"expected_revision": 2}, headers=ad)
        assert revoked.status_code == 200 and revoked.json()["state"] == "revoked"
        assert admin.post(revoke, json={"expected_revision": 3}, headers=ad).status_code == 409
        renewed = operator.post(_path(a), json={"host": HOST}, headers=op)
        assert renewed.status_code == 201 and renewed.json()["id"] != row["id"]
        assert renewed.json()["state"] == "requested"


def test_sql_refuses_what_the_routes_refuse(scenario: Scenario) -> None:
    a, _ = scenario.organizations
    with _client(scenario) as operator, _client(scenario) as owner_b:
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        scenario.login(owner_b, "owner_b")
        host_id = operator.post(_path(a), json={"host": HOST}, headers=op).json()["id"]
        token = str(operator.cookies[COOKIE])
        database = scenario.foundation.database
        # An operator cannot approve directly in SQL, nor insert an approved row.
        for statement in (
            "UPDATE emailmonitor.publisher_host_approvals SET state='approved',"
            "approved_by=requested_by,approved_at=now(),approval_reference='x' WHERE id=:id",
            "INSERT INTO emailmonitor.publisher_host_approvals"
            "(id,organization_id,host,state,requested_by,approved_by,approved_at,"
            "approval_reference) SELECT gen_random_uuid(),organization_id,'other.example.org',"
            "'approved',requested_by,requested_by,now(),'x' FROM "
            "emailmonitor.publisher_host_approvals WHERE id=:id",
        ):
            with pytest.raises(DBAPIError):
                with database.tenant(token, a, Capability.READ_ORGANIZATION) as (c, _):
                    c.execute(text(statement), {"id": host_id})
        # Another tenant's owner sees and changes nothing.
        with database.tenant(
            str(owner_b.cookies[COOKIE]), scenario.organizations[1], Capability.READ_ORGANIZATION
        ) as (c, _):
            assert (
                c.execute(
                    text("SELECT count(*) FROM emailmonitor.publisher_host_approvals")
                ).scalar()
                == 0
            )
            changed = c.execute(
                text(
                    "UPDATE emailmonitor.publisher_host_approvals "
                    "SET host='x.example.org' WHERE id=:id"
                ),
                {"id": host_id},
            )
            assert changed.rowcount == 0
