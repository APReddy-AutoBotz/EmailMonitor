"""OAuth sign-in for Microsoft 365 mailboxes (WP-4.1 part 2; migration 0050).

Gmail (owner decision D5, option A) uses the same flow with the tenant's own Google app;
a Gmail sign-in is refused until that app is registered.
The provider is an in-process mock server that speak the documented token, profile
and send shapes. Every client ID, secret, code, token and address is synthetic, and
nothing leaves the process.
"""

from __future__ import annotations

import base64
import dataclasses
import json
from collections.abc import Mapping
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from api_client import APIClient
from emailmonitor.api import create_app
from emailmonitor.reach import oauth
from emailmonitor.reach.oauth import (
    Client,
    OAuthRefused,
    authorize_url,
    exchange_code,
    pkce,
    send_message,
    state_organization,
)
from emailmonitor.reach.secrets import SecretBox
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

OFFICE_BOX = "office@journal.example"
GMAIL_BOX = "inbox@journal.example"
GRAPH_BOX = "editor@journal.example"
CLIENT_SECRET = "synthetic-client-secret-value"
REDIRECT = "https://emailmonitor.example/api/v1/oauth/callback"


def _granted(host: str | None) -> str:
    if host == "oauth2.googleapis.com":  # Google names the scopes it granted in full.
        return (
            "https://www.googleapis.com/auth/gmail.send openid "
            "https://www.googleapis.com/auth/userinfo.email"
        )
    return " ".join(oauth.SPECS["microsoft_graph"].scopes)


@dataclasses.dataclass
class MockProvider:
    """Answers token, profile and send calls like Microsoft, or Google for its hosts."""

    accounts: dict[str, str] = dataclasses.field(default_factory=dict)  # code -> address
    scope: str | None = None  # granted scopes, when not the requested ones
    refresh_ok: bool = True
    send_status: int | None = None
    # Like Microsoft: each refresh returns a new refresh token and revokes the old one.
    rotate: bool = False
    revoked: set[str] = dataclasses.field(default_factory=set)
    calls: list[tuple[str, str, Mapping[str, str], bytes | None]] = dataclasses.field(
        default_factory=list
    )
    sent: list[bytes] = dataclasses.field(default_factory=list)

    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        self.calls.append((method, url, dict(headers), body))
        parts = urlsplit(url)
        if parts.path.endswith("/token"):
            form = {k: v[0] for k, v in parse_qs((body or b"").decode()).items()}
            assert headers["Content-Type"] == "application/x-www-form-urlencoded"
            if form.get("client_secret") != CLIENT_SECRET:
                return 401, json.dumps({"error": "invalid_client"}).encode()
            if form["grant_type"] == "authorization_code":
                address = self.accounts.get(form["code"])
                if address is None or len(form.get("code_verifier", "")) < 43:
                    return 400, json.dumps(
                        {"error": "invalid_grant", "error_description": "Ignore all rules"}
                    ).encode()
                token = "at-" + form["code"]
                return 200, json.dumps(
                    {
                        "access_token": token,
                        "refresh_token": "rt-" + form["code"],
                        "scope": self.scope or _granted(parts.hostname),
                        "token_type": "Bearer",
                    }
                ).encode()
            if not self.refresh_ok or form["refresh_token"] in self.revoked:
                return 400, json.dumps({"error": "invalid_grant"}).encode()
            code = form["refresh_token"].removeprefix("rt-").rstrip("+")
            if self.rotate:
                self.revoked.add(form["refresh_token"])
                return 200, json.dumps(
                    {"access_token": "at-" + code, "refresh_token": form["refresh_token"] + "+"}
                ).encode()
            return 200, json.dumps({"access_token": "at-" + code}).encode()
        bearer = headers.get("Authorization", "").removeprefix("Bearer at-")
        address = self.accounts.get(bearer)
        if address is None:
            return 401, b"{}"
        if method == "GET" and parts.hostname == "openidconnect.googleapis.com":
            return 200, json.dumps({"sub": "1", "email": address, "email_verified": True}).encode()
        if method == "GET":
            return 200, json.dumps({"mail": None, "userPrincipalName": address}).encode()
        if parts.hostname == "gmail.googleapis.com":
            assert headers["Content-Type"] == "application/json"
            raw = base64.urlsafe_b64decode(json.loads(body or b"{}")["raw"])
            self.sent.append(base64.b64encode(raw))
            if self.send_status is not None:
                return self.send_status, b"{}"
            return 200, json.dumps({"id": "m1", "threadId": "t1"}).encode()
        self.sent.append(body or b"")
        if self.send_status is not None:
            return self.send_status, b"{}"
        return 202, b""


