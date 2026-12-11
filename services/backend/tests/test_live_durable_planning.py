"""WP-1.5d-2 (option A, part 2, partial): live Europe PMC planning in the durable path.

Unit checks for the process gate, the closed live policy shape and live keyword
planning; two-tenant SQL checks that ``Discovery.plan`` admits a live search plan
only with the process configured for live sources, the tenant's own
``tenant_live_sources`` row and its own approved live policy. No network is used.
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID, uuid4

import pytest
from emailmonitor.config import Settings
from emailmonitor.discovery.planning import LIVE_SOURCE, plan_input
from emailmonitor.discovery.service import Discovery
from emailmonitor.fetching.fixture import require_fixture_or_live
from emailmonitor.fetching.safety import IsolationUnavailable
from emailmonitor.jobs.models import JobRequest
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.sources.policy import PolicyProposal
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_europe_pmc_source_tenant import ledger
from test_job_contracts import request_body
from test_live_source_fences_tenant import admin as admin
from test_live_source_fences_tenant import approve_live, enable, live_policy
from test_source_foundation import policy_body
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

LIVE_SETTINGS = Settings(
    environment="production",
    live_sources=frozenset({"europe-pmc"}),
    live_approval_reference="owner-decision-2026-11-19",
)
SEARCH = re.compile(
    r"^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?"
    r"(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$"
)
DENIED = (AuthorizationDenied, HTTPException, DBAPIError)


def test_process_gate() -> None:
    require_fixture_or_live(SETTINGS)
    require_fixture_or_live(LIVE_SETTINGS)
    for settings in (
        Settings(environment="production"),
        Settings(environment="development"),
        Settings(environment="test"),
    ):
        with pytest.raises(IsolationUnavailable):
            require_fixture_or_live(settings)
    # The settings model itself refuses live sources outside production.
    with pytest.raises(ValueError):
        Settings(
            environment="test",
            fixture_mode=True,
            live_sources=frozenset({"europe-pmc"}),
            live_approval_reference="x",
        )


def test_policy_shapes_are_closed_per_mode() -> None:
    assert PolicyProposal.model_validate(live_policy()).execution_mode == "live"
    assert PolicyProposal.model_validate(policy_body()).execution_mode == "fixture"
    refused: list[dict[str, Any]] = [
        live_policy(allowed_hosts=["synthetic.publisher.example"]),
        live_policy(allowed_regions=["test-only"]),
        live_policy(robots_handling="fixture_no_network"),
        live_policy(allowed_operations=["fetch_html", "export_contacts"]),
        live_policy(allowed_hosts=["europepmc.org"]),
        policy_body(allowed_hosts=["www.ebi.ac.uk"]),
        policy_body(
            limits={
                "max_concurrent_requests": 1,
                "min_request_interval_seconds": 1,
                "max_articles_per_job": 500,
            }
        ),
        live_policy(
            limits={
                "max_concurrent_requests": 2,
                "min_request_interval_seconds": 1,
                "max_articles_per_job": 25,
            }
        ),
    ]
    for body in refused:
        with pytest.raises(ValueError):
            PolicyProposal.model_validate(body)


def keyword_request(query: str = "myocardial infarction") -> JobRequest:
    body: dict[str, Any] = request_body()
    body["input"] = {"type": "keyword", "source_id": LIVE_SOURCE, "original_query": query}
    return JobRequest.model_validate(body)


def test_live_keyword_plan_is_an_exact_europe_pmc_search_url() -> None:
    plan = plan_input(keyword_request())
    assert (plan.classification, plan.reason, plan.source_id) == (
        "search_results",
        "live_europe_pmc",
        LIVE_SOURCE,
    )
    assert plan.start_url is not None and SEARCH.fullmatch(plan.start_url)
    assert "OPEN_ACCESS%3Ay" in plan.start_url and "pageSize=25" in plan.start_url
    # Query text cannot add hosts or paths: it is encoded into the one query value.
    hostile = plan_input(keyword_request("x&url=https://attacker.example/ #frag"))
    assert hostile.start_url is not None and SEARCH.fullmatch(hostile.start_url)


def live_job(s: Scenario, tenant: int = 0) -> tuple[Any, UUID]:
    book = ledger(s, "owner" if tenant == 0 else "owner_b")
    body: dict[str, Any] = request_body()
    body["input"] = {
        "type": "keyword",
        "source_id": LIVE_SOURCE,
        "original_query": "myocardial infarction",
    }
    job = book.create(s.organizations[tenant], JobRequest.model_validate(body), str(uuid4()))
    return book, job


def discovery_row(admin: Engine, org: UUID, job: UUID) -> dict[str, Any] | None:
    with admin.connect() as c:
        row = (
            c.execute(
                text(
                    "SELECT source_id,plan,checkpoint FROM emailmonitor.discovery "
                    "WHERE organization_id=:org AND job_id=:job"
                ),
                {"org": org, "job": job},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


def test_live_plan_needs_process_gate_tenant_row_and_own_policy(
    scenario: Scenario, admin: Engine
) -> None:
    a, b = scenario.organizations
    approve_live(admin, scenario, 0)
    book, job = live_job(scenario)
    # No tenant row yet: refused.
    with pytest.raises(DENIED):
        Discovery(book.database, book.token, LIVE_SETTINGS).plan(a, job, 1)
    assert discovery_row(admin, a, job) is None
    enable(admin, a)
    # Fixture-mode process (no live source configured): refused, even with the row.
    with pytest.raises(DENIED):
        Discovery(book.database, book.token, SETTINGS).plan(a, job, 1)
    assert discovery_row(admin, a, job) is None
    # Process gate, tenant row and approved live policy: planned.
    Discovery(book.database, book.token, LIVE_SETTINGS).plan(a, job, 1)
    row = discovery_row(admin, a, job)
    assert row is not None and row["source_id"] == LIVE_SOURCE
    assert SEARCH.fullmatch(str(row["plan"]["start_url"]))
    assert row["checkpoint"]["next_url"] == row["plan"]["start_url"]

    # Tenant A's approval and row do not admit tenant B.
    book_b, job_b = live_job(scenario, 1)
    with pytest.raises(DENIED):
        Discovery(book_b.database, book_b.token, LIVE_SETTINGS).plan(b, job_b, 1)
    approve_live(admin, scenario, 1)  # B's own policy, still no B row
    with pytest.raises(DENIED):
        Discovery(book_b.database, book_b.token, LIVE_SETTINGS).plan(b, job_b, 1)
    assert discovery_row(admin, b, job_b) is None


def test_live_date_window_becomes_part_of_the_europe_pmc_query() -> None:
    from urllib.parse import parse_qs, urlsplit

    body: dict[str, Any] = request_body()
    body["input"] = {"type": "keyword", "source_id": LIVE_SOURCE, "original_query": "asthma"}
    body["filters"] = {
        "publication_from": "2024-01-01",
        "publication_to": "2024-12-31",
        "publication_date_type": "published",
    }
    plan = plan_input(JobRequest.model_validate(body))
    assert plan.reason == "live_europe_pmc" and plan.start_url is not None
    assert SEARCH.fullmatch(plan.start_url)
    query = parse_qs(urlsplit(plan.start_url).query)["query"][0]
    assert query.endswith("AND FIRST_PDATE:[2024-01-01 TO 2024-12-31] sort_date:y")
    # Online and issue dates map to their own fields; an open end uses the bound.
    body["filters"] = {"publication_from": "2025-06-01", "publication_date_type": "online"}
    plan = plan_input(JobRequest.model_validate(body))
    assert plan.start_url is not None
    query = parse_qs(urlsplit(plan.start_url).query)["query"][0]
    assert query.endswith("AND E_PDATE:[2025-06-01 TO 2100-12-31] sort_date:y")
    # A date without its type, a journal or an article type is refused, not ignored.
    for refused in (
        {"publication_from": "2024-01-01"},
        {"journal": "Biogeosciences"},
        {"article_types": ["review"]},
    ):
        body["filters"] = refused
        assert plan_input(JobRequest.model_validate(body)).reason == "live_filters_unavailable"
