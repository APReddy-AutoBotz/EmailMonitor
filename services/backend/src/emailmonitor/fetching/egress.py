"""Production protected transport through the deployment's egress proxy (WP-1.2).

Implements the :class:`~emailmonitor.sources.europepmc_live.ProtectedTransport`
port. Each connection is one HTTPS tunnel (``CONNECT host:443``) through the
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
  the environment's ``HTTPS_PROXY`` or from a response; no cookies or
  caller-supplied headers are sent. The one credential is the bearer key that
  ``post_json`` sends to an approved decision API (WP-5.2b), on a tunnel of its own.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.sources.europepmc_live import TransportReply
from emailmonitor.sources.policy import Operation

MAX_HEADER_BYTES = 16_384
MAX_PROXY_REPLY_BYTES = 4_096
DEFAULT_DEADLINE_SECONDS = 60.0
CONNECT_TIMEOUT_SECONDS = 15.0
# Below the proxy's 60 s idle limit (squid.conf read_timeout), so a kept tunnel is
# normally still open when reused.
MAX_IDLE_SECONDS = 30.0
# Tunnels open to one host at a time (owner decision 2026-12-05: Europe PMC up to 3).
MAX_CONNECTIONS_PER_HOST = 3
USER_AGENT = "AuthorRelay/0.1 (academic contact research; operator-configured contact pending)"

# Media types accepted on a 200 response, per operation.
MEDIA_TYPES: dict[Operation, frozenset[str]] = {
    Operation.SEARCH: frozenset({"application/json"}),
    Operation.XML: frozenset({"application/xml", "text/xml"}),
    # Publisher landing pages (WP-2.3/2.4); robots.txt is the one plain-text page.
    Operation.HTML: frozenset({"text/html", "application/xhtml+xml"}),
}
ACCEPT: dict[Operation, str] = {
    Operation.SEARCH: "application/json",
    Operation.XML: "application/xml",
    Operation.HTML: "text/html,application/xhtml+xml",
}
ROBOTS_PATH = "/robots.txt"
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


@dataclass(frozen=True)
class RequestTiming:
    """Where one request's time went (WP-1.4). No URL, query or body content."""

    operation: str
    host: str
    reused_connection: bool
    reconnected: bool
    connect_ms: int
    tls_ms: int
    ttfb_ms: int
    body_ms: int
    total_ms: int
    status: int | None
    response_bytes: int
    outcome: str


class _StaleConnection(Exception):
    """A reused tunnel was closed (by the proxy or origin) before any reply byte."""


@dataclass
class _Phases:
    connect_ms: int = 0
    tls_ms: int = 0
    ttfb_ms: int = 0
    body_ms: int = 0
    response_bytes: int = 0


