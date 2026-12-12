"""The sending dispatcher (document 106, "Sender wiring"), two tenants, mock providers.

A campaign is sent from a signed-in Microsoft 365 mailbox through Graph: the operator
who dispatches it never sees the mailbox's secrets, and another tenant cannot send
from it. A Gmail mailbox (decision D5, option A) signs in with the tenant's own Google
app, asking only to send, and sends through the Gmail API. Nothing leaves the process.
"""

from __future__ import annotations

import base64
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from api_client import APIClient
from emailmonitor.identity.foundation import COOKIE
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.campaigns import SendRefused
from emailmonitor.reach.dispatcher import MailboxSender
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import NOON, Clock, _second_job, sender_details
from test_oauth_mailboxes_tenant import (
    CLIENT_SECRET,
    GRAPH_BOX,
    REDIRECT,
    MockProvider,
    _client,
    _p,
)
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

GMAIL_BOX = "editor@gmail-journal.example"
GOOGLE_CLIENT = "123456789012-abcdefghijklmnop.apps.googleusercontent.com"


def _signed_in_mailbox(
    owner: APIClient,
    ow: dict[str, str],
    org: UUID,
    connector: str = "microsoft_graph",
    address: str = GRAPH_BOX,
    code: str = "graph",
) -> str:
    journal = owner.post(_p(org, "/journals"), json={"name": "J"}, headers=ow).json()
    box = owner.post(
        _p(org, "/mailboxes"),
        json={"journal_id": journal["id"], "address": address, "connector": connector},
        headers=ow,
    ).json()
    client_id = GOOGLE_CLIENT if connector == "gmail" else "00000000-aaaa-bbbb-cccc-000000000001"
    app = {
        "provider": connector,
        "client_id": client_id,
        "client_secret": CLIENT_SECRET,
        "expected_revision": 0,
    }
    assert owner.post(_p(org, "/oauth-clients"), json=app, headers=ow).status_code == 200
    started = owner.post(_p(org, f"/mailboxes/{box['id']}/oauth/start"), headers=ow).json()
    authorize = urlsplit(started["authorize_url"])
    query = {k: v[0] for k, v in parse_qs(authorize.query).items()}
    if connector == "gmail":
        # Only the sensitive send scope and the address; never a restricted Gmail scope.
        assert authorize.hostname == "accounts.google.com"
        assert authorize.path == "/o/oauth2/v2/auth"
        assert query["scope"] == "openid email https://www.googleapis.com/auth/gmail.send"
        assert (query["access_type"], query["prompt"]) == ("offline", "consent")
        assert query["client_id"] == GOOGLE_CLIENT and query["code_challenge_method"] == "S256"
    state = query["state"]
    back = owner.get("/api/v1/oauth/callback", params={"state": state, "code": code})
    assert back.status_code == 200, back.text
    checked = owner.post(
        _p(org, f"/mailboxes/{box['id']}/check"), json={"expected_revision": 2}, headers=ow
    )
    assert checked.json()["state"] == "ready", checked.text
    return str(box["id"])


