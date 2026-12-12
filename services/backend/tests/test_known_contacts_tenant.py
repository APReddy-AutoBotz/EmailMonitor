"""Known contacts (WP-3.2 part 4, migration 0054), two tenants.

An address a campaign already sent to is "Already contacted" in the research export,
and a goal job with ``count_new_contacts_only`` does not count addresses that were
exported or sent to before it was created.
"""

from __future__ import annotations

import os
from email.message import EmailMessage
from uuid import UUID

import pytest
from emailmonitor.jobs.models import JobRequest
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.reach.checks import LoginTarget
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from emailmonitor.results.service import Results
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_admission_tenant import run_until_terminal, tenant_b
from test_campaigns_tenant import Clock, _client, _p, _second_job, sender_details
from test_goal_stops_tenant import goal_job, reasons
from test_job_contracts import request_body
from test_progress_tenant import planned
from test_research_export_tenant import research_csv
from test_results_tenant import prepared, ready
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def _send_one(scenario: Scenario, org: UUID, batch: UUID, association: UUID, address: str) -> None:
    """Send one approved campaign message to a seed address through the API."""
    sent: list[EmailMessage] = []
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok" if isinstance(target, LoginTarget) else "x",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": Clock(),
    }
    with _client(scenario, **parts) as owner:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        journal = owner.post(_p(org, "/journals"), json={"name": "J"}, headers=ow).json()
        mailbox = owner.post(
            _p(org, "/mailboxes"),
            json={
                "journal_id": journal["id"],
                "address": "office@journal.example",
                "connector": "imap_smtp",
                "imap_host": "imap.journal.example",
                "imap_port": 993,
                "smtp_host": "smtp.journal.example",
                "smtp_port": 465,
                "username": "office",
            },
            headers=ow,
        ).json()
        owner.post(
            _p(org, f"/mailboxes/{mailbox['id']}/secret"),
            json={"secret": "synthetic", "expected_revision": 1},
            headers=ow,
        )
        owner.post(
            _p(org, f"/mailboxes/{mailbox['id']}/check"), json={"expected_revision": 2}, headers=ow
        )
        template = owner.post(
            _p(org, "/templates"),
            json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
            headers=ow,
        ).json()
        campaign = owner.post(
            _p(org, "/campaigns"),
            json={
                "name": "Known",
                "template_id": template["id"],
                "mailbox_id": mailbox["id"],
                "recipients": [{"batch_id": str(batch), "association_id": str(association)}],
                "window_start": 9,
                "window_end": 17,
            },
            headers=ow,
        ).json()
        path = _p(org, f"/campaigns/{campaign['id']}")
        sender_details(owner, org, ow)
        assert (
            owner.post(path + "/approve", json={"expected_revision": 1}, headers=ow).status_code
            == 200
        )
        assert (
            owner.post(
                _p(org, "/seed-addresses"), json={"address": address}, headers=ow
            ).status_code
            == 201
        )
        assert owner.post(path + "/send-next", headers=ow).json()["outcome"] == "sent"
    assert len(sent) == 1


def test_new_only_needs_a_target() -> None:
    body = request_body()
    body["options"] = {**body["options"], "count_new_contacts_only": True}  # type: ignore[dict-item]
    with pytest.raises(ValidationError):
        JobRequest.model_validate(body)
    for bad in (False, "true", 1):
        broken = request_body()
        broken["options"] = {
            **broken["options"],  # type: ignore[dict-item]
            "target_contacts": 5,
            "count_new_contacts_only": bad,
        }
        with pytest.raises(ValidationError):
            JobRequest.model_validate(broken)
    body["options"]["target_contacts"] = 5  # type: ignore[index]
    stored = JobRequest.model_validate(body).model_dump(mode="json", exclude_none=True)
    assert stored["options"]["count_new_contacts_only"] is True


