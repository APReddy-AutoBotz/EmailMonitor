"""Landing-page step with Crossref (WP-2.3, owner decision 2026-12-09).

Replayed Crossref and publisher replies only; synthetic DOIs, hosts and addresses.
"""

from __future__ import annotations

from uuid import uuid4

from emailmonitor.discovery.email_ladder import LadderArticle, LadderSteps, resolve
from emailmonitor.discovery.landing_step import landing_link, landing_page_step
from emailmonitor.fetching.publisher_gateway import publisher_gateway
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.sources.scholarly_live import Crossref, ScholarlySource
from test_publisher_gateway import ALLOWLIST, CONTACT, HOST, ROBOTS, SECOND
from test_publisher_gateway import Replay as PageReplay
from test_scholarly_live import Replay, config

ORG = uuid4()
DOI = "10.5555/synthetic.0003"
LANDING = f"https://{HOST}/articles/3/"
ADDRESS = "ana.rivera@synthetic-lab.example"
PAGE = (
    b'<html><head><meta name="citation_title" content="Synthetic article">'
    b'<meta name="citation_author" content="Rivera, Ana">'
    b'<meta name="citation_author_email" content="' + ADDRESS.encode() + b'">'
    b'<meta name="citation_pdf_url" content="https://' + HOST.encode() + b'/articles/3.pdf">'
    b"</head><body></body></html>"
)


def work(landing: str | None) -> dict[str, object]:
    message: dict[str, object] = {"DOI": DOI, "title": ["Synthetic article"]}
    if landing is not None:
        message["resource"] = {"primary": {"URL": landing}}
    return {"message": message}


def crossref(*replies: tuple[int, object, float | None]) -> tuple[Crossref, Replay]:
    replay = Replay(*replies)
    return Crossref(config(ScholarlySource.CROSSREF), replay), replay


def test_crossref_link_then_page_gives_an_evidenced_contact() -> None:
    client, lookups = crossref((200, work(LANDING), None))
    link = landing_link(DOI, client)
    assert (link.url, link.requests, link.outcome) == (LANDING, 1, "ok")
    assert lookups.urls[0].startswith(f"https://api.crossref.org/works/{DOI}?mailto=")

    pages = PageReplay(frozenset({HOST}), ROBOTS, (200, "text/html", PAGE, None))
    policy = publisher_gateway(ORG, {HOST}, ALLOWLIST, CONTACT, None, transport=pages)
    result = resolve(
        LadderArticle(landing_url=link.url),
        LadderSteps(landing_page=landing_page_step(policy, ORG, sleep=lambda _: None)),
    )
    assert result.resolved_by == "landing_page"
    (contact,) = result.contacts
    assert contact.address == ADDRESS and contact.corresponding
    assert ADDRESS in contact.evidence_excerpt and contact.evidence_url == LANDING
    assert result.requests["landing_page"] == 2  # robots.txt and the page
    assert pages.urls == [f"https://{HOST}/robots.txt", LANDING]


def test_no_link_means_no_page_request() -> None:
    client, _ = crossref((200, work(None), None), (404, {}, None))
    assert landing_link(DOI, client).outcome == "no_landing_url"
    assert landing_link(DOI, client).outcome == "not_found"
    assert landing_link(None, client) == landing_link("", client)
    assert landing_link(None, client).requests == 0
    refused = landing_link("not-a-doi", client)
    assert refused.requests == 0 and refused.outcome == "crossref_doi_invalid"


def test_unapproved_or_off_list_host_is_refused_without_a_request() -> None:
    pages = PageReplay(frozenset({HOST}))
    policy = publisher_gateway(ORG, {HOST}, ALLOWLIST, CONTACT, None, transport=pages)
    step = landing_page_step(policy, ORG, sleep=lambda _: None)
    for url in (f"https://{SECOND}/articles/3/", "https://elsewhere.example.org/a/"):
        outcome = step(url)
        assert outcome.outcome == "refused:host_not_approved" and outcome.requests == 0
    assert pages.urls == []


def test_challenge_redirect_and_errors_are_reported_not_retried() -> None:
    pages = PageReplay(
        frozenset({HOST}),
        ROBOTS,
        FetchDenied("egress_redirect_refused"),
        (200, "text/html", b"<html>Just a moment...</html>", None),
        FetchDenied("egress_deadline_exceeded"),
    )
    policy = publisher_gateway(ORG, {HOST}, ALLOWLIST, CONTACT, None, transport=pages)
    step = landing_page_step(policy, ORG, sleep=lambda _: None)
    redirected = step(f"https://{HOST}/a/")
    assert redirected.outcome == "http_302" and redirected.requests == 2
    challenged = step(f"https://{HOST}/b/")
    assert challenged.outcome == "stopped:challenge_page" and challenged.contacts == ()
    assert step(f"https://{HOST}/c/").outcome == "refused:host_stopped"
    assert len(pages.urls) == 3

    failing = PageReplay(frozenset({HOST}), ROBOTS, FetchDenied("egress_deadline_exceeded"))
    policy = publisher_gateway(ORG, {HOST}, ALLOWLIST, CONTACT, None, transport=failing)
    timed_out = landing_page_step(policy, ORG, sleep=lambda _: None)(f"https://{HOST}/a/")
    assert timed_out.outcome == "refused:egress_deadline_exceeded" and timed_out.requests == 2
