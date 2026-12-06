"""Identity requests through the deployment's egress proxy (WP-1.5c).

The issuer adapter's :class:`~emailmonitor.identity.issuer.IdentityHttp` port,
implemented on the same tunnel and response checks as the Europe PMC transport
(:mod:`emailmonitor.fetching.egress`): CONNECT through the proxy, origin TLS
verified end to end, approved identity hosts only (checked before any socket), no
redirects, bounded headers, body and deadline, no compression. One connection per
request; nothing is kept or retried. The identity hosts must also be on the
proxy's allowlist, which is an owner decision (document 95), not something this
module can change.
"""

from __future__ import annotations

import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from emailmonitor.fetching.egress import EgressProxy, EgressProxyTransport, _Phases
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.identity.issuer import (
    MAX_DOCUMENT_BYTES,
    HttpReply,
    IssuerDenied,
    form_body,
    https_url,
)

IDENTITY_DEADLINE_SECONDS = 10.0


@dataclass
class IdentityEgress(EgressProxyTransport):
    """GET/POST to approved identity hosts through the egress proxy."""

    def request(
        self,
        method: Literal["GET", "POST"],
        url: str,
        *,
        form: Mapping[str, str] | None = None,
        max_bytes: int = MAX_DOCUMENT_BYTES,
    ) -> HttpReply:
        target = https_url(url, frozenset(self.allowed_hosts), allow_query=False)
        parsed = urlsplit(target)
        host = parsed.hostname or ""
        if method not in ("GET", "POST") or (method == "POST") != (form is not None):
            raise IssuerDenied("identity_request_denied")
        if type(max_bytes) is not int or not 0 < max_bytes <= MAX_DOCUMENT_BYTES:
            raise IssuerDenied("identity_request_denied")
        body = form_body(form) if form is not None else b""
        path = parsed.path or "/"
        lines = [
            f"{method} {path} HTTP/1.1",
            f"Host: {host}",
            f"User-Agent: {self.user_agent}",
            "Accept: application/json",
            "Accept-Encoding: identity",
            "Connection: close",
        ]
        if form is not None:
            lines += [
                "Content-Type: application/x-www-form-urlencoded",
                f"Content-Length: {len(body)}",
            ]
        head = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
        deadline = self.clock() + self.deadline_seconds
        phases = _Phases()
        try:
            stream = self._open(host, deadline, phases)
            try:
                stream.settimeout(self._remaining(deadline))
                stream.sendall(head + body)
                status, headers, reply, _ = self._response(stream, deadline, max_bytes, phases)
            finally:
                stream.close()
        except FetchDenied:
            raise IssuerDenied("identity_transport_denied") from None
        except (TimeoutError, OSError, ssl.SSLError, UnicodeError, ValueError):
            raise IssuerDenied("identity_transport_denied") from None
        if 300 <= status < 400:
            raise IssuerDenied("identity_redirect_refused")
        media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        return HttpReply(status=status, media_type=media_type, body=reply)


def identity_transport(proxy_url: str, hosts: frozenset[str]) -> IdentityEgress:
    """Identity port for the configured issuer hosts, through ``EM_EGRESS_PROXY``'s proxy."""
    return IdentityEgress(
        proxy=EgressProxy.from_url(proxy_url),
        allowed_hosts=hosts,
        deadline_seconds=IDENTITY_DEADLINE_SECONDS,
        reuse_connections=False,
    )