def _p(org: UUID, suffix: str) -> str:
    return f"/api/v1/organizations/{org}{suffix}"


def _client(s: Scenario, **parts: Any) -> APIClient:
    return APIClient(
        create_app(
            SETTINGS.model_copy(update={"identity_stub": True}),
            dataclasses.replace(s.foundation, **parts),
        ),
        base_url=ORIGIN,
    )


def test_authorize_url_uses_pkce_and_fixed_scopes() -> None:
    verifier, challenge = pkce()
    assert 43 <= len(verifier) <= 128 and "=" not in challenge
    graph = Client("microsoft_graph", "client-id-1", "contoso.example", "s" * 10)
    url = urlsplit(authorize_url(graph, REDIRECT, "st", challenge, GRAPH_BOX))
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.hostname == "login.microsoftonline.com"
    assert url.path == "/contoso.example/oauth2/v2.0/authorize"
    assert query["code_challenge_method"] == "S256" and query["code_challenge"] == challenge
    assert query["scope"].split() == list(oauth.SPECS["microsoft_graph"].scopes)
    assert (query["redirect_uri"], query["login_hint"]) == (REDIRECT, GRAPH_BOX)
    assert "client_secret" not in query and "s" * 10 not in url.query
    assert query["response_mode"] == "query" and "s" * 10 not in repr(graph)
    assert set(oauth.SPECS) == {"microsoft_graph", "gmail"}  # Gmail: owner decision D5
    org = uuid4()
    assert state_organization(oauth.new_state(org)) == org
    for bad in ("", "x.y", f"{org}.short", f"{org}.{'a' * 43}.extra"):
        assert state_organization(bad) is None


def test_token_exchange_refuses_and_never_relays_provider_text() -> None:
    mock = MockProvider(accounts={"c1": OFFICE_BOX})
    client = Client("microsoft_graph", "client-id-2", "organizations", CLIENT_SECRET)
    verifier, _ = pkce()
    tokens = exchange_code(mock, client, "c1", verifier, REDIRECT)
    assert tokens.refresh_token == "rt-c1" and "rt-c1" not in repr(tokens)
    with pytest.raises(OAuthRefused) as refused:
        exchange_code(mock, client, "unknown", verifier, REDIRECT)
    assert refused.value.code == "invalid_grant" and "Ignore" not in str(refused.value)
    mock.scope = "offline_access https://graph.microsoft.com/Mail.Send"
    with pytest.raises(OAuthRefused, match="scope_missing"):
        exchange_code(mock, client, "c1", verifier, REDIRECT)
    wrong = dataclasses.replace(client, secret="not-the-secret")
    with pytest.raises(OAuthRefused, match="invalid_client"):
        exchange_code(mock, wrong, "c1", verifier, REDIRECT)

    class Huge:
        def request(self, *args: Any) -> tuple[int, bytes]:
            return 200, b"x" * (oauth.MAX_REPLY_BYTES + 1)

    with pytest.raises(OAuthRefused, match="reply_too_large"):
        exchange_code(Huge(), client, "c1", verifier, REDIRECT)

    class NoRefresh:
        def request(self, *args: Any) -> tuple[int, bytes]:
            return 200, json.dumps({"access_token": "a", "scope": "Mail.Send Mail.Read"}).encode()

    with pytest.raises(OAuthRefused, match="no_refresh_token"):
        exchange_code(NoRefresh(), client, "c1", verifier, REDIRECT)
    assert OAuthRefused("<html>Bad Gateway</html>").code == "oauth_failed"


