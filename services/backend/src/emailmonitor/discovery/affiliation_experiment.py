"""WP-1.5a experiment: addresses in Europe PMC author affiliations vs JATS contacts.

Owner request 2026-12-05: request the Europe PMC search with ``resultType=core``,
take addresses that appear literally in each author's affiliation text, and compare
them with the JATS-derived contacts of the same articles (the 180 articles of the
WP-1.4 benchmark): coverage, agreement on the person, and time. This is a
measurement only. It does not change the extraction ladder and produces no
contacts for outreach. Gate 1c (document 19) rejected it as a ladder step; it
stays as a report tool.

Usage, inside a one-off ``worker`` container (document 95), with the WP-1.4
workbook mounted read-only:

    python -m emailmonitor.discovery.affiliation_experiment --tenant UUID \
        --baseline /exports/wp-1.4-....xlsx --out /exports/affiliation-experiment.xlsx

Controls are the live run's: per-tenant flag, owner approval reference, egress only
through the proxy, request starts at most 1/s with the approved concurrency and
fall-back. Standard output carries counts only; names and addresses go only to
``--out`` on the owner's machine.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import zipfile
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree

from emailmonitor.associations.normalization import normalize
from emailmonitor.discovery.live_run import (
    DEFAULT_CONCURRENCY,
    LiveRunConfig,
    TransportFactory,
    _safe,
    timing_summary,
)
from emailmonitor.fetching.egress import RequestTiming, europe_pmc_transport
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.results.render import xlsx_bytes
from emailmonitor.sources.europepmc_core import CoreAuthor, CoreRecord
from emailmonitor.sources.europepmc_live import (
    EUROPE_PMC_MAX_CONCURRENCY,
    EuropePmcLiveGateway,
    SourceThrottle,
)
from emailmonitor.sources.europepmc_search import MAX_CORE_PAGE_SIZE, EuropePmcSearchRequest

MAX_ARTICLES = 500
MAX_BASELINE_BYTES = 8 * 1024 * 1024
_PMCID = re.compile(r"PMC\d{3,10}")
# Candidate spans only; every candidate must pass the shared address normaliser.
_CANDIDATE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+")
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


# ---------------------------------------------------------------- baseline


@dataclass(frozen=True)
class BaselineContact:
    pmcid: str
    address: str
    first_name: str
    last_name: str


@dataclass(frozen=True)
class Baseline:
    pmcids: tuple[str, ...]
    contacts: tuple[BaselineContact, ...]
    fetch_requests: int
    fetch_seconds: float


def _sheet_rows(archive: zipfile.ZipFile, index: int) -> list[list[str]]:
    shared: list[str] = []
    if "xl/sharedStrings.xml" in archive.namelist():
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
        shared = ["".join(t.text or "" for t in si.iter(f"{_NS}t")) for si in root]
    root = ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml"))
    rows: list[list[str]] = []
    for row in root.iter(f"{_NS}row"):
        values: list[str] = []
        for cell in row.findall(f"{_NS}c"):
            kind = cell.get("t")
            if kind == "inlineStr":
                values.append("".join(t.text or "" for t in cell.iter(f"{_NS}t")))
            else:
                raw = cell.find(f"{_NS}v")
                text = raw.text if raw is not None and raw.text else ""
                values.append(shared[int(text)] if kind == "s" and text else text)
        rows.append(values)
    return rows


def _table(rows: list[list[str]]) -> list[dict[str, str]]:
    if not rows:
        return []
    header = rows[0]
    return [dict(zip(header, row, strict=False)) for row in rows[1:]]


def read_baseline(path: Path) -> Baseline:
    """Read a WP-1.4 live-run workbook (sheets Contacts, Articles, Run, Timings)."""
    if not path.is_file() or path.stat().st_size > MAX_BASELINE_BYTES:
        raise FetchDenied("baseline_workbook_unavailable")
    with zipfile.ZipFile(path) as archive:
        contacts = _table(_sheet_rows(archive, 1))
        articles = _table(_sheet_rows(archive, 2))
        timings = _table(_sheet_rows(archive, 4))
    pmcids: list[str] = []
    for article in articles:
        pmcid = article.get("PMCID", "")
        if _PMCID.fullmatch(pmcid) and pmcid not in pmcids:
            pmcids.append(pmcid)
    if not pmcids or len(pmcids) > MAX_ARTICLES:
        raise FetchDenied("baseline_articles_out_of_bounds")
    found: list[BaselineContact] = []
    for row in contacts:
        match = _PMCID.search(row.get("Article URL", "")) or _PMCID.search(
            row.get("Email found at", "")
        )
        address = normalize(row.get("Email", "x")).normalized_address
        if match and address:
            found.append(
                BaselineContact(
                    match.group(0), address, row.get("First name", ""), row.get("Last name", "")
                )
            )
    fetches = [row for row in timings if row.get("Operation") == "fetch_xml"]
    seconds = sum(float(row.get("Total ms") or 0) for row in fetches) / 1000
    return Baseline(tuple(pmcids), tuple(found), len(fetches), round(seconds, 1))


# ------------------------------------------------------------------ compare


def affiliation_addresses(author: CoreAuthor) -> set[str]:
    """Addresses that appear literally in this author's affiliation strings."""
    found: set[str] = set()
    for text in author.affiliations:
        for match in _CANDIDATE.finditer(text):
            candidate = match.group(0).rstrip(".-")
            address = normalize(candidate).normalized_address if candidate else None
            if address:
                found.add(address)
    return found


