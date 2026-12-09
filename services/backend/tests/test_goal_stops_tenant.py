"""Goal-driven jobs (WP-3.1): a target contact count and a time budget stop the job in SQL."""

from uuid import UUID, uuid4

import pytest
from emailmonitor.discovery.service import Discovery
from emailmonitor.jobs.ledger import Ledger
from emailmonitor.jobs.models import JobRequest
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.progress.service import Progress
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from test_admission_tenant import rows, run_until_terminal, tenant_b, try_claim
from test_job_contracts import request_body
from test_progress_tenant import planned
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario


def goal_job(progress: Progress, org: UUID, **goal: int) -> UUID:
    request = request_body()
    request["input"] = {
        "type": "keyword",
        "source_id": "synthetic-publisher",
        "original_query": "Myocardial Infarction",
    }
    request["options"] = {
        "max_articles": 500,
        "max_search_pages": 2,
        "author_target": "both",
        **goal,
    }
    job = Ledger(progress.database, progress.token, progress.settings).create(
        org, JobRequest.model_validate(request), str(uuid4())
    )
    Discovery(progress.database, progress.token, progress.settings).plan(org, job, 1)
    return job


def reasons(progress: Progress, org: UUID, job: UUID) -> dict[str, str]:
    return {item.id.hex: item.reason for item in progress.items(org, job)}


def test_goal_options_are_bounded_and_optional() -> None:
    body = request_body()
    assert (
        "target_contacts"
        not in JobRequest.model_validate(body).model_dump(exclude_none=True)["options"]
    )
    for bad in (
        {"target_contacts": 0},
        {"target_contacts": 10001},
        {"time_budget_minutes": 0},
        {"time_budget_minutes": 1441},
        {"target_contacts": None},
        {"target_contacts": "5"},
    ):
        broken = request_body()
        broken["options"] = {**broken["options"], **bad}  # type: ignore[dict-item]
        with pytest.raises(ValidationError):
            JobRequest.model_validate(broken)


def test_target_reached_stops_the_job_and_tenant_b_is_untouched(scenario: Scenario) -> None:
    progress, _ = planned(scenario)
    org = scenario.organizations[0]
    unlimited = goal_job(progress, org)
    progress.start(org, unlimited, progress.snapshot(org, unlimited).revision)
    run_until_terminal(progress, org, unlimited)
    reference = progress.snapshot(org, unlimited)
    found = reference.accepted_associations + reference.review_needed_associations
    assert found >= 2, "the synthetic keyword fixture must give more than one contact"

    job = goal_job(progress, org, target_contacts=1)
    progress.start(org, job, progress.snapshot(org, job).revision)
    b_progress, b_job = tenant_b(scenario)
    run_until_terminal(progress, org, job)
    state = progress.snapshot(org, job)
    assert state.discovery_stop_reason == "target_reached"
    assert state.state == "completed_partial"
    assert 1 <= state.accepted_associations + state.review_needed_associations < found
    assert "target_reached" in reasons(progress, org, job).values()
    # The stop is final: a reconcile or a stale delivery adds nothing.
    before = state.model_dump()
    progress.reconcile(org, job)
    assert progress.snapshot(org, job).model_dump() == before
    # Tenant B's job is untouched and its rows are not visible to tenant A.
    assert b_progress.snapshot(scenario.organizations[1], b_job).discovery_stop_reason != (
        "target_reached"
    )
    assert all(row["job_id"] != b_job for row in progress.pending(org))
    view = progress.goal(org, job)
    assert (view.stop_reason, view.target_contacts, view.eta_seconds) == ("target_reached", 1, None)
    assert view.contacts_found >= 1 and view.articles_examined >= 1
    assert view.elapsed_seconds is not None and view.yield_percent is not None
    unlimited_view = progress.goal(org, unlimited)
    assert unlimited_view.target_contacts is None and unlimited_view.stop_reason is None
    assert unlimited_view.contacts_found == found
    with pytest.raises(AuthorizationDenied):
        b_progress.goal(org, job)


def test_time_budget_reached_stops_the_job(scenario: Scenario) -> None:
    progress, _ = planned(scenario)
    org = scenario.organizations[0]
    job = goal_job(progress, org, time_budget_minutes=1)
    progress.start(org, job, progress.snapshot(org, job).revision)
    discovery = try_claim(progress, org, job, rows(progress, org, job)[0])
    assert discovery is not None
    progress.process_fixture(discovery)
    # Move the job's start back two minutes, as an administrator could only in a test.
    admin = create_engine(scenario.admin_url)
    with admin.begin() as c:
        c.execute(
            text("""UPDATE emailmonitor.execution_runs
SET created_at=created_at-interval '2 minutes' WHERE organization_id=:org AND job_id=:job"""),
            {"org": org, "job": job},
        )
    admin.dispose()
    assert try_claim(progress, org, job, rows(progress, org, job)[0]) is None
    run_until_terminal(progress, org, job)
    state = progress.snapshot(org, job)
    assert state.discovery_stop_reason == "time_budget_reached"
    assert state.accepted_associations + state.review_needed_associations == 0
    assert set(reasons(progress, org, job).values()) >= {"time_budget_reached"}
    view = progress.goal(org, job)
    assert view.stop_reason == "time_budget_reached" and view.time_budget_minutes == 1
    assert view.elapsed_seconds is not None and view.elapsed_seconds >= 120
