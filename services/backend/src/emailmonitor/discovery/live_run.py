"""Live Europe PMC keyword run for one tenant (WP-1.3).

Usage, inside an application container of the Compose deployment (document 95):

    python -m emailmonitor.discovery.live_run --tenant UUID --query "myocardial infarction" \
        --months 24 --max-results 100 --out /exports/run.xlsx

Controls, all checked before any network request:

* **Per-tenant flag, off by default.** ``EM_LIVE_EUROPE_PMC_TENANTS`` lists the
  tenant ids allowed to run live Europe PMC. Any other tenant is refused.
* **Owner approval reference** ``EM_LIVE_EUROPE_PMC_APPROVAL`` (the decision id) is
  required and becomes the connector's ``LiveSourceApproval`` (1 request/s,
  concurrency 1, raw retention 0 hours).
* **Egress only through the proxy** ``EM_EGRESS_PROXY`` via the production transport
  (WP-1.2); only ``www.ebi.ac.uk`` is reachable.

Pipeline: Europe PMC search (open-access articles first published in the window)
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
from uuid import UUID

from emailmonitor.discovery.openaccess_live import live_europe_pmc_orchestrator
from emailmonitor.discovery.openaccess_orchestrator import (
    MAX_RESULTS,
    DiscoveryFilters,
    DiscoveryResult,
    ExtractedAcademicContact,
)
from emailmonitor.fetching.egress import europe_pmc_transport
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.results.render import RenderDenied, safe_csv, xlsx_bytes
from emailmonitor.sources.europepmc_live import (
    EUROPE_PMC_MIN_INTERVAL_SECONDS,
    LiveApiLimits,
    LiveSourceApproval,
    ProtectedTransport,
    SourceThrottle,
)

APPROVAL_VALIDITY = timedelta(days=1)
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
        )

    def require_tenant(self, tenant: UUID) -> None:
        if tenant not in self.enabled_tenants:
            raise FetchDenied("live_source_not_enabled_for_tenant")

    def approval(self, now: datetime, max_articles: int) -> LiveSourceApproval:
        if not self.approval_reference:
            raise FetchDenied("live_source_approval_missing")
        return LiveSourceApproval(
            source="europe_pmc",
            purpose="academic_contact_research",
            permission_reference=self.approval_reference,
            valid_until=now + APPROVAL_VALIDITY,
            limits=LiveApiLimits(
                max_concurrent_requests=1,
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
    result: DiscoveryResult, keyword: str, summary: dict[str, object], found_at: str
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
    run = [["Field", "Value"]] + [[k, str(v)] for k, v in summary.items()]
    return (
        xlsx_bytes(
            [
                ("Contacts", [CONTACT_COLUMNS, *contacts]),
                ("Articles", [ARTICLE_COLUMNS, *articles]),
                ("Run", run),
            ]
        ),
        withheld + withheld_articles,
    )


def run(
    *,
    tenant: UUID,
    keyword: str,
    months: int,
    max_results: int,
    out: Path,
    env: Mapping[str, str],
    transport_factory: Callable[[str], ProtectedTransport] = europe_pmc_transport,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    throttle: SourceThrottle | None = None,
) -> dict[str, object]:
    config = LiveRunConfig.from_environment(env)
    config.require_tenant(tenant)  # before any network or file access
    if out.exists():
        raise FetchDenied("live_output_exists")
    if not 1 <= max_results <= MAX_RESULTS:
        raise FetchDenied("max_results_out_of_bounds")
    started_at = now()
    approval = config.approval(started_at, max_results)
    transport = transport_factory(config.proxy_url)
    orchestrator, gateway = live_europe_pmc_orchestrator(
        approval, transport, reference_year=started_at.year, throttle=throttle
    )
    query = window_query(keyword, started_at.date(), months)
    clock = time.monotonic()
    result = orchestrator.discover_and_extract(
        query,
        source="europe-pmc",
        max_results=max_results,
        target_roles="corresponding",
        filters=DiscoveryFilters(),
    )
    elapsed = round(time.monotonic() - clock, 1)
    statuses: dict[str, int] = {}
    for article in result.articles:
        statuses[article.status] = statuses.get(article.status, 0) + 1
    review: dict[str, int] = {}
    for contact in result.contacts_extracted:
        review[contact.outreach_eligibility] = review.get(contact.outreach_eligibility, 0) + 1
    summary: dict[str, object] = {
        "tenant": str(tenant),
        "source": "europe-pmc (live)",
        "keyword": keyword,
        "europe_pmc_query": query,
        "window_months": months,
        "open_access_only": True,
        "author_role": "corresponding",
        "started_at_utc": started_at.isoformat(timespec="seconds"),
        "elapsed_seconds": elapsed,
        "requests_made": gateway.requests_made,
        "hit_count_reported": result.hit_count_reported,
        "articles_examined": result.total_articles_scanned,
        "articles_with_full_text": result.articles_with_full_text,
        "article_outcomes": statuses,
        "contacts": len(result.contacts_extracted),
        "contacts_by_review_status": review,
        "source_errors": result.source_errors,
        "stop_reason": "single search page processed (max_results)",
    }
    data, withheld = workbook(result, keyword, summary, started_at.isoformat(timespec="seconds"))
    out.write_bytes(data)
    summary["rows_withheld_formula_unsafe"] = withheld
    summary["output_bytes"] = len(data)
    return summary


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    import os

    parser = argparse.ArgumentParser(prog="python -m emailmonitor.discovery.live_run")
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("--query", required=True)
    parser.add_argument("--months", type=int, default=24)
    parser.add_argument("--max-results", type=int, default=100)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        summary = run(
            tenant=args.tenant,
            keyword=args.query,
            months=args.months,
            max_results=args.max_results,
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
