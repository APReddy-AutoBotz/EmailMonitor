"""The real ``OAuthHTTP`` for Microsoft 365 and Gmail: HTTPS through the egress proxy.

Only the approved provider hosts (document 106; decision D5), and only the headers
``reach.oauth`` sends: Content-Type and Authorization. Every transport failure
becomes the short code ``provider_unreachable``; no URL, token or provider text is put in an error.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from emailmonitor.fetching.egress import EgressProxy, EgressProxyTransport
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.reach.oauth import MAX_REPLY_BYTES, OAuthRefused
from emailmonitor.reach.provider_hosts import GOOGLE_HOSTS, MICROSOFT_HOSTS

ALLOWED_HEADERS = frozenset({"content-type", "authorization", "accept"})


@dataclass
class EgressOAuthHTTP:
    transport: EgressProxyTransport

    @classmethod
    def microsoft(cls, proxy_url: str) -> EgressOAuthHTTP:
        return cls.providers(proxy_url, microsoft=True, google=False)

    @classmethod
    def providers(cls, proxy_url: str, *, microsoft: bool, google: bool) -> EgressOAuthHTTP:
        hosts = (MICROSOFT_HOSTS if microsoft else frozenset()) | (
            GOOGLE_HOSTS if google else frozenset()
        )
        if not hosts:
            raise ValueError("At least one mail provider required")
        return cls(
            EgressProxyTransport(
                EgressProxy.from_url(proxy_url),
                allowed_hosts=hosts,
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

    def download(self, url: str, authorization: str, max_bytes: int) -> tuple[int, bytes]:
        """A bounded GET for the Microsoft 365 reader: delta pages and message MIME.

        Same host and URL rules as ``request`` (only the transport's approved hosts),
        GET with a bearer token only; a reply over ``max_bytes`` (at
        most the transport's 1 MiB) is the short code ``reply_too_large``.
        """
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme != "https" or parts.port is not None or parts.username or parts.fragment:
            raise OAuthRefused("host_not_allowed")
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        try:
            reply = self.transport.provider_request(
                "GET",
                SafeURL(normalized=f"https://{host}{path}", host=host, path=path),
                content_type=None,
                authorization=authorization,
                body=None,
                max_bytes=max_bytes,
            )
        except FetchDenied as denied:
            codes = {
                "egress_host_denied": "host_not_allowed",
                "egress_body_too_large": "reply_too_large",
            }
            raise OAuthRefused(codes.get(str(denied), "provider_unreachable")) from None
        return reply.status_code, reply.body
