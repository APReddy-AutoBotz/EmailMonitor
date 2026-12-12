"""The sending dispatcher (document 106, "Sender wiring"), two tenants, mock Microsoft.

A campaign is sent from a signed-in Microsoft 365 mailbox through Graph: the operator
who dispatches it never sees the mailbox's secrets, and another tenant cannot send
from it. Nothing leaves the process.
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


def _signed_in_mailbox(owner: APIClient, ow: dict[str, str], org: UUID) -> str:
    journal = owner.post(_p(org, "/journals"), json={"name": "J"}, headers=ow).json()
    box = owner.post(
        _p(org, "/mailboxes"),
        json={"journal_id": journal["id"], "address": GRAPH_BOX, "connector": "microsoft_graph"},
        headers=ow,
    ).json()
    app = {
        "provider": "microsoft_graph",
        "client_id": "00000000-aaaa-bbbb-cccc-000000000001",
        "client_secret": CLIENT_SECRET,
        "expected_revision": 0,
    }
    assert owner.post(_p(org, "/oauth-clients"), json=app, headers=ow).status_code == 200
    started = owner.post(_p(org, f"/mailboxes/{box['id']}/oauth/start"), headers=ow).json()
    state = parse_qs(urlsplit(started["authorize_url"]).query)["state"][0]
    back = owner.get("/api/v1/oauth/callback", params={"state": state, "code": "graph"})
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
