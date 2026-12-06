"""WP-2.3 (NR-F05): email resolution ladder on synthetic fixtures, with request counts."""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path

import pytest
from emailmonitor.discovery import email_ladder
from emailmonitor.discovery.email_ladder import (
    LadderArticle,
    LadderContact,
    LadderSteps,
    StepResult,
    from_jats,
    from_page,
    from_pdf,
    from_pubmed_affiliations,
    resolve,
)
from emailmonitor.extraction.citation_meta import parse_citation_page
from emailmonitor.extraction.jats import parse_jats_xml
from emailmonitor.extraction.pdf_contacts import parse_pdf_contacts
from emailmonitor.sources.openaccess import PmcIdentifier
from pdf_fixture_builder import document

ROOT = Path(__file__).resolve().parents[3]
JATS = ROOT / "fixtures" / "jats"
PAGE = ROOT / "fixtures" / "publisher-html" / "highwire-article.html"
LANDING = "https://journal.publisher.example/sops/2026/0142"
EMPTY_PAGE = b"<html><head><meta name='citation_title' content='Synthetic'>" + (
    b"<meta name='citation_pdf_url' content='https://journal.publisher.example/a.pdf'>"
    b"</head><body><p>No contact here.</p></body></html>"
)
PDF_LINE = "Correspondence: Ada Synthetic, ada.synthetic@lab.example"


class Counter:
    def __init__(self) -> None:
        self.calls: dict[str, list[str]] = {}

    def wrap(self, step: str, fn: Callable[[str], StepResult]) -> Callable[[str], StepResult]:
        def call(key: str) -> StepResult:
            self.calls.setdefault(step, []).append(key)
            return fn(key)

        return call


def jats_step(name: str) -> Callable[[str], StepResult]:
    def run(pmcid: str) -> StepResult:
        data = (JATS / name).read_bytes()
        return StepResult(from_jats(parse_jats_xml(data, PmcIdentifier(value=pmcid))), 1)

    return run


def page_step(data: bytes) -> Callable[[str], StepResult]:
    def run(url: str) -> StepResult:
        observation = parse_citation_page(data, url)
        return StepResult(from_page(observation), 1, observation.pdf_url)

    return run


def pdf_step(lines: list[str]) -> Callable[[str], StepResult]:
    # Stands in for the isolated parser worker: same parser, supplied bytes.
    def run(url: str) -> StepResult:
        data = document([[(72.0, 720.0 - 14 * i, 9.0, t) for i, t in enumerate(lines)]])
        return StepResult(from_pdf(parse_pdf_contacts(data, ["Ada Synthetic"]), url), 1)

    return run


def test_jats_corresponding_author_stops_the_ladder() -> None:
    counter = Counter()
    steps = LadderSteps(
        jats=counter.wrap("jats", jats_step("plos-sample.xml")),
        landing_page=counter.wrap("landing_page", page_step(PAGE.read_bytes())),
        pdf=counter.wrap("pdf", pdf_step([PDF_LINE])),
    )
    result = resolve(LadderArticle(pmcid="PMC10293847", landing_url=LANDING), steps)
    assert result.resolved_by == "jats"
    assert result.contacts and all(c.corresponding for c in result.contacts)
    assert result.requests == {"jats": 1} and result.total_requests == 1
    assert set(counter.calls) == {"jats"}


def test_landing_page_email_means_the_pdf_is_never_fetched() -> None:
    counter = Counter()
    steps = LadderSteps(
        jats=counter.wrap("jats", jats_step("no-contact.xml")),
        landing_page=counter.wrap("landing_page", page_step(PAGE.read_bytes())),
        pdf=counter.wrap("pdf", pdf_step([PDF_LINE])),
    )
    result = resolve(LadderArticle(pmcid="PMC10293847", landing_url=LANDING), steps)
    assert result.resolved_by == "landing_page"
    assert [c.step for c in result.contacts] == ["landing_page"]
    assert result.requests == {"jats": 1, "landing_page": 1}
    # The page offered citation_pdf_url, but the PDF was not requested.
    assert "pdf" not in counter.calls


def test_pdf_is_the_last_step_and_uses_the_page_supplied_pdf_url() -> None:
    counter = Counter()
    steps = LadderSteps(
        jats=counter.wrap("jats", jats_step("no-contact.xml")),
        landing_page=counter.wrap("landing_page", page_step(EMPTY_PAGE)),
        pdf=counter.wrap("pdf", pdf_step([PDF_LINE])),
    )
    result = resolve(LadderArticle(pmcid="PMC10293847", landing_url=LANDING), steps)
    assert result.resolved_by == "pdf"
    assert counter.calls["pdf"] == ["https://journal.publisher.example/a.pdf"]
    assert [c.address for c in result.contacts] == ["ada.synthetic@lab.example"]
    assert result.requests == {"jats": 1, "landing_page": 1, "pdf": 1}


def test_no_pdf_url_means_no_pdf_request_and_refusals_are_recorded() -> None:
    counter = Counter()
    refused = StepResult((), 0, None, "refused:robots_disallowed")
    steps = LadderSteps(
        landing_page=counter.wrap("landing_page", lambda _: refused),
        pdf=counter.wrap("pdf", pdf_step([PDF_LINE])),
    )
    result = resolve(LadderArticle(landing_url=LANDING), steps)
    assert result.resolved_by is None and result.contacts == ()
    assert result.outcomes == {"landing_page": "refused:robots_disallowed"}
    assert "pdf" not in counter.calls  # never guessed from the landing URL


