"""WP-1.2: production protected transport through the egress proxy.

A local fake proxy accepts ``CONNECT``, then terminates TLS itself with a
certificate from a throw-away test CA and plays the origin. No network beyond
127.0.0.1 is used. The real proxy's network rules are proven separately in
scripts/deploy/egress_acceptance.py (document 95).
"""

from __future__ import annotations

import datetime as dt
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from emailmonitor.fetching.egress import EgressProxy, EgressProxyTransport, RequestTiming
from emailmonitor.fetching.europepmc import HOSTS
from emailmonitor.fetching.safety import FetchDenied, SafeURL, classify_url
from emailmonitor.sources.europepmc_live import (
    EuropePmcLiveGateway,
    LiveApiLimits,
    LiveSourceApproval,
    SourceThrottle,
)
from emailmonitor.sources.europepmc_search import EuropePmcSearchRequest
from emailmonitor.sources.policy import Operation

ROOT = Path(__file__).resolve().parents[3]
HOST = "www.ebi.ac.uk"
SEARCH_URL = EuropePmcSearchRequest(query="myocardial infarction").plan_url()
XML_URL = f"https://{HOST}/europepmc/webservices/rest/PMC1234567/fullTextXML"


# --------------------------------------------------------------------- test PKI


def _name(common: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])


