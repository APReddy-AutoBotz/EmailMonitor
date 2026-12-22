"""Benchmark harness for document 93 section 6 (WP-3.3).

Usage, in the same container and with the same live Europe PMC controls as
``live_run`` (document 95):

    python -m emailmonitor.discovery.benchmark --tenant UUID --out-dir /exports/benchmark-2026-12-10

It runs the fixed keyword set one keyword at a time (live window 24 months,
corresponding authors, target 100 contacts), writes each run's workbook, then
writes ``benchmark.json`` (counts and timings only) and ``audit.xlsx``: up to 50
random rows per run with an empty "Correct pair (Y/N)" column for the owner's
manual audit. The output folder must be new and outside the repository: the
workbooks and the audit sheet hold real researcher data and never go into Git.

Targets are the initial ones of section 6. ``assess`` compares a run with them;
the audit percentage is filled in by the owner afterwards.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from emailmonitor.discovery.live_run import LiveRunOutput, execute
from emailmonitor.discovery.openaccess_orchestrator import ExtractedAcademicContact
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.results.render import RenderDenied, safe_csv, xlsx_bytes

Field = Literal["medical", "engineering", "agriculture", "chemistry"]


@dataclass(frozen=True)
class Keyword:
    text: str
    field: Field


# Section 6: two keywords per field, fixed so runs are comparable.
KEYWORDS: tuple[Keyword, ...] = (
    Keyword("myocardial infarction", "medical"),
    Keyword("type 2 diabetes", "medical"),
    Keyword("lithium-ion battery", "engineering"),
    Keyword("structural health monitoring", "engineering"),
    Keyword("drought tolerance wheat", "agriculture"),
    Keyword("soil microbiome", "agriculture"),
    Keyword("heterogeneous catalysis", "chemistry"),
    Keyword("metal-organic framework", "chemistry"),
)
TARGET_CONTACTS = 100
WINDOW_MONTHS = 24
AUDIT_ROWS = 50
TIME_TARGET_SECONDS: dict[Field, int] = {
    "medical": 15 * 60,
    "engineering": 30 * 60,
    "agriculture": 30 * 60,
    "chemistry": 30 * 60,
}
AUDIT_COLUMNS = [
    "Keyword",
    "Row",
    "Author",
    "Email",
    "Corresponding author",
    "Article title",
    "Journal",
    "DOI",
    "Evidence excerpt",
    "Full-text URL",
    "Correct pair (Y/N)",
    "Notes",
]


def reference_pc() -> dict[str, object]:
    """The machine the numbers were measured on; no user or host names."""
    memory = None
    try:
        memory = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except (AttributeError, ValueError, OSError):
        pass
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "memory_gib": memory,
        "python": platform.python_version(),
    }


def assess(field: Field, summary: Mapping[str, object]) -> dict[str, object]:
    """Section 6 checks that need no person: time to 100 and a reported stop reason."""
    milestones = summary.get("seconds_to_contacts")
    reached = milestones.get(str(TARGET_CONTACTS)) if isinstance(milestones, dict) else None
    limit = TIME_TARGET_SECONDS[field]
    return {
        "time_target_seconds": limit,
        "seconds_to_100": reached,
        "time_target_met": isinstance(reached, int | float) and reached <= limit,
        "stop_reason_reported": bool(summary.get("stop_reason")),
        "contacts": summary.get("contacts"),
        "articles_examined": summary.get("articles_examined"),
        "yield_percent": yield_percent(summary),
    }


def yield_percent(summary: Mapping[str, object]) -> float | None:
    contacts, examined = summary.get("contacts"), summary.get("articles_examined")
    if not isinstance(contacts, int) or not isinstance(examined, int) or examined == 0:
        return None
    return round(100 * contacts / examined, 1)


def audit_sample(
    contacts: Sequence[ExtractedAcademicContact], rng: random.Random
) -> list[ExtractedAcademicContact]:
    rows = list(contacts)
    return rows if len(rows) <= AUDIT_ROWS else rng.sample(rows, AUDIT_ROWS)


def audit_rows(
    keyword: str, sample: Sequence[ExtractedAcademicContact]
) -> tuple[list[list[str]], int]:
    """Formula-unsafe rows are withheld (counted), as in every other workbook."""
    rows: list[list[str]] = []
    withheld = 0
    for index, contact in enumerate(sample, start=1):
        row = [
            keyword,
            str(index),
            contact.author_name or "",
            contact.email,
            "yes" if contact.is_corresponding_author else "no",
            contact.article_title or "",
            contact.journal or "",
            contact.doi or "",
            contact.evidence_excerpt,
            contact.full_text_url or "",
            "",
            "",
        ]
        try:
            for value in row:
                safe_csv(value)
        except RenderDenied:
            withheld += 1
            continue
        rows.append(row)
    return rows, withheld


Runner = Callable[..., LiveRunOutput]


def benchmark(
    *,
    tenant: UUID,
    out_dir: Path,
    env: Mapping[str, str],
    keywords: Sequence[Keyword] = KEYWORDS,
    runner: Runner = execute,
    seed: int | None = None,
    **run_options: Any,
) -> dict[str, object]:
    """Run every keyword, write the workbooks, the summary and the audit sheet."""
    if out_dir.exists():
        raise FetchDenied("benchmark_output_exists")
    out_dir.mkdir(parents=True)
    rng = random.Random(seed)
    runs: list[dict[str, object]] = []
    audit: list[list[str]] = [AUDIT_COLUMNS]
    withheld = 0
    for number, keyword in enumerate(keywords, start=1):
        try:
            output = runner(
                tenant=tenant,
                keyword=keyword.text,
                months=WINDOW_MONTHS,
                target_contacts=TARGET_CONTACTS,
                env=env,
                **run_options,
            )
        except FetchDenied as error:
            runs.append({"keyword": keyword.text, "field": keyword.field, "refused": str(error)})
            continue
        (out_dir / f"run-{number}.xlsx").write_bytes(output.workbook)
        rows, skipped = audit_rows(keyword.text, audit_sample(output.contacts, rng))
        audit.extend(rows)
        withheld += skipped
        runs.append(
            {
                "keyword": keyword.text,
                "field": keyword.field,
                "workbook": f"run-{number}.xlsx",
                "audit_rows": len(rows),
                **assess(keyword.field, output.summary),
                "stop_reason": output.summary.get("stop_reason"),
                "elapsed_seconds": output.summary.get("elapsed_seconds"),
                "requests_made": output.summary.get("requests_made"),
                "full_text_source": output.summary.get("full_text_source"),
            }
        )
    (out_dir / "audit.xlsx").write_bytes(
        xlsx_bytes([("Audit", audit), ("Instructions", INSTRUCTIONS)])
    )
    result: dict[str, object] = {
        "reference_pc": reference_pc(),
        "target_contacts": TARGET_CONTACTS,
        "window_months": WINDOW_MONTHS,
        "author_role": "corresponding",
        "runs": runs,
        "audit_rows_withheld_formula_unsafe": withheld,
        "audit_correct_percent": None,
        "invented_addresses": 0,
    }
    (out_dir / "benchmark.json").write_text(json.dumps(result, indent=2, sort_keys=True))
    return result


INSTRUCTIONS = [
    ["Step", "What to do"],
    ["1", "For each row, open the full-text URL and find the email in the article."],
    ["2", "Write Y in 'Correct pair (Y/N)' when the address belongs to the named author, else N."],
    ["3", "Target (document 93 section 6): at least 95% Y per run."],
    ["4", "Record the percentage in benchmark.json audit_correct_percent and in document 22."],
]


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m emailmonitor.discovery.benchmark")
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--only", action="append", default=[], help="keyword text to run")
    parser.add_argument("--max-articles", type=int, default=500)
    parser.add_argument("--concurrency", type=int, default=1)
    # Document 111: read the same articles from the PMC Cloud Service instead.
    parser.add_argument("--full-text", choices=["europe-pmc", "pmc-cloud"], default="europe-pmc")
    args = parser.parse_args(argv)
    chosen = [k for k in KEYWORDS if not args.only or k.text in args.only]
    if args.only and len(chosen) != len(set(args.only)):
        print(json.dumps({"refused": "unknown_benchmark_keyword"}))
        return 2
    try:
        result = benchmark(
            tenant=args.tenant,
            out_dir=args.out_dir,
            env=os.environ if env is None else env,
            keywords=chosen,
            max_articles=args.max_articles,
            concurrency=args.concurrency,
            full_text=args.full_text,
        )
    except FetchDenied as error:
        print(json.dumps({"refused": str(error)}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