def _fold(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    letters = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", letters.casefold())


def same_person(author: CoreAuthor, first: str, last: str) -> bool:
    """Same family name and same first initial (accents, case, punctuation ignored)."""
    author_last = author.last_name or ""
    author_first = author.first_name or ""
    if not author_last and author.full_name:
        parts = author.full_name.split()
        author_last, author_first = (parts[0], parts[-1]) if len(parts) > 1 else (parts[0], "")
    a_last, b_last = _fold(author_last), _fold(last)
    a_first, b_first = _fold(author_first), _fold(first)
    return bool(a_last) and a_last == b_last and a_first[:1] == b_first[:1] != ""


def compare(
    baseline: Baseline, records: Mapping[str, CoreRecord]
) -> tuple[dict[str, object], list[list[str]]]:
    jats: dict[str, dict[str, BaselineContact]] = {}
    for contact in baseline.contacts:
        jats.setdefault(contact.pmcid, {})[contact.address] = contact
    counts = {
        "articles_requested": len(baseline.pmcids),
        "articles_returned_by_core": 0,
        "articles_with_any_affiliation_text": 0,
        "articles_with_jats_contact": 0,
        "articles_with_affiliation_address": 0,
        "articles_with_both": 0,
        "articles_jats_only": 0,
        "articles_affiliation_only": 0,
        "jats_contacts": 0,
        "affiliation_addresses": 0,
        "same_address_same_article": 0,
        "jats_contacts_not_in_affiliations": 0,
        "affiliation_addresses_not_in_jats": 0,
        "shared_address_person_agrees": 0,
        "shared_address_person_disagrees": 0,
        "shared_address_on_several_authors": 0,
    }
    rows: list[list[str]] = [
        [
            "PMCID",
            "Email",
            "In JATS contacts",
            "In affiliation text",
            "JATS name",
            "Affiliation authors",
            "Person",
        ]
    ]
    for pmcid in baseline.pmcids:
        record = records.get(pmcid)
        by_address: dict[str, list[CoreAuthor]] = {}
        if record is not None:
            counts["articles_returned_by_core"] += 1
            if any(author.affiliations for author in record.authors):
                counts["articles_with_any_affiliation_text"] += 1
            for author in record.authors:
                for address in affiliation_addresses(author):
                    by_address.setdefault(address, []).append(author)
        from_jats = jats.get(pmcid, {})
        has_jats, has_aff = bool(from_jats), bool(by_address)
        counts["articles_with_jats_contact"] += has_jats
        counts["articles_with_affiliation_address"] += has_aff
        counts["articles_with_both"] += has_jats and has_aff
        counts["articles_jats_only"] += has_jats and not has_aff
        counts["articles_affiliation_only"] += has_aff and not has_jats
        counts["jats_contacts"] += len(from_jats)
        counts["affiliation_addresses"] += len(by_address)
        for address in sorted(set(from_jats) | set(by_address)):
            jats_contact = from_jats.get(address)
            authors = by_address.get(address, [])
            person = ""
            if jats_contact and authors:
                counts["same_address_same_article"] += 1
                if len(authors) > 1:
                    counts["shared_address_on_several_authors"] += 1
                    person = "several authors"
                elif same_person(authors[0], jats_contact.first_name, jats_contact.last_name):
                    counts["shared_address_person_agrees"] += 1
                    person = "agrees"
                else:
                    counts["shared_address_person_disagrees"] += 1
                    person = "disagrees"
            elif jats_contact:
                counts["jats_contacts_not_in_affiliations"] += 1
            else:
                counts["affiliation_addresses_not_in_jats"] += 1
            rows.append(
                [
                    pmcid,
                    address,
                    "yes" if jats_contact else "no",
                    "yes" if authors else "no",
                    f"{jats_contact.first_name} {jats_contact.last_name}".strip()
                    if jats_contact
                    else "",
                    "; ".join(a.full_name or "" for a in authors),
                    person,
                ]
            )
    return dict(counts), rows


# ---------------------------------------------------------------------- run


def batches(pmcids: Sequence[str], size: int = MAX_CORE_PAGE_SIZE) -> list[tuple[str, ...]]:
    return [tuple(pmcids[i : i + size]) for i in range(0, len(pmcids), size)]


def core_request(pmcids: Sequence[str]) -> EuropePmcSearchRequest:
    return EuropePmcSearchRequest(
        query=" OR ".join(f"PMCID:{p}" for p in pmcids),
        page_size=min(MAX_CORE_PAGE_SIZE, max(1, len(pmcids))),
        open_access_only=False,
        full_text_in_epmc_only=False,
        result_type="core",
    )


def execute(
    *,
    tenant: UUID,
    baseline: Baseline,
    env: Mapping[str, str],
    transport_factory: TransportFactory = europe_pmc_transport,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    throttle: SourceThrottle | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    concurrency: int = DEFAULT_CONCURRENCY,
    batch_size: int = MAX_CORE_PAGE_SIZE,
) -> tuple[dict[str, object], bytes]:
    config = LiveRunConfig.from_environment(env)
    config.require_tenant(tenant)  # before any network or file output
    if type(concurrency) is not int or not 1 <= concurrency <= EUROPE_PMC_MAX_CONCURRENCY:
        raise FetchDenied("concurrency_out_of_bounds")
    if type(batch_size) is not int or not 1 <= batch_size <= MAX_CORE_PAGE_SIZE:
        raise FetchDenied("batch_size_out_of_bounds")
    started_at = now()
    approval = config.approval(started_at, len(baseline.pmcids), concurrency)
    timings: list[RequestTiming] = []
    transport = transport_factory(config.proxy_url, timings.append, max_connections=concurrency)
    # The approval is checked against the same clock that dated it.
    gateway = EuropePmcLiveGateway(approval, transport, throttle=throttle, now=now)
    records: dict[str, CoreRecord] = {}
    failures: dict[str, int] = {}
    clock = monotonic()

    def one(group: tuple[str, ...]) -> tuple[CoreRecord, ...] | str:
        try:
            return gateway.search_core(core_request(group))
        except FetchDenied as error:
            return str(error)

    try:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            groups = batches(baseline.pmcids, batch_size)
            for group, outcome in zip(groups, pool.map(one, groups), strict=True):
                if isinstance(outcome, str):
                    failures[outcome] = failures.get(outcome, 0) + len(group)
                    continue
                for record in outcome:
                    if record.pmcid in group and record.pmcid not in records:
                        records[record.pmcid] = record
    finally:
        close = getattr(transport, "close", None)
        if callable(close):
            close()
    elapsed = round(monotonic() - clock, 1)
    counts, rows = compare(baseline, records)
    returned = Baseline(
        tuple(p for p in baseline.pmcids if p in records),
        tuple(c for c in baseline.contacts if c.pmcid in records),
        baseline.fetch_requests,
        baseline.fetch_seconds,
    )
    counts_returned, _ = compare(returned, records)
    summary: dict[str, object] = {
        "experiment": "europe-pmc core affiliation addresses vs JATS contacts (WP-1.5a)",
        "started_at_utc": started_at.isoformat(timespec="seconds"),
        "comparison": counts,
        "comparison_on_articles_returned_by_core": counts_returned,
        "batch_size": batch_size,
        "failed_articles": failures,
        "time": {
            "core_requests": gateway.requests_made,
            "core_wall_seconds": elapsed,
            "core_request_seconds_total": round(sum(t.total_ms for t in timings) / 1000, 1),
            "jats_fetch_requests_in_baseline": baseline.fetch_requests,
            "jats_fetch_seconds_total_in_baseline": baseline.fetch_seconds,
        },
        "concurrency": gateway.concurrency,
        "timings": timing_summary(timings),
    }
    kept, withheld = _safe(rows[1:])
    run_rows = [["Field", "Value"]] + [
        [key, json.dumps(value, sort_keys=True) if isinstance(value, dict) else str(value)]
        for key, value in summary.items()
    ]
    summary["rows_withheld_formula_unsafe"] = withheld
    data = xlsx_bytes([("Addresses", [rows[0], *kept]), ("Run", run_rows)])
    return summary, data


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    import os

    parser = argparse.ArgumentParser(prog="python -m emailmonitor.discovery.affiliation_experiment")
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--batch-size", type=int, default=MAX_CORE_PAGE_SIZE)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.out.exists():
            raise FetchDenied("live_output_exists")
        environment = os.environ if env is None else env
        LiveRunConfig.from_environment(environment).require_tenant(args.tenant)
        summary, data = execute(
            tenant=args.tenant,
            baseline=read_baseline(args.baseline),
            env=environment,
            concurrency=args.concurrency,
            batch_size=args.batch_size,
        )
        args.out.write_bytes(data)
    except FetchDenied as error:
        print(json.dumps({"refused": str(error)}))
        return 2
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