@dataclass
class Pki:
    ca_file: Path
    leaf: dict[str, tuple[Path, Path]]


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> Pki:
    base = tmp_path_factory.mktemp("pki")
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (
        x509.CertificateBuilder()
        .subject_name(_name("WP-1.2 test CA"))
        .issuer_name(_name("WP-1.2 test CA"))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    ca_file = base / "ca.pem"
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    leaf: dict[str, tuple[Path, Path]] = {}
    for host in (HOST, "wrong.example"):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (
            x509.CertificateBuilder()
            .subject_name(_name(host))
            .issuer_name(ca.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .sign(ca_key, hashes.SHA256())
        )
        cert_file, key_file = base / f"{host}.pem", base / f"{host}.key"
        cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_file.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        leaf[host] = (cert_file, key_file)
    return Pki(ca_file, leaf)


# ------------------------------------------------------------------ fake proxy


@dataclass
class FakeProxy:
    pki: Pki
    response: bytes = b""
    refuse: bool = False
    certificate_host: str = HOST
    stall: bool = False
    silent_close: bool = False
    keep_alive: bool = False
    responses: list[bytes] = field(default_factory=list)
    connects: list[str] = field(default_factory=list)
    requests: list[bytes] = field(default_factory=list)
    # Serve each client on its own thread and hold each reply for ``delay`` seconds.
    concurrent: bool = False
    delay: float = 0.0
    in_flight: int = 0
    peak_in_flight: int = 0
    tunnels_open: int = 0
    peak_tunnels: int = 0
    counter: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            if self.concurrent:
                threading.Thread(target=self._serve_one, args=(client,), daemon=True).start()
            else:
                self._serve_one(client)

    def _serve_one(self, client: socket.socket) -> None:
        with client:
            client.settimeout(5)
            with self.counter:
                self.tunnels_open += 1
                self.peak_tunnels = max(self.peak_tunnels, self.tunnels_open)
            try:
                self._handle(client)
            except (OSError, ssl.SSLError):
                pass
            finally:
                with self.counter:
                    self.tunnels_open -= 1

    def _handle(self, client: socket.socket) -> None:
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = client.recv(1)
            if not chunk:
                return
            head += chunk
        self.connects.append(head.split(b"\r\n", 1)[0].decode())
        if self.refuse:
            client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return
        client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cert, key = self.pki.leaf[self.certificate_host]
        context.load_cert_chain(cert, key)
        with context.wrap_socket(client, server_side=True) as tls:
            while True:
                request = b""
                while b"\r\n\r\n" not in request:
                    chunk = tls.recv(4096)
                    if not chunk:
                        return
                    request += chunk
                self.requests.append(request)
                if self.silent_close:
                    return
                if self.stall:
                    threading.Event().wait(3)
                    return
                if self.delay:
                    with self.counter:
                        self.in_flight += 1
                        self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
                    threading.Event().wait(self.delay)
                    with self.counter:
                        self.in_flight -= 1
                tls.sendall(self.responses.pop(0) if self.responses else self.response)
                if not self.keep_alive:
                    return

    def close(self) -> None:
        self.server.close()


@pytest.fixture
def proxy(pki: Pki) -> Iterator[FakeProxy]:
    fake = FakeProxy(pki)
    yield fake
    fake.close()


def transport(pki: Pki, proxy: FakeProxy, **kwargs: object) -> EgressProxyTransport:
    return EgressProxyTransport(
        EgressProxy("127.0.0.1", proxy.port),
        HOSTS,
        tls_context=ssl.create_default_context(cafile=str(pki.ca_file)),
        **kwargs,  # type: ignore[arg-type]
    )


def http(status: str, headers: dict[str, str], body: bytes = b"") -> bytes:
    lines = [f"HTTP/1.1 {status}"] + [f"{k}: {v}" for k, v in headers.items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def chunked(body: bytes, size: int = 7) -> bytes:
    out = b""
    for start in range(0, len(body), size):
        piece = body[start : start + size]
        out += f"{len(piece):x}\r\n".encode() + piece + b"\r\n"
    return out + b"0\r\n\r\n"


SEARCH_JSON = (ROOT / "fixtures" / "europepmc" / "search-crispr.json").read_bytes()


# ----------------------------------------------------------------------- tests


def test_search_is_tunnelled_through_the_proxy_with_verified_tls(
    pki: Pki, proxy: FakeProxy
) -> None:
    proxy.response = http(
        "200 OK",
        {"Content-Type": "application/json;charset=UTF-8", "Content-Length": str(len(SEARCH_JSON))},
        SEARCH_JSON,
    )
    url = classify_url(SEARCH_URL, HOSTS)
    reply = transport(pki, proxy).get(url, Operation.SEARCH, 1_000_000)
    assert reply.status_code == 200 and reply.body == SEARCH_JSON
    assert reply.media_type == "application/json"
    assert proxy.connects == [f"CONNECT {HOST}:443 HTTP/1.1"]
    request = proxy.requests[0].decode()
    assert request.startswith(f"GET {url.path} HTTP/1.1\r\n")
    assert f"Host: {HOST}\r\n" in request and "Accept-Encoding: identity" in request
    lowered = request.lower()
    assert "cookie" not in lowered and "authorization" not in lowered and "proxy-" not in lowered


def test_chunked_full_text_is_decoded(pki: Pki, proxy: FakeProxy) -> None:
    body = b"<?xml version='1.0'?><article>" + b"x" * 5000 + b"</article>"
    proxy.response = http(
        "200 OK", {"Content-Type": "application/xml", "Transfer-Encoding": "chunked"}, chunked(body)
    )
    reply = transport(pki, proxy).get(classify_url(XML_URL, HOSTS), Operation.XML, 1_000_000)
    assert reply.body == body and reply.media_type == "application/xml"


def test_host_outside_the_approved_set_is_refused_before_any_socket(
    pki: Pki, proxy: FakeProxy
) -> None:
    other = classify_url(
        "https://api.crossref.org/works/10.5555/x", frozenset({"api.crossref.org"})
    )
    with pytest.raises(FetchDenied, match="egress_host_denied"):
        transport(pki, proxy).get(other, Operation.SEARCH, 1000)
    forged = SafeURL("https://evil.example/x", HOST, "/x")
    with pytest.raises(FetchDenied, match="egress_url_denied"):
        transport(pki, proxy).get(forged, Operation.SEARCH, 1000)
    with pytest.raises(FetchDenied, match="egress_host_denied"):
        transport(pki, proxy).get(f"https://{HOST}/x", Operation.SEARCH, 1000)  # type: ignore[arg-type]
    assert proxy.connects == []


def test_proxy_refusal_stops_the_request(pki: Pki, proxy: FakeProxy) -> None:
    proxy.refuse = True
    with pytest.raises(FetchDenied, match="egress_proxy_refused"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)
    assert proxy.requests == []


@pytest.mark.parametrize(
    "location", ["https://evil.example/steal", f"https://{HOST}/elsewhere", "http://10.0.0.1/"]
)
def test_redirects_are_refused_and_never_followed(
    pki: Pki, proxy: FakeProxy, location: str
) -> None:
    proxy.response = http("302 Found", {"Location": location, "Content-Length": "0"})
    with pytest.raises(FetchDenied, match="egress_redirect_refused"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)
    assert len(proxy.connects) == 1


def test_oversized_declared_body_is_refused_before_reading(pki: Pki, proxy: FakeProxy) -> None:
    proxy.response = http("200 OK", {"Content-Type": "application/json", "Content-Length": "5000"})
    with pytest.raises(FetchDenied, match="egress_body_too_large"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 4999)


def test_oversized_chunked_body_is_refused(pki: Pki, proxy: FakeProxy) -> None:
    proxy.response = http(
        "200 OK",
        {"Content-Type": "application/json", "Transfer-Encoding": "chunked"},
        chunked(b"{" + b" " * 3000 + b"}", size=1000),
    )
    with pytest.raises(FetchDenied, match="egress_body_too_large"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 2000)


@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Type": "application/json", "Content-Length": "2", "Content-Encoding": "gzip"},
        {"Content-Type": "application/json"},
        {"Content-Type": "application/json", "Content-Length": "2", "Transfer-Encoding": "chunked"},
        {"Content-Type": "application/json", "Transfer-Encoding": "gzip, chunked"},
    ],
)
def test_unsupported_framing_or_encoding_is_refused(
    pki: Pki, proxy: FakeProxy, headers: dict[str, str]
) -> None:
    proxy.response = http("200 OK", headers, b"{}")
    with pytest.raises(FetchDenied, match="egress_(compressed_response|response_framing)_denied"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)


def test_wrong_media_type_on_success_is_refused(pki: Pki, proxy: FakeProxy) -> None:
    proxy.response = http("200 OK", {"Content-Type": "text/html", "Content-Length": "2"}, b"<>")
    with pytest.raises(FetchDenied, match="egress_media_type_denied"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)


def test_certificate_for_another_host_is_refused(pki: Pki, proxy: FakeProxy) -> None:
    """A proxy (or anything on the path) presenting another name cannot read the request."""
    proxy.certificate_host = "wrong.example"
    with pytest.raises(FetchDenied, match="egress_tls_denied"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)
    assert proxy.requests == []


def test_untrusted_ca_is_refused(pki: Pki, proxy: FakeProxy) -> None:
    proxy.response = http(
        "200 OK", {"Content-Type": "application/json", "Content-Length": "2"}, b"{}"
    )
    system_trust = EgressProxyTransport(EgressProxy("127.0.0.1", proxy.port), HOSTS)
    with pytest.raises(FetchDenied, match="egress_tls_denied"):
        system_trust.get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)


