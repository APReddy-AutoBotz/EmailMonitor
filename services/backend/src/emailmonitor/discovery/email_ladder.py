"""Email resolution ladder per article (WP-2.3, NR-F05).

Steps, cheapest and most structured first; the ladder stops at the first step that
yields a corresponding-author address with evidence:

1. ``jats``: Europe PMC / PMC full-text JATS (``parse_jats_xml``);
2. ``pubmed_affiliation``: PubMed affiliation strings ("Electronic address: ...").
   These are **not** corresponding by default (WP-1.5a measured about a quarter on the
   wrong person): each is kept with reason ``affiliation_email_unconfirmed`` and the
   ladder continues. It is promoted to corresponding only when a later step (landing
   page or PDF) shows the same address as corresponding; JATS runs first, so a JATS
   corresponding address has already stopped the ladder;
3. ``landing_page``: the publisher landing page (``parse_citation_page``:
   ``citation_author_email``, correspondence ``mailto:`` blocks);
4. ``pdf``: the article PDF, parsed only by the isolated parser worker
   (``parse_pdf_contacts`` behind the PDF channel, EM-008).

The ladder itself never fetches or parses: each step is an injected callable, so
the request count of every step is visible and the PDF is requested only when the
earlier steps gave nothing usable. The PDF URL comes from the landing page
(``citation_pdf_url``) or the article record; it is never guessed.

No address is invented: an address is kept only when it appears verbatim in its
evidence excerpt, and only literal addresses produced by the parsers are used.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from emailmonitor.extraction.citation_meta import PageObservation
from emailmonitor.extraction.jats import JatsObservation
from emailmonitor.extraction.pdf_contacts import PdfContactObservation

Step = Literal["jats", "pubmed_affiliation", "landing_page", "pdf"]
STEPS: Final[tuple[Step, ...]] = ("jats", "pubmed_affiliation", "landing_page", "pdf")
ADDRESS: Final = re.compile(
    r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,63}$"
)
# PubMed may append an author's address to an affiliation this way. It does not say
# which author is corresponding, and the affiliation may belong to someone else.
ELECTRONIC: Final = re.compile(
    r"electronic address:\s*([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}[A-Za-z])", re.I
)
JATS_CORRESPONDING: Final = frozenset(
    {"corresp_xref", "corresp_initials", "corresp_name_proximity", "sole_corresponding_author"}
)
PAGE_CORRESPONDING: Final = frozenset({"correspondence_block_surname"})
PDF_CORRESPONDING: Final = frozenset({"pdf_correspondence_surname"})
UNCONFIRMED: Final = "affiliation_email_unconfirmed"


@dataclass(frozen=True)
class LadderContact:
    address: str
    step: Step
    evidence_url: str
    evidence_excerpt: str
    corresponding: bool
    author_position: int | None = None
    reason: str | None = None  # e.g. "affiliation_email_unconfirmed", "confirmed_by_pdf"

    def evidenced(self) -> bool:
        return bool(ADDRESS.fullmatch(self.address)) and (
            self.address.lower() in self.evidence_excerpt.lower()
        )


@dataclass(frozen=True)
class LadderArticle:
    pmcid: str | None = None
    pmid: str | None = None
    landing_url: str | None = None
    pdf_url: str | None = None


@dataclass(frozen=True)
class StepResult:
    contacts: tuple[LadderContact, ...] = ()
    requests: int = 0
    pdf_url: str | None = None  # only the landing page step may supply one
    outcome: str = "ok"  # e.g. "ok", "refused:robots_disallowed", "stopped:challenge_page"


@dataclass(frozen=True)
class LadderSteps:
    jats: Callable[[str], StepResult] | None = None
    pubmed_affiliation: Callable[[str], StepResult] | None = None
    landing_page: Callable[[str], StepResult] | None = None
    pdf: Callable[[str], StepResult] | None = None  # isolated parser worker only


@dataclass
class LadderResult:
    contacts: tuple[LadderContact, ...] = ()
    resolved_by: Step | None = None
    requests: dict[Step, int] = field(default_factory=dict)
    outcomes: dict[Step, str] = field(default_factory=dict)
    dropped_unevidenced: int = 0

    @property
    def total_requests(self) -> int:
        return sum(self.requests.values())


def _usable(contacts: Iterable[LadderContact]) -> tuple[list[LadderContact], int]:
    kept, dropped = [], 0
    for contact in contacts:
        if contact.evidenced():
            kept.append(contact)
        else:
            dropped += 1
    return kept, dropped


def resolve(article: LadderArticle, steps: LadderSteps) -> LadderResult:
    result = LadderResult()
    pdf_url = article.pdf_url
    fallback: list[LadderContact] = []
    for step in STEPS:
        call = getattr(steps, step)
        key = {
            "jats": article.pmcid,
            "pubmed_affiliation": article.pmid,
            "landing_page": article.landing_url,
            "pdf": pdf_url,
        }[step]
        if call is None or key is None:
            continue
        outcome: StepResult = call(key)
        result.requests[step] = outcome.requests
        result.outcomes[step] = outcome.outcome
        if step == "landing_page" and outcome.pdf_url and pdf_url is None:
            pdf_url = outcome.pdf_url
        kept, dropped = _usable(outcome.contacts)
        result.dropped_unevidenced += dropped
        corresponding = [c for c in kept if c.corresponding]
        if corresponding:
            confirmed = {c.address.lower() for c in corresponding}
            promoted = [
                replace(c, corresponding=True, reason=f"confirmed_by_{step}")
                for c in fallback
                if c.step == "pubmed_affiliation" and c.address.lower() in confirmed
            ]
            result.contacts = tuple(corresponding + promoted)
            result.resolved_by = step
            return result
        fallback.extend(kept)
    # No corresponding author anywhere: keep evidenced non-corresponding addresses for
    # review, from the first step that had any.
    if fallback:
        first = fallback[0].step
        result.contacts = tuple(c for c in fallback if c.step == first)
    return result


# Adapters from the existing parsers' observations. Each keeps the literal address
# and the parser's own excerpt as evidence.


def from_jats(observation: JatsObservation) -> tuple[LadderContact, ...]:
    return tuple(
        LadderContact(
            address=c.raw_address,
            step="jats",
            evidence_url=observation.url,
            evidence_excerpt=c.evidence.excerpt,
            corresponding=c.association_basis in JATS_CORRESPONDING,
            author_position=c.author_positions[0] if c.author_positions else None,
        )
        for c in observation.candidates
    )


def from_page(observation: PageObservation) -> tuple[LadderContact, ...]:
    url = observation.page_url or ""
    contacts = []
    for c in observation.candidates:
        position = c.author_positions[0] if c.author_positions else None
        corresponding = c.association_basis in PAGE_CORRESPONDING
        if c.association_basis == "highwire_author_sequence" and position is not None:
            # citation_author_email: corresponding only when it is the page's sole address.
            corresponding = len(observation.candidates) == 1
        contacts.append(
            LadderContact(
                c.raw_address, "landing_page", url, c.evidence.excerpt, corresponding, position
            )
        )
    return tuple(contacts)


def from_pdf(observation: PdfContactObservation, pdf_url: str) -> tuple[LadderContact, ...]:
    return tuple(
        LadderContact(
            address=c.raw_address,
            step="pdf",
            evidence_url=pdf_url,
            evidence_excerpt=c.excerpt,
            corresponding=c.association_basis in PDF_CORRESPONDING,
            author_position=c.author_position,
        )
        for c in observation.candidates
    )


def from_pubmed_affiliations(
    pmid: str, affiliations: Iterable[tuple[int, str]]
) -> tuple[LadderContact, ...]:
    """``(author_position, affiliation)`` pairs from a PubMed record (already fetched)."""
    url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    contacts = []
    for position, text in affiliations:
        for match in ELECTRONIC.finditer(text):
            address = match.group(1).rstrip(".")
            start = max(0, match.start() - 120)
            contacts.append(
                LadderContact(
                    address,
                    "pubmed_affiliation",
                    url,
                    text[start : match.end() + 20],
                    False,
                    position,
                    UNCONFIRMED,
                )
            )
    return tuple(contacts)
