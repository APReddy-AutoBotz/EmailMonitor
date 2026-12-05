"""Production protected transport through the deployment's egress proxy (WP-1.2).

Implements the :class:`~emailmonitor.sources.europepmc_live.ProtectedTransport`
port. Every request opens one HTTPS tunnel (``CONNECT host:443``) through the
configured egress proxy and verifies the origin's certificate end to end, so the
proxy can neither read nor change the exchange. Network-level controls live in the
proxy (document 95: HTTPS only, exact-name allowlist, IP literals and private,
loopback, link-local and metadata destinations refused after resolution). This
module keeps the in-process checks on top of that:

* the URL must be a :class:`SafeURL` (already classified by the caller) whose host
  is in this transport's approved host set; anything else is refused before any
  socket is opened;
* no redirects are followed: any 3xx is refused;
* response header size, body size (declared and actual, both identity and chunked
  framing) and an absolute per-request deadline are bounded;
* compressed bodies are refused; successful responses must have the media type
  expected for the operation;
* the proxy address comes from trusted deployment configuration only, never from
  the environment's ``HTTPS_PROXY`` or from a response; no cookies, credentials or
  caller-supplied headers are sent.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.sources.europepmc_live import TransportReply
from emailmonitor.sources.policy import Operation

MAX_HEADER_BYTES = 16_384
MAX_PROXY_REPLY_BYTES = 4_096
DEFAULT_DEADLINE_SECONDS = 60.0
CONNECT_TIMEOUT_SECONDS = 15.0
USER_AGENT = "EmailMonitor/0.1 (academic contact research; operator-configured contact pending)"

# Media types accepted on a 200 response, per operation.
MEDIA_TYPES: dict[Operation, frozenset[str]] = {
    Operation.SEARCH: frozenset({"application/json"}),
    Operation.XML: frozenset({"application/xml", "text/xml"}),
}
ACCEPT: dict[Operation, str] = {
    Operation.SEARCH: "application/json",
    Operation.XML: "application/xml",
}
_PROXY_HOST = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)


@dataclass(frozen=True)
class EgressProxy:
    """Address of the deployment's egress proxy (trusted configuration)."""

    host: str
    port: int

    def __post_init__(self) -> None:
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise FetchDenied("egress_proxy_config_denied")
        try:
            ipaddress.ip_address(self.host)
        except ValueError:
            if not _PROXY_HOST.fullmatch(self.host) or len(self.host) > 253:
                raise FetchDenied("egress_proxy_config_denied") from None

    @classmethod
    def from_url(cls, value: str) -> EgressProxy:
        """Parse ``http://host:port`` (the form used in deploy/compose, ``EM_EGRESS_PROXY``)."""
        try:
            parts = urlsplit(value)
            if (
                parts.scheme != "http"
                or parts.username is not None
                or parts.password is not None
                or parts.path not in ("", "/")
                or parts.query
                or parts.fragment
                or parts.hostname is None
                or parts.port is None
            ):
                raise ValueError
            return cls(parts.hostname, parts.port)
        except ValueError:
            raise FetchDenied("egress_proxy_config_denied") from None


