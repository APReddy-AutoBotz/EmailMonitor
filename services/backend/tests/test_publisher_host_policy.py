"""WP-2.4 (NR-F06): publisher host policy on fixtures. No network is used."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from emailmonitor.fetching.publisher_policy import (
    Admission,
    FetchResult,
    HostApprovals,
    HostPolicyError,
    PublisherHostPolicy,
    Refusal,
    is_challenge,
    load_proxy_allowlist,
    normalise_host,
    user_agent,
)

ROOT = Path(__file__).resolve().parents[3]
HOST = "journals.publisher.example"
OTHER = "other.publisher.example"
ROBOTS = b"""User-agent: *
Disallow: /search
Crawl-delay: 5

User-agent: AuthorRelay
Disallow: /private/
Disallow: /search
"""
PAGE = b"<html><head><meta name='citation_title' content='Synthetic'></head></html>"
ROBOTS_OK = FetchResult(200, ROBOTS)
ALL_HOSTS = frozenset({HOST, OTHER})
CHALLENGE = (
    b"<html><title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x'></script>"
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Fixtures:
    def __init__(self, pages: dict[str, list[FetchResult]], robots: FetchResult) -> None:
        self.pages = pages
        self.robots = robots
        self.calls: list[str] = []

    def __call__(self, url: str) -> FetchResult:
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            return self.robots
        queue = self.pages.get(url)
        if not queue:
            raise AssertionError(f"Unexpected fetch {url}")
        return queue.pop(0) if len(queue) > 1 else queue[0]


def setup(
    pages: dict[str, list[FetchResult]] | None = None,
    robots: FetchResult = ROBOTS_OK,
    allowlist: frozenset[str] = ALL_HOSTS,
) -> tuple[PublisherHostPolicy, Fixtures, Clock, UUID, HostApprovals]:
    tenant, requester, admin = uuid4(), uuid4(), uuid4()
    approvals = HostApprovals()
    approvals.request(tenant, HOST, requester, "operator")
    approvals.approve(tenant, HOST, admin, "admin", "owner-decision-synthetic")
    fixtures = Fixtures(pages or {}, robots)
    clock = Clock()
    return (
        PublisherHostPolicy(approvals, allowlist, fixtures, clock=clock),
        fixtures,
        clock,
        tenant,
        approvals,
    )


def url(path: str, host: str = HOST) -> str:
    return f"https://{host}{path}"


def test_robots_disallow_is_honoured_for_the_product_token() -> None:
    policy, fixtures, _, tenant, _ = setup({url("/article/1"): [FetchResult(200, PAGE)]})
    assert policy.admit(tenant, url("/private/a")).refusal is Refusal.ROBOTS_DISALLOWED
    assert policy.admit(tenant, url("/search?q=x")).refusal is Refusal.ROBOTS_DISALLOWED
    assert policy.admit(tenant, url("/article/1")).admitted
    # robots.txt fetched once and cached; the disallowed pages were never fetched.
    assert fixtures.calls == [url("/robots.txt")]


@pytest.mark.parametrize(
    ("status", "allowed"), [(404, True), (410, True), (401, False), (403, False), (500, False)]
)
def test_unavailable_or_unreachable_robots(status: int, allowed: bool) -> None:
    policy, _, _, tenant, _ = setup(robots=FetchResult(status))
    admission = policy.admit(tenant, url("/article/1"))
    assert admission.admitted is allowed
    if not allowed:
        assert admission.refusal is Refusal.ROBOTS_DISALLOWED


def test_throttle_is_measured_and_never_below_crawl_delay() -> None:
    pages = {url(f"/article/{n}"): [FetchResult(200, PAGE)] for n in range(4)}
    star_only = b"User-agent: *\nCrawl-delay: 5\n"
    policy, _, clock, tenant, _ = setup(pages, robots=FetchResult(200, star_only))
    starts: list[float] = []
    for n in range(4):
        result = policy.fetch(tenant, url(f"/article/{n}"), sleep=clock.sleep)
        assert isinstance(result, FetchResult) and result.status == 200
        starts.append(clock.now)
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    assert gaps == [5.0, 5.0, 5.0]
    # Without Crawl-delay the default is one request per 2 s.
    policy, _, clock, tenant, _ = setup(
        pages={url("/a"): [FetchResult(200, PAGE)]}, robots=FetchResult(404)
    )
    policy.fetch(tenant, url("/a"), sleep=clock.sleep)
    assert policy.admit(tenant, url("/a")).wait_seconds == 2.0
    with pytest.raises(HostPolicyError):
        PublisherHostPolicy(
            HostApprovals(), frozenset(), lambda _: FetchResult(200), default_interval=1
        )


@pytest.mark.parametrize(
    "result",
    [
        FetchResult(403, CHALLENGE),
        FetchResult(503, CHALLENGE),
        FetchResult(200, b"<div class='g-recaptcha'></div>"),
        FetchResult(403, b"", {"cf-mitigated": "challenge"}),
    ],
)
def test_challenge_page_stops_the_host_without_retry(result: FetchResult) -> None:
    pages = {url("/article/1"): [result], url("/article/2"): [FetchResult(200, PAGE)]}
    policy, fixtures, clock, tenant, _ = setup(pages, robots=FetchResult(404))
    assert is_challenge(result) or result.status == 403
    first = policy.fetch(tenant, url("/article/1"), sleep=clock.sleep)
    assert isinstance(first, FetchResult)
    assert policy.stopped(tenant, HOST) in {"challenge_page", "http_403"}
    second = policy.fetch(tenant, url("/article/2"), sleep=clock.sleep)
    assert second == Admission(False, Refusal.HOST_STOPPED)
    assert fixtures.calls == [url("/robots.txt"), url("/article/1")]


@pytest.mark.parametrize("status", [401, 403])
def test_401_and_403_stop_the_host(status: int) -> None:
    pages = {url("/a"): [FetchResult(status)], url("/b"): [FetchResult(200, PAGE)]}
    policy, fixtures, clock, tenant, _ = setup(pages, robots=FetchResult(404))
    policy.fetch(tenant, url("/a"), sleep=clock.sleep)
    assert policy.stopped(tenant, HOST) == f"http_{status}"
    assert policy.admit(tenant, url("/b")).refusal is Refusal.HOST_STOPPED
    assert url("/b") not in fixtures.calls


@pytest.mark.parametrize(
    "location",
    [
        "https://idp.nature.com/authorize?response_type=cookie&client_id=grover",
        "https://login.publisher.example/",
        "https://synthetic.publisher.example/action/sso?redirectUri=%2Fa",
        "/user/login?destination=/a",
    ],
)
def test_redirect_to_an_identity_page_stops_the_host(location: str) -> None:
    pages = {
        url("/a"): [FetchResult(303, b"", {"Location": location})],
        url("/b"): [FetchResult(200, PAGE)],
    }
    policy, fixtures, clock, tenant, _ = setup(pages, robots=FetchResult(404))
    policy.fetch(tenant, url("/a"), sleep=clock.sleep)
    assert policy.stopped(tenant, HOST) == "identity_redirect"
    assert policy.admit(tenant, url("/b")).refusal is Refusal.HOST_STOPPED
    assert url("/b") not in fixtures.calls


def test_ordinary_redirect_does_not_stop_the_host() -> None:
    pages = {url("/a"): [FetchResult(301, b"", {"Location": url("/articles/a")})]}
    policy, _, clock, tenant, _ = setup(pages, robots=FetchResult(404))
    policy.fetch(tenant, url("/a"), sleep=clock.sleep)
    assert policy.stopped(tenant, HOST) is None


def test_one_429_backs_off_and_a_second_429_stops_the_host() -> None:
    pages = {
        url("/a"): [FetchResult(429, b"", {"Retry-After": "30"})],
        url("/b"): [FetchResult(200, PAGE)],
        url("/c"): [FetchResult(429)],
        url("/d"): [FetchResult(429)],
        url("/e"): [FetchResult(200, PAGE)],
    }
    policy, _, clock, tenant, _ = setup(pages, robots=FetchResult(404))
    policy.fetch(tenant, url("/a"), sleep=clock.sleep)
    assert policy.stopped(tenant, HOST) is None
    assert policy.admit(tenant, url("/b")).wait_seconds == 32.0
    policy.fetch(tenant, url("/b"), sleep=clock.sleep)  # success resets the count
    policy.fetch(tenant, url("/c"), sleep=clock.sleep)
    assert policy.stopped(tenant, HOST) is None
    policy.fetch(tenant, url("/d"), sleep=clock.sleep)
    assert policy.stopped(tenant, HOST) == "repeated_429"
    assert policy.admit(tenant, url("/e")).refusal is Refusal.HOST_STOPPED


def test_unapproved_host_is_never_fetched_by_policy_or_proxy() -> None:
    policy, fixtures, _, tenant, approvals = setup()
    # Not approved for this tenant: refused before robots.txt is fetched.
    assert policy.admit(tenant, url("/a", OTHER)).refusal is Refusal.HOST_NOT_APPROVED
    # Tenant A's approval does not admit tenant B.
    assert policy.admit(uuid4(), url("/a")).refusal is Refusal.HOST_NOT_APPROVED
    # Approved by the tenant but absent from the proxy allow list: refused as well.
    approvals.request(tenant, OTHER, uuid4(), "operator")
    approvals.approve(tenant, OTHER, uuid4(), "owner", "owner-decision-synthetic")
    narrow, narrow_calls, _, _, _ = setup(allowlist=frozenset({HOST}))
    narrow.approvals = approvals
    assert narrow.admit(tenant, url("/a", OTHER)).refusal is Refusal.HOST_NOT_IN_PROXY_ALLOWLIST
    assert fixtures.calls == [] and narrow_calls.calls == []
    # For page fetching, the shipped proxy allow list holds exactly the D2 publisher
    # hosts (owner, 2026-12-06) besides Europe PMC and Crossref (owner, 2026-12-09).
    # The service hosts on it (Jev, Microsoft 365; owner, 2026-12-12) are left out, and
    # no tenant can approve one; conditional and refused hosts are absent.
    shipped = load_proxy_allowlist(
        (ROOT / "deploy/compose/egress-proxy/allowlist.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert shipped == frozenset(
        {
            "www.ebi.ac.uk",
            "api.crossref.org",
            "bg.copernicus.org",
            "journals.plos.org",
            "www.beilstein-journals.org",
            "www.scielo.br",
        }
    )
    assert shipped.isdisjoint(
        {"www.mdpi.com", "peerj.com", "www.cureus.com", "www.frontiersin.org"}
    )


@pytest.mark.parametrize(
    "bad",
    [
        "http://journals.publisher.example/a",
        "https://journals.publisher.example:8443/a",
        "https://user@journals.publisher.example/a",
        "https://192.0.2.1/a",
        "https://[2001:db8::1]/a",
        "https://localhost/a",
        "ftp://journals.publisher.example/a",
    ],
)
def test_url_shape_refused(bad: str) -> None:
    policy, fixtures, _, tenant, _ = setup()
    assert policy.admit(tenant, bad).refusal in {Refusal.URL_SHAPE, Refusal.HOST_NOT_APPROVED}
    assert fixtures.calls == []


def test_approval_flow_roles_and_revocation() -> None:
    tenant, actor = uuid4(), uuid4()
    approvals = HostApprovals()
    with pytest.raises(HostPolicyError):
        approvals.request(tenant, HOST, actor, "viewer")
    approvals.request(tenant, HOST, actor, "operator")
    for role in ("operator", "reviewer", "viewer", "data_steward"):
        with pytest.raises(HostPolicyError):
            approvals.approve(tenant, HOST, actor, role, "ref")
    with pytest.raises(HostPolicyError):
        approvals.approve(uuid4(), HOST, actor, "owner", "ref")  # other tenant's request
    with pytest.raises(HostPolicyError):
        approvals.approve(tenant, HOST, actor, "owner", "")
    approvals.approve(tenant, HOST, actor, "owner", "owner-decision-synthetic")
    assert approvals.approved(tenant, HOST)
    approvals.revoke(tenant, HOST, "admin")
    assert not approvals.approved(tenant, HOST)
    with pytest.raises(HostPolicyError):
        approvals.approve(tenant, HOST, actor, "owner", "again")
    for host in ("*.publisher.example", "publisher", "a..b.example", "10.0.0.1"):
        with pytest.raises(HostPolicyError):
            normalise_host(host)
    assert normalise_host("Journals.Publisher.Example.") == HOST


def test_user_agent_needs_a_configured_contact() -> None:
    for contact in (None, "", "someone", "http://insecure.example/contact"):
        with pytest.raises(HostPolicyError):
            user_agent(contact)
    agent = user_agent("https://operator.example.test/contact")
    assert agent == (
        "AuthorRelay/0.1 (academic contact research; +https://operator.example.test/contact)"
    )


def test_service_hosts_can_never_be_approved_as_publisher_hosts() -> None:
    from emailmonitor.fetching.publisher_policy import HostPolicyError, normalise_host
    from emailmonitor.monitor.jev_transport import JEV_HOST
    from emailmonitor.reach.provider_hosts import MICROSOFT_HOSTS, SERVICE_ONLY_HOSTS
    from emailmonitor.sources.pmc_cloud import PMC_CLOUD_HOST

    assert JEV_HOST in SERVICE_ONLY_HOSTS and MICROSOFT_HOSTS <= SERVICE_ONLY_HOSTS
    assert PMC_CLOUD_HOST in SERVICE_ONLY_HOSTS
    for host in sorted(SERVICE_ONLY_HOSTS):
        with pytest.raises(HostPolicyError):
            normalise_host(host.upper() + ".")
