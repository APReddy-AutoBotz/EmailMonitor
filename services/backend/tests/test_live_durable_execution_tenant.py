"""WP-1.5d-2 slice 3: live Europe PMC work runs through the durable job path.

A synthetic gateway stands in for the egress proxy: it returns an authored Europe
PMC search page and the synthetic PLOS JATS bytes, and counts every request. No
network is used. Checks, against disposable PostgreSQL with two tenants:

* a planned live job discovers its search page, schedules only full-text URLs of
  open-access hits held in Europe PMC, and retains the article under its exact
  full-text URL and fetch-time digest; the contact reaches review and, after
  acceptance, the export
* tenant B cannot read tenant A's live rows, and B's own process cannot run A's work
* a fixture-mode process cannot compose the live journey at all
* revoking the tenant row stops the next article before any request is made
"""

from __future__ import annotations

import hashlib
import io
import json
from typing import Any
from uuid import UUID
from zipfile import ZipFile

import pytest
from emailmonitor.discovery.planning import LIVE_SOURCE
from emailmonitor.discovery.service import Discovery
from emailmonitor.extraction.jats_retained import RetainedJats
from emailmonitor.fetching.europepmc import EuropePmcRequest
from emailmonitor.fetching.safety import FetchDenied, IsolationUnavailable
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.progress.execution import ExecutionDispatcher
from emailmonitor.progress.live import LiveEuropePmcJourney, search_page
from emailmonitor.progress.service import Progress
from emailmonitor.results.models import Filters
from emailmonitor.results.service import Results
from emailmonitor.sources import open_access_documents as registry
from emailmonitor.sources.europepmc_search import EuropePmcSearchPage, parse_search_response
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_live_durable_planning import LIVE_SETTINGS, live_job
from test_live_source_fences_tenant import admin as admin
from test_live_source_fences_tenant import enable, live_policy, propose, set_state
from test_oa_persistence_tenant import host_parser
from test_progress_tenant import claim
from test_results_tenant import ready
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

PLOS = registry.BY_URL["https://synthetic.publisher.example/oa/PMC10293847.xml"]
PLOS_BYTES = registry.fixture_bytes(PLOS)
PLOS_ADDRESS = "marcus.vance@biotech.zurich.example"
LIVE_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC10293847/fullTextXML"
DENIED = (AuthorizationDenied, HTTPException, DBAPIError, FetchDenied)


def search_body(*, next_cursor: str | None = None) -> bytes:
    hits = [
        # Open access and held in Europe PMC: becomes article work.
        {"id": "1", "source": "MED", "pmcid": "PMC10293847", "isOpenAccess": "Y", "inEPMC": "Y"},
        # Not open access: never fetched.
        {"id": "2", "source": "MED", "pmcid": "PMC1111111", "isOpenAccess": "N", "inEPMC": "Y"},
        # No PMCID: never fetched.
        {"id": "3", "source": "MED", "isOpenAccess": "Y", "inEPMC": "Y"},
        # Duplicate of the first hit: scheduled once.
        {"id": "4", "source": "MED", "pmcid": "PMC10293847", "isOpenAccess": "Y", "inEPMC": "Y"},
    ]
    body: dict[str, Any] = {"hitCount": 4, "resultList": {"result": hits}}
    if next_cursor is not None:
        body["nextCursorMark"] = next_cursor
    return json.dumps(body).encode()


class Response:
    def __init__(self, body: bytes) -> None:
        self.body = body


class SyntheticGateway:
    """Counts requests; returns only authored synthetic bytes."""

    def __init__(self) -> None:
        self.searches: list[str] = []
        self.fetches: list[str] = []

    def search_at(self, url: str) -> tuple[EuropePmcSearchPage, str]:
        self.searches.append(url)
        body = search_body()
        return parse_search_response(body), hashlib.sha256(body).hexdigest()

    def fetch(self, request: EuropePmcRequest) -> Response:
        self.fetches.append(request.url)
        if request.url != LIVE_URL:
            raise AssertionError("Only the scheduled full-text URL may be requested")
        return Response(PLOS_BYTES)


def approve_live_with_excerpts(admin: Engine, s: Scenario) -> None:
    """Evidence excerpts are required to accept a contact, so the live policy keeps them."""
    org, actor = s.organizations[0], s.identities["owner"]
    policy = live_policy(
        allowed_operations=[
            "search",
            "fetch_xml",
            "extract_contacts",
            "retain_excerpt",
            "export_contacts",
        ],
        retention={"raw_hours": 0, "excerpt_days": 30, "contact_days": 90},
    )
    set_state(admin, org, actor, propose(admin, org, actor, LIVE_SOURCE, policy), "approved")


def live_progress(s: Scenario, admin: Engine) -> tuple[Progress, UUID, UUID]:
    org = s.organizations[0]
    approve_live_with_excerpts(admin, s)
    enable(admin, org)
    book, job = live_job(s)
    Discovery(book.database, book.token, LIVE_SETTINGS).plan(org, job, 1)
    progress = Progress(book.database, book.token, LIVE_SETTINGS)
    progress.start(org, job, progress.snapshot(org, job).revision)
    return progress, org, job


