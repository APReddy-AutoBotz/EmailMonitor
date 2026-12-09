"""Saved searches (WP-3.2, NR-F11; migration 0038) against PostgreSQL with two tenants."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

import pytest
from api_client import APIClient
from emailmonitor.api import create_app
from emailmonitor.jobs.models import JobRequest
from emailmonitor.jobs.saved_searches import next_run, repeat_request
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from test_durable_jobs import SETTINGS
from test_html_extraction_tenant import approved
from test_job_contracts import request_body
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def _client(s: Scenario) -> APIClient:
    return APIClient(
        create_app(SETTINGS.model_copy(update={"identity_stub": True}), s.foundation),
        base_url=ORIGIN,
    )


def _path(organization: UUID, suffix: str = "") -> str:
    return f"/api/v1/organizations/{organization}/saved-searches{suffix}"


def _search() -> dict[str, object]:
    body = request_body()
    body["input"] = {
        "type": "keyword",
        "source_id": "synthetic-publisher",
        "original_query": "Myocardial Infarction",
    }
    body["options"] = {"max_articles": 50, "max_search_pages": 2, "author_target": "both"}
    return body


def test_repeat_asks_only_for_articles_since_the_previous_run() -> None:
    base = JobRequest.model_validate(_search())
    assert repeat_request(base.model_dump(mode="json", exclude_none=True), None) == base
    since = datetime(2026, 12, 9, 23, 30, tzinfo=UTC)
    repeated = repeat_request(base.model_dump(mode="json", exclude_none=True), since)
    assert repeated.filters.publication_from == date(2026, 12, 9)
    assert repeated.filters.publication_date_type == "published"
    # A live Europe PMC repeat plans a search limited to that first-publication window.
    from emailmonitor.discovery.planning import plan_input

    live = _search()
    live["input"] = {"type": "keyword", "source_id": "europe-pmc-live", "original_query": "asthma"}
    plan = plan_input(repeat_request(live, since))
    assert plan.reason == "live_europe_pmc" and plan.start_url is not None
    assert "FIRST_PDATE%3A%5B2026-12-09+TO+2100-12-31%5D" in plan.start_url
    later = _search()
    later["filters"] = {"publication_from": "2027-01-01"}
    kept = repeat_request(later, since)
    assert kept.filters.publication_from == date(2027, 1, 1)
    ended = _search()
    ended["filters"] = {"publication_from": "2020-01-01", "publication_to": "2021-01-01"}
    with pytest.raises(HTTPException):
        repeat_request(ended, since)
    assert next_run("none", since) is None
    assert next_run("weekly", since) == datetime(2026, 12, 16, 23, 30, tzinfo=UTC)


def test_saved_search_save_run_schedule_and_archive_per_tenant(scenario: Scenario) -> None:
    approved(scenario)
    a, b = scenario.organizations
    with _client(scenario) as operator, _client(scenario) as viewer, _client(scenario) as owner_b:
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        vw = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(viewer, "viewer")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        body = {"name": " Cardiology weekly ", "request": _search(), "schedule": "weekly"}

        created = operator.post(_path(a), json=body, headers=op)
        assert created.status_code == 201, created.text
        row = created.json()
        assert (row["name"], row["schedule"], row["row_version"]) == (
            "Cardiology weekly",
            "weekly",
            1,
        )
        assert row["next_run_at"] is not None and row["last_job_id"] is None
        assert operator.post(_path(a), json=body, headers=op).status_code == 409
        link = {
            **body,
            "name": "Link",
            "request": {
                **_search(),
                "input": {
                    "type": "url",
                    "url": "https://synthetic.publisher.example/article-a.html",
                },
            },
        }
        assert operator.post(_path(a), json=link, headers=op).status_code == 422
        assert viewer.post(_path(a), json={**body, "name": "Viewer"}, headers=vw).status_code == 404
        assert [item["id"] for item in viewer.get(_path(a)).json()] == [row["id"]]

        # Tenant B sees nothing and cannot run, reschedule or archive A's search.
        assert owner_b.get(_path(a)).status_code == 404
        assert owner_b.get(_path(b)).json() == []
        for suffix, payload in (
            ("/run", None),
            ("/schedule", {"schedule": "none", "expected_revision": 1}),
            ("/archive", {"expected_revision": 1}),
        ):
            hidden = owner_b.post(_path(b, f"/{row['id']}{suffix}"), json=payload, headers=ob)
            assert hidden.status_code == 404

        first = operator.post(_path(a, f"/{row['id']}/run"), headers=op)
        assert first.status_code == 201, first.text
        assert first.json()["since"] is None
        job = first.json()["job_id"]
        assert operator.get(f"/api/v1/organizations/{a}/jobs/{job}").status_code == 200
        after = operator.get(_path(a)).json()[0]
        assert after["last_job_id"] == job and after["row_version"] == 2

        second = operator.post(_path(a, f"/{row['id']}/run"), headers=op)
        assert second.status_code == 201 and second.json()["job_id"] != job
        assert second.json()["since"] == after["last_run_at"][:10]

        stale = operator.post(
            _path(a, f"/{row['id']}/schedule"),
            json={"schedule": "daily", "expected_revision": 1},
            headers=op,
        )
        assert stale.status_code == 409
        daily = operator.post(
            _path(a, f"/{row['id']}/schedule"),
            json={"schedule": "none", "expected_revision": 3},
            headers=op,
        )
        assert daily.status_code == 200 and daily.json()["next_run_at"] is None
        archived = operator.post(
            _path(a, f"/{row['id']}/archive"), json={"expected_revision": 4}, headers=op
        )
        assert archived.status_code == 200 and archived.json()["state"] == "archived"
        assert operator.get(_path(a)).json() == []
        assert operator.post(_path(a, f"/{row['id']}/run"), headers=op).status_code == 409

    # Without a tenant session, row-level security hides the row from the runtime role.
    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_runtime"))
        changed = c.execute(
            text("UPDATE emailmonitor.saved_searches SET name='x' WHERE id=:id"),
            {"id": row["id"]},
        )
        assert changed.rowcount == 0
    with engine.begin() as c:
        assert (
            c.execute(
                text("SELECT name FROM emailmonitor.saved_searches WHERE id=:id"), {"id": row["id"]}
            ).scalar_one()
            == "Cardiology weekly"
        )
    engine.dispose()
