"""Bounded parser for Europe PMC ``resultType=core`` search records (WP-1.5a experiment).

Only the parts needed to compare affiliation-text addresses with full-text (JATS)
contacts are kept: identifiers and, per author, the name and the affiliation strings.
The response body is untrusted data: nothing in it is requested, followed or
interpreted as an instruction.
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ConfigDict, Field

from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.sources.europepmc_search import MAX_CORE_PAGE_SIZE, MAX_PAYLOAD_BYTES

MAX_AUTHORS = 300
MAX_AFFILIATIONS = 10
MAX_AFFILIATION_CHARS = 2000


class CoreAuthor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    position: int = Field(ge=1, le=MAX_AUTHORS)
    full_name: str | None = Field(default=None, max_length=300)
    first_name: str | None = Field(default=None, max_length=200)
    last_name: str | None = Field(default=None, max_length=200)
    affiliations: tuple[str, ...] = Field(default=(), max_length=MAX_AFFILIATIONS)


class CoreRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    pmcid: str | None = Field(default=None, pattern=r"^PMC\d{3,10}$")
    doi: str | None = Field(default=None, max_length=256)
    authors: tuple[CoreAuthor, ...] = Field(default=(), max_length=MAX_AUTHORS)


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:limit] if cleaned else None


def _affiliations(author: dict[str, object]) -> tuple[str, ...]:
    found: list[str] = []
    details = author.get("authorAffiliationDetailsList")
    items = details.get("authorAffiliation") if isinstance(details, dict) else None
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                text = _text(item.get("affiliation"), MAX_AFFILIATION_CHARS)
                if text and text not in found:
                    found.append(text)
    legacy = _text(author.get("affiliation"), MAX_AFFILIATION_CHARS)
    if legacy and legacy not in found:
        found.append(legacy)
    return tuple(found[:MAX_AFFILIATIONS])


def parse_core_records(data: bytes) -> tuple[CoreRecord, ...]:
    if len(data) > MAX_PAYLOAD_BYTES:
        raise FetchDenied("europe_pmc_search_payload_too_large")
    try:
        payload = json.loads(data.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise FetchDenied("invalid_europe_pmc_search_json") from None
    result_list = payload.get("resultList") if isinstance(payload, dict) else None
    results = result_list.get("result") if isinstance(result_list, dict) else None
    if not isinstance(results, list):
        raise FetchDenied("missing_europe_pmc_result_list")
    records: list[CoreRecord] = []
    for item in results[:MAX_CORE_PAGE_SIZE]:
        if not isinstance(item, dict):
            continue
        pmcid = _text(item.get("pmcid"), 16)
        pmcid = pmcid.upper() if pmcid else None
        if pmcid is not None and not pmcid[3:].isdigit():
            pmcid = None
        author_list = item.get("authorList")
        raw_authors = author_list.get("author") if isinstance(author_list, dict) else None
        authors: list[CoreAuthor] = []
        if isinstance(raw_authors, list):
            for index, raw in enumerate(raw_authors[:MAX_AUTHORS], start=1):
                if not isinstance(raw, dict):
                    continue
                authors.append(
                    CoreAuthor(
                        position=index,
                        full_name=_text(raw.get("fullName"), 300),
                        first_name=_text(raw.get("firstName"), 200),
                        last_name=_text(raw.get("lastName"), 200),
                        affiliations=_affiliations(raw),
                    )
                )
        records.append(
            CoreRecord(
                pmcid=pmcid if pmcid and 6 <= len(pmcid) <= 13 else None,
                doi=_text(item.get("doi"), 256),
                authors=tuple(authors),
            )
        )
    return tuple(records)
