"""WP-1.5a experiment: affiliation-text addresses (resultType=core) vs JATS contacts.

Synthetic data only; no network.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from emailmonitor.discovery.affiliation_experiment import (
    Baseline,
    BaselineContact,
    affiliation_addresses,
    batches,
    compare,
    core_request,
    execute,
    main,
    read_baseline,
    same_person,
)
from emailmonitor.fetching.egress import RequestTiming
from emailmonitor.fetching.safety import FetchDenied, SafeURL, classify_url
from emailmonitor.results.render import xlsx_bytes
from emailmonitor.sources.europepmc_core import CoreAuthor, CoreRecord, parse_core_records
from emailmonitor.sources.europepmc_live import SourceThrottle, TransportReply
from emailmonitor.sources.europepmc_search import EuropePmcSearchRequest
from emailmonitor.sources.policy import Operation
from test_europepmc_live import FakeClock

TENANT_A = UUID("00000000-0000-4000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-4000-8000-00000000000b")
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
ENV = {
    "EM_EGRESS_PROXY": "http://egress-proxy:3128",
    "EM_LIVE_EUROPE_PMC_TENANTS": str(TENANT_A),
    "EM_LIVE_EUROPE_PMC_APPROVAL": "owner-decision-2026-11-19",
}
HOSTS = frozenset({"www.ebi.ac.uk"})


def author(position: int, first: str, last: str, *affiliations: str) -> dict[str, object]:
    return {
        "fullName": f"{last} {first[:1]}",
        "firstName": first,
        "lastName": last,
        "authorAffiliationDetailsList": {
            "authorAffiliation": [{"affiliation": text} for text in affiliations]
        },
    }


CORE = {
    "hitCount": 2,
    "resultList": {
        "result": [
            {
                "pmcid": "PMC1000001",
                "authorList": {
                    "author": [
                        author(
                            1, "Ana", "Núñez", "Dept. A, Example University. ana.nunez@example.edu."
                        ),
                        author(2, "Bo", "Lee", "Dept. B, Example University"),
                    ]
                },
            },
            {
                "pmcid": "PMC1000002",
                "authorList": {
                    "author": [
                        author(1, "Cy", "Park", "Lab C. Correspondence: shared@example.org"),
                        author(2, "Di", "Ray", "Lab C. Correspondence: shared@example.org"),
                        author(3, "Ed", "Fox", "Lab D. ed.fox at example dot org"),
                    ]
                },
            },
        ]
    },
}

BASELINE = Baseline(
    pmcids=("PMC1000001", "PMC1000002", "PMC1000003"),
    contacts=(
        BaselineContact("PMC1000001", "ana.nunez@example.edu", "Ana", "Nunez"),
        BaselineContact("PMC1000002", "shared@example.org", "Cy", "Park"),
        BaselineContact("PMC1000003", "only.jats@example.net", "Gil", "Ott"),
    ),
    fetch_requests=3,
    fetch_seconds=30.0,
)


# ------------------------------------------------------------------- grammar


def test_core_search_url_passes_the_closed_grammar_with_a_small_page() -> None:
    url = core_request(["PMC1000001", "PMC1000002"]).plan_url()
    assert classify_url(url, HOSTS)
    params = parse_qs(urlsplit(url).query)
    assert params["resultType"] == ["core"] and params["pageSize"] == ["2"]
    assert params["query"] == ["(PMCID:PMC1000001 OR PMCID:PMC1000002)"]


def test_core_page_size_is_capped_at_25() -> None:
    with pytest.raises(ValueError, match="core_page_size_too_large"):
        EuropePmcSearchRequest(query="x", page_size=26, result_type="core")
    lite = EuropePmcSearchRequest(query="x", page_size=26).plan_url()
    assert classify_url(lite, HOSTS)
    with pytest.raises(FetchDenied):
        classify_url(lite.replace("resultType=lite", "resultType=core"), HOSTS)
    with pytest.raises(FetchDenied):
        classify_url(lite.replace("resultType=lite", "resultType=full"), HOSTS)


def test_batches_cover_every_article_once() -> None:
    ids = [f"PMC{1000000 + i}" for i in range(180)]
    groups = batches(ids)
    assert [len(g) for g in groups] == [25] * 7 + [5]
    assert [p for g in groups for p in g] == ids


# ------------------------------------------------------------ parse/extract


def test_core_records_keep_authors_and_affiliations() -> None:
    records = parse_core_records(json.dumps(CORE).encode())
    assert [r.pmcid for r in records] == ["PMC1000001", "PMC1000002"]
    assert records[0].authors[0].affiliations == (
        "Dept. A, Example University. ana.nunez@example.edu.",
    )
    with pytest.raises(FetchDenied):
        parse_core_records(b"{}")


def test_only_literal_valid_addresses_are_taken_from_affiliations() -> None:
    a = CoreAuthor(
        position=1,
        affiliations=(
            "Uni. Email: x.y@uni.edu. Also x.y@uni.edu",
            "z at uni dot edu; broken@; @nodomain; ok-2@sub.uni.org-",
        ),
    )
    assert affiliation_addresses(a) == {"x.y@uni.edu", "ok-2@sub.uni.org"}


def test_person_match_ignores_accents_and_needs_the_same_initial() -> None:
    a = CoreAuthor(position=1, first_name="Ana", last_name="Núñez")
    assert same_person(a, "ana", "Nunez")
    assert not same_person(a, "Bea", "Nunez")
    assert not same_person(a, "Ana", "Nunes")
    assert same_person(CoreAuthor(position=1, full_name="Nunez A"), "Ana", "Núñez")


def test_comparison_counts() -> None:
    records = {r.pmcid or "": r for r in parse_core_records(json.dumps(CORE).encode())}
    counts, rows = compare(BASELINE, records)
    assert counts == {
        "articles_requested": 3,
        "articles_returned_by_core": 2,
        "articles_with_any_affiliation_text": 2,
        "articles_with_jats_contact": 3,
        "articles_with_affiliation_address": 2,
        "articles_with_both": 2,
        "articles_jats_only": 1,
        "articles_affiliation_only": 0,
        "jats_contacts": 3,
        "affiliation_addresses": 2,
        "same_address_same_article": 2,
        "jats_contacts_not_in_affiliations": 1,
        "affiliation_addresses_not_in_jats": 0,
        "shared_address_person_agrees": 1,
        "shared_address_person_disagrees": 0,
        "shared_address_on_several_authors": 1,
    }
    assert rows[0][0] == "PMCID" and len(rows) == 4


# ------------------------------------------------------------------- execute


class CoreTransport:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        assert operation is Operation.SEARCH
        self.urls.append(url.normalized)
        return TransportReply(200, "application/json", json.dumps(CORE).encode(), 5, ttfb_ms=4)


class Factory:
    def __init__(self) -> None:
        self.transport = CoreTransport()
        self.calls = 0

    def __call__(
        self, proxy_url: str, on_timing: Callable[[RequestTiming], None], *, max_connections: int
    ) -> CoreTransport:
        self.calls += 1
        return self.transport


def test_flag_is_required_before_any_transport() -> None:
    factory = Factory()
    with pytest.raises(FetchDenied, match="live_source_not_enabled_for_tenant"):
        execute(tenant=TENANT_B, baseline=BASELINE, env=ENV, transport_factory=factory)
    assert factory.calls == 0


def test_execute_reports_counts_and_writes_detail_only_to_the_workbook() -> None:
    factory = Factory()
    clock = FakeClock()
    summary, data = execute(
        tenant=TENANT_A,
        baseline=BASELINE,
        env=ENV,
        transport_factory=factory,
        now=lambda: NOW,
        throttle=SourceThrottle(1.0, max_concurrent=3, clock=clock, sleep=clock.sleep),
        concurrency=3,
    )
    assert len(factory.transport.urls) == 1 and "resultType=core" in factory.transport.urls[0]
    comparison = summary["comparison"]
    assert isinstance(comparison, dict) and comparison["same_address_same_article"] == 2
    text = json.dumps(summary)
    assert "@" not in text and "Nunez" not in text  # counts only on stdout
    assert data[:2] == b"PK"


def test_baseline_is_read_from_a_live_run_workbook(tmp_path: Path) -> None:
    contacts = [
        ["Name", "First name", "Last name", "Email", "Article URL", "Email found at"],
        [
            "Ana Nunez",
            "Ana",
            "Nunez",
            "Ana.Nunez@Example.edu",
            "https://europepmc.org/article/PMC/PMC1000001",
            "",
        ],
    ]
    articles = [["PMCID", "DOI"], ["PMC1000001", ""], ["PMC1000002", ""], ["bogus", ""]]
    run_sheet = [["Field", "Value"]]
    timings = [["#", "Operation", "Total ms"], ["1", "search", "900"], ["2", "fetch_xml", "1500"]]
    path = tmp_path / "baseline.xlsx"
    path.write_bytes(
        xlsx_bytes(
            [
                ("Contacts", contacts),
                ("Articles", articles),
                ("Run", run_sheet),
                ("Timings", timings),
            ]
        )
    )
    baseline = read_baseline(path)
    assert baseline.pmcids == ("PMC1000001", "PMC1000002")
    assert baseline.contacts == (
        BaselineContact("PMC1000001", "Ana.Nunez@example.edu", "Ana", "Nunez"),
    )
    assert baseline.fetch_requests == 1 and baseline.fetch_seconds == 1.5


def test_cli_refuses_an_existing_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out.xlsx"
    out.write_bytes(b"keep")
    code = main(
        ["--tenant", str(TENANT_A), "--baseline", str(tmp_path / "b.xlsx"), "--out", str(out)],
        env=ENV,
    )
    assert code == 2 and out.read_bytes() == b"keep"
    assert json.loads(capsys.readouterr().out) == {"refused": "live_output_exists"}


def test_record_model_is_closed() -> None:
    with pytest.raises(ValueError):
        CoreRecord(pmcid="12345")


def test_batch_size_is_bounded_and_splits_requests() -> None:
    clock = FakeClock()
    with pytest.raises(FetchDenied, match="batch_size_out_of_bounds"):
        execute(
            tenant=TENANT_A, baseline=BASELINE, env=ENV, transport_factory=Factory(), batch_size=26
        )
    factory = Factory()
    summary, _ = execute(
        tenant=TENANT_A,
        baseline=BASELINE,
        env=ENV,
        transport_factory=factory,
        now=lambda: NOW,
        throttle=SourceThrottle(1.0, max_concurrent=3, clock=clock, sleep=clock.sleep),
        concurrency=3,
        batch_size=1,
    )
    assert len(factory.transport.urls) == 3 and summary["batch_size"] == 1
    returned = summary["comparison_on_articles_returned_by_core"]
    assert isinstance(returned, dict) and returned["articles_requested"] == 2
