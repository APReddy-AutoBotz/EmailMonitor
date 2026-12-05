"""WP-2.6 (NR-F08): blocked articles listed with links; dropped documents complete
them in the same job's export. End-to-end on synthetic fixtures, no network."""

from __future__ import annotations

from pathlib import Path

from pdf_fixture_builder import document

from emailmonitor.discovery.document_intake import extract_document
from emailmonitor.discovery.manual_fallback import (
    ArticleStatus,
    blocked_articles,
    complete_with_documents,
    job_export,
)

ROOT = Path(__file__).resolve().parents[3]
PLOS = (ROOT / "fixtures" / "jats" / "plos-sample.xml").read_bytes()
PLOS_DOI = "10.5555/oa.plos.3002145"
PDF_DOI = "10.5555/syn.pdf.1"


def pdf(doi: str, address: str = "ada.synthetic@lab.example") -> bytes:
    return document(
        [
            [
                (72.0, 720.0, 9.0, "Synthetic cardiac outcomes"),
                (72.0, 706.0, 9.0, f"https://doi.org/{doi}"),
                (72.0, 692.0, 9.0, f"Correspondence: Ada Synthetic, {address}"),
            ]
        ]
    )


STATUSES = [
    ArticleStatus("a-resolved", "Resolved", "10.5555/syn.ok", None, None, "resolved", 2),
    ArticleStatus(
        "a-challenge",
        "Blocked by a challenge page",
        PDF_DOI,
        "https://journals.publisher.example/doi/10.5555/syn.pdf.1",
        None,
        "stopped:challenge_page",
        0,
    ),
    ArticleStatus(
        "a-robots",
        "Refused by robots",
        PLOS_DOI,
        "https://journals.publisher.example/doi/10.5555/oa.plos.3002145",
        "https://journals.publisher.example/doi/pdf/10.5555/oa.plos.3002145",
        "refused:robots_disallowed",
        0,
    ),
    ArticleStatus("a-empty", "No address anywhere", None, None, None, "resolved", 0),
]


def test_blocked_articles_are_listed_with_known_links_only() -> None:
    blocked = blocked_articles(STATUSES)
    assert [b.key for b in blocked] == ["a-challenge", "a-robots", "a-empty"]
    challenge, robots, empty = blocked
    assert challenge.reason == "stopped:challenge_page"
    assert challenge.links == (
        f"https://doi.org/{PDF_DOI}",
        "https://journals.publisher.example/doi/10.5555/syn.pdf.1",
    )
    assert len(robots.links) == 3
    assert empty.links == () and empty.reason == "no_contact_found"


def test_dropped_documents_complete_blocked_articles_in_the_same_export() -> None:
    automatic = extract_document(
        pdf("10.5555/syn.ok", "b.synthetic@lab.example"),
        known_authors=["Ada Synthetic"],
        reference_year=2026,
    ).contacts
    assert automatic
    blocked = blocked_articles(STATUSES)
    outcome = complete_with_documents(
        blocked,
        [("saved-from-browser.pdf", pdf(PDF_DOI)), ("plos.xml", PLOS)],
        known_authors={"a-challenge": ["Ada Synthetic"]},
        reference_year=2026,
    )
    assert set(outcome.completed) == {"a-challenge", "a-robots"}  # matched by stated DOI
    assert [b.key for b in outcome.still_blocked] == ["a-empty"]
    assert outcome.unmatched_documents == [] and outcome.refused == {}
    rows = job_export(automatic, outcome)
    emails = [row.raw_email for row in rows]
    assert "b.synthetic@lab.example" in emails and "ada.synthetic@lab.example" in emails
    assert len(emails) == len(set(emails))
    manual = [c for contacts in outcome.completed.values() for c in contacts]
    assert all(c.source == "document" for c in manual)
    assert {c.doi for c in manual} == {PDF_DOI, PLOS_DOI}
    # Each address appears verbatim in its evidence.
    assert all(c.email.lower() in c.evidence_excerpt.lower() for c in manual)
    # Dropping the same files again adds nothing new to the export.
    again = complete_with_documents(
        blocked,
        [("again.pdf", pdf(PDF_DOI))],
        known_authors={"a-challenge": ["Ada Synthetic"]},
        reference_year=2026,
    )
    assert len(job_export(automatic, outcome)) == len(rows)
    assert again.completed.keys() == {"a-challenge"}


def test_documents_that_match_nothing_or_contradict_are_not_attached() -> None:
    blocked = blocked_articles(STATUSES)
    outcome = complete_with_documents(
        blocked,
        [
            ("unrelated.pdf", pdf("10.5555/not.in.this.job")),
            ("wrong-assignment.pdf", pdf("10.5555/not.in.this.job")),
            ("resolved-article.pdf", pdf("10.5555/syn.ok")),
            ("empty.pdf", b"   "),
        ],
        assignments={
            "wrong-assignment.pdf": "a-challenge",
            "resolved-article.pdf": "a-resolved",
        },
        reference_year=2026,
    )
    assert outcome.completed == {}
    assert outcome.unmatched_documents == ["unrelated.pdf"]
    assert outcome.refused == {
        "wrong-assignment.pdf": "document_doi_contradicts_article",
        "resolved-article.pdf": "assignment_not_a_blocked_article",
        "empty.pdf": "empty_document",
    }
    assert [b.key for b in outcome.still_blocked] == ["a-challenge", "a-robots", "a-empty"]


def test_assignment_completes_an_article_without_a_doi() -> None:
    blocked = blocked_articles(STATUSES)
    outcome = complete_with_documents(
        blocked,
        [("manual.pdf", pdf(PDF_DOI))],
        assignments={"manual.pdf": "a-empty"},
        known_authors={"a-empty": ["Ada Synthetic"]},
        reference_year=2026,
    )
    assert set(outcome.completed) == {"a-empty"}
