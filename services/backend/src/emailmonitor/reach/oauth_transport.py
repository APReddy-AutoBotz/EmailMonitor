"""The real ``OAuthHTTP`` for Microsoft 365: HTTPS through the egress proxy (document 106).

Only the two Microsoft hosts, and only the headers ``reach.oauth`` sends: Content-Type
and Authorization. Every transport failure becomes the short code
``provider_unreachable``; no URL, token or provider text is put in an error.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from emailmonitor.fetching.egress import EgressProxy, EgressProxyTransport
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.reach.oauth import MAX_REPLY_BYTES, OAuthRefused
from emailmonitor.reach.provider_hosts import MICROSOFT_HOSTS

ALLOWED_HEADERS = frozenset({"content-type", "authorization", "accept"})


@dataclass
class EgressOAuthHTTP:
    transport: EgressProxyTransport

    @classmethod
    def microsoft(cls, proxy_url: str) -> EgressOAuthHTTP:
        return cls(
            EgressProxyTransport(
                EgressProxy.from_url(proxy_url),
                allowed_hosts=MICROSOFT_HOSTS,
                deadline_seconds=30,
                reuse_connections=False,
            )
        )

    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        lowered = {key.lower(): value for key, value in headers.items()}
        if not set(lowered) <= ALLOWED_HEADERS:
            raise OAuthRefused("header_not_allowed")
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme != "https" or parts.port is not None or parts.username or parts.fragment:
            raise OAuthRefused("host_not_allowed")
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        try:
            reply = self.transport.provider_request(
                method,
                SafeURL(normalized=f"https://{host}{path}", host=host, path=path),
                content_type=lowered.get("content-type") if body is not None else None,
                authorization=lowered.get("authorization"),
                body=body,
                max_bytes=MAX_REPLY_BYTES,
            )
        except FetchDenied as denied:
            code = "host_not_allowed" if str(denied) == "egress_host_denied" else None
            raise OAuthRefused(code or "provider_unreachable") from None
        return reply.status_code, reply.body
