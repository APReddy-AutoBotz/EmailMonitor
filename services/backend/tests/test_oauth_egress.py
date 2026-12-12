"""Microsoft 365 over the egress proxy (document 106): a local fake proxy only.

The fake proxy's certificate is for the test host, so the transport is built for that
host here; production builds it for the two Microsoft hosts (``EgressOAuthHTTP.microsoft``).
"""

from __future__ import annotations

import base64
import ssl
from collections.abc import Iterator
from email.message import EmailMessage
from pathlib import Path

import pytest
from emailmonitor.fetching.egress import EgressProxy, EgressProxyTransport
from emailmonitor.fetching.safety import FetchDenied, SafeURL
from emailmonitor.reach.oauth import OAuthRefused
from emailmonitor.reach.oauth_transport import EgressOAuthHTTP
from emailmonitor.reach.provider_hosts import GOOGLE_HOSTS, MICROSOFT_HOSTS
from emailmonitor.runtime import provision
from emailmonitor.runtime.production_api import mail_parts
from test_egress_transport import HOST, FakeProxy, Pki, http
from test_egress_transport import pki as pki  # noqa: F401 - module fixture
from test_production_identity import api, api_document

TOKEN = "Bearer " + "a" * 2000  # Microsoft access tokens are long JWTs.


@pytest.fixture
def proxy(pki: Pki) -> Iterator[FakeProxy]:  # noqa: F811
    fake = FakeProxy(pki)
    yield fake
    fake.close()


def transport(pki: Pki, proxy: FakeProxy) -> EgressProxyTransport:  # noqa: F811
    return EgressProxyTransport(
        EgressProxy("127.0.0.1", proxy.port),
        frozenset({HOST}),
        tls_context=ssl.create_default_context(cafile=str(pki.ca_file)),
        deadline_seconds=5,
        reuse_connections=False,
    )


def head(proxy: FakeProxy) -> list[str]:
    return proxy.requests[-1].split(b"\r\n\r\n", 1)[0].decode().split("\r\n")


