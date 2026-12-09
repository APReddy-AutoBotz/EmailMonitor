"""Document 98: the live acceptance command approves a publisher host as the owner.

Two tenants on disposable PostgreSQL. ``approve_host`` goes through the same
``request_host_row`` and ``approve_host_row`` calls as the Sources screen's routes,
under the owner's session; a second call reuses the approval, a revoked host is not
re-approved by it, and tenant B never sees tenant A's host. ``landing_counts``
reports outcome codes and hosts only.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.organizations.roles import Capability
from emailmonitor.runtime import live_acceptance
from sqlalchemy import create_engine, text
from test_live_source_fences_tenant import caller
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

HOST = "bg.copernicus.org"


def hosts(s: Scenario, tenant: int, org: UUID) -> list[tuple[str, str, str | None]]:
    book, own = caller(s, tenant)
    with book.database.tenant(book.token, own, Capability.READ_ORGANIZATION) as (c, _):
        return [
            (str(r[0]), str(r[1]), r[2])
            for r in c.execute(
                text(
                    "SELECT host,state,approval_reference FROM "
                    "emailmonitor.publisher_host_approvals WHERE organization_id=:org"
                ),
                {"org": org},
            ).all()
        ]


def test_owner_approves_a_publisher_host_for_its_own_tenant_only(scenario: Scenario) -> None:
    org, other = scenario.organizations
    book, _ = caller(scenario, 0)
    state = live_acceptance.approve_host(book.database, book.token, org, HOST, "owner-approved")
    assert state == "approved"
    assert hosts(scenario, 0, org) == [(HOST, "approved", "owner-approved")]
    again = live_acceptance.approve_host(book.database, book.token, org, HOST, "other-ref")
    assert again == "already_approved"
    assert hosts(scenario, 0, org) == [(HOST, "approved", "owner-approved")]
    # Tenant B sees nothing of A's host and cannot approve for A.
    assert hosts(scenario, 1, org) == [] and hosts(scenario, 1, other) == []
    book_b, _ = caller(scenario, 1)
    with pytest.raises(AuthorizationDenied):
        live_acceptance.approve_host(book_b.database, book_b.token, org, HOST, "x")

    admin = create_engine(scenario.admin_url)
    try:
        with admin.connect() as c:
            actions: list[str] = list(
                c.execute(
                    text(
                        "SELECT action FROM emailmonitor.audit_events WHERE organization_id=:org "
                        "AND action LIKE 'publisher_host.%' ORDER BY occurred_at"
                    ),
                    {"org": org},
                )
                .scalars()
                .all()
            )
        assert list(actions) == ["publisher_host.requested", "publisher_host.approved"]
        counts = live_acceptance.landing_counts(admin, org, UUID(int=0))
        assert counts == {"landing_pages_recorded": 0, "landing_outcomes": {}, "landing_hosts": {}}
    finally:
        admin.dispose()
