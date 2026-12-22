"""Document 113: searches started in the app read articles from the PMC Cloud Service.

Synthetic gateways only, against disposable PostgreSQL with two tenants (migration 0066):

* the bucket is used only when the tenant's own approved policy names its host and the
  worker is set up for it; otherwise articles still come from Europe PMC
* the record, evidence and export name the bucket address the text was read from
* tenant A's approval admits nothing for tenant B
* the monthly article limit is 50,000
"""

from __future__ import annotations

import hashlib
import io
import json
from uuid import UUID
from zipfile import ZipFile

import pytest
from emailmonitor.administration.models import Entitlements
from emailmonitor.associations.models import Review
from emailmonitor.discovery.service import Discovery
from emailmonitor.extraction.jats_retained import RetainedJats
from emailmonitor.fetching.europepmc import EuropePmcRequest
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.progress.execution import ExecutionDispatcher
from emailmonitor.progress.service import Progress
from emailmonitor.results.models import Filters
from emailmonitor.results.service import Results
from emailmonitor.sources.pmc_cloud import PmcCloudRequest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_live_durable_execution_tenant import (
    LIVE_URL,
    PLOS_ADDRESS,
    PLOS_BYTES,
    Response,
    SyntheticGateway,
)
from test_live_durable_planning import LIVE_SETTINGS, live_job
from test_live_source_fences_tenant import (
    FULL_TEXT,
    LIVE,
    admitted,
    caller,
    document,
    enable,
    live_policy,
    propose,
    set_state,
)
from test_live_source_fences_tenant import admin as admin
from test_oa_persistence_tenant import host_parser
from test_progress_tenant import claim
from test_results_tenant import ready
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

BUCKET = "pmc-oa-opendata.s3.amazonaws.com"
CLOUD_URL = f"https://{BUCKET}/PMC10293847.1/PMC10293847.1.xml"
BOTH = ["www.ebi.ac.uk", BUCKET]


class Cloud:
    def __init__(self) -> None:
        self.fetches: list[str] = []

    def fetch(self, request: EuropePmcRequest) -> Response:
        assert isinstance(request, PmcCloudRequest)
        self.fetches.append(request.url)
        return Response(PLOS_BYTES)


def approve(admin: Engine, s: Scenario, tenant: int, hosts: list[str]) -> None:
    org, actor = s.organizations[tenant], s.identities["owner" if tenant == 0 else "owner_b"]
    policy = live_policy(
        allowed_hosts=hosts,
        allowed_operations=[
            "search",
            "fetch_xml",
            "extract_contacts",
            "retain_excerpt",
            "export_contacts",
        ],
        retention={"raw_hours": 0, "excerpt_days": 30, "contact_days": 90},
    )
    set_state(admin, org, actor, propose(admin, org, actor, LIVE, policy), "approved")
    enable(admin, org)


def started(admin: Engine, s: Scenario, hosts: list[str]) -> tuple[Progress, UUID, UUID]:
    approve(admin, s, 0, hosts)
    org = s.organizations[0]
    book, job = live_job(s)
    Discovery(book.database, book.token, LIVE_SETTINGS).plan(org, job, 1)
    progress = Progress(book.database, book.token, LIVE_SETTINGS)
    progress.start(org, job, progress.snapshot(org, job).revision)
    return progress, org, job


# ------------------------------------------------------------------ admission


def test_bucket_urls_need_a_policy_that_names_the_bucket(scenario: Scenario, admin: Engine) -> None:
    a, b = scenario.organizations[:2]
    approve(admin, scenario, 0, BOTH)
    approve(admin, scenario, 1, ["www.ebi.ac.uk"])
    assert admitted(scenario, a, CLOUD_URL) and admitted(scenario, a, FULL_TEXT)
    # Tenant B approved Europe PMC only: nothing new, and nothing old is lost.
    assert not admitted(scenario, b, CLOUD_URL) and admitted(scenario, b, FULL_TEXT)
    # Tenant B cannot ask about tenant A.
    assert not admitted(scenario, a, CLOUD_URL, as_tenant=1)
    assert document(scenario, b, CLOUD_URL) is None
    found = document(scenario, a, CLOUD_URL)
    assert isinstance(found, dict)
    assert found["provider"] == "pmc-cloud" and found["pmcid"] == "PMC10293847"
    assert found["canonical_url"] == CLOUD_URL


@pytest.mark.parametrize(
    "url",
    [
        CLOUD_URL.replace("PMC10293847.1.xml", "PMC5550001.1.xml"),
        CLOUD_URL.replace(".1/", ".2/").replace(".1.xml", ".2.xml"),
        CLOUD_URL.replace(".xml", ".pdf"),
        CLOUD_URL.replace("https", "http"),
        CLOUD_URL + "?list-type=2",
        f"https://{BUCKET}/?list-type=2",
        CLOUD_URL.replace(BUCKET, BUCKET + ".attacker.example"),
        CLOUD_URL.replace(BUCKET, "other-bucket.s3.amazonaws.com"),
    ],
)
def test_no_other_bucket_url_is_admitted(scenario: Scenario, admin: Engine, url: str) -> None:
    approve(admin, scenario, 0, BOTH)
    assert not admitted(scenario, scenario.organizations[0], url)
    assert document(scenario, scenario.organizations[0], url) is None


