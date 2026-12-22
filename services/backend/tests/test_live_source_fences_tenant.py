"""WP-1.5d-1 (document 96 section 7, option A): live Europe PMC admission fences.

Real PostgreSQL (disposable, synthetic), two tenants. Every fixture fence widened by
migration 0029 admits live work only through ``live_source_admitted`` /
``live_source_enabled`` / ``live_open_access_document``, called with the fence's own
tenant. Each of those needs all of: a ``tenant_live_sources`` row for that tenant,
the live catalog row on www.ebi.ac.uk, a current approved live policy of that tenant,
and (for URLs) an exact Europe PMC REST URL. No network is used.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import datetime
from typing import Final
from uuid import UUID

import pytest
from emailmonitor.jobs.ledger import Ledger
from emailmonitor.organizations.roles import Capability
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_europe_pmc_source_tenant import ledger
from test_source_foundation import policy_body
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

LIVE: Final = "europe-pmc-live"
FULL_TEXT: Final = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC1234567/fullTextXML"
SEARCH: Final = (
    "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=synthetic&format=json"
)
DIGEST: Final = "a" * 64
OTHER_HOSTS: Final = (
    "https://www.ebi.ac.uk.attacker.example/europepmc/webservices/rest/PMC1234567/fullTextXML",
    "http://www.ebi.ac.uk/europepmc/webservices/rest/PMC1234567/fullTextXML",
    "https://europepmc.org/europepmc/webservices/rest/PMC1234567/fullTextXML",
    "https://synthetic.publisher.example/oa/PMC1234567.xml",
    "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC1234567/supplementaryFiles",
    "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=a b",
    "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=" + "a" * 1901,
)
# Every function migration 0029 widened, and the helper each must call with its tenant.
WIDENED: Final = {
    "guard_discovery": "live_source_admitted(NEW.organization_id,",
    "guard_article_observation": "live_open_access_document(NEW.organization_id,",
    "fixture_admission_claim": "live_source_admitted(p_org,",
    "association_parent_fence": "live_source_admitted(p_org,",
    "association_batch_current": "live_source_admitted(p_org,",
    "publication_batch_state": "live_source_admitted(p_org,",
    "retained_article_batch_current": "live_source_admitted(p_org,",
    "execution_read_allowed": "live_source_admitted(p_org,",
    "retained_article_job_current": "live_source_admitted(p_org,",
    "publication_job_state": "live_source_admitted(p_org,",
    "results_fence": "live_source_enabled(p_org,",
    "export_valid": "live_source_enabled(p_org,",
    "publication_export_state": "live_source_enabled(p_org,",
}
HELPERS: Final = re.compile(
    r"emailmonitor\.(live_source_admitted|live_source_enabled|live_open_access_document)"
    r"\(([^,]+),"
)


def live_policy(**overrides: object) -> dict[str, object]:
    body = policy_body(
        execution_mode="live",
        allowed_hosts=["www.ebi.ac.uk"],
        allowed_operations=["search", "fetch_xml", "extract_contacts", "export_contacts"],
        permission_reference="owner-decision-2026-11-19",
        allowed_regions=["provider-hosted"],
        robots_handling="provider_api_terms",
        limits={
            "max_concurrent_requests": 1,
            "min_request_interval_seconds": 1,
            "max_articles_per_job": 25,
        },
        retention={"raw_hours": 0, "excerpt_days": 0, "contact_days": 90},
    )
    body.update(overrides)
    return body


@pytest.fixture
def admin(scenario: Scenario) -> Iterator[Engine]:
    engine = create_engine(scenario.admin_url)
    try:
        yield engine
    finally:
        engine.dispose()


def propose(admin: Engine, org: UUID, actor: UUID, source: str, policy: dict[str, object]) -> int:
    expiry = datetime.fromisoformat(str(policy["valid_until"]).replace("Z", "+00:00"))
    with admin.begin() as c:
        c.execute(
            text(
                "INSERT INTO emailmonitor.source_policy_heads(organization_id,source_id) "
                "VALUES(:org,:source) ON CONFLICT DO NOTHING"
            ),
            {"org": org, "source": source},
        )
        version = int(
            c.execute(
                text(
                    "SELECT current_version+1 FROM emailmonitor.source_policy_heads "
                    "WHERE organization_id=:org AND source_id=:source FOR UPDATE"
                ),
                {"org": org, "source": source},
            ).scalar_one()
        )
        c.execute(
            text(
                "INSERT INTO emailmonitor.source_policies"
                "(organization_id,source_id,version,state,policy,created_by,valid_until) "
                "VALUES(:org,:source,:version,'pending_review',CAST(:policy AS jsonb),"
                ":actor,:expiry)"
            ),
            {
                "org": org,
                "source": source,
                "version": version,
                "policy": json.dumps(policy),
                "actor": actor,
                "expiry": expiry,
            },
        )
        c.execute(
            text(
                "UPDATE emailmonitor.source_policy_heads SET current_version=:version "
                "WHERE organization_id=:org AND source_id=:source"
            ),
            {"org": org, "source": source, "version": version},
        )
    return version


def set_state(admin: Engine, org: UUID, actor: UUID, version: int, state: str) -> None:
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.source_policies SET state=:state,"
                "reviewed_by=CASE WHEN :state='approved' THEN CAST(:actor AS uuid) "
                "ELSE reviewed_by END,"
                "approved_at=CASE WHEN :state='approved' THEN now() ELSE approved_at END "
                "WHERE organization_id=:org AND source_id=:source AND version=:version"
            ),
            {"org": org, "source": LIVE, "version": version, "state": state, "actor": actor},
        )


def approve_live(admin: Engine, s: Scenario, tenant: int) -> int:
    org = s.organizations[tenant]
    actor = s.identities["owner" if tenant == 0 else "owner_b"]
    version = propose(admin, org, actor, LIVE, live_policy())
    set_state(admin, org, actor, version, "approved")
    return version


def enable(admin: Engine, org: UUID) -> None:
    with admin.begin() as c:
        c.execute(
            text(
                "INSERT INTO emailmonitor.tenant_live_sources"
                "(organization_id,source_id,approval_reference) "
                "VALUES(:org,:source,'owner-decision-2026-11-19')"
            ),
            {"org": org, "source": LIVE},
        )


def caller(s: Scenario, tenant: int) -> tuple[Ledger, UUID]:
    """A real runtime session (owner login) for tenant 0 or 1."""
    return ledger(s, "owner" if tenant == 0 else "owner_b"), s.organizations[tenant]


def ask(
    s: Scenario, org: UUID, sql: str, values: dict[str, object], as_tenant: int | None
) -> object:
    tenant = s.organizations.index(org) if as_tenant is None else as_tenant
    book, own = caller(s, tenant)
    with book.database.tenant(book.token, own, Capability.READ_ORGANIZATION) as (c, _):
        return c.execute(text(sql), {"org": org, **values}).scalar_one()


def admitted(
    s: Scenario, org: UUID, url: str, source: str = LIVE, *, as_tenant: int | None = None
) -> bool:
    sql = "SELECT emailmonitor.live_source_admitted(:org,:source,:url)"
    return bool(ask(s, org, sql, {"source": source, "url": url}, as_tenant))


def enabled(s: Scenario, org: UUID, source: str = LIVE, *, as_tenant: int | None = None) -> bool:
    sql = "SELECT emailmonitor.live_source_enabled(:org,:source)"
    return bool(ask(s, org, sql, {"source": source}, as_tenant))


def document(
    s: Scenario, org: UUID, url: str, digest: str = DIGEST, *, as_tenant: int | None = None
) -> object:
    sql = "SELECT emailmonitor.live_open_access_document(:org,:source,:url,:digest)"
    return ask(s, org, sql, {"source": LIVE, "url": url, "digest": digest}, as_tenant)


def test_no_tenant_row_refuses_even_with_an_approved_live_policy(
    scenario: Scenario, admin: Engine
) -> None:
    a = scenario.organizations[0]
    approve_live(admin, scenario, 0)
    assert not enabled(scenario, a)
    assert not admitted(scenario, a, FULL_TEXT)
    assert not admitted(scenario, a, SEARCH)
    assert document(scenario, a, FULL_TEXT) is None
    enable(admin, a)
    assert enabled(scenario, a)
    assert admitted(scenario, a, FULL_TEXT) and admitted(scenario, a, SEARCH)
    doc = document(scenario, a, FULL_TEXT)
    assert isinstance(doc, dict)
    assert doc["pmcid"] == "PMC1234567" and doc["canonical_url"] == FULL_TEXT
    assert doc["content_digest"] == DIGEST
    # A bad digest yields no document, so guard_article_observation refuses the row.
    assert document(scenario, a, FULL_TEXT, "not-a-digest") is None


def test_no_approved_live_policy_refuses_even_with_a_tenant_row(
    scenario: Scenario, admin: Engine
) -> None:
    a = scenario.organizations[0]
    enable(admin, a)
    assert not enabled(scenario, a) and not admitted(scenario, a, FULL_TEXT)
    version = propose(admin, a, scenario.identities["owner"], LIVE, live_policy())
    assert not admitted(scenario, a, FULL_TEXT), "pending review must not admit"
    set_state(admin, a, scenario.identities["owner"], version, "approved")
    assert admitted(scenario, a, FULL_TEXT)
    set_state(admin, a, scenario.identities["owner"], version, "revoked")
    assert not enabled(scenario, a) and not admitted(scenario, a, FULL_TEXT)


def test_tenant_a_approval_does_not_admit_tenant_b(scenario: Scenario, admin: Engine) -> None:
    a, b = scenario.organizations
    approve_live(admin, scenario, 0)
    enable(admin, a)
    assert admitted(scenario, a, FULL_TEXT)
    assert not enabled(scenario, b)
    assert not admitted(scenario, b, FULL_TEXT) and not admitted(scenario, b, SEARCH)
    assert document(scenario, b, FULL_TEXT) is None
    # B's own policy without B's own tenant row is still refused.
    approve_live(admin, scenario, 1)
    assert not admitted(scenario, b, FULL_TEXT)
    enable(admin, b)
    assert admitted(scenario, b, FULL_TEXT)


def test_helpers_answer_only_about_the_callers_own_tenant(
    scenario: Scenario, admin: Engine
) -> None:
    a, b = scenario.organizations
    approve_live(admin, scenario, 1)
    enable(admin, b)
    # Tenant B's own runtime session: admitted.
    assert enabled(scenario, b) and admitted(scenario, b, FULL_TEXT)
    assert isinstance(document(scenario, b, FULL_TEXT), dict)
    # A real tenant-A runtime session asking about tenant B: false / no document.
    assert not enabled(scenario, b, as_tenant=0)
    assert not admitted(scenario, b, FULL_TEXT, as_tenant=0)
    assert not admitted(scenario, b, SEARCH, as_tenant=0)
    assert document(scenario, b, FULL_TEXT, as_tenant=0) is None
    # No tenant context at all (owner/superuser connection): false as well.
    with admin.connect() as c:
        for sql in (
            "SELECT emailmonitor.live_caller_tenant(:org)",
            "SELECT emailmonitor.live_source_enabled(:org,'europe-pmc-live')",
        ):
            assert c.execute(text(sql), {"org": b}).scalar_one() is False
    assert admitted(scenario, a, FULL_TEXT) is False  # A itself is not enabled


def test_other_hosts_and_shapes_are_refused(scenario: Scenario, admin: Engine) -> None:
    a = scenario.organizations[0]
    approve_live(admin, scenario, 0)
    enable(admin, a)
    for url in OTHER_HOSTS:
        assert not admitted(scenario, a, url), url
        assert document(scenario, a, url) is None, url
    # A search URL is never an Open Access document.
    assert document(scenario, a, SEARCH) is None
    # Only the live source is admitted; the fixture sources are not widened by a row.
    for source in ("europe-pmc", "synthetic-publisher"):
        assert not admitted(scenario, a, FULL_TEXT, source)
        assert not enabled(scenario, a, source)


def test_tenant_live_source_rows_are_owner_written_and_revocation_is_final(
    scenario: Scenario, admin: Engine
) -> None:
    a = scenario.organizations[0]
    approve_live(admin, scenario, 0)
    enable(admin, a)
    runtime = scenario.foundation.database.engine
    with pytest.raises(DBAPIError), runtime.begin() as c:
        c.execute(
            text(
                "INSERT INTO emailmonitor.tenant_live_sources"
                "(organization_id,source_id,approval_reference) VALUES(:org,:source,'x')"
            ),
            {"org": scenario.organizations[1], "source": LIVE},
        )
    with pytest.raises(DBAPIError), admin.begin() as c:
        c.execute(
            text(
                "INSERT INTO emailmonitor.tenant_live_sources(organization_id,source_id,"
                "approval_reference) VALUES(:org,'europe-pmc','x')"
            ),
            {"org": scenario.organizations[1]},
        )
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.tenant_live_sources SET revoked_at=clock_timestamp() "
                "WHERE organization_id=:org"
            ),
            {"org": a},
        )
    assert not admitted(scenario, a, FULL_TEXT)
    with pytest.raises(DBAPIError, match="LIVE_SOURCE_IMMUTABLE"), admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.tenant_live_sources SET revoked_at=NULL "
                "WHERE organization_id=:org"
            ),
            {"org": a},
        )


def test_live_policy_shape_is_bound_to_the_live_catalog_row(
    scenario: Scenario, admin: Engine
) -> None:
    a = scenario.organizations[0]
    owner = scenario.identities["owner"]
    refused = (
        live_policy(allowed_hosts=["synthetic.publisher.example"]),
        live_policy(allowed_hosts=["www.ebi.ac.uk", "europepmc.org"]),
        live_policy(execution_mode="fixture"),
        live_policy(allowed_regions=["test-only"]),
        live_policy(robots_handling="fixture_no_network"),
        live_policy(
            limits={
                "max_concurrent_requests": 3,
                "min_request_interval_seconds": 1,
                "max_articles_per_job": 25,
            }
        ),
        live_policy(
            limits={
                "max_concurrent_requests": 1,
                "min_request_interval_seconds": 0,
                "max_articles_per_job": 25,
            }
        ),
        live_policy(allowed_operations=["fetch_html", "export_contacts"]),
    )
    for body in refused:
        with pytest.raises(DBAPIError, match="PLATFORM_POLICY_CEILING"):
            propose(admin, a, owner, LIVE, body)
    # A live shape on a fixture source is refused too.
    with pytest.raises(DBAPIError, match="PLATFORM_POLICY_CEILING"):
        propose(admin, a, owner, "europe-pmc", live_policy(allowed_operations=["fetch_xml"]))
    assert propose(admin, a, owner, LIVE, live_policy()) == 1


def test_catalog_lists_the_live_source_only_to_an_enabled_tenant(
    scenario: Scenario, admin: Engine
) -> None:
    enable(admin, scenario.organizations[0])

    def listed(role: str, tenant: int) -> list[str]:
        with scenario.client() as client:
            scenario.login(client, role)
            response = client.get(
                f"/api/v1/organizations/{scenario.organizations[tenant]}/sources",
                headers={"Origin": ORIGIN},
            )
            assert response.status_code == 200, response.text
            return [row["source_id"] for row in response.json()]

    assert listed("viewer", 0) == ["europe-pmc", LIVE, "synthetic-publisher"]
    assert listed("owner_b", 1) == ["europe-pmc", "synthetic-publisher"]


def test_every_widened_fence_admits_live_work_only_through_its_own_tenant(
    admin: Engine,
) -> None:
    with admin.connect() as c:
        for name, call in WIDENED.items():
            # Older overloads keep their fixture-only checks (stricter); the widened
            # overload must call the helper, and no overload may name the live host.
            rows: list[object] = list(
                c.execute(
                    text(
                        "SELECT pg_get_functiondef(p.oid) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid=p.pronamespace "
                        "WHERE n.nspname='emailmonitor' AND p.proname=:name"
                    ),
                    {"name": name},
                ).scalars()
            )
            bodies = [str(row) for row in rows]
            assert any(call in body for body in bodies), name
            for body in bodies:
                tenants = {m.group(2) for m in HELPERS.finditer(body)}
                assert tenants <= {"p_org", "NEW.organization_id"}, (name, tenants)
                assert "ebi.ac.uk" not in body and r"ebi\.ac\.uk" not in body, name


def test_runtime_reads_but_cannot_write_live_enablement(scenario: Scenario) -> None:
    runtime = scenario.foundation.database.engine
    with runtime.connect() as c:
        allowed = c.execute(
            text(
                "SELECT has_function_privilege(current_user,"
                "'emailmonitor.live_source_admitted(uuid,text,text)','EXECUTE'),"
                "has_table_privilege(current_user,'emailmonitor.tenant_live_sources','INSERT'),"
                "has_table_privilege(current_user,'emailmonitor.tenant_live_sources','UPDATE')"
            )
        ).one()
    assert tuple(allowed) == (True, False, False)
