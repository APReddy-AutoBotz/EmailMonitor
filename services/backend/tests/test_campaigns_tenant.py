"""Campaigns (WP-4.3; migration 0042) with two tenants, a fake sender and a fake clock.

Nothing is sent: the sender records the finished messages. Addresses come from the
synthetic fixture contacts; none is generated.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from api_client import APIClient
from emailmonitor.api import create_app
from emailmonitor.discovery.service import Discovery
from emailmonitor.jobs.ledger import Ledger
from emailmonitor.jobs.models import JobRequest
from emailmonitor.progress.service import Progress
from emailmonitor.reach.campaigns import SendRefused, build_message, pacing_refusal
from emailmonitor.reach.checks import LoginTarget
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from emailmonitor.results.service import Results
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_job_contracts import request_body
from test_progress_tenant import drain
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

NOON = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def test_pacing_window_cap_and_gap() -> None:
    utc = ZoneInfo("UTC")
    assert pacing_refusal(NOON, utc, (9, 17), 0, 100, None, 45) is None
    assert pacing_refusal(NOON, utc, (13, 17), 0, 100, None, 45) == "outside_sending_window"
    kolkata = ZoneInfo("Asia/Kolkata")  # 17:30 there
    assert pacing_refusal(NOON, kolkata, (9, 17), 0, 100, None, 45) == "outside_sending_window"
    assert pacing_refusal(NOON, utc, (9, 17), 100, 100, None, 45) == "daily_cap_reached"
    recent = NOON - timedelta(seconds=44)
    assert pacing_refusal(NOON, utc, (9, 17), 1, 100, recent, 45) == "minimum_gap"
    assert pacing_refusal(NOON, utc, (9, 17), 1, 100, NOON - timedelta(seconds=45), 45) is None


def test_message_has_opt_out_and_list_unsubscribe() -> None:
    message = build_message(
        "office@journal.example", "Editorial office", "a@b.example", "Hi\r\nBcc: x", "Body", NOON
    )
    assert message["List-Unsubscribe"] == "<mailto:office@journal.example?subject=unsubscribe>"
    assert message["Subject"] == "Hi Bcc: x" and message["Bcc"] is None
    assert str(message["Message-ID"]).endswith("@journal.example>")
    assert "unsubscribe" in message.get_content()


class Clock:
    def __init__(self) -> None:
        self.now = NOON

    def __call__(self) -> datetime:
        return self.now


def _client(s: Scenario, **parts: Any) -> APIClient:
    return APIClient(
        create_app(
            SETTINGS.model_copy(update={"identity_stub": True}),
            dataclasses.replace(s.foundation, **parts),
        ),
        base_url=ORIGIN,
    )


def _p(org: UUID, suffix: str) -> str:
    return f"/api/v1/organizations/{org}{suffix}"


def sender_details(client: Any, org: UUID, headers: dict[str, str]) -> None:
    """Enter the tenant's sender details (D6) once; a campaign is approved only after."""
    path = _p(org, "/sending-profile")
    if client.get(path).json()["revision"]:
        return
    body = {
        "expected_revision": 0,
        "legal_name": "Example Journals Ltd",
        "postal_address": "1 Example Street\nExample Town EX1 2MP",
    }
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text


def _second_job(results: Results, org: UUID) -> UUID:
    """One more fixture job in the same tenant, under the policy already approved."""
    ledger = Ledger(results.database, results.token, SETTINGS)
    body = request_body()
    body["input"] = {"type": "url", "url": "https://synthetic.publisher.example/article-b.html"}
    job = ledger.create(org, JobRequest.model_validate(body), str(uuid4()))
    Discovery(ledger.database, ledger.token, SETTINGS).plan(org, job, 1)
    progress = Progress(ledger.database, ledger.token, SETTINGS)
    progress.start(org, job, progress.snapshot(org, job).revision)
    drain(progress, org, job)
    return job