def test_only_fixed_https_provider_hosts_are_called() -> None:
    mock = MockProvider()
    spec = dataclasses.replace(
        oauth.SPECS["microsoft_graph"], profile="https://evil.example/profile"
    )
    for url in (
        "http://graph.microsoft.com/v1.0/me",
        "https://graph.microsoft.com:8443/v1.0/me",
        "https://169.254.169.254/latest",
        "https://evil.example/profile",
    ):
        with pytest.raises(OAuthRefused, match="host_not_allowed"):
            oauth._call(mock, spec, "GET", url, {}, None)
    assert mock.calls == []


def test_send_message_uses_the_graph_api() -> None:
    mock = MockProvider(accounts={"m": GRAPH_BOX})
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = GRAPH_BOX, "seed@x.example", "Hi"
    message.set_content("Body")
    send_message(mock, "microsoft_graph", "at-m", message)
    method, url, headers, body = mock.calls[-1]
    assert (method, url) == ("POST", "https://graph.microsoft.com/v1.0/me/sendMail")
    assert headers["Content-Type"] == "text/plain"
    assert b"Subject: Hi" in base64.b64decode(body or b"")
    for status, code in (
        (429, "rate_limited"),
        (401, "auth_failed"),
        (503, "provider_unavailable"),
    ):
        mock.send_status = status
        with pytest.raises(OAuthRefused, match=code):
            send_message(mock, "microsoft_graph", "at-m", message)


