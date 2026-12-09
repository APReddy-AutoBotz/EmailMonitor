"""WP-2.1: live PubMed, OpenAlex, Crossref and Unpaywall connectors (no network).

Recorded-response replays run through the live code path (typed URL grammar,
``classify_url``, throttle, budget, back-off, stop) with an injected transport.
All replies are authored synthetic data: example DOIs under 10.5555, invented
titles, no real researcher data. None of the four hosts is in the egress proxy
allowlist; enabling one is the owner's decision.
"""

from __future__ import annotations

import json
import socket
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from emailmonitor.fetching.api_grammar import API_HOSTS, api_query
from emailmonitor.fetching.egress import EgressProxyTransport, scholarly_transport
from emailmonitor.fetching.safety import FetchDenied, SafeURL, classify_url
from emailmonitor.sources.europepmc_live import TransportReply
from emailmonitor.sources.policy import Operation
from emailmonitor.sources.scholarly_live import (
    Crossref,
    OpenAlex,
    PubMed,
    ScholarlyConfig,
    ScholarlySource,
    Unpaywall,
    scholarly_client,
)
from pydantic import ValidationError

KEY = "synthetic-key-0123456789"
CONTACT = "operator@example.org"
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Connector tests must not open network connections")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


class Replay:
    """Returns recorded replies in order and records every URL it was asked for."""

    def __init__(self, *replies: tuple[int, object, float | None]) -> None:
        self.replies = list(replies)
        self.urls: list[str] = []

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        assert operation is Operation.SEARCH
        self.urls.append(url.normalized)
        status, body, retry_after = self.replies.pop(0)
        raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
        return TransportReply(status, "application/json; charset=UTF-8", raw, 5, retry_after)


class Clock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


def config(source: ScholarlySource, **changes: Any) -> ScholarlyConfig:
    body: dict[str, Any] = {
        "source": source,
        "daily_budget": 100,
        "min_interval_seconds": 1.0,
        "contact_email": CONTACT,
    }
    if source in (ScholarlySource.PUBMED, ScholarlySource.OPENALEX):
        body["api_key"] = KEY
    body.update(changes)
    return ScholarlyConfig.model_validate(body)


PUBMED_SEARCH = {"esearchresult": {"count": "2", "idlist": ["40000001", "40000002"]}}
PUBMED_SUMMARY = {
    "result": {
        "uids": ["40000001", "40000002"],
        "40000001": {
            "title": "Synthetic cardiology study A",
            "fulljournalname": "Journal of Synthetic Medicine",
            "sortpubdate": "2026/11/02 00:00",
            "articleids": [
                {"idtype": "doi", "value": "10.5555/synthetic.0001"},
                {"idtype": "pmc", "value": "PMC9900001"},
            ],
        },
        "40000002": {"title": "Synthetic study B", "articleids": []},
    }
}
OPENALEX_PAGE = {
    "results": [
        {
            "doi": "https://doi.org/10.5555/synthetic.0002",
            "title": "Synthetic open access work",
            "publication_date": "2026-10-01",
            "ids": {"pmcid": "https://www.ncbi.nlm.nih.gov/pmc/articles/pmc9900002", "pmid": "x"},
            "primary_location": {"source": {"display_name": "Synthetic Reports"}},
        },
        "not-a-work",
    ]
}
CROSSREF_WORK = {
    "message": {
        "DOI": "10.5555/synthetic.0003",
        "title": ["Synthetic crossref title"],
        "container-title": ["Synthetic Letters"],
        "issued": {"date-parts": [[2026, 9, 15]]},
        "URL": "https://doi.org/10.5555/synthetic.0003",
        "resource": {"primary": {"URL": "https://journal.synthetic-publisher.example/articles/3/"}},
    }
}
UNPAYWALL_WORK = {
    "doi": "10.5555/synthetic.0004",
    "is_oa": True,
    "best_oa_location": {
        "url_for_landing_page": "https://synthetic.publisher.example/article-a.html",
        "url_for_pdf": "http://insecure.example/a.pdf",
        "host_type": "publisher",
        "license": "cc-by",
    },
}


