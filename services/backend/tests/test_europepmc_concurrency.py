"""WP-1.5a: Europe PMC concurrency 3 with automatic fall-back (owner decision 2026-12-05).

Synthetic transports only; no network.
"""

from __future__ import annotations

import json
import random
import threading
import time
from datetime import timedelta

import pytest
from emailmonitor.discovery.openaccess_live import live_europe_pmc_orchestrator
from emailmonitor.discovery.openaccess_orchestrator import DiscoveryResult
from emailmonitor.fetching.europepmc import EuropePmcRequest
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.sources.europepmc_live import (
    EUROPE_PMC_MAX_CONCURRENCY,
    EuropePmcLiveGateway,
    LiveApiLimits,
    SourceThrottle,
    TransportReply,
    TtfbWatch,
)
from emailmonitor.sources.openaccess import PmcIdentifier
from emailmonitor.sources.policy import Operation
from test_europepmc_live import NOW, FakeClock, ReplayTransport, approval, search_body

FIXTURE_PMCIDS = ["PMC10293847", "PMC1234567", "PMC887766", "PMC7700001"]


def limits(concurrency: int) -> LiveApiLimits:
    return LiveApiLimits(
        max_concurrent_requests=concurrency,
        min_request_interval_seconds=1.0,
        max_articles_per_job=100,
    )


class ThreadClock(FakeClock):
    """Fake monotonic clock shared by threads; sleeping advances it."""

    def __init__(self) -> None:
        super().__init__()
        self.lock = threading.Lock()

    def sleep(self, seconds: float) -> None:
        with self.lock:
            super().sleep(seconds)


class GatedTransport:
    """Holds every request open until released; records how many were open at once."""

    def __init__(self, clock: ThreadClock, reply: TransportReply | None = None) -> None:
        self.clock = clock
        self.reply = reply or TransportReply(404, "text/plain", b"not found", 5, ttfb_ms=5)
        self.lock = threading.Lock()
        self.open = 0
        self.peak = 0
        self.starts: list[float] = []
        self.release = threading.Event()

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        with self.lock:
            self.open += 1
            self.peak = max(self.peak, self.open)
            self.starts.append(self.clock())
        self.release.wait(5)
        with self.lock:
            self.open -= 1
        return self.reply


def run_parallel(gateway: EuropePmcLiveGateway, transport: GatedTransport, n: int) -> None:
    def one() -> None:
        try:
            gateway.fetch(EuropePmcRequest(pmcid=PmcIdentifier(value="PMC887766")))
        except FetchDenied:
            pass

    threads = [threading.Thread(target=one) for _ in range(n)]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and transport.open < min(n, transport_limit(gateway)):
        time.sleep(0.01)
    time.sleep(0.1)  # a fourth request would have started by now if it could
    transport.release.set()
    for thread in threads:
        thread.join(5)


def transport_limit(gateway: EuropePmcLiveGateway) -> int:
    final = gateway.concurrency["final"]
    assert isinstance(final, int)
    return final


# -------------------------------------------------------------------- limits


def test_live_limits_accept_up_to_three_and_refuse_more() -> None:
    for value in (1, 2, 3):
        assert limits(value).max_concurrent_requests == value
    assert EUROPE_PMC_MAX_CONCURRENCY == 3
    with pytest.raises(ValueError):
        limits(4)
    with pytest.raises(ValueError):
        limits(0)
    with pytest.raises(FetchDenied, match="throttle_concurrency_denied"):
        SourceThrottle(1.0, max_concurrent=4)


def test_throttle_cannot_exceed_the_approval() -> None:
    clock = ThreadClock()
    with pytest.raises(FetchDenied, match="throttle_concurrency_denied"):
        EuropePmcLiveGateway(
            approval(limits=limits(2)),
            GatedTransport(clock),
            throttle=SourceThrottle(1.0, max_concurrent=3, clock=clock, sleep=clock.sleep),
            now=lambda: NOW,
            clock=clock,
        )


# ------------------------------------------------------------- concurrency


def test_at_most_three_open_and_starts_at_least_one_second_apart() -> None:
    clock = ThreadClock()
    transport = GatedTransport(clock)
    gateway = EuropePmcLiveGateway(
        approval(limits=limits(3)),
        transport,
        throttle=SourceThrottle(1.0, max_concurrent=3, clock=clock, sleep=clock.sleep),
        now=lambda: NOW,
        clock=clock,
    )
    run_parallel(gateway, transport, 6)
    assert transport.peak == 3
    assert len(transport.starts) == 6
    # Six starts at least one (fake) second apart need at least five seconds.
    assert clock.t - 1000.0 >= 5.0 and clock.slept and min(clock.slept) > 0


