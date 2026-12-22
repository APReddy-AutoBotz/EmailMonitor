"""PMC Cloud Service trial (document 111). Synthetic replay only, no network."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

import pytest
from emailmonitor.discovery.live_run import FullTextSource, LiveRunOutput, execute
from emailmonitor.fetching.egress import RequestTiming, europe_pmc_transport, pmc_cloud_transport
from emailmonitor.fetching.europepmc import EuropePmcFixtureGateway, EuropePmcRequest
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.sources.europepmc_live import LiveApiLimits, SourceThrottle, TransportReply
from emailmonitor.sources.europepmc_search import EuropePmcSearchRequest
from emailmonitor.sources.openaccess import PmcIdentifier
from emailmonitor.sources.pmc_cloud import PMC_CLOUD_HOST, PmcCloudGateway
from emailmonitor.sources.policy import Operation
from test_europepmc_live import JATS, NOW, FakeClock, approval
from test_live_run import ENV, TENANT_A, TENANT_B, Factory
from test_live_run import NOW as RUN_NOW

ARTICLE = EuropePmcRequest(pmcid=PmcIdentifier(value="PMC10293847"))
URL = f"https://{PMC_CLOUD_HOST}/PMC10293847.1/PMC10293847.1.xml"
FIXTURES = EuropePmcFixtureGateway._FIXTURE_MAP
CLOUD_ENV = {**ENV, "EM_LIVE_PMC_CLOUD_APPROVAL": "owner-decision-2026-12-22"}


class CloudTransport:
    """The bucket: objects served with its generic media type, 404 for anything else."""

    def __init__(self, reply: TransportReply | None = None) -> None:
        self.reply = reply
        self.requests: list[SafeURL] = []
        self.proxies: list[str] = []

    def __call__(
        self,
        proxy_url: str,
        on_timing: Callable[[RequestTiming], None],
        *,
        max_connections: int,
    ) -> CloudTransport:
        self.proxies.append(proxy_url)
        return self

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        assert operation is Operation.XML
        self.requests.append(url)
        if self.reply is not None:
            return self.reply
        name = FIXTURES.get(url.path.split("/")[1].removesuffix(".1"))
        if name is None:
            return TransportReply(404, "application/xml", b"<Error/>", 5)
        return TransportReply(200, "binary/octet-stream", (JATS / name).read_bytes(), 10)


LIMITS = LiveApiLimits(
    max_concurrent_requests=1, min_request_interval_seconds=1, max_articles_per_job=100
)


def gateway(transport: CloudTransport, clock: FakeClock | None = None) -> PmcCloudGateway:
    clock = clock or FakeClock()
    return PmcCloudGateway(
        approval(source="pmc_cloud", limits=LIMITS),
        transport,
        throttle=SourceThrottle(1, clock=clock, sleep=clock.sleep),
        now=lambda: NOW,
        clock=clock,
    )


# ------------------------------------------------------------------ gateway


def test_only_the_typed_version_1_url_is_requested() -> None:
    transport = CloudTransport()
    response = gateway(transport).fetch(ARTICLE)
    assert [u.normalized for u in transport.requests] == [URL]
    assert response.request.url == URL and response.media_type == "application/xml"


def test_search_is_refused_because_its_host_is_not_approved_here() -> None:
    transport = CloudTransport()
    with pytest.raises(FetchDenied):
        gateway(transport).search(EuropePmcSearchRequest(query="x"))
    assert transport.requests == []


def test_an_approval_for_another_source_is_refused() -> None:
    with pytest.raises(FetchDenied, match="live_source_approval_invalid"):
        PmcCloudGateway(approval(), CloudTransport(), now=lambda: NOW)
    expired = approval(source="pmc_cloud", valid_until=NOW - timedelta(days=1))
    with pytest.raises(FetchDenied):
        PmcCloudGateway(expired, CloudTransport(), now=lambda: NOW).fetch(ARTICLE)


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (TransportReply(404, "application/xml", b"<Error/>", 1), "pmc_cloud_full_text_not_found"),
        (TransportReply(500, "application/xml", b"<Error/>", 1), "pmc_cloud_http_500"),
        (TransportReply(200, "text/html", b"<html>", 1), "invalid_media_type_not_xml"),
        (TransportReply(200, "binary/octet-stream", b"%PDF-1.7", 1), "invalid_media_type_not_xml"),
        (TransportReply(200, "binary/octet-stream", b"", 1), "invalid_media_type_not_xml"),
    ],
)
def test_unusable_replies_are_refused(reply: TransportReply, reason: str) -> None:
    with pytest.raises(FetchDenied, match=reason):
        gateway(CloudTransport(reply)).fetch(ARTICLE)


@pytest.mark.parametrize("status", [401, 403])
def test_access_refused_stops_the_source(status: int) -> None:
    transport = CloudTransport(TransportReply(status, "application/xml", b"<Error/>", 1))
    source = gateway(transport)
    with pytest.raises(FetchDenied, match="pmc_cloud_access_refused"):
        source.fetch(ARTICLE)
    with pytest.raises(FetchDenied, match="pmc_cloud_source_stopped"):
        source.fetch(ARTICLE)
    assert len(transport.requests) == 1


@pytest.mark.parametrize("status", [429, 503])
def test_rate_limit_starts_a_back_off(status: int) -> None:
    transport = CloudTransport(TransportReply(status, "application/xml", b"<Error/>", 1))
    source = gateway(transport)
    with pytest.raises(FetchDenied, match="pmc_cloud_rate_limited"):
        source.fetch(ARTICLE)
    with pytest.raises(FetchDenied, match="pmc_cloud_backoff_active"):
        source.fetch(ARTICLE)
    assert len(transport.requests) == 1


def test_requests_start_at_least_one_second_apart() -> None:
    clock = FakeClock()
    source = gateway(CloudTransport(), clock)
    source.fetch(ARTICLE)
    source.fetch(ARTICLE)
    assert sum(clock.slept) == pytest.approx(1.0)


def test_generic_media_type_is_accepted_for_this_host_only() -> None:
    cloud = pmc_cloud_transport("http://egress-proxy:3128")
    assert cloud.media_types.keys() == {Operation.XML}
    assert "binary/octet-stream" in cloud.media_types[Operation.XML]
    other = europe_pmc_transport("http://egress-proxy:3128")
    assert "binary/octet-stream" not in other.media_types[Operation.XML]
    with pytest.raises(FetchDenied, match="egress_proxy_unconfigured"):
        pmc_cloud_transport(None)


# ------------------------------------------------------------------ live run


def go(
    cloud: CloudTransport,
    factory: Factory,
    *,
    tenant: UUID = TENANT_A,
    env: dict[str, str] | None = None,
    full_text: FullTextSource = "pmc-cloud",
) -> LiveRunOutput:
    clock = FakeClock()
    return execute(
        tenant=tenant,
        keyword="myocardial infarction",
        months=24,
        target_contacts=100,
        max_articles=10,
        env=CLOUD_ENV if env is None else env,
        transport_factory=factory,
        now=lambda: RUN_NOW,
        throttle=SourceThrottle(1, clock=clock, sleep=clock.sleep),
        full_text=full_text,
        cloud_transport_factory=cloud,
        cloud_throttle=SourceThrottle(1, clock=clock, sleep=clock.sleep),
    )


def test_run_searches_europe_pmc_and_reads_articles_from_the_cloud_service() -> None:
    cloud, factory = CloudTransport(), Factory()
    output = go(cloud, factory)
    assert [op for _, op, _ in factory.transport.requests] == [Operation.SEARCH]
    assert {u.host for u in cloud.requests} == {PMC_CLOUD_HOST} and len(cloud.requests) == 2
    assert cloud.proxies == ["http://egress-proxy:3128"]
    assert output.summary["full_text_source"] == "pmc-cloud"
    assert output.summary["requests_made"] == 3
    # The evidence link names the address the article was really read from.
    assert output.contacts
    assert all(
        c.full_text_url and c.full_text_url.startswith(f"https://{PMC_CLOUD_HOST}/")
        for c in output.contacts
    )


def test_both_routes_give_the_same_contacts() -> None:
    old = go(CloudTransport(), Factory(), full_text="europe-pmc")
    new = go(CloudTransport(), Factory())
    assert old.summary["full_text_source"] == "europe-pmc"
    assert [(c.email, c.author_name, c.evidence_excerpt) for c in old.contacts] == [
        (c.email, c.author_name, c.evidence_excerpt) for c in new.contacts
    ]


def test_cloud_service_needs_its_own_approval_and_the_tenant_flag() -> None:
    cloud, factory = CloudTransport(), Factory()
    with pytest.raises(FetchDenied, match="live_source_approval_missing"):
        go(cloud, factory, env=ENV)
    with pytest.raises(FetchDenied, match="live_source_not_enabled_for_tenant"):
        go(cloud, factory, tenant=TENANT_B)
    assert cloud.proxies == [] and factory.proxies == []
    # Without the option nothing goes to the new host, even with the approval set.
    go(cloud, factory, full_text="europe-pmc")
    assert cloud.proxies == [] and cloud.requests == []


def test_a_refusing_cloud_service_ends_the_run() -> None:
    cloud = CloudTransport(TransportReply(403, "application/xml", b"<Error/>", 1))
    output = go(cloud, Factory())
    assert output.summary["stop_reason"] == "source_stopped"
    assert len(cloud.requests) == 1 and not output.contacts