@dataclass
class EgressProxyTransport:
    """HTTPS requests tunnelled through the egress proxy.

    At most ``max_connections_per_host`` requests (1-3) are open to one host at a
    time; further callers wait. With ``reuse_connections`` (default) a verified TLS
    connection to an approved host is kept after a cleanly framed response and
    reused for a later request to the same host, one request per connection at a
    time, never more kept connections than the per-host limit. It is dropped after any error, a
    ``Connection: close`` reply, unread or surplus bytes, or ``max_idle_seconds``
    of idleness (below the proxy's 60 s idle limit). A reused connection that
    turns out to be closed before any reply byte is replaced by one fresh
    connection for the same request; nothing else is ever retried.
    """

    proxy: EgressProxy
    allowed_hosts: frozenset[str]
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS
    tls_context: ssl.SSLContext = field(default_factory=ssl.create_default_context)
    user_agent: str = USER_AGENT
    clock: Callable[[], float] = time.monotonic
    reuse_connections: bool = True
    max_idle_seconds: float = MAX_IDLE_SECONDS
    on_timing: Callable[[RequestTiming], None] | None = None
    max_connections_per_host: int = 1
    media_types: Mapping[Operation, frozenset[str]] = field(default_factory=lambda: MEDIA_TYPES)
    _idle: dict[str, list[tuple[ssl.SSLSocket, float]]] = field(
        default_factory=dict, init=False, repr=False
    )
    _active: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.Condition = field(default_factory=threading.Condition, init=False, repr=False)

    def __post_init__(self) -> None:
        if type(self.proxy) is not EgressProxy:
            raise FetchDenied("egress_proxy_config_denied")
        if not self.allowed_hosts or not all(isinstance(h, str) for h in self.allowed_hosts):
            raise FetchDenied("egress_hosts_denied")
        if not 0 < self.deadline_seconds <= 300:
            raise FetchDenied("egress_deadline_denied")
        if not 0 < self.max_idle_seconds <= MAX_IDLE_SECONDS:
            raise FetchDenied("egress_idle_limit_denied")
        if (
            type(self.max_connections_per_host) is not int
            or not 1 <= self.max_connections_per_host <= MAX_CONNECTIONS_PER_HOST
        ):
            raise FetchDenied("egress_connection_limit_denied")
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
        if operation not in self.media_types:
            raise FetchDenied("egress_operation_denied")
        if type(max_bytes) is not int or not 0 < max_bytes <= 16 * 1024 * 1024:
            raise FetchDenied("egress_limit_denied")
        started = self.clock()
        deadline = started + self.deadline_seconds
        phases = _Phases()
        reused = reconnected = False
        status: int | None = None
        outcome = "ok"
        try:
            with self._lock:
                while self._active.get(url.host, 0) >= self.max_connections_per_host:
                    if not self._lock.wait(timeout=self._remaining(deadline)):
                        raise FetchDenied("egress_deadline_exceeded")
                self._active[url.host] = self._active.get(url.host, 0) + 1
                stream = self._take_idle(url.host)
            try:
                reused = stream is not None
                if stream is None:
                    stream = self._open(url.host, deadline, phases)
                try:
                    try:
                        status, headers, body, reusable = self._exchange(
                            stream, url, operation, deadline, max_bytes, phases, reused
                        )
                    except _StaleConnection:
                        stream.close()
                        reconnected = True
                        phases = _Phases()
                        stream = self._open(url.host, deadline, phases)
                        status, headers, body, reusable = self._exchange(
                            stream, url, operation, deadline, max_bytes, phases, False
                        )
                except BaseException:
                    stream.close()
                    raise
                with self._lock:
                    kept = self._idle.setdefault(url.host, [])
                    if (
                        reusable
                        and self.reuse_connections
                        and len(kept) < self.max_connections_per_host
                    ):
                        kept.append((stream, self.clock()))
                    else:
                        stream.close()
            finally:
                with self._lock:
                    self._active[url.host] -= 1
                    self._lock.notify_all()
            if 300 <= status < 400:
                raise FetchDenied("egress_redirect_refused")
            media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
            accepted = self.media_types[operation]
            if operation is Operation.HTML and url.path == ROBOTS_PATH:
                accepted = frozenset({"text/plain"})
            if status == 200 and media_type not in accepted:
                raise FetchDenied("egress_media_type_denied")
            return TransportReply(
                status_code=status,
                media_type=media_type,
                body=body,
                elapsed_ms=int((self.clock() - started) * 1000),
                retry_after_seconds=_retry_after(headers.get("retry-after")),
                ttfb_ms=phases.ttfb_ms,
            )
        except FetchDenied as error:
            outcome = str(error)
            raise
        finally:
            if self.on_timing is not None:
                self.on_timing(
                    RequestTiming(
                        operation=operation.value,
                        host=url.host,
                        reused_connection=reused,
                        reconnected=reconnected,
                        connect_ms=phases.connect_ms,
                        tls_ms=phases.tls_ms,
                        ttfb_ms=phases.ttfb_ms,
                        body_ms=phases.body_ms,
                        total_ms=int((self.clock() - started) * 1000),
                        status=status,
                        response_bytes=phases.response_bytes,
                        outcome=outcome,
                    )
                )

    def post_json(
        self, url: SafeURL, body: bytes, authorization: str, max_bytes: int
    ) -> TransportReply:
        """One JSON POST with a bearer key, for an approved decision API (WP-5.2b).

        The only request this transport sends with a body or a credential. It uses
        a fresh tunnel that is closed afterwards (no reuse), follows no redirect,
        sends only the fixed headers below, and accepts a JSON reply only. The key
        is never logged or put in an error.
        """
        if type(url) is not SafeURL or url.host not in self.allowed_hosts:
            raise FetchDenied("egress_host_denied")
        if not url.normalized.startswith(f"https://{url.host}/") or not url.path.startswith("/"):
            raise FetchDenied("egress_url_denied")
        if not isinstance(body, bytes) or not 0 < len(body) <= 65_536:
            raise FetchDenied("egress_request_body_denied")
        if not re.fullmatch(r"Bearer [\x21-\x7e]{8,512}", authorization):
            raise FetchDenied("egress_credential_denied")
        if type(max_bytes) is not int or not 0 < max_bytes <= 1024 * 1024:
            raise FetchDenied("egress_limit_denied")
        started = self.clock()
        deadline = started + self.deadline_seconds
        phases = _Phases()
        with self._lock:
            while self._active.get(url.host, 0) >= self.max_connections_per_host:
                if not self._lock.wait(timeout=self._remaining(deadline)):
                    raise FetchDenied("egress_deadline_exceeded")
            self._active[url.host] = self._active.get(url.host, 0) + 1
        try:
            stream = self._open(url.host, deadline, phases)
            try:
                stream.settimeout(self._remaining(deadline))
                stream.sendall(
                    (
                        f"POST {url.path} HTTP/1.1\r\nHost: {url.host}\r\n"
                        f"User-Agent: {self.user_agent}\r\nAccept: application/json\r\n"
                        "Content-Type: application/json\r\n"
                        f"Content-Length: {len(body)}\r\n"
                        f"Authorization: {authorization}\r\n"
                        "Accept-Encoding: identity\r\nConnection: close\r\n\r\n"
                    ).encode("ascii")
                    + body
                )
                status, headers, reply, _ = self._response(stream, deadline, max_bytes, phases)
            except TimeoutError:
                raise FetchDenied("egress_deadline_exceeded") from None
            except (OSError, ssl.SSLError, UnicodeError, ValueError):
                raise FetchDenied("egress_connection_denied") from None
            finally:
                stream.close()
        finally:
            with self._lock:
                self._active[url.host] -= 1
                self._lock.notify_all()
        if 300 <= status < 400:
            raise FetchDenied("egress_redirect_refused")
        media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if status == 200 and media_type != "application/json":
            raise FetchDenied("egress_media_type_denied")
        return TransportReply(
            status_code=status,
            media_type=media_type,
            body=reply,
            elapsed_ms=int((self.clock() - started) * 1000),
            retry_after_seconds=_retry_after(headers.get("retry-after")),
            ttfb_ms=phases.ttfb_ms,
        )

    def provider_request(
        self,
        method: str,
        url: SafeURL,
        *,
        content_type: str | None,
        authorization: str | None,
        body: bytes | None,
        max_bytes: int,
    ) -> TransportReply:
        """One call to an approved mail provider's sign-in or mail API (document 106).

        GET or POST only, on a fresh tunnel closed afterwards, no redirect followed,
        only the fixed headers below. A body goes only with one of three content types;
        the bearer token is never logged or put in an error. Any reply media type is
        returned, for the caller's own checks.
        """
        if method not in ("GET", "POST"):
            raise FetchDenied("egress_method_denied")
        if type(url) is not SafeURL or url.host not in self.allowed_hosts:
            raise FetchDenied("egress_host_denied")
        if not url.normalized.startswith(f"https://{url.host}/") or not re.fullmatch(
            r"/[\x21-\x7e]{0,2047}", url.path
        ):
            raise FetchDenied("egress_url_denied")
        if method == "GET":
            if body is not None or content_type is not None:
                raise FetchDenied("egress_request_body_denied")
        elif (
            not isinstance(body, bytes)
            or content_type
            not in ("application/x-www-form-urlencoded", "application/json", "text/plain")
            or not 0 < len(body) <= 6 * 1024 * 1024
        ):
            raise FetchDenied("egress_request_body_denied")
        if authorization is not None and not re.fullmatch(
            r"Bearer [\x21-\x7e]{8,8192}", authorization
        ):
            raise FetchDenied("egress_credential_denied")
        if type(max_bytes) is not int or not 0 < max_bytes <= 1024 * 1024:
            raise FetchDenied("egress_limit_denied")
        head = (
            f"{method} {url.path} HTTP/1.1\r\nHost: {url.host}\r\n"
            f"User-Agent: {self.user_agent}\r\nAccept: application/json\r\n"
        )
        if body is not None:
            head += f"Content-Type: {content_type}\r\nContent-Length: {len(body)}\r\n"
        if authorization is not None:
            head += f"Authorization: {authorization}\r\n"
        head += "Accept-Encoding: identity\r\nConnection: close\r\n\r\n"
        started = self.clock()
        deadline = started + self.deadline_seconds
        phases = _Phases()
        with self._lock:
            while self._active.get(url.host, 0) >= self.max_connections_per_host:
                if not self._lock.wait(timeout=self._remaining(deadline)):
                    raise FetchDenied("egress_deadline_exceeded")
            self._active[url.host] = self._active.get(url.host, 0) + 1
        try:
            stream = self._open(url.host, deadline, phases)
            try:
                stream.settimeout(self._remaining(deadline))
                stream.sendall(head.encode("ascii") + (body or b""))
                status, headers, reply, _ = self._response(stream, deadline, max_bytes, phases)
            except TimeoutError:
                raise FetchDenied("egress_deadline_exceeded") from None
            except (OSError, ssl.SSLError, UnicodeError, ValueError):
                raise FetchDenied("egress_connection_denied") from None
            finally:
                stream.close()
        finally:
            with self._lock:
                self._active[url.host] -= 1
                self._lock.notify_all()
        if 300 <= status < 400:
            raise FetchDenied("egress_redirect_refused")
        return TransportReply(
            status_code=status,
            media_type=headers.get("content-type", "").split(";", 1)[0].strip().lower(),
            body=reply,
            elapsed_ms=int((self.clock() - started) * 1000),
            retry_after_seconds=_retry_after(headers.get("retry-after")),
            ttfb_ms=phases.ttfb_ms,
        )

    def close(self) -> None:
        """Close kept connections (end of a run)."""
        with self._lock:
            for kept in self._idle.values():
                for stream, _ in kept:
                    stream.close()
            self._idle.clear()

    # ------------------------------------------------------------------ helpers

    def _take_idle(self, host: str) -> ssl.SSLSocket | None:
        """Most recently used kept connection that is still inside the idle limit."""
        kept = self._idle.get(host, [])
        while kept:
            stream, since = kept.pop()
            if self.clock() - since <= self.max_idle_seconds:
                return stream
            stream.close()
        return None

    def _open(self, host: str, deadline: float, phases: _Phases) -> ssl.SSLSocket:
        mark = self.clock()
        try:
            raw = socket.create_connection(
                (self.proxy.host, self.proxy.port),
                timeout=min(CONNECT_TIMEOUT_SECONDS, self._remaining(deadline)),
            )
        except TimeoutError:
            raise FetchDenied("egress_proxy_unreachable") from None
        except OSError:
            raise FetchDenied("egress_proxy_unreachable") from None
        try:
            try:
                self._tunnel(raw, host, deadline)
            except TimeoutError:
                raise FetchDenied("egress_deadline_exceeded") from None
            except OSError:
                raise FetchDenied("egress_connection_denied") from None
            phases.connect_ms = int((self.clock() - mark) * 1000)
            mark = self.clock()
            try:
                raw.settimeout(self._remaining(deadline))
                stream = self.tls_context.wrap_socket(raw, server_hostname=host)
            except TimeoutError:
                raise FetchDenied("egress_deadline_exceeded") from None
            except (OSError, ssl.SSLError):
                raise FetchDenied("egress_tls_denied") from None
            phases.tls_ms = int((self.clock() - mark) * 1000)
            return stream
        except BaseException:
            raw.close()
            raise

    def _exchange(
        self,
        stream: ssl.SSLSocket,
        url: SafeURL,
        operation: Operation,
        deadline: float,
        max_bytes: int,
        phases: _Phases,
        reused: bool,
    ) -> tuple[int, dict[str, str], bytes, bool]:
        connection = "keep-alive" if self.reuse_connections else "close"
        try:
            stream.settimeout(self._remaining(deadline))
            stream.sendall(
                (
                    f"GET {url.path} HTTP/1.1\r\nHost: {url.host}\r\n"
                    f"User-Agent: {self.user_agent}\r\nAccept: {ACCEPT[operation]}\r\n"
                    f"Accept-Encoding: identity\r\nConnection: {connection}\r\n\r\n"
                ).encode("ascii")
            )
            return self._response(stream, deadline, max_bytes, phases)
        except FetchDenied as error:
            if reused and str(error) == "egress_no_response":
                raise _StaleConnection from None
            raise
        except TimeoutError:
            # A socket timeout is the request deadline, not a refused connection.
            raise FetchDenied("egress_deadline_exceeded") from None
        except (OSError, ssl.SSLError, UnicodeError, ValueError):
            if reused and phases.ttfb_ms == 0:
                raise _StaleConnection from None
            raise FetchDenied("egress_connection_denied") from None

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
        self, stream: ssl.SSLSocket, deadline: float, max_bytes: int, phases: _Phases
    ) -> tuple[int, dict[str, str], bytes, bool]:
        """Read one response. The flag says whether the connection may be reused."""
        sent = self.clock()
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
            if not buffer:
                phases.ttfb_ms = max(1, int((self.clock() - sent) * 1000))
            buffer.extend(chunk)
        first_byte = self.clock()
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
        reusable = (
            status_parts[0] == "HTTP/1.1" and "close" not in headers.get("connection", "").lower()
        )
        if 300 <= status < 400:
            return status, headers, b"", False
        encoding = headers.get("transfer-encoding", "").lower()
        if encoding:
            if encoding != "chunked" or "content-length" in headers:
                raise FetchDenied("egress_response_framing_denied")
            remainder = bytearray(rest)
            body = self._chunked(stream, deadline, remainder, max_bytes)
            reusable = reusable and not remainder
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
        phases.body_ms = int((self.clock() - first_byte) * 1000)
        phases.response_bytes = len(body)
        return status, headers, body, reusable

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


