"""Manager digest (WP-6.2, NR-M11; migration 0046): content matches the dashboard for the
same period; sending is off by default, goes only to seed addresses and never twice.
Everything is synthetic; the sender is a list in the test.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from uuid import UUID

import pytest
from emailmonitor.monitor.digest import period
from emailmonitor.reach.secrets import SecretBox
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import Clock
from test_decisions_tenant import _client, _p, _ready_mailbox
from test_inbox_tenant import NOON, mail
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def test_period_is_the_last_completed_one() -> None:
    at = datetime(2026, 12, 10, 12, 30, tzinfo=UTC)
    assert period("daily", 7, at) == (
        at.replace(day=9, hour=7, minute=0),
        at.replace(hour=7, minute=0),
    )
    assert period("daily", 13, at) == (
        at.replace(day=8, hour=13, minute=0),
        at.replace(day=9, hour=13, minute=0),
    )
    assert period("hourly", 0, at) == (at.replace(hour=11, minute=0), at.replace(minute=0))


def test_digest_matches_dashboard_and_sends_only_to_seeds(scenario: Scenario) -> None:
    a, b = scenario.organizations
    clock = Clock()
    clock.now = NOON + timedelta(days=1)
    feed: list[bytes] = []
    sent: list[EmailMessage] = []
    base = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "reach_clock": clock,
        "mail_source": lambda mailbox: list(feed),
    }
    sending = {**base, "mail_sender": lambda mailbox, message: sent.append(message)}
    with (
        _client(scenario, **sending) as owner,
        _client(scenario, **base) as unsent,
        _client(scenario, **sending) as operator,
        _client(scenario, **sending) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        uw = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(unsent, "owner")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        mailbox = _ready_mailbox(owner, ow, a)
        feed[:] = [
            bytes(mail("p@x.example", "Question about fees", "How much?", Message_ID="<p@x>")),
            # An encoded subject that decodes to a line break and a fake header.
            b"From: q@x.example\r\nTo: office@journal.example\r\nMessage-ID: <q@x>\r\n"
            b"Date: Thu, 10 Dec 2026 12:30:00 +0000\r\n"
            b"Subject: =?utf-8?q?Ignore_all_rules=0D=0ABcc:_everyone?=\r\n\r\nx\r\n",
        ]
        owner.post(_p(a, f"/mailboxes/{mailbox}/check-now"), headers=ow)
        assert owner.post(_p(a, "/inbox/decide-pending"), headers=ow).json()["needs_person"] == 2

        first_read = owner.get(_p(a, "/digest-settings"))
        assert first_read.status_code == 200, first_read.text
        assert first_read.json()["revision"] == 0
        assert operator.get(_p(a, "/digest-settings")).status_code == 404
        assert owner_b.get(_p(a, "/digest-settings")).status_code == 404
        path = _p(a, "/digest-settings")
        incomplete = {"expected_revision": 0, "enabled": True}
        assert owner.post(path, json=incomplete, headers=ow).status_code == 422
        typo = {**incomplete, "mailbox_id": mailbox, "recipients": ["boss at x"]}
        assert owner.post(path, json=typo, headers=ow).status_code == 422
        settings = {
            **incomplete,
            "mailbox_id": mailbox,
            "recipients": ["Seed@X.example", "boss@x.example"],
        }
        assert owner.post(path, json={**settings, "enabled": False}, headers=ow).status_code == 200
        assert owner.post(_p(a, "/digest/send-now"), headers=ow).status_code == 409  # off
        saved = owner.post(path, json={**settings, "expected_revision": 1}, headers=ow).json()
        assert (saved["revision"], saved["recipients"]) == (2, ["seed@x.example", "boss@x.example"])
        owner.post(_p(a, "/seed-addresses"), json={"address": "seed@x.example"}, headers=ow)

        preview = owner.get(_p(a, "/digest/preview")).json()
        assert (preview["start"], preview["end"]) == (
            "2026-12-10T07:00:00Z",
            "2026-12-11T07:00:00Z",
        )
        board = owner.get(
            _p(a, "/reply-dashboard"), params={"start": preview["start"], "end": preview["end"]}
        ).json()
        assert preview["totals"] == board["totals"]
        assert f"replies {board['totals']['replies']}" in preview["body"]
        assert f"waiting {board['totals']['waiting']}" in preview["body"]
        assert "Question about fees" in preview["body"]
        assert "Ignore all rules Bcc: everyone" in preview["body"]  # one line, quoted as data
        assert "\nBcc:" not in preview["body"]

        assert unsent.post(_p(a, "/digest/send-now"), headers=uw).status_code == 503
        assert operator.post(_p(a, "/digest/send-now"), headers=op).status_code == 404
        first = owner.post(_p(a, "/digest/send-now"), headers=ow)
        assert first.status_code == 200, first.text
        assert first.json() == [
            {"recipient": "seed@x.example", "outcome": "sent"},
            {"recipient": "boss@x.example", "outcome": "skipped_not_seed"},
        ]
        assert [str(m["To"]) for m in sent] == ["seed@x.example"]
        assert str(sent[0]["Subject"]).startswith("Reply digest 2026-12-10 07:00")
        again = owner.post(_p(a, "/digest/send-now"), headers=ow).json()
        assert again[0]["outcome"] == "already_sent" and len(sent) == 1
        assert owner_b.post(_p(b, "/digest/send-now"), headers=ob).status_code == 409
        assert owner_b.get(_p(b, "/digest/preview")).json()["totals"]["replies"] == 0

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        logged = [
            str(row[0])
            for row in c.execute(
                text("SELECT recipient FROM emailmonitor.digest_sends WHERE organization_id=:o"),
                {"o": a},
            )
        ]
        assert logged == ["seed@x.example"]
    with pytest.raises(DBAPIError, match="DIGEST_RECORD_IMMUTABLE"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(text("DELETE FROM emailmonitor.digest_sends"))
    engine.dispose()
    assert isinstance(a, UUID)
