"""Bounded, versioned landing-page byte protocol for the network-none parser (doc 98 WP2).

Publisher HTML is untrusted input, so ``parse_citation_page`` runs in the same
network-none parser as JATS. A short canonical JSON header line names the page URL
and the SHA-256 of the bytes, then the exact raw bytes follow. No tenant,
credential or job authority enters the parser; the URL is provenance only and is
never requested there.
"""

from __future__ import annotations

import hashlib
import json
from typing import BinaryIO, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from emailmonitor.extraction.citation_meta import PageObservation, parse_citation_page

# The publisher gateway reads at most 2 MiB of a page (MAX_PAGE_BYTES).
MAX_BYTES = 2 * 1024 * 1024
MAX_HEADER = 2304
PREFIX = b'{"protocol":"page-input-v1",'


class PageExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    protocol: Literal["page-input-v1"] = "page-input-v1"
    page_url: str = Field(max_length=2048, pattern=r"^https://[a-z0-9.-]{1,253}/[!-~]*$")
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def fragment_free(self) -> PageExpectation:
        if "#" in self.page_url:
            raise ValueError("Fragment-free page URL required")
        return self

    def check_bytes(self, data: bytes) -> None:
        if (
            type(data) is not bytes
            or not 1 <= len(data) <= MAX_BYTES
            or hashlib.sha256(data).hexdigest() != self.content_digest
        ):
            raise ValueError("Bounded matching page provenance required")

    def check_observation(self, observed: PageObservation) -> None:
        if observed.page_url != self.page_url or observed.content_digest != self.content_digest:
            raise ValueError("Parser provenance mismatch")


def encode_header(expected: PageExpectation) -> bytes:
    return expected.model_dump_json().encode("ascii") + b"\n"


def encode_input(data: bytes, expected: PageExpectation) -> bytes:
    expected = PageExpectation.model_validate(expected.model_dump())
    expected.check_bytes(data)
    header = encode_header(expected)
    if len(header) > MAX_HEADER or not header.startswith(PREFIX):
        raise ValueError("Bounded page input header required")
    return header + data


def _strict_json(raw: str) -> object:
    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate parser field")
            result[key] = value
        return result

    def constant(value: str) -> None:
        raise ValueError("Invalid parser number")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def read_input(stream: BinaryIO) -> tuple[bytes, PageExpectation]:
    header = stream.readline(MAX_HEADER + 1)
    if len(header) > MAX_HEADER or not header.endswith(b"\n"):
        raise ValueError("Bounded page input header required")
    document = _strict_json(header.decode("ascii"))
    expected = PageExpectation.model_validate_json(json.dumps(document))
    if encode_header(expected) != header:
        raise ValueError("Canonical parser input header required")
    data = stream.read(MAX_BYTES + 1)
    expected.check_bytes(data)
    return data, expected


def parse_input(stream: BinaryIO) -> PageObservation:
    """Called only inside the parser after its isolation checks; pure testable protocol."""
    data, expected = read_input(stream)
    observed = parse_citation_page(data, expected.page_url)
    expected.check_observation(observed)
    return observed


def decode_output(output: bytes, data: bytes, expected: PageExpectation) -> PageObservation:
    """Worker side: accept only the exact envelope describing these bytes and this URL."""
    from emailmonitor.extraction.xml_retained import MAX_ENVELOPE

    expected = PageExpectation.model_validate(expected.model_dump())
    expected.check_bytes(data)
    if not output or len(output) > MAX_ENVELOPE:
        raise ValueError("Bounded parser output required")
    text = output.decode("utf-8")
    if not text.endswith("\n") or "\n" in text[:-1]:
        raise ValueError("Exact parser envelope required")
    document = _strict_json(text[:-1])
    if (
        not isinstance(document, dict)
        or set(document) != {"profile", "observation"}
        or document["profile"] != "network-none-parser-v1"
    ):
        raise ValueError("Registered parser profile required")
    observed = PageObservation.model_validate_json(json.dumps(document["observation"]))
    expected.check_observation(observed)
    return observed