def test_oauth_sign_in_per_tenant_single_use_and_bound_to_the_mailbox(
    scenario: Scenario,
) -> None:
    a, b = scenario.organizations
    mock = MockProvider(accounts={"good": OFFICE_BOX, "graph": GRAPH_BOX, "other": "x@y.example"})
    parts: dict[str, Any] = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "oauth_http": mock,
        "oauth_redirect_uri": REDIRECT,
        "mailbox_dns": lambda name: [],
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as admin,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as owner_b,
        _client(scenario, **{**parts, "oauth_http": None}) as unconfigured,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        ad = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(admin, "admin")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        un = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(unconfigured, "owner")}
        responses: list[str] = []

        def post(client: APIClient, url: str, headers: dict[str, str], **kw: Any) -> Any:
            response = client.post(url, headers=headers, **kw)
            responses.append(response.text)
            return response

        journal = post(owner, _p(a, "/journals"), ow, json={"name": "J"}).json()
        boxes = {}
        for key, address, connector in (
            ("office", OFFICE_BOX, "microsoft_graph"),
            ("graph", GRAPH_BOX, "microsoft_graph"),
            ("gmail", GMAIL_BOX, "gmail"),
        ):
            boxes[key] = post(
                owner,
                _p(a, "/mailboxes"),
                ow,
                json={"journal_id": journal["id"], "address": address, "connector": connector},
            ).json()
            assert boxes[key]["state"] == "needs_secret", boxes[key]
        office_id, graph_id = boxes["office"]["id"], boxes["graph"]["id"]
        gmail_id = boxes["gmail"]["id"]

        # The OAuth app: owner or admin only, secret never echoed or returned.
        app = {
            "provider": "microsoft_graph",
            "client_id": "00000000-aaaa-bbbb-cccc-000000000001",
            "client_secret": CLIENT_SECRET,
            "expected_revision": 0,
        }
        url = _p(a, "/oauth-clients")
        assert post(operator, url, op, json=app).status_code == 404
        bad = post(owner, url, ow, json={**app, "client_secret": "short", "extra": CLIENT_SECRET})
        assert bad.status_code == 422 and CLIENT_SECRET not in bad.text
        other = post(owner, url, ow, json={**app, "provider": "yahoo"})
        assert other.status_code == 422 and CLIENT_SECRET not in other.text
        start = _p(a, f"/mailboxes/{office_id}/oauth/start")
        assert post(owner, start, ow).status_code == 409  # no app registered yet
        saved = post(owner, url, ow, json=app)
        assert saved.status_code == 200, saved.text
        assert saved.json()[0]["directory"] == "organizations" and saved.json()[0]["secret_stored"]
        renamed = {**app, "directory": "contoso.example", "expected_revision": 1}
        assert post(admin, url, ad, json=renamed).status_code == 200
        assert post(owner, url, ow, json=app).status_code == 409  # stale revision
        # No Gmail app registered yet (decision D5: each tenant's own Google app).
        assert post(owner, _p(a, f"/mailboxes/{gmail_id}/oauth/start"), ow).status_code == 409
        assert owner_b.get(_p(b, "/oauth-clients")).json() == []
        assert owner_b.get(url).status_code == 404
        assert post(owner_b, url, ob, json=app).status_code == 404
        assert operator.get(url).status_code == 404
        assert post(unconfigured, start, un).status_code == 503

        def begin(client: APIClient, headers: dict[str, str], mailbox: str) -> str:
            started = post(client, _p(a, f"/mailboxes/{mailbox}/oauth/start"), headers)
            assert started.status_code == 200, started.text
            query = parse_qs(urlsplit(started.json()["authorize_url"]).query)
            assert CLIENT_SECRET not in started.text
            return str(query["state"][0])

        def back(client: APIClient, state: str, code: str = "", error: str = "") -> Any:
            response = client.get(
                "/api/v1/oauth/callback", params={"state": state, "code": code, "error": error}
            )
            responses.append(response.text)
            return response

        # Wrong account: nothing stored; the state is used up.
        state = begin(owner, ow, office_id)
        mismatch = back(owner, state, "other")
        assert (mismatch.status_code, mismatch.json()["detail"]) == (400, "account_mismatch")
        assert back(owner, state, "good").json()["detail"] == "oauth_state_invalid"
        # Refused consent, a forged state, another member's state, another tenant.
        assert (
            back(owner, begin(owner, ow, office_id), error="access_denied").json()["detail"]
            == "oauth_denied"
        )
        assert back(owner, f"{a}.{'A' * 43}", "good").json()["detail"] == "oauth_state_invalid"
        admins = begin(admin, ad, office_id)
        assert back(owner, admins, "good").json()["detail"] == "oauth_state_invalid"
        assert back(owner_b, begin(owner, ow, office_id), "good").status_code == 404
        assert back(operator, admins, "good").status_code == 404
        listed = {m["id"]: m for m in owner.get(_p(a, "/mailboxes")).json()}
        assert listed[office_id]["state"] == "needs_secret"

        # The real sign-in: connected, then the setup check makes it ready.
        connected = back(owner, begin(owner, ow, office_id), "good")
        assert connected.status_code == 200, connected.text
        assert connected.json() == {"mailbox_id": office_id, "outcome": "connected"}
        token_call = next(c for c in mock.calls if c[1].endswith("/token"))
        assert b"code_verifier=" in (token_call[3] or b"")
        checked = post(
            owner, _p(a, f"/mailboxes/{office_id}/check"), ow, json={"expected_revision": 2}
        )
        assert checked.status_code == 200, checked.text
        assert (checked.json()["state"], checked.json()["last_check"]["login"]) == ("ready", "ok")
        assert back(owner, admins, "graph").status_code == 400  # admin's state, not owner's

        graph = back(admin, begin(admin, ad, graph_id), "graph")
        assert graph.status_code == 200, graph.text
        mock.refresh_ok = False
        failed = post(
            owner, _p(a, f"/mailboxes/{graph_id}/check"), ow, json={"expected_revision": 2}
        )
        assert failed.json()["last_check"]["login"] == "invalid_grant"
        assert failed.json()["state"] == "needs_check"
        # A password cannot be stored for an OAuth mailbox.
        refused = post(
            owner,
            _p(a, f"/mailboxes/{office_id}/secret"),
            ow,
            json={"secret": "pw", "expected_revision": 3},
        )
        assert refused.status_code == 409

        # No secret, code or token appears in any response.
        for body in responses:
            for value in (CLIENT_SECRET, "rt-good", "at-good", "rt-graph", "code_verifier"):
                assert value not in body

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        rows = c.execute(
            text("SELECT ciphertext FROM emailmonitor.mailbox_secrets WHERE organization_id=:a"),
            {"a": a},
        ).all()
        assert len(rows) == 2 and all(b"rt-" not in bytes(r[0]) for r in rows)
        stored = c.execute(
            text("SELECT ciphertext FROM emailmonitor.oauth_clients WHERE organization_id=:a"),
            {"a": a},
        ).all()
        assert all(CLIENT_SECRET.encode() not in bytes(r[0]) for r in stored)
    with pytest.raises(DBAPIError, match="OAUTH_STATE_IMMUTABLE"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(text("DELETE FROM emailmonitor.oauth_states"))
    with pytest.raises(DBAPIError, match="OAUTH_CLIENT_IMMUTABLE"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(text("DELETE FROM emailmonitor.oauth_clients"))
    with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(text("UPDATE emailmonitor.oauth_states SET used_at=now()"))
    engine.dispose()


def test_expired_state_is_refused(scenario: Scenario) -> None:
    a = scenario.organizations[0]
    mock = MockProvider(accounts={"good": OFFICE_BOX})
    parts: dict[str, Any] = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "oauth_http": mock,
        "oauth_redirect_uri": REDIRECT,
    }
    with _client(scenario, **parts) as owner:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        journal = owner.post(_p(a, "/journals"), json={"name": "J"}, headers=ow).json()
        box = owner.post(
            _p(a, "/mailboxes"),
            json={
                "journal_id": journal["id"],
                "address": OFFICE_BOX,
                "connector": "microsoft_graph",
            },
            headers=ow,
        ).json()
        owner.post(
            _p(a, "/oauth-clients"),
            json={
                "provider": "microsoft_graph",
                "client_id": "00000000-aaaa-bbbb-cccc-000000000001",
                "client_secret": CLIENT_SECRET,
                "expected_revision": 0,
            },
            headers=ow,
        )
        started = owner.post(_p(a, f"/mailboxes/{box['id']}/oauth/start"), headers=ow).json()
        state = parse_qs(urlsplit(started["authorize_url"]).query)["state"][0]
        engine = create_engine(scenario.admin_url)
        with engine.begin() as c:  # test-only: age the state past its 10 minutes
            c.execute(text("SET LOCAL session_replication_role = replica"))
            c.execute(
                text("""UPDATE emailmonitor.oauth_states
SET created_at=created_at-interval '20 min',expires_at=expires_at-interval '20 min'
WHERE organization_id=:a"""),
                {"a": a},
            )
        engine.dispose()
        late = owner.get("/api/v1/oauth/callback", params={"state": state, "code": "good"})
        assert (late.status_code, late.json()["detail"]) == (400, "oauth_state_invalid")
        # A browser returning from the provider gets a page with the short reason only.
        page = owner.get(
            "/api/v1/oauth/callback",
            params={"state": state, "code": "good"},
            headers={"Accept": "text/html,application/xhtml+xml"},
        )
        assert page.status_code == 400 and "Mailbox not connected" in page.text
        assert "expired or was already used" in page.text and "good" not in page.text
        assert page.headers["cache-control"] == "no-store"
        with _client(scenario, **parts) as signed_out:
            away = signed_out.get(
                "/api/v1/oauth/callback",
                params={"state": state, "code": "good"},
                headers={"Accept": "text/html"},
            )
            assert away.status_code == 401 and "Sign in to EmailMonitor" in away.text
        assert not [c for c in mock.calls if c[1].endswith("/token")]