def test_stalled_origin_is_bounded_by_the_deadline(pki: Pki, proxy: FakeProxy) -> None:
    proxy.stall = True
    with pytest.raises(FetchDenied, match="egress_deadline_exceeded"):
        transport(pki, proxy, deadline_seconds=1.0).get(
            classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000
        )


def test_tunnel_closed_before_any_reply_is_reported_as_no_response(
    pki: Pki, proxy: FakeProxy
) -> None:
    """Live finding 2026-12-05: Squid closes an idle tunnel after its read limit
    while the origin has sent nothing; that is not a framing error."""
    proxy.silent_close = True
    with pytest.raises(FetchDenied, match="egress_no_response"):
        transport(pki, proxy).get(classify_url(XML_URL, HOSTS), Operation.XML, 1000)


@pytest.mark.parametrize(
    "response",
    [
        http("200 OK", {"Content-Type": "application/xml", "Content-Length": "100"}, b"<a>"),
        http(
            "200 OK",
            {"Content-Type": "application/xml", "Transfer-Encoding": "chunked"},
            chunked(b"<article>" * 20)[:-5],
        ),
    ],
)
def test_body_cut_off_before_its_end_is_truncated(
    pki: Pki, proxy: FakeProxy, response: bytes
) -> None:
    proxy.response = response
    with pytest.raises(FetchDenied, match="egress_response_truncated"):
        transport(pki, proxy).get(classify_url(XML_URL, HOSTS), Operation.XML, 10_000)


def test_oversized_headers_are_refused(pki: Pki, proxy: FakeProxy) -> None:
    proxy.response = http("200 OK", {"X-Pad": "a" * 20_000, "Content-Length": "0"})
    with pytest.raises(FetchDenied, match="egress_headers_too_large"):
        transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)


