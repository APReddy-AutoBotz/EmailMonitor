"""WP-1.5d-2: live Europe PMC JATS retention and the isolated parser gate (no network).

A live record has no registered document: its durable URL is the exact Europe PMC
``fullTextXML`` URL and its provenance is the SHA-256 the live executor recorded
over the fetched bytes. These checks cover the Python model; the database guard
(``live_open_access_document``, migration 0029) re-checks the same fields and the
tenant's admission in the SQL suites.
"""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

import pytest
from emailmonitor.config import Settings
from emailmonitor.extraction.jats import JatsObservation, parse_jats_xml
from emailmonitor.extraction.jats_retained import (
    RetainedJats,
    live_full_text_pmcid,
    retain_jats,
    retain_live_jats,
)
from emailmonitor.extraction.xml_retained import XmlBinding
from emailmonitor.fetching.safety import IsolationUnavailable
from emailmonitor.parsing.jats_channel import parse_isolated
from emailmonitor.parsing.jats_protocol import JatsExpectation
from emailmonitor.sources import open_access_documents as registry

PLOS = registry.BY_URL["https://synthetic.publisher.example/oa/PMC10293847.xml"]
DATA = registry.fixture_bytes(PLOS)
DIGEST = hashlib.sha256(DATA).hexdigest()
LIVE_URL = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{PLOS.identifier.value}/fullTextXML"
BINDING = XmlBinding(
    organization=uuid4(),
    job=uuid4(),
    item=uuid4(),
    generation=1,
    deletion_generation=1,
    policy_version=1,
    discovery_revision=1,
)


def observed() -> JatsObservation:
    return parse_jats_xml(DATA, PLOS.identifier)


def test_live_url_shape_is_exact() -> None:
    assert live_full_text_pmcid(LIVE_URL) == PLOS.identifier.value
    for url in (
        PLOS.source_url,  # a registered fixture path is never live
        LIVE_URL + "?x=1",
        LIVE_URL.replace("https://", "http://"),
        LIVE_URL.replace("www.ebi.ac.uk", "ebi.ac.uk"),
        LIVE_URL.replace("www.ebi.ac.uk", "www.ebi.ac.uk.example"),
        "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC12/fullTextXML",
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=x",
        "https://www.ebi.ac.uk/europepmc/webservices/rest/pmc10293847/fullTextXML",
        None,
        7,
    ):
        assert live_full_text_pmcid(url) is None


def test_live_record_binds_url_and_fetch_digest() -> None:
    value = retain_live_jats(observed(), LIVE_URL, DIGEST, BINDING, excerpts=True)
    assert value.url == value.canonical_url == LIVE_URL
    assert value.content_digest == value.acquisition_digest == DIGEST
    assert value.requested_identifier == PLOS.identifier
    assert value.candidates, "the synthetic article has a corresponding-author address"
    for candidate in value.candidates:
        assert candidate.raw_address in candidate.evidence.excerpt
    # Round trip, as commit_jats and the association readers do.
    assert RetainedJats.model_validate_json(value.model_dump_json()) == value


def test_live_record_without_excerpts_strips_them() -> None:
    value = retain_live_jats(observed(), LIVE_URL, DIGEST, BINDING, excerpts=False)
    assert not value.excerpts_retained
    assert all(not c.evidence.excerpt for c in value.candidates)


@pytest.mark.parametrize(
    "url,digest",
    [
        (PLOS.source_url, DIGEST),  # fixture path through the live door
        (LIVE_URL.replace("PMC10293847", "PMC10293848"), DIGEST),  # another PMCID
        (LIVE_URL, "0" * 64),  # digest that the parser did not see
        (LIVE_URL + "?a=b", DIGEST),
    ],
)
def test_live_retention_refuses_wrong_provenance(url: str, digest: str) -> None:
    with pytest.raises(ValueError):
        retain_live_jats(observed(), url, digest, BINDING, excerpts=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("canonical_url", PLOS.canonical_url + "x"),
        ("acquisition_digest", "1" * 64),
        ("content_digest", "1" * 64),
        ("article_pmcid", "PMC999"),
        ("requested_identifier", {"kind": "pmcid", "value": "PMC10293848"}),
    ],
)
def test_live_model_refuses_tampered_provenance(field: str, value: object) -> None:
    document = json.loads(
        retain_live_jats(observed(), LIVE_URL, DIGEST, BINDING, excerpts=True).model_dump_json()
    )
    document[field] = value
    with pytest.raises(ValueError):
        RetainedJats.model_validate_json(json.dumps(document))


def test_fixture_retention_is_unchanged() -> None:
    value = retain_jats(observed(), PLOS, BINDING, excerpts=True)
    assert value.url == PLOS.source_url
    assert value.canonical_url == PLOS.canonical_url
    # The registered canonical URL is the live full-text URL, so the same bytes give
    # the same facts either way; only the durable URL and its authority differ.
    assert PLOS.canonical_url == LIVE_URL
    live = retain_live_jats(observed(), LIVE_URL, DIGEST, BINDING, excerpts=True)
    assert live.model_dump(exclude={"url"}) == value.model_dump(exclude={"url"})


@pytest.mark.parametrize(
    "settings",
    [
        Settings(environment="production"),
        Settings(environment="development"),
        Settings(environment="test"),
    ],
)
def test_isolated_parser_refuses_without_fixture_or_live_configuration(
    settings: Settings,
) -> None:
    expected = JatsExpectation(requested_identifier=PLOS.identifier, content_digest=DIGEST)
    # Refused before any container command runs.
    with pytest.raises(IsolationUnavailable):
        parse_isolated(settings, DATA, expected)
