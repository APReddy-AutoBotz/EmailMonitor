"""Document 98 WP4: landing-page contacts reach review, results and the export.

Against disposable PostgreSQL with two tenants; replayed Crossref and publisher
replies, no network. The article is the synthetic JATS fixture PMC887766 (author
Claire Dubois, no address). Its landing page names "Dubois, Claire" with one
address and a second author not in the JATS with another. Checks:

* the page address of the JATS author is linked to that author for review (never
  auto-accepted); the other page address stays unmatched
* page evidence is kept with its excerpt and the landing-page locator prefix
* after a reviewer accepts, the contact names its evidence source and page URL in
  the results and in the CSV export; tenant B sees none of it
* an export with no landing-page contact keeps its exact earlier layout
"""

from __future__ import annotations

import io
from zipfile import ZipFile

import pytest
from emailmonitor.associations.mapping import PAGE_LOCATOR_PREFIX
from emailmonitor.associations.models import Review
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.results.models import Filters
from emailmonitor.results.service import Results
from sqlalchemy.engine import Engine
from test_landing_step import work as crossref_work
from test_live_durable_execution_tenant import live_progress
from test_live_durable_planning import LIVE_SETTINGS
from test_live_source_fences_tenant import admin as admin
from test_live_source_fences_tenant import caller
from test_page_record_tenant import approve_host
from test_page_worker_flow_tenant import PAGE_URL, Composition, run_article
from test_publisher_gateway import HOST, ROBOTS
from test_results_tenant import ready
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

DUBOIS = "claire.dubois@immuno.synthetic.example"
OTHER = "p.ward@immuno.synthetic.example"
PAGE = (
    b'<html><head><meta name="citation_title" content="Synthetic immunology article">'
    b'<meta name="citation_author" content="Dubois, Claire">'
    b'<meta name="citation_author_email" content="' + DUBOIS.encode() + b'">'
    b'<meta name="citation_author" content="Ward, Peter">'
    b'<meta name="citation_author_email" content="' + OTHER.encode() + b'">'
    b"</head><body></body></html>"
)


def test_page_contact_is_reviewed_and_exported_with_its_source(
    scenario: Scenario, admin: Engine
) -> None:
    progress, org, job = live_progress(scenario, admin)
    approve_host(scenario, org)
    composition = Composition(
        [(200, crossref_work(PAGE_URL), None)], [ROBOTS, (200, "text/html", PAGE, None)]
    )
    assert run_article(progress, org, job, composition) == "needs_review"
    assert composition.pages.urls == [f"https://{HOST}/robots.txt", PAGE_URL]

    batch = next(i.batch_id for i in progress.items(org, job) if i.batch_id is not None)
    bundle = progress.associations.detail(org, batch)
    by_address = {c.address.raw_address: c for c in bundle.candidates}
    assert set(by_address) == {DUBOIS, OTHER}
    page_evidence = [e for e in bundle.evidence if e.locator.startswith(PAGE_LOCATOR_PREFIX)]
    assert page_evidence and all(e.excerpt for e in page_evidence)
    dubois = next(a for a in bundle.associations if a.candidate_id == by_address[DUBOIS].id)
    other = next(a for a in bundle.associations if a.candidate_id == by_address[OTHER].id)
    author = next(a for a in bundle.authors if a.display_name == "Claire Dubois")
    assert (dubois.author_id, dubois.state) == (author.id, "needs_review")
    assert (other.author_id, other.state) == (None, "unmatched")

    results = Results(progress.database, progress.token, LIVE_SETTINGS)
    live = Filters(job_id=job, source_id="europe-pmc-live")
    assert results.contacts(org, live).items == ()  # nothing accepted yet
    progress.associations.review(
        org,
        batch,
        Review(
            association_id=dubois.id,
            expected_revision=dubois.revision,
            action="accept",
            evidence_ids=dubois.evidence_ids,
            reason="Inspected the landing-page author and address evidence",
        ),
    )
    (contact,) = results.contacts(org, live).items
    assert contact.raw_address == DUBOIS
    assert (contact.evidence_source, contact.evidence_url) == ("landing_page", PAGE_URL)

    export = ready(results, org, job, format="csv", source_id="europe-pmc-live")
    with ZipFile(io.BytesIO(results.download(org, export).body)) as archive:
        sheet = archive.read("contacts.csv").decode()
    header, row = sheet.splitlines()[:2]
    assert header.endswith('"Evidence source","Evidence URL"')
    assert row.endswith(f'"Landing page","{PAGE_URL}"') and DUBOIS in row

    # Tenant B reads none of A's contacts.
    book_b, _ = caller(scenario, 1)
    with pytest.raises(AuthorizationDenied):
        Results(book_b.database, book_b.token, LIVE_SETTINGS).contacts(org, live)


def test_export_without_page_contacts_keeps_its_layout(scenario: Scenario, admin: Engine) -> None:
    from test_live_durable_execution_tenant import PLOS_ADDRESS, SyntheticGateway

    progress, org, job = live_progress(scenario, admin)
    composition = Composition([], [])
    assert run_article(progress, org, job, composition, SyntheticGateway()) == "needs_review"
    batch = next(i.batch_id for i in progress.items(org, job) if i.batch_id is not None)
    bundle = progress.associations.detail(org, batch)
    assert not any(e.locator.startswith(PAGE_LOCATOR_PREFIX) for e in bundle.evidence)
    candidate = next(c for c in bundle.candidates if c.address.raw_address == PLOS_ADDRESS)
    association = next(
        a for a in bundle.associations if a.candidate_id == candidate.id and a.author_id
    )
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
    results = Results(progress.database, progress.token, LIVE_SETTINGS)
    (contact,) = results.contacts(org, Filters(job_id=job, source_id="europe-pmc-live")).items
    assert contact.evidence_source is None and contact.evidence_url is None
    assert "evidence_source" not in contact.model_dump()
    export = ready(results, org, job, format="csv", source_id="europe-pmc-live")
    with ZipFile(io.BytesIO(results.download(org, export).body)) as archive:
        header = archive.read("contacts.csv").decode().splitlines()[0]
    assert "Evidence source" not in header and header.endswith('"Article licence"')
