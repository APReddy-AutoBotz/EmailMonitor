"""WP-3.3 benchmark harness (document 93 section 6). Synthetic replay only."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from emailmonitor.discovery.benchmark import (
    AUDIT_ROWS,
    KEYWORDS,
    Keyword,
    assess,
    audit_rows,
    benchmark,
    main,
)
from emailmonitor.discovery.live_run import LiveRunOutput, execute
from emailmonitor.discovery.openaccess_orchestrator import ExtractedAcademicContact
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.sources.europepmc_live import SourceThrottle
from test_europepmc_live import FakeClock
from test_live_run import ENV, NOW, TENANT_A, TENANT_B, Factory


def contact(n: int, email: str | None = None) -> ExtractedAcademicContact:
    return ExtractedAcademicContact.model_construct(
        author_name=f"Author {n}",
        email=email or f"author{n}@university.example",
        is_corresponding_author=True,
        article_title=f"Article {n}",
        journal="Synthetic Journal",
        doi=f"10.5555/{n}",
        evidence_excerpt=f"Correspondence: author{n}@university.example",
        full_text_url=f"https://www.ebi.ac.uk/europepmc/webservices/rest/PMC{1000 + n}/fullTextXML",
    )


def fake(contacts: int, seconds_to_100: float | None) -> Any:
    def runner(**kwargs: Any) -> LiveRunOutput:
        summary: dict[str, object] = {
            "stop_reason": "target_contacts_reached" if seconds_to_100 else "window_exhausted",
            "seconds_to_contacts": {"100": seconds_to_100} if seconds_to_100 else {},
            "contacts": contacts,
            "articles_examined": 200,
            "elapsed_seconds": 10.0,
            "requests_made": 201,
        }
        runner.calls.append(kwargs)  # type: ignore[attr-defined]
        return LiveRunOutput(summary, b"PK-synthetic", tuple(contact(i) for i in range(contacts)))

    runner.calls = []  # type: ignore[attr-defined]
    return runner


def test_keyword_set_is_the_fixed_section_6_set() -> None:
    assert [k.text for k in KEYWORDS] == [
        "myocardial infarction",
        "type 2 diabetes",
        "lithium-ion battery",
        "structural health monitoring",
        "drought tolerance wheat",
        "soil microbiome",
        "heterogeneous catalysis",
        "metal-organic framework",
    ]


def test_assess_uses_the_field_time_targets() -> None:
    medical = assess("medical", {"stop_reason": "x", "seconds_to_contacts": {"100": 901.0}})
    assert medical["time_target_met"] is False and medical["time_target_seconds"] == 900
    chemistry = assess("chemistry", {"stop_reason": "x", "seconds_to_contacts": {"100": 901.0}})
    assert chemistry["time_target_met"] is True
    none = assess("medical", {"seconds_to_contacts": {}, "contacts": 0, "articles_examined": 0})
    assert none["time_target_met"] is False and none["stop_reason_reported"] is False
    assert none["yield_percent"] is None


def test_benchmark_writes_workbooks_summary_and_a_bounded_audit(tmp_path: Path) -> None:
    runner = fake(120, 300.0)
    out = tmp_path / "bench"
    result = benchmark(
        tenant=TENANT_A, out_dir=out, env=ENV, keywords=KEYWORDS[:2], runner=runner, seed=1
    )
    assert [c["target_contacts"] for c in runner.calls] == [100, 100]
    assert all(c["months"] == 24 for c in runner.calls)
    runs = result["runs"]
    assert isinstance(runs, list) and len(runs) == 2
    assert all(r["audit_rows"] == AUDIT_ROWS and r["time_target_met"] for r in runs)
    assert runs[0]["yield_percent"] == 60.0
    assert sorted(p.name for p in out.iterdir()) == [
        "audit.xlsx",
        "benchmark.json",
        "run-1.xlsx",
        "run-2.xlsx",
    ]
    stored = json.loads((out / "benchmark.json").read_text())
    assert stored["audit_correct_percent"] is None and stored["invented_addresses"] == 0
    # The summary never carries an address or a name.
    assert "@" not in json.dumps(stored) and "Author " not in json.dumps(stored)
    with zipfile.ZipFile(out / "audit.xlsx") as book:
        sheet = book.read("xl/worksheets/sheet1.xml").decode()
    assert "Correct pair (Y/N)" in sheet and sheet.count("<row") == 2 * AUDIT_ROWS + 1
    # A new folder each time: never overwritten.
    with pytest.raises(FetchDenied, match="benchmark_output_exists"):
        benchmark(tenant=TENANT_A, out_dir=out, env=ENV, keywords=KEYWORDS[:1], runner=runner)


def test_audit_withholds_formula_unsafe_rows() -> None:
    rows, withheld = audit_rows("k", [contact(1), contact(2, email="=cmd@x.example")])
    assert len(rows) == 1 and withheld == 1


def test_real_run_path_and_tenant_flag(tmp_path: Path) -> None:
    factory = Factory()
    clock = FakeClock()

    def runner(**kwargs: Any) -> LiveRunOutput:
        return execute(
            **kwargs,
            max_articles=10,
            transport_factory=factory,
            now=lambda: NOW,
            throttle=SourceThrottle(1, clock=clock, sleep=clock.sleep),
        )

    result = benchmark(
        tenant=TENANT_A,
        out_dir=tmp_path / "a",
        env=ENV,
        keywords=[Keyword("myocardial infarction", "medical")],
        runner=runner,
    )
    run = result["runs"][0]  # type: ignore[index]
    assert run["stop_reason_reported"] is True and run["contacts"] >= 1
    # Tenant B is not flagged: the run is refused before any transport.
    refused = benchmark(
        tenant=TENANT_B, out_dir=tmp_path / "b", env=ENV, keywords=KEYWORDS[:1], runner=runner
    )
    assert refused["runs"][0]["refused"] == "live_source_not_enabled_for_tenant"  # type: ignore[index]


def test_cli_refuses_unknown_keywords(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        ["--tenant", str(TENANT_A), "--out-dir", str(tmp_path / "x"), "--only", "astrology"],
        env=ENV,
    )
    assert code == 2 and json.loads(capsys.readouterr().out) == {
        "refused": "unknown_benchmark_keyword"
    }
