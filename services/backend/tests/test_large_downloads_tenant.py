"""Downloads of thousands of contacts (document 111): complete, dated and per tenant."""

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from bulk_contacts import add_contacts
from emailmonitor.identity.foundation import COOKIE
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.organizations.roles import Capability
from emailmonitor.results.models import ExportInput, Filters
from emailmonitor.results.service import ExportTooLarge, Results
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_admission_tenant import run_until_terminal, tenant_b
from test_results_tenant import lease, prepared
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario


def request(**changes: object) -> ExportInput:
    return ExportInput.model_validate(
        {
            "format": "csv",
            "purpose": "academic_contact_research",
            "include_article_outcomes": False,
            "layout": "research",
            **changes,
        }
    )


def addresses(results: Results, org: UUID, **changes: object) -> tuple[list[str], bool]:
    """Creates, renders and downloads one file; its addresses and whether more remain."""
    state = results.create(org, request(**changes), str(uuid4()))
    assert results.process(lease(results, org, state.id, 120))
    body = results.download(org, state.id).body.decode()
    rows = list(csv.DictReader(io.StringIO(body)))
    assert len(rows) == state.contacts
    return [row["Email"] for row in rows], results.state(org, state.id).more_contacts


def bulk(found: list[str]) -> set[str]:
    return {address for address in found if address.endswith("@bulk.example")}


def test_new_contacts_after_the_first_two_thousand_are_not_missed(scenario: Scenario) -> None:
    results, job = prepared(scenario)
    org = scenario.organizations[0]
    seed = results.contacts(org, Filters(job_id=job)).items[0]
    # 1,900 contacts are already in a file; 2,150 newer ones sort after them.
    add_contacts(org, seed.batch_id, seed.association_id, 1900)
    first, more = addresses(results, org)
    assert len(bulk(first)) == 1900 and not more
    add_contacts(org, seed.batch_id, seed.association_id, 2150, first=1900)

    # Without "new only" the request is refused, never cut short.
    with pytest.raises(ExportTooLarge):
        results.preview(org, request())
    with pytest.raises(ExportTooLarge):
        results.create(org, request(), str(uuid4()))

    preview = results.preview(org, request(new_contacts_only=True))
    assert preview.contacts == 2000 and preview.more_contacts
    second, more = addresses(results, org, new_contacts_only=True)
    assert len(second) == 2000 and more
    third, more = addresses(results, org, new_contacts_only=True)
    assert not more
    everyone = bulk(first) | bulk(second) | bulk(third)
    assert everyone == {f"author{n}@bulk.example" for n in range(1, 4051)}
    assert not set(first) & set(second) and not set(second) & set(third)
    assert results.preview(org, request(new_contacts_only=True)).contacts == 0


def test_found_range_is_half_open_and_per_tenant(scenario: Scenario) -> None:
    results, job = prepared(scenario)
    org, b_org = scenario.organizations
    b_progress, b_job = tenant_b(scenario)
    b_progress.start(b_org, b_job, b_progress.snapshot(b_org, b_job).revision)
    run_until_terminal(b_progress, b_org, b_job)
    b_results = Results(b_progress.database, b_progress.token, b_progress.settings)
    seed = results.contacts(org, Filters(job_id=job)).items[0]
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    add_contacts(org, seed.batch_id, seed.association_id, 3, found=yesterday)
    add_contacts(org, seed.batch_id, seed.association_id, 2, first=10, found=today)
    day = {"found_from": yesterday.isoformat(), "found_to": today.isoformat()}
    assert results.preview(org, request(**day)).contacts == 3
    found, _ = addresses(results, org, **day)
    assert bulk(found) == {f"author{n}@bulk.example" for n in (1, 2, 3)}
    # Dates and "new only" work together.
    assert results.preview(org, request(**day, new_contacts_only=True)).contacts == 0
    assert bulk(addresses(results, org, found_from=today.isoformat(), new_contacts_only=True)[0])
    # The other tenant sees none of these contacts and cannot ask for them.
    assert b_results.preview(b_org, request(**day)).contacts == 0
    with pytest.raises(AuthorizationDenied):
        b_results.preview(org, request(**day))


def test_only_export_roles_can_ask_which_contacts_are_new(scenario: Scenario) -> None:
    results, _ = prepared(scenario)
    org = scenario.organizations[0]
    call = "SELECT count(*) FROM emailmonitor.result_contacts(:org,CAST(:filters AS jsonb))"
    filters = {"job_id": None, "states": ["accepted"], "author_target": "all", "query": ""}

    def count(session: str, extra: dict[str, object]) -> int:
        with results.database.tenant(session, org, Capability.READ_ORGANIZATION) as (c, _):
            found: int = c.execute(
                text(call), {"org": org, "filters": json.dumps({**filters, **extra})}
            ).scalar_one()
            return found

    with scenario.client() as client:
        scenario.login(client, "owner")
        assert count(str(client.cookies[COOKIE]), {"new_only": True}) >= 1
    with scenario.client() as client:
        scenario.login(client, "viewer")
        viewer = str(client.cookies[COOKIE])
    assert count(viewer, {}) >= 1
    with pytest.raises(DBAPIError, match="RESULT_SCOPE_DENIED"):
        count(viewer, {"new_only": True})


@pytest.mark.parametrize(
    "bad",
    [
        {"found_from": "2026-12-22T00:00:00"},
        {"found_from": 1766361600},
        {"found_from": "2026-12-22T00:00:00Z", "found_to": "2026-12-22T00:00:00Z"},
        {"found_to": "1999-01-01T00:00:00Z"},
    ],
)
def test_found_range_needs_ordered_times_with_a_zone(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        request(**bad)


def test_requests_without_dates_keep_their_stored_form() -> None:
    assert not {"found_from", "found_to"} & set(request().model_dump(mode="json"))
    dated = request(found_from="2026-12-22T00:00:00+05:30").model_dump(mode="json")
    assert dated["found_from"] == "2026-12-21T18:30:00Z"