def test_replays_parse_through_the_live_code_path() -> None:
    clock = Clock()
    pubmed_replay = Replay((200, PUBMED_SEARCH, None), (200, PUBMED_SUMMARY, None))
    pubmed = PubMed(config(ScholarlySource.PUBMED), pubmed_replay, clock=clock)
    ids = pubmed.search("myocardial infarction", retmax=5, mindate="2025/01", maxdate="2026/12")
    clock.value += 2
    hits = pubmed.summaries(ids)
    assert ids == ["40000001", "40000002"]
    assert hits[0].doi == "10.5555/synthetic.0001" and hits[0].pmcid == "PMC9900001"
    assert hits[1].doi is None and hits[1].pmcid is None
    assert all(
        u.startswith("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/") for u in pubmed_replay.urls
    )
    assert "api_key=" in pubmed_replay.urls[0] and "tool=emailmonitor" in pubmed_replay.urls[0]

    openalex = OpenAlex(config(ScholarlySource.OPENALEX), Replay((200, OPENALEX_PAGE, None)))
    [work] = openalex.search("crispr", per_page=10, from_date="2025-01-01")
    assert work.doi == "10.5555/synthetic.0002" and work.pmcid == "PMC9900002"
    assert work.pmid is None and work.journal == "Synthetic Reports"

    crossref = Crossref(config(ScholarlySource.CROSSREF), Replay((200, CROSSREF_WORK, None)))
    hit = crossref.work("https://doi.org/10.5555/SYNTHETIC.0003")
    assert hit is not None and hit.publication_date == "2026-09-15"
    assert hit.journal == "Synthetic Letters"
    assert hit.landing_url == "https://journal.synthetic-publisher.example/articles/3/"
    plain = {
        "message": {
            **CROSSREF_WORK["message"],
            "resource": {"primary": {"URL": "http://x.example/"}},
        }
    }
    insecure = Crossref(config(ScholarlySource.CROSSREF), Replay((200, plain, None)))
    assert (insecure.work("10.5555/synthetic.0003") or hit).landing_url is None

    replay = Replay((200, UNPAYWALL_WORK, None), (404, {}, None))
    unpaywall = Unpaywall(config(ScholarlySource.UNPAYWALL), replay, clock=clock)
    location = unpaywall.location("10.5555/synthetic.0004")
    assert location is not None and location.is_oa
    assert location.landing_url == "https://synthetic.publisher.example/article-a.html"
    assert location.pdf_url is None  # plain http is never offered as a link
    clock.value += 2
    assert unpaywall.location("10.5555/synthetic.0404") is None
    assert replay.urls[
        0
    ] == "https://api.unpaywall.org/v2/10.5555/synthetic.0004?email=" + CONTACT.replace("@", "%40")


@pytest.mark.parametrize("retry_after,expected", [(30.0, 30.0), (None, 1.0), (99999.0, 3600.0)])
def test_429_and_503_back_off_honouring_retry_after(
    retry_after: float | None, expected: float
) -> None:
    clock = Clock()
    replay = Replay((429, {}, retry_after), (503, {}, None), (200, CROSSREF_WORK, None))
    client = Crossref(config(ScholarlySource.CROSSREF), replay, clock=clock)
    with pytest.raises(FetchDenied, match="crossref_rate_limited"):
        client.work("10.5555/synthetic.0003")
    clock.value += expected - 0.01
    with pytest.raises(FetchDenied, match="crossref_backoff_active"):
        client.work("10.5555/synthetic.0003")
    assert len(replay.urls) == 1  # nothing sent during the pause
    clock.value += 0.02
    with pytest.raises(FetchDenied, match="crossref_rate_limited"):
        client.work("10.5555/synthetic.0003")
    clock.value += 1.0
    assert client.work("10.5555/synthetic.0003") is not None


@pytest.mark.parametrize("status", [401, 403])
def test_401_and_403_stop_the_source(status: int) -> None:
    clock = Clock()
    replay = Replay((status, {}, None))
    client = OpenAlex(config(ScholarlySource.OPENALEX), replay, clock=clock)
    with pytest.raises(FetchDenied, match="openalex_access_refused"):
        client.search("crispr")
    clock.value += 10_000
    with pytest.raises(FetchDenied, match="openalex_source_stopped"):
        client.search("crispr")
    assert client.stopped and len(replay.urls) == 1


