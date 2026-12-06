"""Manual fallback for blocked articles (WP-2.6, NR-F08).

When the publisher path cannot read an article (host not approved, robots.txt,
401/403, repeated 429, a challenge page, or simply no address found), the job
lists the article with the links it already knows. The operator opens those links
in their own browser, saves the PDF or XML, and drops the files into the existing
document intake (``extract_document``, the same parsers as OA-024). The contacts
extracted there are added to the same job's export, marked ``source="document"``.

Matching a dropped file to a blocked article is explicit: by an operator-chosen
assignment, or by the DOI the document itself states. A document whose DOI
contradicts its assignment is refused; a document that matches no blocked article
is reported and adds nothing. Nothing here fetches, and links are never guessed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from emailmonitor.discovery.document_intake import MAX_DOCUMENT_BYTES, extract_document
from emailmonitor.discovery.openaccess_orchestrator import (
    ExtractedAcademicContact,
    normalize_doi,
)
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.results.outreach import ContactExportItem

MAX_DOCUMENTS: Final = 500


@dataclass(frozen=True)
class ArticleStatus:
    """What the automatic path learned about one article of a job."""

    key: str
    title: str | None
    doi: str | None
    landing_url: str | None
    pdf_url: str | None
    outcome: str  # e.g. "resolved", "refused:robots_disallowed", "stopped:challenge_page"
    contacts_found: int


@dataclass(frozen=True)
class BlockedArticle:
    key: str
    title: str | None
    doi: str | None
    links: tuple[str, ...]
    reason: str


@dataclass
class FallbackOutcome:
    completed: dict[str, tuple[ExtractedAcademicContact, ...]] = field(default_factory=dict)
    refused: dict[str, str] = field(default_factory=dict)
    unmatched_documents: list[str] = field(default_factory=list)
    still_blocked: list[BlockedArticle] = field(default_factory=list)


def blocked_articles(statuses: Iterable[ArticleStatus]) -> list[BlockedArticle]:
    """Articles to show the operator, each with only the links already known."""
    blocked = []
    for status in statuses:
        if status.outcome == "resolved" and status.contacts_found > 0:
            continue
        links = tuple(
            link
            for link in (
                f"https://doi.org/{status.doi}" if status.doi else None,
                status.landing_url,
                status.pdf_url,
            )
            if link
        )
        reason = status.outcome if status.outcome != "resolved" else "no_contact_found"
        blocked.append(BlockedArticle(status.key, status.title, status.doi, links, reason))
    return blocked


def complete_with_documents(
    blocked: Sequence[BlockedArticle],
    documents: Sequence[tuple[str, bytes]],
    *,
    assignments: Mapping[str, str] | None = None,
    known_authors: Mapping[str, Sequence[str]] | None = None,
    reference_year: int | None = None,
) -> FallbackOutcome:
    """Extract dropped documents and attach their contacts to blocked articles only."""
    if len(documents) > MAX_DOCUMENTS:
        raise FetchDenied("document_count_limit_exceeded")
    by_key = {article.key: article for article in blocked}
    by_doi = {normalize_doi(a.doi): a for a in blocked if a.doi and normalize_doi(a.doi)}
    assigned = dict(assignments or {})
    outcome = FallbackOutcome()
    done: dict[str, list[ExtractedAcademicContact]] = {}
    for name, data in documents:
        if name in assigned and assigned[name] not in by_key:
            outcome.refused[name] = "assignment_not_a_blocked_article"
            continue
        if len(data) > MAX_DOCUMENT_BYTES:
            outcome.refused[name] = "document_byte_limit_exceeded"
            continue
        target = by_key.get(assigned.get(name, ""))
        try:
            result = extract_document(
                data,
                known_authors=(known_authors or {}).get(target.key if target else "", ()),
                reference_year=reference_year,
            )
        except FetchDenied as exc:
            outcome.refused[name] = str(exc)[:200]
            continue
        stated = normalize_doi(result.doi) if result.doi else None
        if target is None:
            target = by_doi.get(stated) if stated else None
            if target is None:
                outcome.unmatched_documents.append(name)
                continue
        expected = normalize_doi(target.doi) if target.doi else None
        if stated and expected and stated != expected:
            outcome.refused[name] = "document_doi_contradicts_article"
            continue
        if result.contacts:
            done.setdefault(target.key, []).extend(result.contacts)
    outcome.completed = {key: tuple(contacts) for key, contacts in done.items()}
    outcome.still_blocked = [a for a in blocked if a.key not in outcome.completed]
    return outcome


def job_export(
    automatic: Sequence[ExtractedAcademicContact], outcome: FallbackOutcome
) -> list[ContactExportItem]:
    """The job's export: automatic contacts, then manual-fallback contacts, each once."""
    seen: set[str] = set()
    items: list[ContactExportItem] = []
    manual = [c for contacts in outcome.completed.values() for c in contacts]
    for contact in [*automatic, *manual]:
        if contact.contact_id in seen:
            continue
        seen.add(contact.contact_id)
        items.append(contact.to_export_item())
    return items
