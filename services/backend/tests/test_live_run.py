"""WP-1.3 live Europe PMC run: tenant flag, window, workbook. Synthetic replay only."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from emailmonitor.discovery.live_run import (
    CONTACT_COLUMNS,
    LiveRunConfig,
    _safe,
    main,
    run,
    timing_rows,
    timing_summary,
    window_query,
)
from emailmonitor.fetching.egress import RequestTiming
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.sources.europepmc_live import SourceThrottle, TransportReply
from emailmonitor.sources.policy import Operation
from test_europepmc_live import FakeClock, ReplayTransport, search_body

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

    def __call__(
        self,
        proxy_url: str,
        on_timing: Callable[[RequestTiming], None],
        *,
        max_connections: int,
    ) -> ReplayTransport:
        self.max_connections = max_connections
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
        target_contacts=100,
        max_articles=10,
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
            target_contacts=100,
            max_articles=10,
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
        " AND OPEN_ACCESS:y AND IN_EPMC:y sort_date:y"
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


# ------------------------------------------------------------- paging (WP-1.4)


class PagedTransport(ReplayTransport):
    """Two search pages linked by cursorMark; page 2 ends the result set."""

    def __init__(self) -> None:
        super().__init__()
        self.cursors: list[str] = []

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        if operation is Operation.SEARCH:
            self.requests.append((url, operation, max_bytes))
            cursor = parse_qs(urlsplit(url.normalized).query)["cursorMark"][0]
            self.cursors.append(cursor)
            if cursor == "*":
                body = {"hitCount": 3, "resultList": {"result": HITS[:1]}, "nextCursorMark": "AoE1"}
            else:
                body = {"hitCount": 3, "resultList": {"result": HITS[1:]}, "nextCursorMark": None}
            return TransportReply(200, "application/json", json.dumps(body).encode(), 5)
        return super().get(url, operation, max_bytes)


def paged(tmp_path: Path, **kwargs: int) -> tuple[dict[str, object], PagedTransport]:
    transport = PagedTransport()
    clock = FakeClock()
    timings_seen: list[Callable[[RequestTiming], None]] = []

    def factory(
        proxy_url: str, on_timing: Callable[[RequestTiming], None], *, max_connections: int
    ) -> PagedTransport:
        timings_seen.append(on_timing)
        return transport

    summary = run(
        tenant=TENANT_A,
        keyword="myocardial infarction",
        months=24,
        target_contacts=kwargs.get("target_contacts", 100),
        max_articles=kwargs.get("max_articles", 50),
        out=tmp_path / "paged.xlsx",
        env=ENV,
        transport_factory=factory,
        now=lambda: NOW,
        throttle=SourceThrottle(1, clock=clock, sleep=clock.sleep),
    )
    assert len(timings_seen) == 1
    return summary, transport


def test_pages_follow_the_cursor_until_the_results_end(tmp_path: Path) -> None:
    summary, transport = paged(tmp_path)
    assert transport.cursors == ["*", "AoE1"]
    assert summary["search_pages"] == 2
    assert summary["stop_reason"] == "window_exhausted"
    assert summary["articles_examined"] == 2


def test_paging_stops_at_the_target_number_of_contacts(tmp_path: Path) -> None:
    summary, transport = paged(tmp_path, target_contacts=1)
    assert summary["stop_reason"] == "target_contacts_reached"
    assert transport.cursors == ["*"]  # page 2 never requested
    assert summary["contacts"] != 0
    assert summary["seconds_to_contacts"].keys() == {"1"}  # type: ignore[attr-defined]


def test_paging_stops_at_the_article_ceiling(tmp_path: Path) -> None:
    summary, transport = paged(tmp_path, max_articles=1)
    assert summary["stop_reason"] == "max_articles_reached"
    assert summary["articles_examined"] == 1 and transport.cursors == ["*"]


def test_targets_are_bounded(tmp_path: Path) -> None:
    with pytest.raises(FetchDenied, match="max_articles_out_of_bounds"):
        paged(tmp_path, max_articles=501)
    with pytest.raises(FetchDenied, match="target_contacts_out_of_bounds"):
        paged(tmp_path, target_contacts=0)


def test_timing_summary_reports_phases() -> None:
    def timing(ttfb: int, reused: bool) -> RequestTiming:
        return RequestTiming(
            "fetch_xml",
            "www.ebi.ac.uk",
            reused,
            False,
            0 if reused else 200,
            0 if reused else 400,
            ttfb,
            50,
            ttfb + 650,
            200,
            1000,
            "ok",
        )

    summary = timing_summary([timing(10_000, False), timing(12_000, True), timing(14_000, True)])
    assert summary["requests"] == 3 and summary["reused_connections"] == 2
    assert summary["ttfb_ms"] == {"median": 12_000, "p90": 14_000, "total_s": 36.0}
    assert timing_rows([timing(1, False)])[1][2] == "no"


# --------------------------------------------------------- concurrency (WP-1.5a)


def test_concurrency_is_bounded_before_any_transport(tmp_path: Path) -> None:
    for bad in (0, 4):
        factory = Factory()
        with pytest.raises(FetchDenied, match="concurrency_out_of_bounds"):
            run(
                tenant=TENANT_A,
                keyword="myocardial infarction",
                months=24,
                target_contacts=10,
                max_articles=10,
                out=tmp_path / "c.xlsx",
                env=ENV,
                transport_factory=factory,
                now=lambda: NOW,
                concurrency=bad,
            )
        assert factory.proxies == []


def test_concurrency_three_by_configuration_is_reported(tmp_path: Path) -> None:
    factory = Factory()
    clock = FakeClock()
    summary = run(
        tenant=TENANT_A,
        keyword="myocardial infarction",
        months=24,
        target_contacts=100,
        max_articles=10,
        out=tmp_path / "c3.xlsx",
        env=ENV,
        transport_factory=factory,
        now=lambda: NOW,
        throttle=SourceThrottle(1, max_concurrent=3, clock=clock, sleep=clock.sleep),
        concurrency=3,
    )
    assert factory.max_connections == 3
    assert summary["concurrency"] == {
        "configured": 3,
        "final": 3,
        "fallback_reason": None,
        "fallback_after_requests": None,
        "ttfb_baseline_median_ms": None,
        "ttfb_latest_median_ms": None,
    }


def test_default_concurrency_is_one(tmp_path: Path) -> None:
    from emailmonitor.discovery import live_run

    assert live_run.DEFAULT_CONCURRENCY == 1
    factory = Factory()
    summary = run(
        tenant=TENANT_A,
        keyword="myocardial infarction",
        months=24,
        target_contacts=100,
        max_articles=10,
        out=tmp_path / "c1.xlsx",
        env=ENV,
        transport_factory=factory,
        now=lambda: NOW,
    )
    assert factory.max_connections == 1
    concurrency = summary["concurrency"]
    assert isinstance(concurrency, dict) and concurrency["configured"] == 1
