"""Searches, contacts and files per company journal (document 112), with two tenants."""

import csv
import io
from uuid import UUID, uuid4

import pytest
from api_client import APIClient
from bulk_contacts import add_contacts
from emailmonitor.api import create_app
from emailmonitor.discovery.service import Discovery
from emailmonitor.jobs.ledger import Ledger
from emailmonitor.jobs.models import JobRequest
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.organizations.roles import Capability
from emailmonitor.progress.service import Progress
from emailmonitor.results.models import ExportInput, Filters
from emailmonitor.results.service import Results
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_admission_tenant import tenant_b
from test_durable_jobs import SETTINGS
from test_html_extraction_tenant import approved
from test_job_contracts import request_body
from test_progress_tenant import claim, drain
from test_results_tenant import lease
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

ARTICLE = "https://synthetic.publisher.example/"


def journal(s: Scenario, org: UUID, user: str, name: str) -> str:
    app = create_app(SETTINGS.model_copy(update={"identity_stub": True}), s.foundation)
    with APIClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN, "X-CSRF-Token": s.login(client, user)}
        made = client.post(
            f"/api/v1/organizations/{org}/journals", json={"name": name}, headers=headers
        )
        assert made.status_code == 201, made.text
        return str(made.json()["id"])


def body(article: str, journal_id: str | None) -> JobRequest:
    document = request_body()
    document["input"] = {"type": "url", "url": ARTICLE + article}
    if journal_id is not None:
        document["journal_id"] = journal_id
    return JobRequest.model_validate(document)


def planned(ledger: Ledger, org: UUID, article: str, journal_id: str | None) -> UUID:
    job = ledger.create(org, body(article, journal_id), str(uuid4()))
    Discovery(ledger.database, ledger.token, SETTINGS).plan(org, job, 1)
    progress = Progress(ledger.database, ledger.token, SETTINGS)
    progress.start(org, job, progress.snapshot(org, job).revision)
    return job


def export(journal_id: str | None = None, **changes: object) -> ExportInput:
    document = {"format": "csv", "purpose": "academic_contact_research", **changes}
    document.setdefault("include_article_outcomes", False)
    if journal_id is not None:
        document["journal_id"] = journal_id
    return ExportInput.model_validate({"layout": "research", **document})


def emails(results: Results, org: UUID, request: ExportInput) -> set[str]:
    state = results.create(org, request, str(uuid4()))
    assert state.journal_id == request.journal_id
    assert results.process(lease(results, org, state.id, 120))
    rows = csv.DictReader(io.StringIO(results.download(org, state.id).body.decode()))
    return {row["Email"] for row in rows}


def test_each_journal_has_its_own_contacts_outcomes_and_file(scenario: Scenario) -> None:
    org, b_org = scenario.organizations
    first, second = (journal(scenario, org, "admin", name) for name in ("Heart", "Brain"))
    ledger = approved(scenario)
    progress = Progress(ledger.database, ledger.token, SETTINGS)
    results = Results(ledger.database, ledger.token, SETTINGS)
    jobs = [
        planned(ledger, org, "article-a.html", first),
        planned(ledger, org, "article-b.html", second),
        planned(ledger, org, "article-a.html", None),
    ]
    for job in jobs:
        drain(progress, org, job)

    def found(journal_id: str) -> tuple[set[UUID], set[UUID]]:
        contacts = results.contacts(org, Filters(journal_id=UUID(journal_id)), limit=200).items
        outcomes = results.outcomes(org, journal_id=UUID(journal_id), limit=200).items
        return {row.job_id for row in contacts}, {row.job_id for row in outcomes}

    assert found(first) == ({jobs[0]}, {jobs[0]})
    assert found(second)[1] == {jobs[1]}
    assert {row.job_id for row in results.contacts(org, Filters(), limit=200).items} >= {
        jobs[0],
        jobs[2],
    }
    # A cursor made for one journal is refused for another.
    page = results.contacts(org, Filters(), limit=1)
    with pytest.raises(ValueError):
        results.contacts(org, Filters(journal_id=UUID(first)), page.next_cursor)

    # Files: 300 more for the first journal, none of them in the second journal's file.
    seed = results.contacts(org, Filters(job_id=jobs[0])).items[0]
    add_contacts(org, seed.batch_id, seed.association_id, 300)
    bulk = {f"author{n}@bulk.example" for n in range(1, 301)}
    assert results.preview(org, export(first)).contacts == 300 + len(
        results.contacts(org, Filters(job_id=jobs[0]), limit=200).items
    )
    assert results.preview(org, export(first, include_article_outcomes=True)).article_outcomes == 1
    assert bulk <= emails(results, org, export(first))
    assert not bulk & emails(results, org, export(second, include_unresolved=True))
    # "New" stays company-wide: these were already in the first journal's file.
    assert results.preview(org, export(first, new_contacts_only=True)).contacts == 0

    # The other tenant: no access to this one, and nothing under this journal's id.
    b_progress, _ = tenant_b(scenario)
    b_results = Results(b_progress.database, b_progress.token, SETTINGS)
    assert b_results.contacts(b_org, Filters(journal_id=UUID(first))).items == ()
    assert b_results.preview(b_org, export(first)).contacts == 0
    with pytest.raises(AuthorizationDenied):
        b_results.contacts(org, Filters(journal_id=UUID(first)))