@dataclass
class EgressProxyTransport:
    """One HTTPS request per call, tunnelled through the egress proxy."""

    proxy: EgressProxy
    allowed_hosts: frozenset[str]
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS
    tls_context: ssl.SSLContext = field(default_factory=ssl.create_default_context)
    user_agent: str = USER_AGENT
    clock: Callable[[], float] = time.monotonic

    def __post_init__(self) -> None:
        if type(self.proxy) is not EgressProxy:
            raise FetchDenied("egress_proxy_config_denied")
        if not self.allowed_hosts or not all(isinstance(h, str) for h in self.allowed_hosts):
            raise FetchDenied("egress_hosts_denied")
        if not 0 < self.deadline_seconds <= 300:
            raise FetchDenied("egress_deadline_denied")
        if not re.fullmatch(r"[\x20-\x7e]{1,200}", self.user_agent):
            raise FetchDenied("egress_user_agent_denied")
        if self.tls_context.verify_mode != ssl.CERT_REQUIRED or not self.tls_context.check_hostname:
            raise FetchDenied("tls_verification_required")
        self.tls_context.minimum_version = ssl.TLSVersion.TLSv1_2

    # ------------------------------------------------------------------ public

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply:
        if type(url) is not SafeURL or url.host not in self.allowed_hosts:
            raise FetchDenied("egress_host_denied")
        if not url.normalized.startswith(f"https://{url.host}/") or not url.path.startswith("/"):
            raise FetchDenied("egress_url_denied")
        if operation not in MEDIA_TYPES:
            raise FetchDenied("egress_operation_denied")
        if type(max_bytes) is not int or not 0 < max_bytes <= 16 * 1024 * 1024:
            raise FetchDenied("egress_limit_denied")
        started = self.clock()
        deadline = started + self.deadline_seconds
        try:
            raw = socket.create_connection(
                (self.proxy.host, self.proxy.port),
                timeout=min(CONNECT_TIMEOUT_SECONDS, self._remaining(deadline)),
            )
        except OSError:
            raise FetchDenied("egress_proxy_unreachable") from None
        try:
            self._tunnel(raw, url.host, deadline)
            try:
                stream = self.tls_context.wrap_socket(raw, server_hostname=url.host)
            except TimeoutError:
                raise FetchDenied("egress_deadline_exceeded") from None
            except (OSError, ssl.SSLError):
                raise FetchDenied("egress_tls_denied") from None
            with stream:
                stream.settimeout(self._remaining(deadline))
                stream.sendall(
                    (
                        f"GET {url.path} HTTP/1.1\r\nHost: {url.host}\r\n"
                        f"User-Agent: {self.user_agent}\r\nAccept: {ACCEPT[operation]}\r\n"
                        "Accept-Encoding: identity\r\nConnection: close\r\n\r\n"
                    ).encode("ascii")
                )
                status, headers, body = self._response(stream, deadline, max_bytes)
        except FetchDenied:
            raise
        except TimeoutError:
            # A socket timeout is the request deadline, not a refused connection.
            raise FetchDenied("egress_deadline_exceeded") from None
        except (OSError, ssl.SSLError, UnicodeError, ValueError):
            raise FetchDenied("egress_connection_denied") from None
        finally:
            raw.close()
        if 300 <= status < 400:
            raise FetchDenied("egress_redirect_refused")
        media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if status == 200 and media_type not in MEDIA_TYPES[operation]:
            raise FetchDenied("egress_media_type_denied")
        return TransportReply(
            status_code=status,
            media_type=media_type,
            body=body,
            elapsed_ms=int((self.clock() - started) * 1000),
            retry_after_seconds=_retry_after(headers.get("retry-after")),
        )

    # ------------------------------------------------------------------ helpers

    def _remaining(self, deadline: float) -> float:
        left = deadline - self.clock()
        if left <= 0:
            raise FetchDenied("egress_deadline_exceeded")
        return left

    def _tunnel(self, raw: socket.socket, host: str, deadline: float) -> None:
        raw.settimeout(self._remaining(deadline))
        raw.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode("ascii"))
        reply = bytearray()
        # Read byte-wise up to the blank line so no TLS bytes are consumed here.
        while not reply.endswith(b"\r\n\r\n"):
            if len(reply) >= MAX_PROXY_REPLY_BYTES:
                raise FetchDenied("egress_proxy_reply_denied")
            raw.settimeout(self._remaining(deadline))
            chunk = raw.recv(1)
            if not chunk:
                raise FetchDenied("egress_proxy_reply_denied")
            reply.extend(chunk)
        line = bytes(reply).split(b"\r\n", 1)[0]
        parts = line.split(b" ", 2)
        if len(parts) < 2 or not parts[0].startswith(b"HTTP/1."):
            raise FetchDenied("egress_proxy_reply_denied")
        if parts[1] != b"200":
            raise FetchDenied("egress_proxy_refused")

    def _recv(self, stream: ssl.SSLSocket, deadline: float, size: int) -> bytes:
        stream.settimeout(self._remaining(deadline))
        return stream.recv(size)

    def _response(
        self, stream: ssl.SSLSocket, deadline: float, max_bytes: int
    ) -> tuple[int, dict[str, str], bytes]:
        buffer = bytearray()
        while b"\r\n\r\n" not in buffer:
            if len(buffer) > MAX_HEADER_BYTES:
                raise FetchDenied("egress_headers_too_large")
            chunk = self._recv(stream, deadline, 4096)
            if not chunk:
                # Closed before any reply (e.g. the proxy's idle limit while the
                # origin was still preparing it) or in the middle of the headers.
                raise FetchDenied(
                    "egress_no_response" if not buffer else "egress_response_framing_denied"
                )
            buffer.extend(chunk)
        head, _, rest = bytes(buffer).partition(b"\r\n\r\n")
        if len(head) > MAX_HEADER_BYTES:
            raise FetchDenied("egress_headers_too_large")
        lines = head.decode("latin-1").split("\r\n")
        status_parts = lines[0].split(" ", 2)
        if (
            len(status_parts) < 2
            or status_parts[0] not in ("HTTP/1.1", "HTTP/1.0")
            or not re.fullmatch(r"[1-5][0-9]{2}", status_parts[1])
        ):
            raise FetchDenied("egress_response_framing_denied")
        status = int(status_parts[1])
        headers: dict[str, str] = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if not sep or not name or name != name.strip():
                raise FetchDenied("egress_response_framing_denied")
            key = name.lower()
            if key in headers and key in ("content-length", "transfer-encoding"):
                raise FetchDenied("egress_response_framing_denied")
            headers[key] = value.strip()
        if headers.get("content-encoding", "identity").lower() not in ("identity", ""):
            raise FetchDenied("egress_compressed_response_denied")
        if 300 <= status < 400:
            return status, headers, b""
        encoding = headers.get("transfer-encoding", "").lower()
        if encoding:
            if encoding != "chunked" or "content-length" in headers:
                raise FetchDenied("egress_response_framing_denied")
            body = self._chunked(stream, deadline, bytearray(rest), max_bytes)
        else:
            length = headers.get("content-length")
            if length is None or not re.fullmatch(r"[0-9]{1,10}", length):
                raise FetchDenied("egress_response_framing_denied")
            size = int(length)
            if size > max_bytes:
                raise FetchDenied("egress_body_too_large")
            body_buffer = bytearray(rest)
            while len(body_buffer) < size:
                chunk = self._recv(stream, deadline, min(65536, size - len(body_buffer)))
                if not chunk:
                    raise FetchDenied("egress_response_truncated")
                body_buffer.extend(chunk)
            if len(body_buffer) != size:
                raise FetchDenied("egress_response_framing_denied")
            body = bytes(body_buffer)
        return status, headers, body

    def _chunked(
        self, stream: ssl.SSLSocket, deadline: float, buffer: bytearray, max_bytes: int
    ) -> bytes:
        body = bytearray()

        def need(count: int) -> None:
            while len(buffer) < count:
                if len(buffer) > max_bytes + MAX_HEADER_BYTES:
                    raise FetchDenied("egress_body_too_large")
                chunk = self._recv(stream, deadline, 65536)
                if not chunk:
                    raise FetchDenied("egress_response_truncated")
                buffer.extend(chunk)

        def line() -> bytes:
            while b"\r\n" not in buffer:
                if len(buffer) > 1024:
                    raise FetchDenied("egress_response_framing_denied")
                need(len(buffer) + 1)
            value, _, remainder = bytes(buffer).partition(b"\r\n")
            buffer[:] = remainder
            return value

        while True:
            size_text = line().split(b";", 1)[0].strip()
            if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", size_text):
                raise FetchDenied("egress_response_framing_denied")
            size = int(size_text, 16)
            if size == 0:
                # Trailers are not accepted; the next line must be empty.
                if line() != b"":
                    raise FetchDenied("egress_response_framing_denied")
                return bytes(body)
            if len(body) + size > max_bytes:
                raise FetchDenied("egress_body_too_large")
            need(size + 2)
            body.extend(buffer[:size])
            if buffer[size : size + 2] != b"\r\n":
                raise FetchDenied("egress_response_framing_denied")
            del buffer[: size + 2]


def _retry_after(value: str | None) -> float | None:
    if value is None or not re.fullmatch(r"[0-9]{1,6}", value.strip()):
        return None
    return float(value.strip())


def europe_pmc_transport(proxy_url: str | None) -> EgressProxyTransport:
    """Deployment composition for the owner-approved Europe PMC source.

    ``proxy_url`` is the trusted deployment value (``EM_EGRESS_PROXY`` in
    deploy/compose). Without it there is no live transport at all.
    """
    from emailmonitor.fetching.europepmc import HOSTS as EUROPE_PMC_HOSTS

    if not proxy_url:
        raise FetchDenied("egress_proxy_unconfigured")
    return EgressProxyTransport(EgressProxy.from_url(proxy_url), EUROPE_PMC_HOSTS)
