"""WP-1.3 live Europe PMC run: tenant flag, window, workbook. Synthetic replay only."""

from __future__ import annotations

import json
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from test_europepmc_live import FakeClock, ReplayTransport, search_body

from emailmonitor.discovery.live_run import (
    CONTACT_COLUMNS,
    LiveRunConfig,
    _safe,
    main,
    run,
    window_query,
)
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.sources.europepmc_live import SourceThrottle
from emailmonitor.sources.policy import Operation

TENANT_A = UUID("00000000-0000-4000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-4000-8000-00000000000b")
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
ENV = {
    "EM_EGRESS_PROXY": "http://egress-proxy:3128",
    "EM_LIVE_EUROPE_PMC_TENANTS": str(TENANT_A),
    "EM_LIVE_EUROPE_PMC_APPROVAL": "owner-decision-2026-11-19",
}
HITS: list[dict[str, object]] = [
    {"id": "1", "source": "MED", "pmcid": "PMC10293847", "isOpenAccess": "Y", "inEPMC": "Y"},
    {"id": "2", "source": "MED", "pmcid": "PMC5550001", "isOpenAccess": "Y", "inEPMC": "Y"},
]


class Factory:
    def __init__(self) -> None:
        self.transport = ReplayTransport(search=search_body(HITS))
        self.proxies: list[str] = []

    def __call__(self, proxy_url: str) -> ReplayTransport:
        self.proxies.append(proxy_url)
        return self.transport


def go(
    tmp_path: Path, tenant: UUID = TENANT_A, env: dict[str, str] | None = None
) -> tuple[dict[str, object], Factory, Path]:
    factory = Factory()
    clock = FakeClock()
    out = tmp_path / "run.xlsx"
    summary = run(
        tenant=tenant,
        keyword="myocardial infarction",
        months=24,
        max_results=10,
        out=out,
        env=ENV if env is None else env,
        transport_factory=factory,
        now=lambda: NOW,
        throttle=SourceThrottle(1, clock=clock, sleep=clock.sleep),
    )
    return summary, factory, out


def sheet(out: Path, index: int) -> str:
    with zipfile.ZipFile(out) as archive:
        return archive.read(f"xl/worksheets/sheet{index}.xml").decode()


# ------------------------------------------------------------------ tenant flag


def test_flag_is_off_by_default_and_refuses_before_any_transport(tmp_path: Path) -> None:
    for env in ({}, {**ENV, "EM_LIVE_EUROPE_PMC_TENANTS": ""}):
        with pytest.raises(FetchDenied, match="live_source_not_enabled_for_tenant"):
            go(tmp_path, env=env)
    assert not (tmp_path / "run.xlsx").exists()


def test_two_tenants_only_the_flagged_one_runs(tmp_path: Path) -> None:
    factory = Factory()
    with pytest.raises(FetchDenied, match="live_source_not_enabled_for_tenant"):
        run(
            tenant=TENANT_B,
            keyword="myocardial infarction",
            months=24,
            max_results=10,
            out=tmp_path / "b.xlsx",
            env=ENV,
            transport_factory=factory,
            now=lambda: NOW,
        )
    assert factory.proxies == [] and factory.transport.requests == []
    assert not (tmp_path / "b.xlsx").exists()
    summary, factory_a, _ = go(tmp_path, tenant=TENANT_A)
    assert summary["tenant"] == str(TENANT_A)
    assert factory_a.proxies == ["http://egress-proxy:3128"]


def test_malformed_flag_and_missing_approval_are_refused(tmp_path: Path) -> None:
    with pytest.raises(FetchDenied, match="live_tenant_flag_invalid"):
        LiveRunConfig.from_environment({"EM_LIVE_EUROPE_PMC_TENANTS": "tenant-a"})
    env = {k: v for k, v in ENV.items() if k != "EM_LIVE_EUROPE_PMC_APPROVAL"}
    with pytest.raises(FetchDenied, match="live_source_approval_missing"):
        go(tmp_path, env=env)


def test_existing_output_is_never_overwritten(tmp_path: Path) -> None:
    (tmp_path / "run.xlsx").write_bytes(b"keep")
    with pytest.raises(FetchDenied, match="live_output_exists"):
        go(tmp_path)
    assert (tmp_path / "run.xlsx").read_bytes() == b"keep"


def test_cli_prints_refusal_without_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--tenant", str(TENANT_B), "--query", "x", "--out", "unused.xlsx"], env=ENV)
    assert code == 2
    assert json.loads(capsys.readouterr().out) == {"refused": "live_source_not_enabled_for_tenant"}


# ------------------------------------------------------------------ window


def test_window_is_the_last_24_months_by_first_publication_date() -> None:
    assert window_query("myocardial infarction", date(2026, 12, 5), 24) == (
        "(myocardial infarction) AND FIRST_PDATE:[2024-12-05 TO 2026-12-05]"
    )
    assert window_query("x", date(2026, 3, 31), 1).endswith("[2026-02-28 TO 2026-03-31]")
    for months in (0, 121):
        with pytest.raises(FetchDenied, match="live_window_out_of_bounds"):
            window_query("x", date(2026, 12, 5), months)
    for keyword in ("", "a) OR (b", "x AND FIRST_PDATE:[1900-01-01 TO 2100-01-01]"):
        with pytest.raises(FetchDenied, match="live_keyword_invalid"):
            window_query(keyword, date(2026, 12, 5), 24)


def test_search_request_carries_window_and_open_access(tmp_path: Path) -> None:
    summary, factory, _ = go(tmp_path)
    url, operation, _ = factory.transport.requests[0]
    assert operation is Operation.SEARCH and url.host == "www.ebi.ac.uk"
    assert parse_qs(urlsplit(url.normalized).query)["query"] == [
        "((myocardial infarction) AND FIRST_PDATE:[2024-12-05 TO 2026-12-05])"
        " AND OPEN_ACCESS:y AND IN_EPMC:y"
    ]
    assert {u.host for u, _, _ in factory.transport.requests} == {"www.ebi.ac.uk"}
    assert summary["requests_made"] == len(factory.transport.requests) == 3


# ------------------------------------------------------------------ workbook


def test_workbook_has_contacts_articles_and_run_sheets(tmp_path: Path) -> None:
    summary, _, out = go(tmp_path)
    contacts = sheet(out, 1)
    for column in CONTACT_COLUMNS:
        assert f">{column}</t>" in contacts
    assert ">myocardial infarction</t>" in contacts
    assert ">corresponding</t>" in contacts
    assert "PMC10293847" in sheet(out, 2) and "full_text_unavailable" in sheet(out, 2)
    assert ">europe_pmc_query</t>" in sheet(out, 3)
    assert summary["contacts"] and summary["article_outcomes"]
    assert summary["rows_withheld_formula_unsafe"] == 0
    # Standard output summary never carries addresses.
    assert "@" not in json.dumps(summary)


def test_formula_unsafe_rows_are_withheld_and_counted() -> None:
    kept, withheld = _safe([["ok", "fine"], ["=HYPERLINK(1)", "x"], ["a\x07", "b"]])
    assert kept == [["ok", "fine"]] and withheld == 2