def test_a_search_cannot_name_another_tenants_journal(scenario: Scenario) -> None:
    org, b_org = scenario.organizations
    foreign = journal(scenario, b_org, "owner_b", "Theirs")
    ledger = approved(scenario)
    for unknown in (foreign, str(uuid4())):
        with pytest.raises(HTTPException) as refused:
            ledger.create(org, body("article-a.html", unknown), str(uuid4()))
        assert refused.value.status_code == 409
    # SQL refuses it too, without the application's check.
    with (
        pytest.raises(DBAPIError, match="REQUEST_JOURNAL_REQUIRED"),
        ledger.database.tenant(ledger.token, org, Capability.ACQUIRE_SOURCE) as (c, ctx),
    ):
        c.execute(
            text("""INSERT INTO emailmonitor.jobs(organization_id,id,created_by,kind,request,state)
VALUES(:org,:id,:actor,'extraction',CAST(:body AS jsonb),'draft')"""),
            {
                "org": org,
                "id": uuid4(),
                "actor": ctx.identity_id,
                "body": body("article-a.html", foreign).model_dump_json(exclude_none=True),
            },
        )


def test_a_retry_and_a_saved_search_keep_the_journal(scenario: Scenario) -> None:
    org, b_org = scenario.organizations
    own = journal(scenario, org, "admin", "Heart")
    foreign = journal(scenario, b_org, "owner_b", "Theirs")
    ledger = approved(scenario)
    progress = Progress(ledger.database, ledger.token, SETTINGS)
    job = planned(ledger, org, "article-a.html", own)
    for _ in range(3):
        progress.finish(claim(progress, org, job), failure="worker_failure")
    continuation = progress.retry(org, job, progress.snapshot(org, job).revision)
    drain(progress, org, continuation)
    results = Results(ledger.database, ledger.token, SETTINGS)
    kept = results.contacts(org, Filters(journal_id=UUID(own)), limit=200).items
    assert {row.job_id for row in kept} == {continuation}

    app = create_app(SETTINGS.model_copy(update={"identity_stub": True}), scenario.foundation)
    with APIClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(client, "operator")}
        base = f"/api/v1/organizations/{org}"
        saved = {"name": "Weekly", "request": {**request_body(), "journal_id": own}}
        made = client.post(base + "/saved-searches", json=saved, headers=headers)
        assert made.status_code == 201, made.text
        run = client.post(f"{base}/saved-searches/{made.json()['id']}/run", headers=headers)
        assert run.status_code == 201, run.text
        listed = {row["id"]: row["journal_id"] for row in client.get(base + "/jobs").json()}
        assert listed[run.json()["job_id"]] == own
        topics = {row["id"]: row["topic"] for row in client.get(base + "/jobs").json()}
        assert topics[run.json()["job_id"]] == "original"
        assert topics[str(job)] and topics[str(job)].endswith("/article-a.html")
        with APIClient(app, base_url=ORIGIN) as other:
            scenario.login(other, "owner_b")
            assert other.get(base + "/jobs").status_code == 404
            theirs = other.get(f"/api/v1/organizations/{b_org}/jobs")
            assert theirs.status_code == 200 and str(job) not in theirs.text
            assert "article-a.html" not in theirs.text
        saved = {"name": "Other", "request": {**request_body(), "journal_id": foreign}}
        refused = client.post(base + "/saved-searches", json=saved, headers=headers)
        assert refused.status_code == 409
        for path in ("contacts", "article-outcomes"):
            answer = client.get(f"{base}/{path}", params={"journal_id": own})
            assert answer.status_code == 200, answer.text
        assert client.get(f"{base}/contacts", params={"journal_id": "x"}).status_code == 422


def test_requests_without_a_journal_keep_their_stored_form() -> None:
    assert "journal_id" not in export().model_dump(mode="json")
    assert "journal_id" not in Filters().model_dump(mode="json")
    assert "journal_id" not in body("article-a.html", None).model_dump(exclude_none=True)
    for bad in ("", "Heart", str(uuid4()).upper()):
        with pytest.raises(ValueError):
            body("article-a.html", bad)
