"""Publisher page gateway (WP-2.3/2.4): approvals, allow list, policy and transport.

Replayed replies only; no socket is opened. Synthetic hosts and contact.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from emailmonitor.fetching.publisher_gateway import (
    REDIRECT_STATUS,
    TenantApprovedHosts,
    fetchable_hosts,
    publisher_gateway,
)
from emailmonitor.fetching.publisher_policy import (
    Admission,
    FetchResult,
    HostPolicyError,
    PublisherHostPolicy,
    Refusal,
)
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.sources.europepmc_live import TransportReply
from emailmonitor.sources.policy import Operation

ORG, OTHER = uuid4(), uuid4()
HOST = "journal.synthetic-publisher.example"
SECOND = "press.synthetic-publisher.example"
ALLOWLIST = frozenset({HOST, SECOND})
CONTACT = "mailto:operator@synthetic-operator.example"
PAGE = b"<html><head><meta name='citation_title' content='x'></head></html>"


class Replay:
    def __init__(self, hosts: frozenset[str], *replies: object) -> None:
        self.allowed_hosts = hosts
        self.replies = list(replies)
        self.urls: list[str] = []

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        assert operation is Operation.HTML and max_bytes == 2 * 1024 * 1024
        self.urls.append(url.normalized)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        assert isinstance(reply, tuple)
        status, media, body, retry = reply
        return TransportReply(status, media, body, 5, retry)


ROBOTS = (200, "text/plain", b"User-agent: *\nDisallow: /private/\n", None)


def gateway(replay: Replay, approved: frozenset[str] = frozenset({HOST})) -> PublisherHostPolicy:
    return publisher_gateway(ORG, approved, ALLOWLIST, CONTACT, None, transport=replay)


def test_only_hosts_both_approved_and_allowlisted_are_fetchable() -> None:
    assert fetchable_hosts({HOST, "other.example.org", "10.0.0.1", "BAD HOST"}, ALLOWLIST) == {HOST}
    approvals = TenantApprovedHosts(ORG, frozenset({HOST}))
    assert approvals.approved(ORG, HOST) and not approvals.approved(OTHER, HOST)
    with pytest.raises(FetchDenied, match="publisher_hosts_unavailable"):
        publisher_gateway(ORG, {"other.example.org"}, ALLOWLIST, CONTACT, "http://proxy:3128")
    with pytest.raises(HostPolicyError, match="contact"):
        publisher_gateway(ORG, {HOST}, ALLOWLIST, None, "http://proxy:3128")
    wide = Replay(ALLOWLIST)
    with pytest.raises(FetchDenied, match="publisher_transport_scope_denied"):
        gateway(wide)


def test_robots_then_page_through_the_transport() -> None:
    replay = Replay(frozenset({HOST}), ROBOTS, (200, "text/html", PAGE, None))
    policy = gateway(replay)
    result = policy.fetch(ORG, f"https://{HOST}/articles/1/", sleep=lambda _: None)
    assert isinstance(result, FetchResult) and result.body == PAGE
    assert replay.urls == [f"https://{HOST}/robots.txt", f"https://{HOST}/articles/1/"]
    refused = policy.fetch(ORG, f"https://{HOST}/private/a/", sleep=lambda _: None)
    assert refused == Admission(False, Refusal.ROBOTS_DISALLOWED)
    assert len(replay.urls) == 2


def test_other_tenant_unapproved_and_query_urls_never_reach_the_transport() -> None:
    replay = Replay(frozenset({HOST}), ROBOTS)
    policy = gateway(replay)
    assert policy.fetch(OTHER, f"https://{HOST}/articles/1/") == Admission(
        False, Refusal.HOST_NOT_APPROVED
    )
    assert policy.fetch(ORG, f"https://{SECOND}/articles/1/") == Admission(
        False, Refusal.HOST_NOT_APPROVED
    )
    assert replay.urls == []
    with pytest.raises(FetchDenied):
        policy.fetch(ORG, f"https://{HOST}/article?id=10.5555/x", sleep=lambda _: None)
    assert replay.urls == [f"https://{HOST}/robots.txt"]


def test_redirect_is_not_followed_and_challenge_or_403_stops_the_host() -> None:
    replay = Replay(
        frozenset({HOST}),
        ROBOTS,
        FetchDenied("egress_redirect_refused"),
        (200, "text/html", b"<html>Just a moment...</html>", None),
    )
    policy = gateway(replay)
    redirected = policy.fetch(ORG, f"https://{HOST}/a/", sleep=lambda _: None)
    assert isinstance(redirected, FetchResult) and redirected.status == REDIRECT_STATUS
    assert policy.stopped(ORG, HOST) is None
    policy.fetch(ORG, f"https://{HOST}/b/", sleep=lambda _: None)
    assert policy.stopped(ORG, HOST) == "challenge_page"
    assert policy.fetch(ORG, f"https://{HOST}/c/") == Admission(False, Refusal.HOST_STOPPED)

    forbidden = Replay(frozenset({HOST}), ROBOTS, (403, "text/html", b"", None))
    policy = gateway(forbidden)
    policy.fetch(ORG, f"https://{HOST}/a/", sleep=lambda _: None)
    assert policy.stopped(ORG, HOST) == "http_403"
    assert len(forbidden.urls) == 2


def test_retry_after_reaches_the_policy() -> None:
    replay = Replay(
        frozenset({HOST}),
        ROBOTS,
        (429, "text/html", b"", 7.0),
        (429, "text/html", b"", 7.0),
    )
    waits: list[float] = []
    policy = gateway(replay)
    policy.fetch(ORG, f"https://{HOST}/a/", sleep=waits.append)
    assert policy.stopped(ORG, HOST) is None
    policy.fetch(ORG, f"https://{HOST}/b/", sleep=waits.append)
    assert waits and waits[-1] >= 7.0
    assert policy.stopped(ORG, HOST) == "repeated_429"


def test_other_transport_errors_propagate() -> None:
    replay = Replay(frozenset({HOST}), ROBOTS, FetchDenied("egress_deadline_exceeded"))
    with pytest.raises(FetchDenied, match="egress_deadline_exceeded"):
        gateway(replay).fetch(ORG, f"https://{HOST}/a/", sleep=lambda _: None)