def europe_pmc_transport(
    proxy_url: str | None,
    on_timing: Callable[[RequestTiming], None] | None = None,
    *,
    max_connections: int = 1,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
) -> EgressProxyTransport:
    """Deployment composition for the owner-approved Europe PMC source.

    ``proxy_url`` is the trusted deployment value (``EM_EGRESS_PROXY`` in
    deploy/compose). Without it there is no live transport at all.
    """
    from emailmonitor.fetching.europepmc import HOSTS as EUROPE_PMC_HOSTS

    if not proxy_url:
        raise FetchDenied("egress_proxy_unconfigured")
    return EgressProxyTransport(
        EgressProxy.from_url(proxy_url),
        EUROPE_PMC_HOSTS,
        on_timing=on_timing,
        max_connections_per_host=max_connections,
        deadline_seconds=deadline_seconds,
    )


def pmc_cloud_transport(
    proxy_url: str | None,
    on_timing: Callable[[RequestTiming], None] | None = None,
    *,
    max_connections: int = 1,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
) -> EgressProxyTransport:
    """PMC Cloud Service full text through the egress proxy (document 113).

    XML only; the bucket's generic ``binary/octet-stream`` label is accepted for this
    host alone, and ``PmcCloudGateway`` checks the content.
    """
    from emailmonitor.sources.pmc_cloud import PMC_CLOUD_HOSTS, PMC_CLOUD_MEDIA_TYPES

    if not proxy_url:
        raise FetchDenied("egress_proxy_unconfigured")
    return EgressProxyTransport(
        EgressProxy.from_url(proxy_url),
        PMC_CLOUD_HOSTS,
        on_timing=on_timing,
        max_connections_per_host=max_connections,
        media_types={Operation.XML: PMC_CLOUD_MEDIA_TYPES},
        deadline_seconds=deadline_seconds,
    )