def test_rate_limit_reply_carries_retry_after(pki: Pki, proxy: FakeProxy) -> None:
    proxy.response = http("429 Too Many Requests", {"Retry-After": "120", "Content-Length": "0"})
    reply = transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)
    assert reply.status_code == 429 and reply.retry_after_seconds == 120.0


def test_environment_proxy_variables_are_ignored(
    pki: Pki, proxy: FakeProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://203.0.113.9:9")
    monkeypatch.setenv("https_proxy", "http://203.0.113.9:9")
    proxy.response = http(
        "200 OK", {"Content-Type": "application/json", "Content-Length": "2"}, b"{}"
    )
    transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)
    assert len(proxy.connects) == 1


@pytest.mark.parametrize(
    "value",
    [
        "https://egress-proxy:3128",
        "http://user:pw@egress-proxy:3128",
        "http://egress-proxy",
        "http://egress-proxy:3128/path",
        "http://egress-proxy:3128?x=1",
        "http://EGRESS PROXY:3128",
    ],
)
def test_proxy_configuration_is_strict(value: str) -> None:
    with pytest.raises(FetchDenied, match="egress_proxy_config_denied"):
        EgressProxy.from_url(value)
    assert EgressProxy.from_url("http://egress-proxy:3128") == EgressProxy("egress-proxy", 3128)


def test_tls_verification_cannot_be_disabled() -> None:
    weak = ssl.create_default_context()
    weak.check_hostname = False
    weak.verify_mode = ssl.CERT_NONE
    with pytest.raises(FetchDenied, match="tls_verification_required"):
        EgressProxyTransport(EgressProxy("egress-proxy", 3128), HOSTS, tls_context=weak)


def test_europe_pmc_gateway_runs_over_the_proxy_transport(pki: Pki, proxy: FakeProxy) -> None:
    """The existing live connector, unchanged, on top of the production transport."""
    proxy.response = http(
        "200 OK",
        {"Content-Type": "application/json", "Transfer-Encoding": "chunked"},
        chunked(SEARCH_JSON, size=4096),
    )
    now = datetime(2026, 12, 5, tzinfo=dt.UTC)
    approval = LiveSourceApproval(
        source="europe_pmc",
        purpose="academic_contact_research",
        permission_reference="owner-decision-2026-11-19",
        valid_until=now + timedelta(days=30),
        limits=LiveApiLimits(
            max_concurrent_requests=1, min_request_interval_seconds=1.0, max_articles_per_job=10
        ),
    )
    clock: Callable[[], float] = lambda: 0.0  # noqa: E731
    gateway = EuropePmcLiveGateway(
        approval,
        transport(pki, proxy),
        throttle=SourceThrottle(1.0, clock=clock, sleep=lambda _: None),
        now=lambda: now,
    )
    page = gateway.search(EuropePmcSearchRequest(query="myocardial infarction"))
    assert page.hits and gateway.requests_made == 1
    assert proxy.connects == [f"CONNECT {HOST}:443 HTTP/1.1"]


def test_deployment_composition_requires_the_proxy() -> None:
    from emailmonitor.fetching.egress import europe_pmc_transport

    for missing in (None, ""):
        with pytest.raises(FetchDenied, match="egress_proxy_unconfigured"):
            europe_pmc_transport(missing)
    built = europe_pmc_transport("http://egress-proxy:3128")
    assert built.proxy == EgressProxy("egress-proxy", 3128)
    assert built.allowed_hosts == HOSTS == frozenset({HOST})


# ------------------------------------------------------- connection reuse (WP-1.4)


def xml_reply(body: bytes = b"<article/>", version: str = "HTTP/1.1", **extra: str) -> bytes:
    reply = http(
        "200 OK",
        {"Content-Type": "application/xml", "Content-Length": str(len(body)), **extra},
        body,
    )
    return reply.replace(b"HTTP/1.1", version.encode(), 1)


def recorded(
    pki: Pki, proxy: FakeProxy, **kwargs: object
) -> tuple[EgressProxyTransport, list[RequestTiming]]:
    timings: list[RequestTiming] = []
    return transport(pki, proxy, on_timing=timings.append, **kwargs), timings