def test_concurrency_one_keeps_one_request_open() -> None:
    clock = ThreadClock()
    transport = GatedTransport(clock)
    gateway = EuropePmcLiveGateway(
        approval(limits=limits(1)),
        transport,
        throttle=SourceThrottle(1.0, clock=clock, sleep=clock.sleep),
        now=lambda: NOW,
        clock=clock,
    )
    run_parallel(gateway, transport, 3)
    assert transport.peak == 1


@pytest.mark.parametrize("status", [429, 503])
def test_rate_limit_falls_back_to_one_for_the_rest_of_the_run(status: int) -> None:
    clock = ThreadClock()
    limited = ReplayTransport(default=TransportReply(status, "text/plain", b"", 5))
    throttle = SourceThrottle(1.0, max_concurrent=3, clock=clock, sleep=clock.sleep)
    gateway = EuropePmcLiveGateway(
        approval(limits=limits(3)), limited, throttle=throttle, now=lambda: NOW, clock=clock
    )
    with pytest.raises(FetchDenied, match="europe_pmc_rate_limited"):
        gateway.fetch(EuropePmcRequest(pmcid=PmcIdentifier(value="PMC887766")))
    assert throttle.limit == 1
    report = gateway.concurrency
    assert report["configured"] == 3 and report["final"] == 1
    assert report["fallback_reason"] == f"http_{status}"
    assert report["fallback_after_requests"] == 1
    # The limit never goes back up during the run.
    assert throttle.fall_back("again") is False and throttle.limit == 1


def test_ttfb_rule_baseline_is_the_first_twenty_requests() -> None:
    watch = TtfbWatch()
    assert not any(watch.observe(1000) for _ in range(20))
    assert watch.baseline_ms == 1000
    # Exactly +50 % is not "more than 50 %".
    assert not any(watch.observe(1500) for _ in range(20))
    assert watch.latest_median_ms == 1500
    fired = [watch.observe(1600) for _ in range(20)]
    assert fired[-1] is True and fired.index(True) == 9  # median of latest 20 crosses


def test_ttfb_rule_needs_twenty_requests_after_the_baseline() -> None:
    watch = TtfbWatch()
    for _ in range(20):
        watch.observe(100)
    assert not any(watch.observe(10_000) for _ in range(19))
    assert watch.observe(10_000) is True


def test_gateway_falls_back_when_time_to_first_byte_rises() -> None:
    clock = ThreadClock()
    replies = [TransportReply(404, "text/plain", b"", 5, ttfb_ms=9)] * 5  # ignored: not 200
    replies += [TransportReply(200, "application/json", search_body([]), 5, ttfb_ms=1000)] * 20
    replies += [TransportReply(200, "application/json", search_body([]), 5, ttfb_ms=2000)] * 20

    class Scripted(ReplayTransport):
        def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
            self.requests.append((url, operation, max_bytes))
            return replies[len(self.requests) - 1]

    throttle = SourceThrottle(1.0, max_concurrent=3, clock=clock, sleep=clock.sleep)
    gateway = EuropePmcLiveGateway(
        approval(limits=limits(3)), Scripted(), throttle=throttle, now=lambda: NOW, clock=clock
    )
    from emailmonitor.sources.europepmc_search import EuropePmcSearchRequest

    for index in range(45):
        try:
            gateway.search(EuropePmcSearchRequest(query="x"))
        except FetchDenied:
            assert index < 5
        if index < 44:
            assert throttle.limit == 3, index
    assert throttle.limit == 1
    report = gateway.concurrency
    assert report["fallback_reason"] == "ttfb_median_rise"
    assert report["ttfb_baseline_median_ms"] == 1000
    assert report["ttfb_latest_median_ms"] == 2000
    assert report["fallback_after_requests"] == 45


# --------------------------------------------------- order under concurrency


class JitterTransport(ReplayTransport):
    """Replays fixtures with random delays so fetches finish out of order."""

    def __init__(self, hits: list[dict[str, object]], seed: int) -> None:
        super().__init__(search=search_body(hits))
        self.random = random.Random(seed)
        self.lock = threading.Lock()

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        if operation is Operation.XML:
            with self.lock:
                delay = self.random.uniform(0, 0.03)
            time.sleep(delay)
        with self.lock:
            return super().get(url, operation, max_bytes)


def hits(n: int) -> list[dict[str, object]]:
    return [
        {
            "id": str(i),
            "source": "MED",
            "pmcid": FIXTURE_PMCIDS[i % len(FIXTURE_PMCIDS)],
            "doi": f"10.5555/jitter.{i}",
            "isOpenAccess": "Y",
            "inEPMC": "Y",
        }
        for i in range(n)
    ]


