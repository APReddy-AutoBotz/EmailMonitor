"""Live Europe PMC keyword run for one tenant (WP-1.3).

Usage, inside an application container of the Compose deployment (document 95):

    python -m emailmonitor.discovery.live_run --tenant UUID --query "myocardial infarction" \
        --months 24 --target-contacts 100 --out /exports/run.xlsx

Controls, all checked before any network request:

* **Per-tenant flag, off by default.** ``EM_LIVE_EUROPE_PMC_TENANTS`` lists the
  tenant ids allowed to run live Europe PMC. Any other tenant is refused.
* **Owner approval reference** ``EM_LIVE_EUROPE_PMC_APPROVAL`` (the decision id) is
  required and becomes the connector's ``LiveSourceApproval`` (request starts at
  most 1/s, ``--concurrency`` 1-3 requests open at once with automatic fall-back to
  1 on 429/503 or a time-to-first-byte rise, raw retention 0 hours).
* **Egress only through the proxy** ``EM_EGRESS_PROXY`` via the production transport
  (WP-1.2); only ``www.ebi.ac.uk`` is reachable.
* **PMC Cloud Service trial** (document 111): ``--full-text pmc-cloud`` reads the same
  articles from ``pmc-oa-opendata.s3.amazonaws.com`` instead, and needs its own
  approval reference ``EM_LIVE_PMC_CLOUD_APPROVAL``.

Pipeline: Europe PMC search pages (cursorMark; open-access articles first published
in the window) until the target number of contacts or the end of the results
-> full-text JATS per article -> literal address observations with evidence ->
review status per contact -> formula-safe XLSX. Nothing is stored in a database;
the workbook is written only to ``--out`` (a host folder outside the repository).
Standard output carries counts only, never names or addresses.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import UUID

from emailmonitor.discovery.openaccess_live import live_europe_pmc_orchestrator
from emailmonitor.discovery.openaccess_orchestrator import (
    DiscoveryResult,
    ExtractedAcademicContact,
)
from emailmonitor.fetching.egress import RequestTiming, europe_pmc_transport, pmc_cloud_transport
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.results.render import RenderDenied, safe_csv, xlsx_bytes
from emailmonitor.sources.europepmc_live import (
    EUROPE_PMC_MAX_CONCURRENCY,
    EUROPE_PMC_MIN_INTERVAL_SECONDS,
    LiveApiLimits,
    LiveSourceApproval,
    ProtectedTransport,
    SourceThrottle,
)
from emailmonitor.sources.pmc_cloud import PmcCloudGateway

# Where article full text is read; search is always Europe PMC (document 111).
FullTextSource = Literal["europe-pmc", "pmc-cloud"]
APPROVAL_VALIDITY = timedelta(days=1)
MAX_TARGET_CONTACTS = 1000
# The connector approval caps articles per job at 500 (LiveApiLimits).
MAX_ARTICLES = 500
# Owner decision at gate 1c (document 19): default 1; 2-3 only when configured
# (--concurrency), with the automatic fall-back to 1.
DEFAULT_CONCURRENCY = 1
# A 429/503 back-off up to this long is waited out (Retry-After honoured, nothing
# requested meanwhile); a longer one ends the run with the results so far.
BACKOFF_WAIT_SECONDS = 120.0


class TransportFactory(Protocol):
    def __call__(
        self,
        proxy_url: str,
        on_timing: Callable[[RequestTiming], None],
        *,
        max_connections: int,
    ) -> ProtectedTransport: ...


CONTACT_COLUMNS = [
    "Name",
    "First name",
    "Last name",
    "Email",
    "Role",
    "Affiliation",
    "Article title",
    "Journal",
    "DOI",
    "Publication year",
    "Article URL",
    "Email found at",
    "Evidence locator",
    "Evidence excerpt",
    "Evidence SHA-256",
    "Keyword",
    "Licence",
    "Review status",
    "Review reasons",
    "History status",
    "Found at (UTC)",
]
ARTICLE_COLUMNS = [
    "PMCID",
    "DOI",
    "Title",
    "Journal",
    "Publication year",
    "Outcome",
    "Reason",
    "Full text URL",
    "Licence",
    "Addresses observed",
    "Contacts kept",
]


@dataclass(frozen=True)
class LiveRunConfig:
    """Deployment configuration for live Europe PMC runs (trusted, from the environment)."""

    proxy_url: str
    enabled_tenants: frozenset[UUID]
    approval_reference: str
    # Document 111: the owner decision for the PMC Cloud Service trial.
    cloud_approval_reference: str = ""

    @classmethod
    def from_environment(cls, env: Mapping[str, str]) -> LiveRunConfig:
        tenants: set[UUID] = set()
        for value in env.get("EM_LIVE_EUROPE_PMC_TENANTS", "").split(","):
            if value.strip():
                try:
                    tenants.add(UUID(value.strip()))
                except ValueError:
                    raise FetchDenied("live_tenant_flag_invalid") from None
        return cls(
            proxy_url=env.get("EM_EGRESS_PROXY", ""),
            enabled_tenants=frozenset(tenants),
            approval_reference=env.get("EM_LIVE_EUROPE_PMC_APPROVAL", ""),
            cloud_approval_reference=env.get("EM_LIVE_PMC_CLOUD_APPROVAL", ""),
        )

    def require_tenant(self, tenant: UUID) -> None:
        if tenant not in self.enabled_tenants:
            raise FetchDenied("live_source_not_enabled_for_tenant")

    def approval(
        self,
        now: datetime,
        max_articles: int,
        concurrency: int = 1,
        source: Literal["europe_pmc", "pmc_cloud"] = "europe_pmc",
    ) -> LiveSourceApproval:
        reference = (
            self.approval_reference if source == "europe_pmc" else self.cloud_approval_reference
        )
        if not reference:
            raise FetchDenied("live_source_approval_missing")
        return LiveSourceApproval(
            source=source,
            purpose="academic_contact_research",
            permission_reference=reference,
            valid_until=now + APPROVAL_VALIDITY,
            limits=LiveApiLimits(
                max_concurrent_requests=concurrency,
                min_request_interval_seconds=EUROPE_PMC_MIN_INTERVAL_SECONDS,
                max_articles_per_job=max_articles,
            ),
        )


def window_query(keyword: str, today: date, months: int) -> str:
    """Keyword restricted to articles first published in the last ``months`` months.

    The search request itself adds ``OPEN_ACCESS:y`` and ``IN_EPMC:y``.
    """
    if not 1 <= months <= 120:
        raise FetchDenied("live_window_out_of_bounds")
    if not keyword.strip() or any(c in keyword for c in "()[]:"):
        raise FetchDenied("live_keyword_invalid")
    start = _months_before(today, months)
    return f"({keyword.strip()}) AND FIRST_PDATE:[{start.isoformat()} TO {today.isoformat()}]"


def _months_before(today: date, months: int) -> date:
    year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
    month += 1
    for day in (today.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def _article_url(contact: ExtractedAcademicContact) -> str:
    if contact.doi:
        return f"https://doi.org/{contact.doi}"
    if contact.pmcid:
        return f"https://europepmc.org/article/PMC/{contact.pmcid}"
    return ""


def contact_row(contact: ExtractedAcademicContact, keyword: str, found_at: str) -> list[str]:
    role = "corresponding" if contact.is_corresponding_author else "other listed author"
    return [
        contact.author_name or "",
        contact.first_name,
        contact.last_name,
        contact.email,
        role,
        "; ".join(contact.affiliations),
        contact.article_title or "",
        contact.journal or "",
        contact.doi or "",
        str(contact.publication_year or ""),
        _article_url(contact),
        contact.full_text_url or "",
        contact.evidence_locator,
        contact.evidence_excerpt,
        contact.content_digest,
        keyword,
        contact.license_category,
        contact.outreach_eligibility,
        "; ".join(contact.eligibility_reasons),
        "not checked (history arrives in WP-3.2)",
        found_at,
    ]


def _safe(rows: list[list[str]]) -> tuple[list[list[str]], int]:
    """Formula-unsafe rows are withheld and counted, never rewritten (EM-011 rule)."""
    kept: list[list[str]] = []
    withheld = 0
    for row in rows:
        try:
            kept.append([safe_csv(value) for value in row])
        except RenderDenied:
            withheld += 1
    return kept, withheld


def workbook(
    result: DiscoveryResult,
    keyword: str,
    summary: dict[str, object],
    found_at: str,
    timings: Sequence[RequestTiming] = (),
) -> tuple[bytes, int]:
    contacts, withheld = _safe(
        [contact_row(c, keyword, found_at) for c in result.contacts_extracted]
    )
    articles, withheld_articles = _safe(
        [
            [
                a.pmcid or "",
                a.doi or "",
                a.title or "",
                a.journal or "",
                str(a.publication_year or ""),
                a.status,
                a.reason or "",
                a.full_text_url or "",
                a.license_category,
                str(a.candidates_observed),
                str(a.contacts_retained),
            ]
            for a in result.articles
        ]
    )
    summary = dict(summary, rows_withheld_formula_unsafe=withheld + withheld_articles)
    run = [["Field", "Value"]] + [
        [k, json.dumps(v, sort_keys=True) if isinstance(v, dict) else str(v)]
        for k, v in summary.items()
    ]
    return (
        xlsx_bytes(
            [
                ("Contacts", [CONTACT_COLUMNS, *contacts]),
                ("Articles", [ARTICLE_COLUMNS, *articles]),
                ("Run", run),
                ("Timings", timing_rows(timings)),
            ]
        ),
        withheld + withheld_articles,
    )


MILESTONES = (0.25, 0.5, 0.75, 1.0)
PHASES = ("connect_ms", "tls_ms", "ttfb_ms", "body_ms", "total_ms")


def _percentile(values: list[int], share: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))]


def timing_summary(timings: Sequence[RequestTiming]) -> dict[str, object]:
    """Per-phase median, 90th percentile and total, over all requests of a run."""
    summary: dict[str, object] = {
        "requests": len(timings),
        "reused_connections": sum(1 for t in timings if t.reused_connection),
        "reconnected": sum(1 for t in timings if t.reconnected),
        "refused": sum(1 for t in timings if t.outcome != "ok"),
    }
    for phase in PHASES:
        values = [int(getattr(t, phase)) for t in timings]
        if values:
            summary[phase] = {
                "median": _percentile(values, 0.5),
                "p90": _percentile(values, 0.9),
                "total_s": round(sum(values) / 1000, 1),
            }
    return summary


def timing_rows(timings: Sequence[RequestTiming]) -> list[list[str]]:
    header = [
        "#",
        "Operation",
        "Reused connection",
        "Reconnected",
        "CONNECT ms",
        "TLS ms",
        "Time to first byte ms",
        "Body ms",
        "Total ms",
        "Status",
        "Bytes",
        "Outcome",
    ]
    rows = [header]
    for index, t in enumerate(timings, 1):
        rows.append(
            [
                str(index),
                t.operation,
                "yes" if t.reused_connection else "no",
                "yes" if t.reconnected else "no",
                str(t.connect_ms),
                str(t.tls_ms),
                str(t.ttfb_ms),
                str(t.body_ms),
                str(t.total_ms),
                str(t.status or ""),
                str(t.response_bytes),
                t.outcome,
            ]
        )
    return rows


@dataclass
class LiveRunOutput:
    summary: dict[str, object]
    workbook: bytes
    # In memory only, for the WP-3.3 audit sheet; never printed.
    contacts: tuple[ExtractedAcademicContact, ...] = ()


def execute(
    *,
    tenant: UUID,
    keyword: str,
    months: int,
    target_contacts: int,
    max_articles: int,
    env: Mapping[str, str],
    transport_factory: TransportFactory = europe_pmc_transport,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    throttle: SourceThrottle | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    concurrency: int = DEFAULT_CONCURRENCY,
    full_text: FullTextSource = "europe-pmc",
    cloud_transport_factory: TransportFactory = pmc_cloud_transport,
    cloud_throttle: SourceThrottle | None = None,
) -> LiveRunOutput:
    """Run one live Europe PMC search for a flagged tenant; nothing is written."""
    config = LiveRunConfig.from_environment(env)
    config.require_tenant(tenant)  # before any network or file access
    if not 1 <= target_contacts <= MAX_TARGET_CONTACTS:
        raise FetchDenied("target_contacts_out_of_bounds")
    if not 1 <= max_articles <= MAX_ARTICLES:
        raise FetchDenied("max_articles_out_of_bounds")
    if type(concurrency) is not int or not 1 <= concurrency <= EUROPE_PMC_MAX_CONCURRENCY:
        raise FetchDenied("concurrency_out_of_bounds")
    started_at = now()
    query = window_query(keyword, started_at.date(), months)
    approval = config.approval(started_at, max_articles, concurrency)
    cloud_approval = (
        config.approval(started_at, max_articles, concurrency, "pmc_cloud")
        if full_text == "pmc-cloud"
        else None
    )
    timings: list[RequestTiming] = []
    cloud_transport: ProtectedTransport | None = None
    cloud: PmcCloudGateway | None = None
    if cloud_approval is not None:
        cloud_transport = cloud_transport_factory(
            config.proxy_url, timings.append, max_connections=concurrency
        )
        cloud = PmcCloudGateway(
            cloud_approval,
            cloud_transport,
            throttle=cloud_throttle,
            backoff_wait_seconds=BACKOFF_WAIT_SECONDS,
            now=now,
        )
    transport = transport_factory(config.proxy_url, timings.append, max_connections=concurrency)
    orchestrator, gateway = live_europe_pmc_orchestrator(
        approval,
        transport,
        reference_year=started_at.year,
        throttle=throttle,
        backoff_wait_seconds=BACKOFF_WAIT_SECONDS,
        now=now,  # the approval is checked against the same clock that dated it
        full_text=cloud,
    )
    clock = monotonic()
    milestones: dict[str, float] = {}
    marks = sorted({max(1, round(target_contacts * share)) for share in MILESTONES})

    def progress(_outcome: object, contacts: int) -> None:
        for mark in marks:
            if contacts >= mark and str(mark) not in milestones:
                milestones[str(mark)] = round(monotonic() - clock, 1)

    try:
        result, stop_reason, pages = orchestrator.discover_europe_pmc_until(
            query,
            target_contacts=target_contacts,
            max_articles=max_articles,
            target_roles="corresponding",
            on_article=progress,
            concurrency=concurrency,
        )
    finally:
        for opened in (transport, cloud_transport):
            close = getattr(opened, "close", None)
            if callable(close):
                close()
    elapsed = round(monotonic() - clock, 1)
    statuses: dict[str, int] = {}
    for article in result.articles:
        statuses[article.status] = statuses.get(article.status, 0) + 1
    review: dict[str, int] = {}
    for contact in result.contacts_extracted:
        review[contact.outreach_eligibility] = review.get(contact.outreach_eligibility, 0) + 1
    licences: dict[str, int] = {}
    for contact in result.contacts_extracted:
        licences[contact.license_category] = licences.get(contact.license_category, 0) + 1
    reader = cloud or gateway  # the gateway that fetched the articles
    years: dict[str, int] = {}
    for article in result.articles:
        year = str(article.publication_year or "unknown")
        years[year] = years.get(year, 0) + 1
    summary: dict[str, object] = {
        "tenant": str(tenant),
        "source": "europe-pmc (live)",
        "full_text_source": full_text,
        "keyword": keyword,
        "europe_pmc_query": query,
        "window_months": months,
        "open_access_only": True,
        "author_role": "corresponding",
        "target_contacts": target_contacts,
        "max_articles": max_articles,
        "started_at_utc": started_at.isoformat(timespec="seconds"),
        "elapsed_seconds": elapsed,
        "seconds_to_contacts": milestones,
        "stop_reason": stop_reason,
        "search_pages": pages,
        "requests_made": gateway.requests_made + (cloud.requests_made if cloud else 0),
        "concurrency": reader.concurrency,
        "backoff": {
            "waits": reader.backoff_waits,
            "waited_seconds": round(reader.backoff_waited_seconds, 1),
            "wait_limit_seconds": BACKOFF_WAIT_SECONDS,
        },
        "hit_count_reported": result.hit_count_reported,
        "articles_examined": result.total_articles_scanned,
        "articles_with_full_text": result.articles_with_full_text,
        "article_outcomes": statuses,
        "articles_by_year": years,
        "contacts": len(result.contacts_extracted),
        "contacts_by_review_status": review,
        "contacts_by_licence": licences,
        "timings": timing_summary(timings),
    }
    data, withheld = workbook(
        result, keyword, summary, started_at.isoformat(timespec="seconds"), timings
    )
    summary["rows_withheld_formula_unsafe"] = withheld
    summary["output_bytes"] = len(data)
    return LiveRunOutput(summary, data, tuple(result.contacts_extracted))


def run(*, out: Path, **kwargs: Any) -> dict[str, object]:
    """``execute`` and write the workbook to ``out`` (never overwritten)."""
    if out.exists():
        raise FetchDenied("live_output_exists")
    output = execute(**kwargs)
    out.write_bytes(output.workbook)
    return output.summary


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    import os

    parser = argparse.ArgumentParser(prog="python -m emailmonitor.discovery.live_run")
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("--query", required=True)
    parser.add_argument("--months", type=int, default=24)
    parser.add_argument("--target-contacts", type=int, default=100)
    parser.add_argument("--max-articles", type=int, default=MAX_ARTICLES)
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--full-text", choices=["europe-pmc", "pmc-cloud"], default="europe-pmc")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        summary = run(
            tenant=args.tenant,
            keyword=args.query,
            months=args.months,
            target_contacts=args.target_contacts,
            max_articles=args.max_articles,
            concurrency=args.concurrency,
            full_text=args.full_text,
            out=args.out,
            env=os.environ if env is None else env,
        )
    except FetchDenied as error:
        print(json.dumps({"refused": str(error)}))
        return 2
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