def test_one_verified_tunnel_is_reused_for_the_same_host(pki: Pki, proxy: FakeProxy) -> None:
    proxy.keep_alive = True
    proxy.response = xml_reply()
    client, timings = recorded(pki, proxy)
    url = classify_url(XML_URL, HOSTS)
    for _ in range(3):
        assert client.get(url, Operation.XML, 1000).body == b"<article/>"
    client.close()
    assert proxy.connects == [f"CONNECT {HOST}:443 HTTP/1.1"]
    assert [t.reused_connection for t in timings] == [False, True, True]
    assert all(b"Connection: keep-alive" in r for r in proxy.requests)
    assert timings[0].ttfb_ms >= 1 and timings[0].outcome == "ok"
    assert timings[0].response_bytes == len(b"<article/>")
    assert timings[1].connect_ms == timings[1].tls_ms == 0


@pytest.mark.parametrize(
    "response",
    [
        xml_reply(Connection="close"),
        xml_reply() + b"HTTP/1.1 200 OK\r\n",  # surplus bytes after the body
        xml_reply(version="HTTP/1.0"),
    ],
)
def test_connection_is_not_kept_after_close_surplus_or_http10(
    pki: Pki, proxy: FakeProxy, response: bytes
) -> None:
    proxy.keep_alive = True
    proxy.response = response
    client, timings = recorded(pki, proxy)
    url = classify_url(XML_URL, HOSTS)
    for _ in range(2):
        try:
            client.get(url, Operation.XML, 1000)
        except FetchDenied:
            pass
    assert len(proxy.connects) == 2
    assert [t.reused_connection for t in timings] == [False, False]


def test_reused_tunnel_closed_before_reply_is_replaced_once(pki: Pki, proxy: FakeProxy) -> None:
    proxy.response = xml_reply()  # the fake closes after each reply, like an idle timeout
    client, timings = recorded(pki, proxy)
    url = classify_url(XML_URL, HOSTS)
    client.get(url, Operation.XML, 1000)
    assert client.get(url, Operation.XML, 1000).body == b"<article/>"
    assert len(proxy.connects) == 2 and len(proxy.requests) == 2
    assert timings[1].reused_connection and timings[1].reconnected  # tried, then replaced


def test_fresh_connection_closed_before_reply_is_not_retried(pki: Pki, proxy: FakeProxy) -> None:
    proxy.silent_close = True
    client, timings = recorded(pki, proxy)
    with pytest.raises(FetchDenied, match="egress_no_response"):
        client.get(classify_url(XML_URL, HOSTS), Operation.XML, 1000)
    assert len(proxy.connects) == 1
    assert timings[0].outcome == "egress_no_response" and not timings[0].reconnected


def test_idle_connection_past_the_limit_is_not_reused(pki: Pki, proxy: FakeProxy) -> None:
    proxy.keep_alive = True
    proxy.response = xml_reply()
    now = [100.0]
    client, timings = recorded(pki, proxy, clock=lambda: now[0], max_idle_seconds=5.0)
    url = classify_url(XML_URL, HOSTS)
    client.get(url, Operation.XML, 1000)
    now[0] += 6.0
    client.get(url, Operation.XML, 1000)
    assert len(proxy.connects) == 2 and not timings[1].reused_connection


def test_no_reuse_when_disabled(pki: Pki, proxy: FakeProxy) -> None:
    proxy.keep_alive = True
    proxy.response = xml_reply()
    client, _ = recorded(pki, proxy, reuse_connections=False)
    url = classify_url(XML_URL, HOSTS)
    client.get(url, Operation.XML, 1000)
    client.get(url, Operation.XML, 1000)
    assert len(proxy.connects) == 2
    assert all(b"Connection: close" in r for r in proxy.requests)


def test_idle_limit_cannot_exceed_the_proxy_idle_window() -> None:
    with pytest.raises(FetchDenied, match="egress_idle_limit_denied"):
        EgressProxyTransport(EgressProxy("127.0.0.1", 3128), HOSTS, max_idle_seconds=61)


# ------------------------------------------------- connections per host (WP-1.5a)