def pubmed(address: str) -> tuple[LadderContact, ...]:
    affiliations = [
        (1, "Department of Synthetic Studies, Example University, Exampletown."),
        (2, f"Example Institute, Exampletown. Electronic address: {address}."),
    ]
    return from_pubmed_affiliations("12345678", affiliations)


def pubmed_ladder(address: str, pdf: Callable[[str], StepResult]) -> tuple[Counter, LadderSteps]:
    counter = Counter()
    contacts = pubmed(address)
    return counter, LadderSteps(
        pubmed_affiliation=counter.wrap("pubmed_affiliation", lambda _: StepResult(contacts, 1)),
        landing_page=counter.wrap("landing_page", page_step(EMPTY_PAGE)),
        pdf=counter.wrap("pdf", pdf),
    )


def test_pubmed_electronic_address_is_unconfirmed_and_the_ladder_continues() -> None:
    contacts = pubmed("b.author@inst.example")
    assert [(c.address, c.author_position, c.corresponding, c.reason) for c in contacts] == [
        ("b.author@inst.example", 2, False, "affiliation_email_unconfirmed")
    ]
    counter, steps = pubmed_ladder("b.author@inst.example", lambda _: StepResult((), 1))
    result = resolve(LadderArticle(pmid="12345678", landing_url=LANDING), steps)
    # Not resolved by PubMed: the landing page and the page-supplied PDF were both tried.
    assert result.resolved_by is None
    assert counter.calls["landing_page"] == [LANDING]
    assert counter.calls["pdf"] == ["https://journal.publisher.example/a.pdf"]
    assert result.requests == {"pubmed_affiliation": 1, "landing_page": 1, "pdf": 1}
    # Kept for review, still unconfirmed.
    assert [(c.address, c.corresponding, c.reason) for c in result.contacts] == [
        ("b.author@inst.example", False, "affiliation_email_unconfirmed")
    ]


def test_pubmed_address_is_promoted_only_when_later_evidence_confirms_it() -> None:
    counter, steps = pubmed_ladder("ada.synthetic@lab.example", pdf_step([PDF_LINE]))
    result = resolve(LadderArticle(pmid="12345678", landing_url=LANDING), steps)
    assert result.resolved_by == "pdf"
    assert [(c.address, c.step, c.corresponding, c.reason) for c in result.contacts] == [
        ("ada.synthetic@lab.example", "pdf", True, None),
        ("ada.synthetic@lab.example", "pubmed_affiliation", True, "confirmed_by_pdf"),
    ]
    assert all(c.evidenced() for c in result.contacts)


def test_pubmed_address_is_not_promoted_by_a_different_corresponding_address() -> None:
    counter, steps = pubmed_ladder("b.author@inst.example", pdf_step([PDF_LINE]))
    result = resolve(LadderArticle(pmid="12345678", landing_url=LANDING), steps)
    assert result.resolved_by == "pdf"
    assert [(c.address, c.step) for c in result.contacts] == [("ada.synthetic@lab.example", "pdf")]


def test_non_corresponding_addresses_are_kept_for_review_after_all_steps() -> None:
    counter = Counter()
    steps = LadderSteps(
        jats=counter.wrap("jats", jats_step("biomed-sample.xml")),
        landing_page=counter.wrap("landing_page", page_step(EMPTY_PAGE)),
        pdf=counter.wrap("pdf", lambda _: StepResult((), 1)),
    )
    result = resolve(LadderArticle(pmcid="PMC10293847", landing_url=LANDING), steps)
    assert result.resolved_by is None
    assert result.contacts and {c.step for c in result.contacts} == {"jats"}
    assert not any(c.corresponding for c in result.contacts)
    assert result.total_requests == 3


@pytest.mark.parametrize(
    "contact",
    [
        LadderContact("made.up@lab.example", "landing_page", LANDING, "no address here", True),
        LadderContact("a.b@lab.example", "pdf", LANDING, "contact: a.b at lab.example", True),
        LadderContact("not-an-address", "jats", LANDING, "not-an-address", True),
    ],
)
def test_address_without_verbatim_evidence_is_dropped(contact: LadderContact) -> None:
    result = resolve(
        LadderArticle(landing_url=LANDING),
        LadderSteps(landing_page=lambda _: StepResult((contact,), 1)),
    )
    assert result.contacts == () and result.dropped_unevidenced == 1


def test_no_invented_addresses_across_fixtures() -> None:
    sources: list[tuple[bytes, tuple[LadderContact, ...]]] = []
    for name in ("plos-sample.xml", "biomed-sample.xml", "usher-base-editing.xml"):
        data = (JATS / name).read_bytes()
        try:
            observation = parse_jats_xml(data, PmcIdentifier(value="PMC10293847"))
        except Exception:  # noqa: BLE001 - fixture tied to another PMCID
            continue
        sources.append((data, from_jats(observation)))
    page = PAGE.read_bytes()
    sources.append((page, from_page(parse_citation_page(page, LANDING))))
    assert sum(len(c) for _, c in sources) >= 4
    for data, contacts in sources:
        text = data.decode("utf-8", errors="replace").lower()
        for contact in contacts:
            assert contact.address.lower() in text
            assert contact.evidenced()


def test_ladder_module_never_parses_pdfs_or_fetches() -> None:
    tree = ast.parse(Path(email_ladder.__file__).read_text(encoding="utf-8"))
    names = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom | ast.Import)
        for alias in node.names
    }
    assert "parse_pdf_contacts" not in names
    assert not names & {"socket", "httpx", "requests", "urllib", "http"}