def scholarly_transport(
    proxy_url: str | None,
    host: str,
    on_timing: Callable[[RequestTiming], None] | None = None,
    *,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
    user_agent: str = USER_AGENT,
) -> EgressProxyTransport:
    """One WP-2.1 scholarly API host through the egress proxy (one connection).

    The host must be one of the four typed APIs. The proxy allowlist still decides
    whether it is reachable; adding a host there is the owner's decision.
    """
    from emailmonitor.fetching.api_grammar import API_HOSTS

    if not proxy_url:
        raise FetchDenied("egress_proxy_unconfigured")
    if host not in API_HOSTS:
        raise FetchDenied("egress_host_denied")
    return EgressProxyTransport(
        EgressProxy.from_url(proxy_url),
        frozenset({host}),
        user_agent=user_agent,
        on_timing=on_timing,
        max_connections_per_host=1,
        deadline_seconds=deadline_seconds,
    )


def publisher_transport(
    proxy_url: str | None,
    hosts: frozenset[str],
    user_agent: str,
    on_timing: Callable[[RequestTiming], None] | None = None,
    *,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
) -> EgressProxyTransport:
    """Publisher landing pages through the egress proxy (WP-2.3/2.4).

    ``hosts`` must already be both approved for the tenant and on the proxy allow
    list (``fetching.publisher_gateway``); the proxy still refuses anything else.
    One connection per host; redirects are never followed.
    """
    if not proxy_url:
        raise FetchDenied("egress_proxy_unconfigured")
    if not hosts:
        raise FetchDenied("egress_hosts_denied")
    return EgressProxyTransport(
        EgressProxy.from_url(proxy_url),
        hosts,
        user_agent=user_agent,
        on_timing=on_timing,
        max_connections_per_host=1,
        deadline_seconds=deadline_seconds,
    )