def discover(
    concurrency: int, seed: int, **kwargs: int
) -> tuple[tuple[DiscoveryResult, str, int], JitterTransport]:
    clock = ThreadClock()
    allowed = min(concurrency, 3)
    transport = JitterTransport(hits(12), seed)
    orchestrator, _ = live_europe_pmc_orchestrator(
        approval(valid_until=NOW + timedelta(days=30), limits=limits(3)),
        transport,
        reference_year=2026,
        throttle=SourceThrottle(1.0, max_concurrent=allowed, clock=clock, sleep=clock.sleep),
    )
    result = orchestrator.discover_europe_pmc_until(
        "x",
        target_contacts=kwargs.get("target_contacts", 1000),
        max_articles=kwargs.get("max_articles", 100),
        concurrency=concurrency,
    )
    return result, transport


def snapshot(result: tuple[DiscoveryResult, str, int]) -> str:
    discovered, stop, pages = result
    return json.dumps(
        {
            "articles": [a.model_dump(mode="json") for a in discovered.articles],
            "contacts": [c.model_dump(mode="json") for c in discovered.contacts_extracted],
            "stop": stop,
            "pages": pages,
        },
        sort_keys=True,
    )


@pytest.fixture(autouse=True)
def _approval_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The orchestrator builds its gateway with the real wall clock; pin it."""
    import emailmonitor.sources.europepmc_live as live_module

    original = live_module.EuropePmcLiveGateway.__init__

    def init(self: EuropePmcLiveGateway, *args: object, **kwargs: object) -> None:
        kwargs.setdefault("now", lambda: NOW)
        original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(live_module.EuropePmcLiveGateway, "__init__", init)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_concurrent_run_gives_the_same_result_as_sequential(seed: int) -> None:
    sequential, _ = discover(1, seed)
    parallel, _ = discover(3, seed)
    assert snapshot(parallel) == snapshot(sequential)


def test_stop_at_target_discards_prefetched_articles_in_order() -> None:
    sequential, _ = discover(1, 7, target_contacts=1)
    parallel, transport = discover(3, 7, target_contacts=1)
    assert snapshot(parallel) == snapshot(sequential)
    fetched = sum(1 for _, op, _ in transport.requests if op is Operation.XML)
    articles = len(sequential[0].articles)
    # At most concurrency - 1 fetches beyond the articles used.
    assert articles <= fetched <= articles + 2


def test_prefetch_never_exceeds_the_article_ceiling() -> None:
    _, transport = discover(3, 5, max_articles=2)
    assert sum(1 for _, op, _ in transport.requests if op is Operation.XML) == 2


def test_orchestrator_concurrency_is_bounded() -> None:
    with pytest.raises(FetchDenied, match="concurrency_out_of_bounds"):
        discover(4, 1)


# ------------------------------------------------------------------ back-off
# Live run 2026-12-05 (concurrency 3): a 429/503 on an article fetch started a
# back-off, the next search page was refused with ``europe_pmc_backoff_active`` and
# the uncaught refusal discarded every result of the run. A short back-off is now
# waited out (Retry-After honoured, nothing requested meanwhile); a longer one, or
# a source stop, ends the run with the results so far.


class ScriptedTransport(ReplayTransport):
    """Replays fixtures; the n-th request of a kind gets a scripted reply."""

    def __init__(
        self,
        hit_list: list[dict[str, object]],
        *,
        search_replies: dict[int, TransportReply] | None = None,
        xml_replies: dict[int, TransportReply] | None = None,
    ) -> None:
        super().__init__(search=search_body(hit_list))
        self.search_replies = search_replies or {}
        self.xml_replies = xml_replies or {}
        self.counts = {Operation.SEARCH: 0, Operation.XML: 0}

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        self.counts[operation] += 1
        scripted = (self.search_replies if operation is Operation.SEARCH else self.xml_replies).get(
            self.counts[operation]
        )
        if scripted is not None:
            self.requests.append((url, operation, max_bytes))
            return scripted
        return super().get(url, operation, max_bytes)


def limited(status: int, retry_after: float | None) -> TransportReply:
    return TransportReply(status, "text/plain", b"", 5, retry_after)


def backoff_gateway(
    transport: ReplayTransport, wait: float
) -> tuple[EuropePmcLiveGateway, ThreadClock]:
    clock = ThreadClock()
    return (
        EuropePmcLiveGateway(
            approval(limits=limits(3)),
            transport,
            throttle=SourceThrottle(1.0, max_concurrent=3, clock=clock, sleep=clock.sleep),
            now=lambda: NOW,
            clock=clock,
            sleep=clock.sleep,
            backoff_wait_seconds=wait,
        ),
        clock,
    )


ARTICLE = EuropePmcRequest(pmcid=PmcIdentifier(value="PMC10293847"))


def test_short_backoff_is_waited_out_then_requests_resume() -> None:
    transport = ScriptedTransport(hits(1), xml_replies={1: limited(503, 30.0)})
    gw, clock = backoff_gateway(transport, wait=120.0)
    with pytest.raises(FetchDenied, match="europe_pmc_rate_limited"):
        gw.fetch(ARTICLE)
    limited_at = clock.t
    gw.fetch(ARTICLE)  # waits 30 s, then the fixture is served
    assert clock.t - limited_at >= 30.0
    assert gw.backoff_waits == 1 and 29.0 <= gw.backoff_waited_seconds <= 30.0
    assert transport.counts[Operation.XML] == 2


def test_backoff_longer_than_the_wait_limit_refuses_without_a_request() -> None:
    transport = ScriptedTransport(hits(1), xml_replies={1: limited(429, 600.0)})
    gw, _ = backoff_gateway(transport, wait=120.0)
    with pytest.raises(FetchDenied, match="europe_pmc_rate_limited"):
        gw.fetch(ARTICLE)
    with pytest.raises(FetchDenied, match="europe_pmc_backoff_active"):
        gw.fetch(ARTICLE)
    assert transport.counts[Operation.XML] == 1 and gw.backoff_waits == 0


@pytest.mark.parametrize("wait", [-1.0, 300.5])
def test_backoff_wait_is_bounded(wait: float) -> None:
    with pytest.raises(FetchDenied, match="backoff_wait_out_of_bounds"):
        backoff_gateway(ReplayTransport(), wait=wait)


def run_with(
    transport: ScriptedTransport, *, wait: float, concurrency: int = 1
) -> tuple[DiscoveryResult, str, int]:
    clock = ThreadClock()
    orchestrator, _ = live_europe_pmc_orchestrator(
        approval(valid_until=NOW + timedelta(days=30), limits=limits(3)),
        transport,
        reference_year=2026,
        throttle=SourceThrottle(1.0, max_concurrent=concurrency, clock=clock, sleep=clock.sleep),
        backoff_wait_seconds=wait,
    )
    return orchestrator.discover_europe_pmc_until(
        "x", target_contacts=1000, max_articles=100, concurrency=concurrency
    )


@pytest.mark.parametrize("concurrency", [1, 3])
def test_long_backoff_on_an_article_ends_the_run_with_results_so_far(concurrency: int) -> None:
    transport = ScriptedTransport(hits(8), xml_replies={3: limited(503, 900.0)})
    result, stop, pages = run_with(transport, wait=120.0, concurrency=concurrency)
    assert stop == "source_backoff" and pages == 1
    statuses = [a.status for a in result.articles]
    # Two articles done, the limited one recorded as failed; nothing after it.
    assert len(statuses) == 3 and statuses[2] == "failed"
    assert result.articles[2].reason == "europe_pmc_rate_limited"
    assert not any(a.reason == "europe_pmc_backoff_active" for a in result.articles)


def test_short_backoff_on_an_article_does_not_stop_the_run() -> None:
    transport = ScriptedTransport(hits(4), xml_replies={2: limited(429, 20.0)})
    result, stop, _ = run_with(transport, wait=120.0)
    assert stop == "window_exhausted" and len(result.articles) == 4
    assert [a.reason for a in result.articles].count("europe_pmc_rate_limited") == 1


def test_refused_search_page_keeps_the_run_and_stops_cleanly() -> None:
    transport = ScriptedTransport(hits(4), search_replies={1: limited(503, 900.0)})
    result, stop, pages = run_with(transport, wait=120.0)
    assert (stop, pages, len(result.articles)) == ("source_backoff", 0, 0)
    assert transport.counts[Operation.SEARCH] == 1  # the retry was refused, not sent


def test_rate_limited_search_page_is_retried_once_after_the_backoff() -> None:
    transport = ScriptedTransport(hits(4), search_replies={1: limited(429, 10.0)})
    result, stop, pages = run_with(transport, wait=120.0)
    assert (stop, pages, len(result.articles)) == ("window_exhausted", 1, 4)
    assert transport.counts[Operation.SEARCH] == 2


def test_other_search_failures_also_keep_the_results() -> None:
    transport = ScriptedTransport(
        hits(4), search_replies={1: TransportReply(500, "text/plain", b"", 5)}
    )
    result, stop, pages = run_with(transport, wait=120.0)
    assert (stop, pages, len(result.articles)) == ("search_failed", 0, 0)
