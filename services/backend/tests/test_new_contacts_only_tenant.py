"""New contacts only (WP-3.2, NR-F10): a repeat export leaves out addresses already exported."""

from uuid import uuid4

from emailmonitor.progress.service import Progress
from emailmonitor.results.service import Results
from test_admission_tenant import new_job, run_until_terminal, tenant_b
from test_durable_jobs import SETTINGS
from test_progress_tenant import drain
from test_results_tenant import options, prepared, ready
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario


def test_repeat_export_has_only_new_addresses_per_tenant(scenario: Scenario) -> None:
    results, first_job = prepared(scenario)
    org = scenario.organizations[0]
    progress = Progress(results.database, results.token, SETTINGS)
    second_job = new_job(progress, org, "https://synthetic.publisher.example/article-a.html")
    progress.start(org, second_job, progress.snapshot(org, second_job).revision)
    drain(progress, org, second_job)
    # Tenant B processes the same synthetic articles before tenant A exports anything.
    b_progress, b_job = tenant_b(scenario)
    b_org = scenario.organizations[1]
    b_progress.start(b_org, b_job, b_progress.snapshot(b_org, b_job).revision)
    run_until_terminal(b_progress, b_org, b_job)

    everything = results.preview(org, options(second_job)).contacts
    assert everything >= 1
    assert results.preview(org, options(second_job, new_contacts_only=True)).contacts == everything

    exported = ready(results, org, first_job)
    assert results.state(org, exported).contacts >= 1
    # The second job found the same addresses: none are new any more.
    assert results.preview(org, options(second_job, new_contacts_only=True)).contacts == 0
    repeat = results.create(org, options(second_job, new_contacts_only=True), str(uuid4()))
    assert repeat.contacts == 0
    assert results.create(org, options(second_job), str(uuid4())).contacts == everything

    # Tenant A's exports never hide tenant B's contacts.
    b_results = Results(b_progress.database, b_progress.token, b_progress.settings)
    b_all = b_results.preview(b_org, options(b_job)).contacts
    assert b_all >= 1
    assert b_results.preview(b_org, options(b_job, new_contacts_only=True)).contacts == b_all

    # A revoked export does not count as delivered.
    for state in results.exports(org):
        if state.state not in {"revoked", "failed", "expired"}:
            results.revoke(org, state.id, state.revision)
    assert results.preview(org, options(second_job, new_contacts_only=True)).contacts == everything