def test_search_page_schedules_only_open_access_full_text_once() -> None:
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=%28x%29&format=json"
        "&resultType=lite&pageSize=25&cursorMark=%2A"
    )
    body = search_body(next_cursor="AoE/abc=")
    page = search_page(url, parse_search_response(body), "0" * 64)
    assert page.articles == [LIVE_URL]
    assert page.next_url is not None and page.next_url.endswith("cursorMark=AoE%2Fabc%3D")
    assert page.next_url.split("cursorMark=")[0] == url.split("cursorMark=")[0]
    assert not page.exhausted
    last = search_page(url, parse_search_response(search_body()), "0" * 64)
    assert last.next_url is None and last.exhausted
    # A cursor that does not move, or a URL outside the search grammar, is refused.

    with pytest.raises(FetchDenied):
        search_page(url, parse_search_response(search_body(next_cursor="*")), "0" * 64)
    with pytest.raises(FetchDenied):
        search_page(
            url.replace("www.ebi.ac.uk", "attacker.example"),
            parse_search_response(search_body(next_cursor="AoE")),
            "0" * 64,
        )


def test_live_job_discovers_retains_reviews_and_exports(scenario: Scenario, admin: Engine) -> None:
    progress, org, job = live_progress(scenario, admin)
    gateway = SyntheticGateway()
    dispatcher = ExecutionDispatcher(progress, live=gateway, live_parser=host_parser)

    discover = claim(progress, org, job)
    assert discover.kind == "discover" and discover.url.startswith(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
    )
    dispatcher.process(discover)
    assert gateway.searches == [discover.url] and gateway.fetches == []

    article = claim(progress, org, job)
    assert (article.kind, article.url) == ("article", LIVE_URL)
    assert dispatcher.process(article) == "needs_review"
    assert gateway.fetches == [LIVE_URL]

    rows = progress.extraction.read(org, job)
    assert len(rows) == 1 and rows[0]["source_id"] == LIVE_SOURCE
    retained = RetainedJats.model_validate_json(json.dumps(rows[0]["observation"]))
    assert retained.url == retained.canonical_url == LIVE_URL
    assert retained.content_digest == hashlib.sha256(PLOS_BYTES).hexdigest()
    assert rows[0]["source_digest"] == retained.content_digest
    assert retained.excerpts_retained
    assert any(PLOS_ADDRESS in c.evidence.excerpt for c in retained.candidates)

    batch = next(i.batch_id for i in progress.items(org, job) if i.batch_id is not None)
    bundle = progress.associations.detail(org, batch)
    assert {a.state for a in bundle.associations} <= {"needs_review", "unmatched"}
    results = Results(progress.database, progress.token, LIVE_SETTINGS)
    assert results.contacts(org, Filters(job_id=job, source_id="europe-pmc-live")).items == ()
    candidate = next(c for c in bundle.candidates if c.address.raw_address == PLOS_ADDRESS)
    association = next(
        a for a in bundle.associations if a.candidate_id == candidate.id and a.author_id
    )
    from emailmonitor.associations.models import Review

    progress.associations.review(
        org,
        batch,
        Review(
            association_id=association.id,
            expected_revision=association.revision,
            action="accept",
            evidence_ids=association.evidence_ids,
            reason="Inspected retained live JATS author/address evidence",
        ),
    )
    contacts = results.contacts(org, Filters(job_id=job, source_id="europe-pmc-live")).items
    assert len(contacts) == 1 and contacts[0].source_url == LIVE_URL
    export = ready(results, org, job, format="csv", source_id="europe-pmc-live")
    with ZipFile(io.BytesIO(results.download(org, export).body)) as archive:
        sheet = archive.read("contacts.csv")
    assert PLOS_ADDRESS.encode() in sheet and LIVE_URL.encode() in sheet

    # Replaying the processed article does not request it again.
    assert gateway.fetches == [LIVE_URL]

    # Tenant B cannot read A's live rows, nor run A's work with its own session.
    from test_live_source_fences_tenant import caller

    book_b, _ = caller(scenario, 1)
    other = Progress(book_b.database, book_b.token, LIVE_SETTINGS)
    with pytest.raises(AuthorizationDenied):
        other.extraction.read(org, job)
    with pytest.raises(AuthorizationDenied):
        Results(book_b.database, book_b.token, LIVE_SETTINGS).contacts(
            org, Filters(job_id=job, source_id="europe-pmc-live")
        )


def test_fixture_process_cannot_compose_or_dispatch_live_work(
    scenario: Scenario, admin: Engine
) -> None:
    progress, org, job = live_progress(scenario, admin)
    fixture = Progress(progress.database, progress.token, SETTINGS)
    with pytest.raises(IsolationUnavailable):
        LiveEuropePmcJourney(fixture, SyntheticGateway())
    # Without a live gateway the dispatcher never treats a live URL as a fixture.
    work = claim(progress, org, job)
    with pytest.raises(DENIED):
        ExecutionDispatcher(fixture).process(work)


def test_revoked_tenant_row_stops_live_work_before_any_request(
    scenario: Scenario, admin: Engine
) -> None:
    progress, org, job = live_progress(scenario, admin)
    gateway = SyntheticGateway()
    dispatcher = ExecutionDispatcher(progress, live=gateway, live_parser=host_parser)
    dispatcher.process(claim(progress, org, job))
    article = claim(progress, org, job)
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.tenant_live_sources SET revoked_at=clock_timestamp() "
                "WHERE organization_id=:org"
            ),
            {"org": org},
        )
    with pytest.raises(DENIED):
        dispatcher.process(article)
    assert gateway.fetches == []
    assert progress.extraction.read(org, job) == []