def test_research_export_marks_already_contacted(scenario: Scenario) -> None:
    results, job = prepared(scenario)
    org, b_org = scenario.organizations
    other = _second_job(results, org)
    target = results.contacts(org, Filters(job_id=job), limit=50).items[0]
    address = (target.normalized_address or target.raw_address).lower()
    _send_one(scenario, org, target.batch_id, target.association_id, address)

    contacted = research_csv(results, org, job)
    assert {row["Email"].lower(): row["Status"] for row in contacted}[address] == (
        "Already contacted"
    )
    fresh = research_csv(results, org, other)
    assert fresh and {row["Status"] for row in fresh if row["Email"].lower() != address} == {"New"}
    # A second export: the other job's contacts are now exported; the contacted address
    # stays contacted (contacted wins over exported).
    again = research_csv(results, org, other)
    assert {row["Status"] for row in again if row["Email"].lower() != address} == {
        "Already exported"
    }
    assert {row["Status"] for row in research_csv(results, org, job)} == {"Already contacted"}

    # Tenant A's send never marks tenant B's contacts.
    b_progress, b_job = tenant_b(scenario)
    b_progress.start(b_org, b_job, b_progress.snapshot(b_org, b_job).revision)
    run_until_terminal(b_progress, b_org, b_job)
    b_results = Results(b_progress.database, b_progress.token, b_progress.settings)
    assert {row["Status"] for row in research_csv(b_results, b_org, b_job)} == {"New"}


def test_goal_counts_only_new_contacts(scenario: Scenario) -> None:
    progress, _ = planned(scenario)
    org, b_org = scenario.organizations
    first = goal_job(progress, org, target_contacts=10000)
    progress.start(org, first, progress.snapshot(org, first).revision)
    run_until_terminal(progress, org, first)
    found = progress.goal(org, first).contacts_found
    assert found >= 2
    # Every address of the first job is exported before the next jobs are created.
    ready(Results(progress.database, progress.token, progress.settings), org, first)

    known = goal_job(progress, org, target_contacts=1, count_new_contacts_only=True)
    progress.start(org, known, progress.snapshot(org, known).revision)
    run_until_terminal(progress, org, known)
    view = progress.goal(org, known)
    assert view.contacts_basis == "new_accepted_and_review_needed_associations"
    assert view.contacts_found == 0 and view.stop_reason is None
    assert "target_reached" not in reasons(progress, org, known).values()
    snapshot = progress.snapshot(org, known)
    assert snapshot.accepted_associations + snapshot.review_needed_associations == found

    # Without the option the same search stops at its target, as before.
    plain = goal_job(progress, org, target_contacts=1)
    progress.start(org, plain, progress.snapshot(org, plain).revision)
    run_until_terminal(progress, org, plain)
    assert progress.goal(org, plain).stop_reason == "target_reached"
    assert progress.goal(org, plain).contacts_basis == "accepted_and_review_needed_associations"

    # Tenant B: nothing of A's is known there, so its new-only goal is reached.
    b_progress, _ = tenant_b(scenario)
    b_job = goal_job(b_progress, b_org, target_contacts=1, count_new_contacts_only=True)
    b_progress.start(b_org, b_job, b_progress.snapshot(b_org, b_job).revision)
    run_until_terminal(b_progress, b_org, b_job)
    assert b_progress.goal(b_org, b_job).stop_reason == "target_reached"
    with pytest.raises(AuthorizationDenied):
        b_progress.goal(org, known)

    # The counting helpers answer only for the caller's own tenant, and the status
    # helper is not callable by the application role at all.
    engine = create_engine(os.environ["EM_TEST_DATABASE_URL"])
    with engine.connect() as c:
        with pytest.raises(DBAPIError):
            c.execute(
                text("SELECT emailmonitor.contact_key_status(:org,'x@example.org',NULL)"),
                {"org": org},
            )
        c.rollback()
    with engine.begin() as c:
        assert (
            c.execute(
                text("SELECT emailmonitor.job_contacts_found(:org,:job)"),
                {"org": org, "job": first},
            ).scalar_one()
            == 0
        )
    engine.dispose()