@pytest.mark.parametrize("hosts", [[BUCKET], [BUCKET, "www.ebi.ac.uk"], [*BOTH, "example.org"]])
def test_policy_hosts_are_one_of_two_exact_lists(
    scenario: Scenario, admin: Engine, hosts: list[str]
) -> None:
    org, owner = scenario.organizations[0], scenario.identities["owner"]
    with pytest.raises(DBAPIError, match="PLATFORM_POLICY_CEILING"):
        propose(admin, org, owner, LIVE, live_policy(allowed_hosts=hosts))


# ------------------------------------------------------------------ jobs


def test_job_reads_reviews_and_exports_from_the_bucket(scenario: Scenario, admin: Engine) -> None:
    progress, org, job = started(admin, scenario, BOTH)
    search, cloud = SyntheticGateway(), Cloud()
    dispatcher = ExecutionDispatcher(progress, live=search, live_parser=host_parser, cloud=cloud)
    dispatcher.process(claim(progress, org, job))
    article = claim(progress, org, job)
    assert (article.kind, article.url) == ("article", CLOUD_URL)
    assert dispatcher.process(article) == "needs_review"
    assert cloud.fetches == [CLOUD_URL] and search.fetches == [] and len(search.searches) == 1

    row = progress.extraction.read(org, job)[0]
    retained = RetainedJats.model_validate_json(json.dumps(row["observation"]))
    assert retained.url == retained.canonical_url == CLOUD_URL
    assert retained.full_text_provider == "pmc-cloud"
    assert retained.content_digest == hashlib.sha256(PLOS_BYTES).hexdigest()

    batch = next(i.batch_id for i in progress.items(org, job) if i.batch_id is not None)
    bundle = progress.associations.detail(org, batch)
    candidate = next(c for c in bundle.candidates if c.address.raw_address == PLOS_ADDRESS)
    found = next(a for a in bundle.associations if a.candidate_id == candidate.id and a.author_id)
    results = Results(progress.database, progress.token, LIVE_SETTINGS)
    # Still a person's decision: nothing is a contact before it is accepted.
    assert results.contacts(org, Filters(job_id=job, source_id=LIVE)).items == ()
    progress.associations.review(
        org,
        batch,
        Review(
            association_id=found.id,
            expected_revision=found.revision,
            action="accept",
            evidence_ids=found.evidence_ids,
            reason="Inspected retained JATS author/address evidence",
        ),
    )
    page = results.contacts(org, Filters(job_id=job, source_id=LIVE))
    assert len(page.items) == 1
    assert page.items[0].source_url == CLOUD_URL
    export = ready(results, org, job, format="csv", source_id=LIVE)
    with ZipFile(io.BytesIO(results.download(org, export).body)) as archive:
        sheet = archive.read("contacts.csv")
    assert PLOS_ADDRESS.encode() in sheet and CLOUD_URL.encode() in sheet

    # Tenant B sees none of it.
    book_b, _ = caller(scenario, 1)
    other = Results(book_b.database, book_b.token, LIVE_SETTINGS)
    with pytest.raises(AuthorizationDenied):
        other.contacts(org, Filters(job_id=job, source_id=LIVE))


@pytest.mark.parametrize(("hosts", "ready_worker"), [(["www.ebi.ac.uk"], True), (BOTH, False)])
def test_without_both_approvals_articles_still_come_from_europe_pmc(
    scenario: Scenario, admin: Engine, hosts: list[str], ready_worker: bool
) -> None:
    progress, org, job = started(admin, scenario, hosts)
    search, cloud = SyntheticGateway(), Cloud()
    dispatcher = ExecutionDispatcher(
        progress, live=search, live_parser=host_parser, cloud=cloud if ready_worker else None
    )
    dispatcher.process(claim(progress, org, job))
    article = claim(progress, org, job)
    assert article.url == LIVE_URL
    dispatcher.process(article)
    assert search.fetches == [LIVE_URL] and cloud.fetches == []


def test_worker_without_the_service_refuses_work_planned_for_it(
    scenario: Scenario, admin: Engine
) -> None:
    progress, org, job = started(admin, scenario, BOTH)
    search = SyntheticGateway()
    ExecutionDispatcher(progress, live=search, live_parser=host_parser, cloud=Cloud()).process(
        claim(progress, org, job)
    )
    article = claim(progress, org, job)
    with pytest.raises(FetchDenied, match="pmc_cloud_not_configured"):
        ExecutionDispatcher(progress, live=search, live_parser=host_parser).process(article)
    assert search.fetches == []


# ------------------------------------------------------------------ monthly limit


def test_monthly_limit_is_50000_in_the_database_and_the_model(admin: Engine) -> None:
    assert Entitlements().monthly_resolution_units == 50_000
    with admin.begin() as c:
        # Installed services refuse to start when the readiness check names an older revision.
        assert c.execute(text("SELECT emailmonitor.service_schema_ready()")).scalar_one()
        default: dict[str, dict[str, int]] = c.execute(
            text("SELECT emailmonitor.administration_default()")
        ).scalar_one()
        assert default["entitlements"]["monthly_resolution_units"] == 50_000
        c.execute(
            text("SELECT emailmonitor.administration_validate(CAST(:v AS jsonb))"),
            {"v": json.dumps(default)},
        )
    default["entitlements"]["monthly_resolution_units"] = 50_001
    with pytest.raises(DBAPIError, match="ADMINISTRATION_CONFIG_INVALID"), admin.begin() as c:
        c.execute(
            text("SELECT emailmonitor.administration_validate(CAST(:v AS jsonb))"),
            {"v": json.dumps(default)},
        )
