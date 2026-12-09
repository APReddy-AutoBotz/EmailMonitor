"""WP-2.3, document 98 work package 1: the landing-page record per live article.

Against disposable PostgreSQL with two tenants (migration 0033). A synthetic
gateway stands in for the egress proxy and no network is used. The page record is
written from the live journey's completion hook, inside the article's execution
lease, which is where the worker flow (work package 3) will write it. Checks:

* an ok record on an approved host is kept, bounded by the article's expiry
* an unapproved host, an address missing from its excerpt and a second record are
  refused by the database guard
* outside the article's execution item the insert is refused while the job runs
* a refused outcome is kept with an empty observation
* tenant B can neither read nor write tenant A's page records
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

import pytest
from emailmonitor.extraction.citation_meta import PageCandidate, PageEvidence, PageObservation
from emailmonitor.extraction.page_record import PageRecord, commit_page, read_pages
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.progress.execution import ExecutionDispatcher
from emailmonitor.progress.live import LiveEuropePmcJourney
from emailmonitor.progress.service import Progress
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_live_durable_execution_tenant import (
    DENIED,
    LIVE_URL,
    PLOS_ADDRESS,
    SyntheticGateway,
    live_progress,
)
from test_live_durable_planning import LIVE_SETTINGS
from test_live_source_fences_tenant import admin as admin
from test_live_source_fences_tenant import caller
from test_oa_persistence_tenant import host_parser
from test_progress_tenant import claim
from test_publisher_hosts_tenant import HOST, _client, _path
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

PAGE = f"https://{HOST}/article/10.5555/synthetic.0001"
DOI = "10.5555/synthetic.0001"
BODY = b"<html><head><meta name='citation_title' content='Synthetic'></head></html>"
DIGEST = hashlib.sha256(BODY).hexdigest()


def approve_host(s: Scenario, org: UUID, host: str = HOST) -> None:
    with _client(s) as operator, _client(s) as admin_client:
        op = {"Origin": ORIGIN, "X-CSRF-Token": s.login(operator, "operator")}
        ad = {"Origin": ORIGIN, "X-CSRF-Token": s.login(admin_client, "admin")}
        row = operator.post(_path(org), json={"host": host}, headers=op).json()
        approved = admin_client.post(
            _path(org, f"/{row['id']}/approve"),
            json={"reference": "synthetic-test", "expected_revision": 1},
            headers=ad,
        )
        assert approved.status_code == 200, approved.text


def ok_record(*, page: str = PAGE, excerpt: str | None = None) -> PageRecord:
    evidence = PageEvidence(
        locator="meta[name=citation_author_email][1]",
        excerpt=f"Correspondence: {PLOS_ADDRESS}" if excerpt is None else excerpt,
        kind="citation_meta",
    )
    observation = PageObservation(
        page_url=page,
        content_digest=DIGEST,
        status="observed",
        doi=DOI,
        candidates=(
            PageCandidate(
                raw_address=PLOS_ADDRESS,
                association_basis="unmatched",
                association_status="unmatched",
                evidence=evidence,
            ),
        ),
    )
    return PageRecord(
        page_url=page, crossref_doi=DOI, outcome="ok", page_digest=DIGEST, observation=observation
    )


def run_article(progress: Progress, org: UUID, job: UUID, hook: Callable[[], None]) -> None:
    """Discover, then process the one article with ``hook`` inside its lease."""
    gateway = SyntheticGateway()
    ExecutionDispatcher(progress, live=gateway, live_parser=host_parser).process(
        claim(progress, org, job)
    )
    article = claim(progress, org, job)
    assert (article.kind, article.url) == ("article", LIVE_URL)
    journey = LiveEuropePmcJourney(progress, gateway, parser=host_parser)
    assert journey.process(article, after_observation=hook) == "needs_review"


def test_page_record_is_fenced_inside_the_article_lease(scenario: Scenario, admin: Engine) -> None:
    progress, org, job = live_progress(scenario, admin)
    approve_host(scenario, org)
    refused: dict[str, BaseException] = {}

    def hook() -> None:
        attempts = {
            "unapproved_host": ok_record(page="https://unapproved.synthetic.example/a/1"),
            "address_not_in_excerpt": ok_record(excerpt="Correspondence: see the journal"),
        }
        for name, record in attempts.items():
            try:
                commit_page(progress, org, job, LIVE_URL, record)
            except DBAPIError as error:
                refused[name] = error
        assert commit_page(progress, org, job, LIVE_URL, ok_record()) == "recorded"
        try:
            commit_page(progress, org, job, LIVE_URL, ok_record())
        except DBAPIError as error:
            refused["second_record"] = error

    run_article(progress, org, job, hook)
    assert set(refused) == {"unapproved_host", "address_not_in_excerpt", "second_record"}
    assert "PAGE_HOST_NOT_APPROVED" in str(refused["unapproved_host"])
    assert "PAGE_OBSERVATION_FENCE" in str(refused["address_not_in_excerpt"])

    rows = read_pages(progress, org, job)
    assert len(rows) == 1
    row = rows[0]
    assert (row["article_url"], row["page_url"], row["outcome"]) == (LIVE_URL, PAGE, "ok")
    assert row["page_digest"] == DIGEST and row["crossref_doi"] == DOI
    stored = PageObservation.model_validate(row["observation"], strict=False)
    assert stored.candidates[0].raw_address == PLOS_ADDRESS
    parent = next(r for r in progress.extraction.read(org, job) if r["article_url"] == LIVE_URL)
    expires, limit = row["expires_at"], parent["expires_at"]
    assert isinstance(expires, datetime) and isinstance(limit, datetime) and expires <= limit

    # Tenant B can neither read A's page records nor write one under A.
    book_b, org_b = caller(scenario, 1)
    other = Progress(book_b.database, book_b.token, LIVE_SETTINGS)
    with pytest.raises(AuthorizationDenied):
        read_pages(other, org, job)
    with pytest.raises(DENIED):
        commit_page(other, org, job, LIVE_URL, ok_record())
    # Under its own tenant, B has no parent article and no approved host.
    with pytest.raises(DENIED):
        commit_page(other, org_b, job, LIVE_URL, ok_record())
    assert read_pages(other, org_b, job) == []
    assert len(read_pages(progress, org, job)) == 1


def test_refused_outcome_keeps_an_empty_observation(scenario: Scenario, admin: Engine) -> None:
    progress, org, job = live_progress(scenario, admin)
    approve_host(scenario, org)
    record = PageRecord(page_url=PAGE, crossref_doi=DOI, outcome="refused:robots")

    run_article(
        progress, org, job, lambda: commit_page(progress, org, job, LIVE_URL, record) and None
    )
    rows = read_pages(progress, org, job)
    assert [(r["outcome"], r["page_digest"], r["observation"]) for r in rows] == [
        ("refused:robots", None, {})
    ]


def test_page_record_outside_the_article_lease_is_refused(
    scenario: Scenario, admin: Engine
) -> None:
    progress, org, job = live_progress(scenario, admin)
    approve_host(scenario, org)
    gateway = SyntheticGateway()
    dispatcher = ExecutionDispatcher(progress, live=gateway, live_parser=host_parser)
    dispatcher.process(claim(progress, org, job))
    article = claim(progress, org, job)
    # Before the article's own observation exists there is nothing to attach to.
    assert progress.snapshot(org, job).state == "running"
    with pytest.raises(DBAPIError, match="PAGE_OBSERVATION_FENCE"):
        commit_page(progress, org, job, LIVE_URL, ok_record())
    # Once the article is processed and the job completes, no page can be added.
    assert dispatcher.process(article) == "needs_review"
    assert progress.snapshot(org, job).state == "completed"
    with pytest.raises(AuthorizationDenied) as denied:
        commit_page(progress, org, job, LIVE_URL, ok_record())
    assert "EXECUTION_WORK_FENCE" in str(denied.value.__cause__)
    assert read_pages(progress, org, job) == []


def test_record_contract_ties_outcome_digest_and_observation() -> None:
    with pytest.raises(ValueError):
        PageRecord(page_url=PAGE, crossref_doi=DOI, outcome="ok")
    with pytest.raises(ValueError):
        PageRecord(page_url=PAGE, crossref_doi=DOI, outcome="refused:robots", page_digest=DIGEST)
    with pytest.raises(ValueError):
        PageRecord(page_url=PAGE, crossref_doi=DOI, outcome="anything goes")
    with pytest.raises(ValueError):
        PageRecord(page_url=PAGE + "#x", crossref_doi=DOI, outcome="http_404")
    good = ok_record()
    assert good.observation is not None
    with pytest.raises(ValueError):
        PageRecord(
            page_url="https://other.synthetic.example/x",
            crossref_doi=DOI,
            outcome="ok",
            page_digest=DIGEST,
            observation=good.observation,
        )