def test_daily_budget_stops_until_the_next_utc_day() -> None:
    clock = Clock()
    day = [date(2026, 12, 8)]
    replay = Replay(*[(200, PUBMED_SEARCH, None)] * 3)
    client = PubMed(
        config(ScholarlySource.PUBMED, daily_budget=2), replay, clock=clock, today=lambda: day[0]
    )
    for _ in range(2):
        client.search("sepsis")
        clock.value += 2
    with pytest.raises(FetchDenied, match="pubmed_daily_budget_exhausted"):
        client.search("sepsis")
    assert len(replay.urls) == 2
    day[0] = date(2026, 12, 9)
    client.search("sepsis")
    assert client.requests_today == 1 and len(replay.urls) == 3


def test_configuration_bounds_and_secrets_never_shown() -> None:
    with pytest.raises(ValidationError, match="interval below"):
        config(ScholarlySource.PUBMED, api_key=None, min_interval_seconds=0.3)
    config(ScholarlySource.PUBMED, min_interval_seconds=0.2)  # 10 req/s ceiling with a key
    with pytest.raises(ValidationError, match="above the source cap"):
        config(ScholarlySource.UNPAYWALL, daily_budget=100_000)
    with pytest.raises(ValidationError, match="Contact address required"):
        config(ScholarlySource.CROSSREF, contact_email=None)
    with pytest.raises(ValidationError, match="takes no API key"):
        config(ScholarlySource.UNPAYWALL, api_key=KEY)
    configured = config(ScholarlySource.OPENALEX)
    client = scholarly_client(configured, Replay((500, {}, None)))
    with pytest.raises(FetchDenied) as refused:
        client.get_json("https://api.openalex.org/works?search=x&api_key=" + KEY)
    rendered = repr(configured) + str(configured) + repr(client) + str(refused.value)
    assert KEY not in rendered and CONTACT not in rendered
    assert json.loads(configured.model_dump_json())["api_key"] == "**********"


@pytest.mark.parametrize(
    "url",
    [
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=1",
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pmc&term=x&retmode=json",
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term=x",
        "https://api.openalex.org/works?search=a&search=b",
        "https://api.openalex.org/works?search=a&filter=institutions.id:I1",
        "https://api.openalex.org/authors?search=a",
        "https://api.crossref.org/works?query=a",
        "https://api.unpaywall.org/v2/10.5555/x?email=a@b.org&extra=1",
        "https://api.unpaywall.org/v2/10.5555/%3Cx%3E?email=a@b.org",
        "https://api.unpaywall.org/v2/10.5555/x?email=a@b.org#frag",
        "https://api.unpaywall.org:8443/v2/10.5555/x?email=a@b.org",
    ],
)
def test_grammar_refuses_anything_but_the_typed_requests(url: str) -> None:
    with pytest.raises(FetchDenied):
        classify_url(url, API_HOSTS)


@pytest.mark.parametrize(
    ("source", "url"),
    [
        (ScholarlySource.CROSSREF, "https://api.crossref.org/members/1"),
        (ScholarlySource.UNPAYWALL, "https://api.unpaywall.org/v2/10.5555/x"),
    ],
)
def test_client_refuses_untyped_paths_before_spending(source: ScholarlySource, url: str) -> None:
    replay = Replay((200, {}, None))
    client = scholarly_client(config(source), replay)
    with pytest.raises(FetchDenied, match="_request_denied"):
        client.get_json(url)
    assert replay.urls == []


def test_grammar_admits_only_its_own_host() -> None:
    assert api_query("api.openalex.org", "/works", "search=a")
    assert not api_query("www.ebi.ac.uk", "/works", "search=a")
    with pytest.raises(FetchDenied, match="host_denied"):
        classify_url("https://api.openalex.org/works?search=a", frozenset({"api.crossref.org"}))


def test_transports_are_single_host_and_the_hosts_are_not_enabled() -> None:
    built = scholarly_transport("http://egress-proxy:3128", "api.unpaywall.org")
    assert isinstance(built, EgressProxyTransport)
    assert built.allowed_hosts == frozenset({"api.unpaywall.org"})
    with pytest.raises(FetchDenied, match="egress_host_denied"):
        scholarly_transport("http://egress-proxy:3128", "example.org")
    with pytest.raises(FetchDenied, match="egress_proxy_unconfigured"):
        scholarly_transport(None, "api.crossref.org")
    allowlist = (ROOT / "deploy/compose/egress-proxy/allowlist.txt").read_text()
    # Owner decision 2026-12-09: Crossref only (landing pages); the other three stay off.
    listed = {line for line in allowlist.splitlines() if line and not line.startswith("#")}
    assert listed & API_HOSTS == {"api.crossref.org"}