def test_connection_limit_per_host_is_bounded() -> None:
    proxy = EgressProxy("127.0.0.1", 3128)
    for bad in (0, 4, True):
        with pytest.raises(FetchDenied, match="egress_connection_limit_denied"):
            EgressProxyTransport(proxy, HOSTS, max_connections_per_host=bad)
    assert EgressProxyTransport(proxy, HOSTS, max_connections_per_host=3)


def test_parallel_requests_stay_within_the_per_host_limit_and_reuse_tunnels(
    pki: Pki, proxy: FakeProxy
) -> None:
    proxy.concurrent = True
    proxy.keep_alive = True
    proxy.delay = 0.3
    proxy.response = http(
        "200 OK", {"Content-Type": "application/json", "Content-Length": "2"}, b"{}"
    )
    timings: list[RequestTiming] = []
    client = transport(pki, proxy, max_connections_per_host=2, on_timing=timings.append)
    url = classify_url(SEARCH_URL, HOSTS)
    replies: list[int] = []

    def one() -> None:
        replies.append(client.get(url, Operation.SEARCH, 1000).status_code)

    threads = [threading.Thread(target=one) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    client.close()
    assert replies == [200] * 6
    assert proxy.peak_in_flight == 2 and proxy.peak_tunnels <= 2
    assert len(proxy.connects) == 2  # the other four requests reused those tunnels
    assert sum(1 for timing in timings if timing.reused_connection) == 4
    assert all(timing.ttfb_ms >= 250 for timing in timings)


def test_reply_carries_time_to_first_byte(pki: Pki, proxy: FakeProxy) -> None:
    proxy.delay = 0.2
    proxy.response = http(
        "200 OK", {"Content-Type": "application/json", "Content-Length": "2"}, b"{}"
    )
    reply = transport(pki, proxy).get(classify_url(SEARCH_URL, HOSTS), Operation.SEARCH, 1000)
    assert reply.ttfb_ms is not None and 150 <= reply.ttfb_ms <= reply.elapsed_ms


# ------------------------------------------- publisher pages (WP-2.3/2.4, HTML only)


def test_publisher_page_and_robots_media_types(pki: Pki, proxy: FakeProxy) -> None:
    page = b"<html><head><title>x</title></head></html>"
    robots = b"User-agent: *\nDisallow: /private/\n"
    proxy.keep_alive = True
    proxy.responses = [
        http("200 OK", {"Content-Type": "text/plain", "Content-Length": str(len(robots))}, robots),
        http(
            "200 OK",
            {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(page))},
            page,
        ),
        http("200 OK", {"Content-Type": "text/plain", "Content-Length": "2"}, b"ok"),
    ]
    client = transport(pki, proxy, user_agent="EmailMonitor/0.1 (+mailto:ops@example.org)")
    robots_url = classify_url(f"https://{HOST}/robots.txt", HOSTS)
    assert client.get(robots_url, Operation.HTML, 1000).body == robots
    page_url = classify_url(f"https://{HOST}/articles/1/", HOSTS)
    reply = client.get(page_url, Operation.HTML, 1000)
    assert reply.body == page and reply.media_type == "text/html"
    request = proxy.requests[1].decode()
    assert "Accept: text/html,application/xhtml+xml\r\n" in request
    assert "User-Agent: EmailMonitor/0.1 (+mailto:ops@example.org)\r\n" in request
    # Plain text is accepted for robots.txt only.
    with pytest.raises(FetchDenied, match="egress_media_type_denied"):
        client.get(page_url, Operation.HTML, 1000)


def test_publisher_transport_requires_proxy_and_hosts() -> None:
    from emailmonitor.fetching.egress import publisher_transport

    with pytest.raises(FetchDenied, match="egress_proxy_unconfigured"):
        publisher_transport(None, frozenset({"bg.copernicus.org"}), "EmailMonitor/0.1")
    with pytest.raises(FetchDenied, match="egress_hosts_denied"):
        publisher_transport("http://egress-proxy:3128", frozenset(), "EmailMonitor/0.1")
    built = publisher_transport(
        "http://egress-proxy:3128", frozenset({"bg.copernicus.org"}), "EmailMonitor/0.1"
    )
    assert built.allowed_hosts == frozenset({"bg.copernicus.org"})
    assert built.max_connections_per_host == 1 and built.user_agent == "EmailMonitor/0.1"
