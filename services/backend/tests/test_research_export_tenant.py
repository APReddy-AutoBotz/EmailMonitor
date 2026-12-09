"""Research layout (WP-3.2, NR-F12): the document 93 section 7 columns, per tenant."""

import csv
import io
from uuid import UUID

import pytest
from emailmonitor.results.render import RESEARCH_HEADER, split_name
from emailmonitor.results.service import Results
from test_admission_tenant import run_until_terminal, tenant_b
from test_results_tenant import prepared, ready
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario


def research_csv(results: Results, org: UUID, job: UUID) -> list[dict[str, str]]:
    export = ready(
        results, org, job, format="csv", include_article_outcomes=False, layout="research"
    )
    text = results.download(org, export).body.decode("utf-8")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == RESEARCH_HEADER
    return [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]


def test_split_name_uses_only_the_published_name() -> None:
    assert split_name("Ada  Lovelace") == ("Ada", "Lovelace")
    assert split_name("Lovelace, Ada") == ("Ada", "Lovelace")
    assert split_name("Madonna") == ("", "Madonna")
    assert split_name("Maria de la Cruz") == ("Maria de la", "Cruz")


def test_research_export_marks_repeats_per_tenant(scenario: Scenario) -> None:
    results, job = prepared(scenario)
    org, b_org = scenario.organizations
    first = research_csv(results, org, job)
    assert first and all(row["Status"] == "New" for row in first)
    for row in first:
        assert "@" in row["Email"] and row["Article URL"].startswith("https://")
        assert row["Email found at"] == row["Article URL"]
        assert row["Role"] in {"Corresponding author", "Other listed author"}
        assert row["Subject field"] == "" and row["Found at"]
        assert row["Year"] == "" or row["Year"].isdigit()
    # The same addresses again: already in an earlier export of this organization.
    second = research_csv(results, org, job)
    assert [r["Email"] for r in second] == [r["Email"] for r in first]
    assert all(row["Status"] == "Already exported" for row in second)
    # A standard export keeps its exact earlier layout.
    standard = ready(results, org, job, format="csv", include_article_outcomes=False)
    header = results.download(org, standard).body.decode("utf-8").splitlines()[0]
    assert header.startswith('"Association ID"')

    # Tenant A's exports never mark tenant B's contacts.
    b_progress, b_job = tenant_b(scenario)
    b_progress.start(b_org, b_job, b_progress.snapshot(b_org, b_job).revision)
    run_until_terminal(b_progress, b_org, b_job)
    b_results = Results(b_progress.database, b_progress.token, b_progress.settings)
    b_rows = research_csv(b_results, b_org, b_job)
    assert b_rows and all(row["Status"] == "New" for row in b_rows)


def test_unknown_layout_is_refused() -> None:
    from emailmonitor.results.models import ExportInput
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ExportInput.model_validate(
            {
                "job_id": None,
                "format": "csv",
                "purpose": "academic_contact_research",
                "layout": "everything",
            }
        )