def test_form_post_get_with_query_and_202_without_body(pki: Pki, proxy: FakeProxy) -> None:  # noqa: F811
    oauth = EgressOAuthHTTP(transport(pki, proxy))
    reply = b'{"access_token":"x"}'
    proxy.response = http(
        "200 OK", {"Content-Type": "application/json", "Content-Length": str(len(reply))}, reply
    )
    status, body = oauth.request(
        "POST",
        f"https://{HOST}/common/oauth2/v2.0/token",
        {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        b"grant_type=refresh_token&refresh_token=r",
    )
    assert (status, body) == (200, reply)
    lines = head(proxy)
    assert lines[0] == "POST /common/oauth2/v2.0/token HTTP/1.1"
    assert "Content-Type: application/x-www-form-urlencoded" in lines
    assert not any(line.lower().startswith("authorization") for line in lines)
    assert proxy.requests[-1].endswith(b"grant_type=refresh_token&refresh_token=r")

    proxy.response = http(
        "200 OK", {"Content-Type": "application/json", "Content-Length": "2"}, b"{}"
    )
    oauth.request(
        "GET",
        f"https://{HOST}/v1.0/me?$select=mail,userPrincipalName",
        {"Authorization": TOKEN},
        None,
    )
    lines = head(proxy)
    assert lines[0] == "GET /v1.0/me?$select=mail,userPrincipalName HTTP/1.1"
    assert f"Authorization: {TOKEN}" in lines
    assert not any(line.lower().startswith("content-") for line in lines)

    message = EmailMessage()
    message["To"] = "a@b.example"
    message.set_content("Hello")
    proxy.response = http("202 Accepted", {"Content-Length": "0"})
    raw = base64.b64encode(message.as_bytes())
    status, body = oauth.request(
        "POST",
        f"https://{HOST}/v1.0/me/sendMail",
        {"Authorization": TOKEN, "Content-Type": "text/plain"},
        raw,
    )
    assert (status, body) == (202, b"")
    names = sorted(line.split(":", 1)[0].lower() for line in head(proxy)[1:])
    assert names == sorted(
        [
            "host",
            "user-agent",
            "accept",
            "content-type",
            "content-length",
            "authorization",
            "accept-encoding",
            "connection",
        ]
    )


def test_adapter_refuses_other_hosts_headers_and_maps_failures(pki: Pki, proxy: FakeProxy) -> None:  # noqa: F811
    oauth = EgressOAuthHTTP(transport(pki, proxy))
    with pytest.raises(OAuthRefused, match="header_not_allowed"):
        oauth.request("GET", f"https://{HOST}/x", {"Cookie": "a=b"}, None)
    with pytest.raises(OAuthRefused, match="host_not_allowed"):
        oauth.request("GET", "https://login.microsoftonline.com/x", {}, None)
    with pytest.raises(OAuthRefused, match="host_not_allowed"):
        oauth.request("GET", f"https://{HOST}:8443/x", {}, None)
    proxy.refuse = True
    with pytest.raises(OAuthRefused, match="provider_unreachable"):
        oauth.request("GET", f"https://{HOST}/x", {}, None)
    assert proxy.requests == []


@pytest.mark.parametrize(
    ("method", "path", "content_type", "authorization", "body", "error"),
    [
        ("DELETE", "/x", None, None, None, "egress_method_denied"),
        ("GET", "/x y", None, None, None, "egress_url_denied"),
        ("GET", "/x\r\nHost: evil", None, None, None, "egress_url_denied"),
        ("GET", "/x", "text/plain", None, None, "egress_request_body_denied"),
        ("POST", "/x", "text/html", None, b"a", "egress_request_body_denied"),
        ("POST", "/x", "text/plain", None, b"", "egress_request_body_denied"),
        ("GET", "/x", None, "Basic abcdefgh", None, "egress_credential_denied"),
        ("GET", "/x", None, "Bearer a\r\nX: y", None, "egress_credential_denied"),
    ],
)
def test_provider_request_refuses_before_any_connection(
    pki: Pki,  # noqa: F811
    proxy: FakeProxy,
    method: str,
    path: str,
    content_type: str | None,
    authorization: str | None,
    body: bytes | None,
    error: str,
) -> None:
    url = SafeURL(normalized=f"https://{HOST}{path}", host=HOST, path=path)
    with pytest.raises(FetchDenied, match=error):
        transport(pki, proxy).provider_request(
            method,
            url,
            content_type=content_type,
            authorization=authorization,
            body=body,
            max_bytes=1024,
        )
    assert proxy.connects == []


def test_download_is_a_bounded_get_with_short_codes(pki: Pki, proxy: FakeProxy) -> None:  # noqa: F811
    oauth = EgressOAuthHTTP(transport(pki, proxy))
    raw = b"From: a@b.example\r\n\r\nHello"
    proxy.response = http(
        "200 OK", {"Content-Type": "message/rfc822", "Content-Length": str(len(raw))}, raw
    )
    status, body = oauth.download(f"https://{HOST}/v1.0/me/messages/A%3D/$value", TOKEN, 1024)
    assert (status, body) == (200, raw)
    lines = head(proxy)
    assert lines[0] == "GET /v1.0/me/messages/A%3D/$value HTTP/1.1"
    assert f"Authorization: {TOKEN}" in lines
    with pytest.raises(OAuthRefused, match="reply_too_large"):
        oauth.download(f"https://{HOST}/v1.0/me/messages/A/$value", TOKEN, 8)
    connects = len(proxy.connects)
    for url in (
        "https://graph.microsoft.com.evil.example/v1.0/me",
        f"http://{HOST}/v1.0/me",
        f"https://{HOST}:8443/v1.0/me",
    ):
        with pytest.raises(OAuthRefused, match="host_not_allowed"):
            oauth.download(url, TOKEN, 1024)
    assert len(proxy.connects) == connects


def test_production_wires_microsoft_only_when_switched_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from emailmonitor.identity.foundation import Foundation
    from emailmonitor.runtime import production_api as production

    with pytest.raises(ValueError, match="mailbox key"):
        api(api_document(microsoft_mail=True))
    keyed = {"mailbox_master_key": "/run/secrets/mailbox_master_key"}
    config = api(api_document(microsoft_mail=True, **keyed))
    monkeypatch.setattr(production, "load_mailbox_key", lambda path: bytes(32))
    base = Foundation(database=object(), provider=object(), authentication=object())  # type: ignore[arg-type]
    wired = mail_parts(base, config)
    off = mail_parts(base, api(api_document(**keyed)))
    assert isinstance(wired.oauth_http, EgressOAuthHTTP)
    assert wired.oauth_http.transport.allowed_hosts == MICROSOFT_HOSTS
    assert wired.oauth_redirect_uri == config.public_origin + "/api/v1/oauth/callback"
    assert off.oauth_http is None and off.oauth_redirect_uri is None
    # Reading Microsoft 365 inboxes needs both switches (documents 106 and 108).
    assert wired.graph_reader is None
    reading = mail_parts(base, api(api_document(microsoft_mail=True, mail_reading=True, **keyed)))
    assert reading.graph_reader is not None and reading.graph_reader.http is reading.oauth_http
    assert mail_parts(base, api(api_document(mail_reading=True, **keyed))).graph_reader is None
    # Gmail (decision D5): Google's three server hosts, alone or with Microsoft's.
    with pytest.raises(ValueError, match="mailbox key"):
        api(api_document(google_mail=True))
    google = mail_parts(base, api(api_document(google_mail=True, **keyed)))
    assert isinstance(google.oauth_http, EgressOAuthHTTP)
    assert google.oauth_http.transport.allowed_hosts == GOOGLE_HOSTS
    both = mail_parts(base, api(api_document(google_mail=True, microsoft_mail=True, **keyed)))
    assert isinstance(both.oauth_http, EgressOAuthHTTP)
    assert both.oauth_http.transport.allowed_hosts == GOOGLE_HOSTS | MICROSOFT_HOSTS
    assert "accounts.google.com" not in GOOGLE_HOSTS  # the browser's host, never the server's


def test_provision_refuses_microsoft_mail_without_the_mailbox_key(tmp_path: Path) -> None:
    with pytest.raises(provision.Refused, match="mailbox_key_required"):
        provision.api_document(
            tmp_path,
            [],
            identity={},
            public_origin="https://localhost:8443",
            scheduler=False,
            mail_reading=False,
            live={},
            microsoft_mail=True,
        )
