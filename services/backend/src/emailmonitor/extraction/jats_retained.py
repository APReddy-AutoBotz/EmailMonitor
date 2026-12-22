"""Typed retained Open Access JATS facts (OA-029, document 91).

The isolated parser's ``JatsObservation`` names the Europe PMC full-text URL as its
``url``. The retained record keeps that as ``canonical_url`` provenance and uses
the registered synthetic article path as its durable ``url``, exactly as the XML
route does. Only registered documents, their pinned digests and the lease binding
can produce a record; the database guard re-checks every one of these fields.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from pydantic import Field, model_validator

from emailmonitor.extraction.html import AuthorFact, Fact, MetadataValues
from emailmonitor.extraction.jats import JatsCandidateFact, JatsObservation
from emailmonitor.extraction.xml_retained import MAX_ENVELOPE, XmlBinding
from emailmonitor.sources.open_access_documents import BY_URL, OpenAccessDocument
from emailmonitor.sources.openaccess import (
    LicenseCategory,
    PmcIdentifier,
    license_category,
    open_access_url,
)
from emailmonitor.sources.pmc_cloud import pmc_cloud_pmcid

JatsReason = Literal["authors_truncated"]
FullTextProvider = Literal["europe-pmc", "pmc-cloud"]
# WP-1.5d: the exact live Europe PMC full-text URL, the same shape that
# ``live_open_access_document`` (migration 0029) accepts. A live record has no
# registered document: its URL is this one, provenance is the fetch-time digest. Since
# migration 0066 the same article may be read from the PMC Cloud Service instead.
LIVE_FULL_TEXT_URL = re.compile(
    r"https://www\.ebi\.ac\.uk/europepmc/webservices/rest/(PMC[0-9]{3,10})/fullTextXML"
)


def live_full_text_pmcid(url: object) -> str | None:
    """PMCID of an exact live full-text URL, else None. Registered fixture URLs never match."""
    if not isinstance(url, str) or url in BY_URL:
        return None
    match = LIVE_FULL_TEXT_URL.fullmatch(url)
    return match.group(1) if match else pmc_cloud_pmcid(url)


def live_provider(url: str) -> FullTextProvider:
    """The service a live full-text URL belongs to; the database guard checks the same."""
    return "pmc-cloud" if pmc_cloud_pmcid(url) is not None else "europe-pmc"


# Keywords are untrusted article text; the database guard enforces the same bound.
MAX_KEYWORD = 300


class RetainedJats(Fact):
    schema_version: Literal["1.0"] = "1.0"
    parser_version: Literal["open-access-jats-v2"] = "open-access-jats-v2"
    route: Literal["jats_xml"] = "jats_xml"
    full_text_provider: FullTextProvider = "europe-pmc"
    url: str = Field(max_length=2048)
    canonical_url: str = Field(max_length=2048)
    requested_identifier: PmcIdentifier
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    acquisition_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["observed", "no_contact", "partial", "unsupported"]
    reasons: list[JatsReason] = Field(default_factory=list, max_length=4)
    article_pmcid: str | None = Field(default=None, pattern=r"^PMC\d{1,12}$")
    keywords: list[Annotated[str, Field(max_length=MAX_KEYWORD)]] = Field(
        default_factory=list, max_length=50
    )
    license_url: str | None = Field(default=None, max_length=2048)
    # Owner decision 2026-11-19 ("allow but flag"): kept with the observation.
    license_category: LicenseCategory
    authors: list[AuthorFact] = Field(default_factory=list, max_length=100)
    candidates: list[JatsCandidateFact] = Field(default_factory=list, max_length=100)
    preferred_metadata: MetadataValues = Field(default_factory=MetadataValues)
    binding: XmlBinding
    excerpts_retained: bool
    isolation_profile: Literal["network-none-parser-v1"] = "network-none-parser-v1"
    identity_association_implemented: Literal[False] = False

    @model_validator(mode="after")
    def retained_integrity(self) -> RetainedJats:
        document = BY_URL.get(self.url)
        live = live_full_text_pmcid(self.url)
        if live is not None:
            # Live provenance: one URL, one fetch-time digest, the URL's own PMCID.
            if (
                self.canonical_url != self.url
                or self.full_text_provider != live_provider(self.url)
                or self.requested_identifier.value != live
                or self.acquisition_digest != self.content_digest
                or (self.article_pmcid is not None and self.article_pmcid != live)
                or self.license_category != license_category(self.license_url)
            ):
                raise ValueError("Live Open Access document provenance required")
        elif (
            document is None
            or self.full_text_provider != "europe-pmc"
            or self.canonical_url != document.canonical_url
            or self.requested_identifier != document.identifier
            or self.content_digest != document.content_digest
            or self.acquisition_digest != document.content_digest
            or (self.article_pmcid is not None and self.article_pmcid != document.pmcid)
            or self.license_category != license_category(self.license_url)
        ):
            raise ValueError("Registered Open Access document provenance required")
        if [a.position for a in self.authors] != list(range(1, len(self.authors) + 1)) or any(
            a.first != (a.position == 1) for a in self.authors
        ):
            raise ValueError("Observed author order required")
        positions = {a.position for a in self.authors}
        evidence = [e for a in self.authors for e in a.evidence]
        for candidate in self.candidates:
            if (
                len(set(candidate.author_positions)) != len(candidate.author_positions)
                or not set(candidate.author_positions) <= positions
                or (
                    self.excerpts_retained
                    and candidate.raw_address not in candidate.evidence.excerpt
                )
            ):
                raise ValueError("Retained JATS structural evidence required")
            evidence.append(candidate.evidence)
        if any(
            not e.locator
            or e.kind != "structured_metadata"
            or bool(e.excerpt) != self.excerpts_retained
            for e in evidence
        ):
            raise ValueError("Consistent retained JATS evidence required")
        if self.status == "unsupported":
            if self.authors or self.candidates:
                raise ValueError("Unsupported outcome cannot assert facts")
        elif not self.authors:
            raise ValueError("Supported outcome requires authors")
        if self.status in ("observed", "no_contact", "unsupported") and self.reasons:
            raise ValueError("Complete outcome cannot carry partial reasons")
        if self.status == "partial" and not self.reasons:
            raise ValueError("Partial outcome needs reasons")
        if self.status in ("observed", "no_contact") and (
            (self.status == "observed") != bool(self.candidates)
        ):
            raise ValueError("Complete outcome must agree with facts")
        return self


def retain_jats(
    observed: JatsObservation,
    document: OpenAccessDocument,
    binding: XmlBinding,
    excerpts: bool,
) -> RetainedJats:
    """Bind an isolated parse to its registered document and the current lease."""
    observed = JatsObservation.model_validate_json(observed.model_dump_json())
    if (
        BY_URL.get(document.source_url) != document
        or observed.requested_identifier != document.identifier
        or observed.content_digest != document.content_digest
        or observed.url != document.canonical_url
    ):
        raise ValueError("Registered Open Access document required")
    return _retain(observed, document.source_url, binding, excerpts)


def _retain(
    observed: JatsObservation,
    url: str,
    binding: XmlBinding,
    excerpts: bool,
    *,
    canonical_url: str | None = None,
    provider: FullTextProvider = "europe-pmc",
) -> RetainedJats:
    if observed.candidates and not observed.authors:
        raise ValueError("Addresses without observed authors cannot be retained")
    status: str = observed.status
    reasons: list[str] = []
    if observed.authors_truncated and status != "unsupported":
        status, reasons = "partial", ["authors_truncated"]
    record: dict[str, object] = {
        "url": url,
        "canonical_url": canonical_url or observed.url,
        "full_text_provider": provider,
        "requested_identifier": observed.requested_identifier.model_dump(mode="json"),
        "content_digest": observed.content_digest,
        "acquisition_digest": observed.content_digest,
        "status": status,
        "reasons": reasons,
        "article_pmcid": observed.article_pmcid,
        "keywords": [keyword[:MAX_KEYWORD] for keyword in observed.keywords],
        "license_url": observed.license_url,
        "license_category": license_category(observed.license_url),
        "authors": [a.model_dump(mode="json") for a in observed.authors],
        "candidates": [c.model_dump(mode="json") for c in observed.candidates],
        "preferred_metadata": {
            "title": observed.title,
            "journal": observed.journal,
            "publication_date": observed.publication_date,
            "doi": observed.doi,
        },
        "binding": binding.model_dump(mode="json"),
        "excerpts_retained": excerpts and bool(observed.authors or observed.candidates),
    }

    def strip(value: object) -> None:
        if isinstance(value, dict):
            if "excerpt" in value:
                value["excerpt"] = ""
            for child in value.values():
                strip(child)
        elif isinstance(value, list):
            for child in value:
                strip(child)

    if not excerpts:
        strip(record)
    result = RetainedJats.model_validate_json(json.dumps(record))
    if len(result.model_dump_json().encode()) > MAX_ENVELOPE:
        raise ValueError("Retained JATS envelope exceeds bounded ceiling")
    return result


def retain_live_jats(
    observed: JatsObservation,
    url: str,
    content_digest: str,
    binding: XmlBinding,
    excerpts: bool,
) -> RetainedJats:
    """Bind an isolated parse of a live full-text response to its URL and fetch digest.

    WP-1.5d option A. ``content_digest`` is the SHA-256 the live executor recorded
    over the exact bytes it fetched; the parser must report the same digest and the
    PMCID of ``url``. The database guard re-checks the URL, digest and tenant
    admission through ``live_open_access_document``.
    """
    observed = JatsObservation.model_validate_json(observed.model_dump_json())
    pmcid = live_full_text_pmcid(url)
    if (
        pmcid is None
        or observed.requested_identifier.value != pmcid
        # The parser names an article by its Europe PMC address, whichever service the
        # bytes came from. The record keeps the address they were really read from.
        or observed.url != open_access_url(observed.requested_identifier)
        or observed.content_digest != content_digest
    ):
        raise ValueError("Live Open Access document required")
    return _retain(observed, url, binding, excerpts, canonical_url=url, provider=live_provider(url))