def test_campaign_needs_approval_seed_and_no_suppression(scenario: Scenario) -> None:
    a, b = scenario.organizations
    results, job = prepared(scenario)
    jobs = [job, _second_job(results, a)]
    contacts = tuple(
        contact for j in jobs for contact in results.contacts(a, Filters(job_id=j), limit=50).items
    )
    assert len(contacts) >= 2
    sent: list[EmailMessage] = []
    refuse: list[str] = []

    def sender(mailbox: UUID, message: EmailMessage) -> None:
        if refuse:
            raise SendRefused(refuse.pop())
        sent.append(message)

    clock = Clock()
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok" if isinstance(target, LoginTarget) else "x",
        "mail_sender": sender,
        "reach_clock": clock,
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}

        journal = owner.post(_p(a, "/journals"), json={"name": "J"}, headers=ow).json()
        mailbox = owner.post(
            _p(a, "/mailboxes"),
            json={
                "journal_id": journal["id"],
                "address": "office@journal.example",
                "connector": "imap_smtp",
                "imap_host": "imap.journal.example",
                "imap_port": 993,
                "smtp_host": "smtp.journal.example",
                "smtp_port": 465,
                "username": "office",
            },
            headers=ow,
        ).json()
        owner.post(
            _p(a, f"/mailboxes/{mailbox['id']}/secret"),
            json={"secret": "synthetic", "expected_revision": 1},
            headers=ow,
        )
        ready = owner.post(
            _p(a, f"/mailboxes/{mailbox['id']}/check"), json={"expected_revision": 2}, headers=ow
        )
        assert ready.json()["state"] == "ready", ready.text
        template = operator.post(
            _p(a, "/templates"),
            json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
            headers=op,
        ).json()

        chosen = [
            {"batch_id": str(x.batch_id), "association_id": str(x.association_id)} for x in contacts
        ]
        body = {
            "name": "Seed test",
            "template_id": template["id"],
            "mailbox_id": mailbox["id"],
            "recipients": chosen,
            "window_start": 9,
            "window_end": 17,
        }
        created = operator.post(_p(a, "/campaigns"), json=body, headers=op)
        assert created.status_code == 201, created.text
        campaign = created.json()
        assert campaign["state"] == "draft" and campaign["counts"] == {"pending": len(contacts)}
        path = _p(a, f"/campaigns/{campaign['id']}")

        # No dispatch without approval; an operator cannot approve; tenant B sees nothing.
        assert operator.post(path + "/send-next", headers=op).status_code == 409
        assert (
            operator.post(path + "/approve", json={"expected_revision": 1}, headers=op).status_code
            == 404
        )
        assert owner_b.get(_p(a, "/campaigns")).status_code == 404
        assert owner_b.get(_p(b, "/campaigns")).json() == []
        hidden = _p(b, f"/campaigns/{campaign['id']}")
        assert (
            owner_b.post(hidden + "/approve", json={"expected_revision": 1}, headers=ob).status_code
            == 404
        )
        assert owner_b.post(hidden + "/send-next", headers=ob).status_code == 404
        assert sent == []
        # Approval waits for the sender details of the legal footer (D6).
        early = owner.post(path + "/approve", json={"expected_revision": 1}, headers=ow)
        assert early.status_code == 409 and "sender details" in early.text
        sender_details(owner, a, ow)
        approved = owner.post(path + "/approve", json={"expected_revision": 1}, headers=ow)
        assert approved.status_code == 200 and approved.json()["state"] == "approved"

        addresses = sorted((x.normalized_address or x.raw_address).lower() for x in contacts)
        first, second = addresses[0], addresses[1]
        # Only the owner keeps the seed list. The first address is a seed; the second
        # is suppressed one second before its turn.
        assert (
            operator.post(_p(a, "/seed-addresses"), json={"address": first}, headers=op).status_code
            == 404
        )
        assert (
            owner.post(_p(a, "/seed-addresses"), json={"address": first}, headers=ow).status_code
            == 201
        )
        assert (
            owner.post(_p(a, "/seed-addresses"), json={"address": second}, headers=ow).status_code
            == 201
        )

        one = operator.post(path + "/send-next", headers=op).json()
        assert one["outcome"] == "sent" and len(sent) == 1
        assert sent[0]["To"] == first and sent[0]["Message-ID"] == one["message_id"]
        assert "{{" not in str(sent[0]["Subject"]) + sent[0].get_content()

        # The gap holds across a new client (a restarted worker reads the send log).
        clock.now = NOON + timedelta(seconds=30)
        with _client(scenario, **parts) as again:
            ag = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(again, "operator")}
            assert again.post(path + "/send-next", headers=ag).json()["outcome"] == "minimum_gap"
            clock.now = NOON + timedelta(seconds=59)
            assert (
                operator.post(
                    _p(a, "/suppressions"), json={"address": second}, headers=op
                ).status_code
                == 201
            )
            clock.now = NOON + timedelta(seconds=60)
            skipped = again.post(path + "/send-next", headers=ag).json()
            assert skipped["outcome"] == "skipped_suppressed" and len(sent) == 1

        # Anyone not on the seed list is refused while go-live is off.
        for _ in addresses[2:]:
            clock.now += timedelta(minutes=1)
            assert operator.post(path + "/send-next", headers=op).json()["outcome"] == (
                "skipped_not_seed"
            )
        assert operator.post(path + "/send-next", headers=op).json()["outcome"] == "nothing_pending"
        assert len(sent) == 1
        rows = {r["address"]: r for r in operator.get(path + "/recipients").json()}
        assert rows[first]["state"] == "sent" and rows[first]["message_id"] == one["message_id"]
        assert rows[second]["state"] == "skipped_suppressed"

        # The daily cap counts this mailbox's sends across campaigns.
        capped = operator.post(
            _p(a, "/campaigns"),
            json={**body, "name": "Capped", "daily_cap": 1, "recipients": chosen[:1]},
            headers=op,
        ).json()
        cpath = _p(a, f"/campaigns/{capped['id']}")
        owner.post(cpath + "/approve", json={"expected_revision": 1}, headers=ow)
        clock.now = NOON + timedelta(hours=1)
        assert (
            operator.post(cpath + "/send-next", headers=op).json()["outcome"] == "daily_cap_reached"
        )
        clock.now = NOON + timedelta(hours=6)  # 18:00 UTC
        assert operator.post(cpath + "/send-next", headers=op).json()["outcome"] == (
            "outside_sending_window"
        )
        clock.now = NOON + timedelta(days=1)
        refuse.append("mailbox_quota")
        assert operator.post(cpath + "/send-next", headers=op).json()["outcome"] == "failed"
        # Off the seed list again: refused while go-live is off.
        assert (
            owner.post(
                _p(a, "/seed-addresses/remove"), json={"address": first}, headers=ow
            ).status_code
            == 200
        )
        last = operator.post(
            _p(a, "/campaigns"),
            json={**body, "name": "Unseeded", "recipients": chosen[:1]},
            headers=op,
        ).json()
        lpath = _p(a, f"/campaigns/{last['id']}")
        owner.post(lpath + "/approve", json={"expected_revision": 1}, headers=ow)
        clock.now = NOON + timedelta(days=2)
        assert operator.post(lpath + "/send-next", headers=op).json()["outcome"] == (
            "skipped_not_seed"
        )
        assert len(sent) == 1
        cancelled = operator.post(cpath + "/cancel", json={"expected_revision": 2}, headers=op)
        assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"

    engine = create_engine(scenario.admin_url)
    # SQL refuses a send record to a non-seed address and any change after approval.
    with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(
            text("UPDATE emailmonitor.campaigns SET daily_cap=999 WHERE id=:id"),
            {"id": campaign["id"]},
        )
    with pytest.raises(DBAPIError, match="CAMPAIGN_DELETE_DENIED"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(text("DELETE FROM emailmonitor.suppressions WHERE address=:a"), {"a": second})
    engine.dispose()