def test_campaign_sends_through_graph_without_exposing_secrets(scenario: Scenario) -> None:
    a, b = scenario.organizations
    results, job = prepared(scenario)
    jobs = [job, _second_job(results, a)]
    contacts = tuple(
        contact for j in jobs for contact in results.contacts(a, Filters(job_id=j), limit=50).items
    )
    mock = MockProvider(accounts={"graph": GRAPH_BOX})
    box = SecretBox(bytes(32))
    parts: dict[str, Any] = {
        "mailbox_secrets": box,
        "oauth_http": mock,
        "oauth_redirect_uri": REDIRECT,
        "mailbox_dns": lambda name: [],
        "mail_sender": MailboxSender(box, mock),
        "reach_clock": Clock(),
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as viewer,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        scenario.login(viewer, "viewer")
        scenario.login(owner_b, "owner_b")
        mailbox = _signed_in_mailbox(owner, ow, a)
        sender_details(owner, a, ow)
        template = operator.post(
            _p(a, "/templates"),
            json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
            headers=op,
        ).json()
        made = operator.post(
            _p(a, "/campaigns"),
            json={
                "name": "Graph",
                "template_id": template["id"],
                "mailbox_id": mailbox,
                "recipients": [
                    {"batch_id": str(x.batch_id), "association_id": str(x.association_id)}
                    for x in contacts
                ],
                "window_start": 9,
                "window_end": 17,
            },
            headers=op,
        )
        assert made.status_code == 201, made.text
        path = _p(a, f"/campaigns/{made.json()['id']}")
        assert owner.post(path + "/approve", json={"expected_revision": 1}, headers=ow).is_success
        first = sorted((x.normalized_address or x.raw_address).lower() for x in contacts)[0]
        owner.post(_p(a, "/seed-addresses"), json={"address": first}, headers=ow)

        # The operator dispatches; the dispatcher refreshes the token and sends by Graph.
        before = len(mock.calls)
        sent = operator.post(path + "/send-next", headers=op)
        assert sent.json()["outcome"] == "sent", sent.text
        calls = mock.calls[before:]
        assert [c[0] for c in calls] == ["POST", "POST"]
        assert calls[0][1].endswith("/oauth2/v2.0/token") and calls[1][1].endswith("/sendMail")
        assert calls[1][2]["Authorization"] == "Bearer at-graph"
        delivered = message_from_bytes(base64.b64decode(mock.sent[-1]), policy=policy.default)
        assert delivered["To"] == first and delivered["From"].addresses[0].addr_spec == GRAPH_BOX
        body = delivered.get_body()
        assert body is not None and "Example Journals Ltd" in body.get_content()
        assert CLIENT_SECRET not in sent.text and "rt-graph" not in sent.text

        # A refusal from Microsoft is a short code on the recipient, never provider text.
        mock.send_status = 429
        parts["reach_clock"].now = NOON.replace(minute=5)
        failed = operator.post(path + "/send-next", headers=op).json()
        assert failed["outcome"] in ("failed", "skipped_not_seed"), failed

        message = EmailMessage()
        message["From"] = GRAPH_BOX
        message["To"] = first
        message.set_content("x")
        dispatcher = MailboxSender(box, mock)
        with pytest.raises(SendRefused, match="tenant_session_required"):
            dispatcher(UUID(mailbox), message)
        database = scenario.foundation.database

        # Tenant B: nothing to send from in its own tenant, and no access to A's.
        token_b = str(owner_b.cookies.get(COOKIE))
        with database.tenant(token_b, b, Capability.READ_ORGANIZATION) as (c, _):
            with pytest.raises(SendRefused, match="mailbox_cannot_send"):
                dispatcher.deliver(c, b, UUID(mailbox), message)
        with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"):
            with database.tenant(token_b, b, Capability.READ_ORGANIZATION) as (c, _):
                dispatcher.deliver(c, a, UUID(mailbox), message)
        # A viewer of tenant A cannot send either.
        token_v = str(viewer.cookies.get(COOKIE))
        with pytest.raises(DBAPIError, match="SENDER_ROLE_REQUIRED"):
            with database.tenant(token_v, a, Capability.READ_ORGANIZATION) as (c, _):
                dispatcher.deliver(c, a, UUID(mailbox), message)
        # The From address must be the mailbox's own.
        token_o = str(operator.cookies.get(COOKIE))
        forged = EmailMessage()
        forged["From"] = "someone@else.example"
        forged["To"] = first
        forged.set_content("x")
        with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
            with pytest.raises(SendRefused, match="sender_mismatch"):
                dispatcher.deliver(c, a, UUID(mailbox), forged)


def test_gmail_signs_in_with_own_google_app_and_sends(scenario: Scenario) -> None:
    a, b = scenario.organizations
    mock = MockProvider(accounts={"gm": GMAIL_BOX})
    box = SecretBox(bytes(32))
    parts: dict[str, Any] = {
        "mailbox_secrets": box,
        "oauth_http": mock,
        "oauth_redirect_uri": REDIRECT,
        "mailbox_dns": lambda name: [],
        "mail_sender": MailboxSender(box, mock),
        "reach_clock": Clock(),
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        scenario.login(operator, "operator")
        scenario.login(owner_b, "owner_b")
        mailbox = _signed_in_mailbox(owner, ow, a, "gmail", GMAIL_BOX, "gm")
        hosts = {urlsplit(call[1]).hostname for call in mock.calls}
        assert hosts == {"oauth2.googleapis.com", "openidconnect.googleapis.com"}
        # Tenant B sees no Google app of tenant A's.
        assert owner_b.get(_p(b, "/oauth-clients")).json() == []

        message = EmailMessage()
        message["From"] = GMAIL_BOX
        message["To"] = "seed@journal.example"
        message["Subject"] = "Invitation"
        message.set_content("Dear author,")
        dispatcher = MailboxSender(box, mock)
        database = scenario.foundation.database
        token_o = str(operator.cookies.get(COOKIE))
        before = len(mock.calls)
        with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
            dispatcher.deliver(c, a, UUID(mailbox), message)
        calls = mock.calls[before:]
        assert [c[1] for c in calls] == [
            "https://oauth2.googleapis.com/token",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        ]
        assert calls[1][2]["Authorization"] == "Bearer at-gm"
        delivered = message_from_bytes(base64.b64decode(mock.sent[-1]), policy=policy.default)
        assert delivered["Subject"] == "Invitation" and delivered["To"] == "seed@journal.example"

        # Google's refusals are short codes, never provider text.
        mock.send_status = 429
        with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
            with pytest.raises(SendRefused, match="rate_limited"):
                dispatcher.deliver(c, a, UUID(mailbox), message)
        token_b = str(owner_b.cookies.get(COOKIE))
        with database.tenant(token_b, b, Capability.READ_ORGANIZATION) as (c, _):
            with pytest.raises(SendRefused, match="mailbox_cannot_send"):
                dispatcher.deliver(c, b, UUID(mailbox), message)


def test_rotated_refresh_token_is_stored_and_used_next(scenario: Scenario) -> None:
    """A provider that rotates refresh tokens (Microsoft may) keeps the mailbox signed in.

    Each send stores the new token, sealed, on top of the secret row it used; the next
    send and the setup check use it. Nobody reads the rotations table directly, another
    tenant cannot store one, and signing the mailbox in again supersedes every rotation.
    """
    a, b = scenario.organizations
    mock = MockProvider(accounts={"graph": GRAPH_BOX})
    box = SecretBox(bytes(32))
    parts: dict[str, Any] = {
        "mailbox_secrets": box,
        "oauth_http": mock,
        "oauth_redirect_uri": REDIRECT,
        "mailbox_dns": lambda name: [],
        "mail_sender": MailboxSender(box, mock),
        "reach_clock": Clock(),
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        scenario.login(operator, "operator")
        scenario.login(owner_b, "owner_b")
        mailbox = _signed_in_mailbox(owner, ow, a)
        mock.rotate = True
        message = EmailMessage()
        message["From"] = GRAPH_BOX
        message["To"] = "seed@journal.example"
        message.set_content("x")
        dispatcher = MailboxSender(box, mock)
        database = scenario.foundation.database
        token_o = str(operator.cookies.get(COOKIE))

        def refresh_tokens_used() -> list[str]:
            return [
                parse_qs((call[3] or b"").decode())["refresh_token"][0]
                for call in mock.calls
                if call[1].endswith("/token") and b"grant_type=refresh_token" in (call[3] or b"")
            ]

        # Three sends in a row: each uses the token the previous one received.
        before = len(refresh_tokens_used())
        for _ in range(3):
            with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
                dispatcher.deliver(c, a, UUID(mailbox), message)
        assert refresh_tokens_used()[before:] == ["rt-graph", "rt-graph+", "rt-graph++"]
        assert len(mock.sent) == 3

        # The setup check uses the newest token too, and stores the next one.
        mailbox_now = owner.get(_p(a, "/mailboxes")).json()
        revision = next(m for m in mailbox_now if m["id"] == mailbox)["row_version"]
        checked = owner.post(
            _p(a, f"/mailboxes/{mailbox}/check"),
            json={"expected_revision": revision},
            headers=ow,
        )
        assert checked.json()["state"] == "ready", checked.text
        assert refresh_tokens_used()[-1] == "rt-graph+++"
        with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
            dispatcher.deliver(c, a, UUID(mailbox), message)
        assert refresh_tokens_used()[-1] == "rt-graph++++"

        # Sealed only: no token in plain text in the table, which the runtime cannot read.
        with pytest.raises(DBAPIError, match="permission denied"):
            with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
                c.execute(text("SELECT 1 FROM emailmonitor.mailbox_token_rotations"))

        # Tenant B cannot store a rotation for tenant A's mailbox, nor read its token.
        token_b = str(owner_b.cookies.get(COOKIE))
        with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"):
            with database.tenant(token_b, b, Capability.READ_ORGANIZATION) as (c, _):
                c.execute(
                    text(
                        "SELECT emailmonitor.store_rotated_refresh_token(:org,:id,1,1,:nonce,:ct)"
                    ),
                    {"org": a, "id": UUID(mailbox), "nonce": bytes(12), "ct": bytes(32)},
                )
        with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"):
            with database.tenant(token_b, b, Capability.READ_ORGANIZATION) as (c, _):
                c.execute(
                    text("SELECT * FROM emailmonitor.mailbox_oauth_secret(:org,:id)"),
                    {"org": a, "id": UUID(mailbox)},
                )
        # Tenant B's own mailbox does not exist in A: nothing to store on.
        with pytest.raises(DBAPIError, match="OAUTH_MAILBOX_REQUIRED"):
            with database.tenant(token_b, b, Capability.READ_ORGANIZATION) as (c, _):
                c.execute(
                    text(
                        "SELECT emailmonitor.store_rotated_refresh_token(:org,:id,1,1,:nonce,:ct)"
                    ),
                    {"org": b, "id": UUID(mailbox), "nonce": bytes(12), "ct": bytes(32)},
                )

        # A stale base version stores nothing.
        with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
            stored: object = c.execute(
                text("SELECT emailmonitor.store_rotated_refresh_token(:org,:id,999,1,:nonce,:ct)"),
                {"org": a, "id": UUID(mailbox), "nonce": bytes(12), "ct": bytes(32)},
            ).scalar_one()
        assert stored is False

        # Signing in again replaces the secret row; older rotations stop counting.
        mock.rotate = False
        mock.accounts["graph2"] = GRAPH_BOX
        started = owner.post(_p(a, f"/mailboxes/{mailbox}/oauth/start"), headers=ow).json()
        state = parse_qs(urlsplit(started["authorize_url"]).query)["state"][0]
        assert owner.get(
            "/api/v1/oauth/callback", params={"state": state, "code": "graph2"}
        ).is_success
        revision = next(m for m in owner.get(_p(a, "/mailboxes")).json() if m["id"] == mailbox)[
            "row_version"
        ]
        again = owner.post(
            _p(a, f"/mailboxes/{mailbox}/check"),
            json={"expected_revision": revision},
            headers=ow,
        )
        assert again.json()["state"] == "ready", again.text
        assert refresh_tokens_used()[-1] == "rt-graph2"
        with database.tenant(token_o, a, Capability.READ_ORGANIZATION) as (c, _):
            dispatcher.deliver(c, a, UUID(mailbox), message)
        assert refresh_tokens_used()[-1] == "rt-graph2"
        assert "rt-graph" not in checked.text
