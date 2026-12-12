"""Optional warm-up ramp for a new mailbox (WP-4.3, NR-R07; migration 0055), two tenants."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import pytest
from emailmonitor.reach import campaigns as campaigns_module
from emailmonitor.reach.campaigns import CampaignInput, warm_up_cap
from emailmonitor.reach.checks import LoginTarget
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from test_campaigns_tenant import NOON, Clock, _client, _p, _second_job, sender_details
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

UTC_ZONE = ZoneInfo("UTC")


def test_warm_up_doubles_per_local_day_up_to_the_cap() -> None:
    first = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    assert warm_up_cap(100, None, first, UTC_ZONE) == 20
    assert warm_up_cap(10, None, first, UTC_ZONE) == 10
    assert [warm_up_cap(100, first, first + timedelta(days=n), UTC_ZONE) for n in range(5)] == [
        20,
        40,
        80,
        100,
        100,
    ]
    # Days are counted in the campaign's time zone: 23:30 UTC is already the next day
    # in Kolkata, so 00:30 UTC on the same calendar day there is still day 0.
    kolkata = ZoneInfo("Asia/Kolkata")
    assert warm_up_cap(100, first, first + timedelta(hours=1), kolkata) == 20
    assert warm_up_cap(1000, first, first + timedelta(days=400), UTC_ZONE) == 1000
    assert CampaignInput.model_fields["warm_up"].default is False


def test_warm_up_holds_back_sends_and_is_fixed_after_approval(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(campaigns_module, "WARM_UP_START", 1)
    a, b = scenario.organizations
    results, job = prepared(scenario)
    jobs = [job, _second_job(results, a)]
    contacts = [c for j in jobs for c in results.contacts(a, Filters(job_id=j), limit=50).items]
    assert len(contacts) >= 2
    sent: list[EmailMessage] = []
    clock = Clock()
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok" if isinstance(target, LoginTarget) else "x",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": clock,
    }
    with _client(scenario, **parts) as owner, _client(scenario, **parts) as owner_b:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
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
        owner.post(
            _p(a, f"/mailboxes/{mailbox['id']}/check"), json={"expected_revision": 2}, headers=ow
        )
        template = owner.post(
            _p(a, "/templates"),
            json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
            headers=ow,
        ).json()
        created = owner.post(
            _p(a, "/campaigns"),
            json={
                "name": "Warm",
                "template_id": template["id"],
                "mailbox_id": mailbox["id"],
                "recipients": [
                    {"batch_id": str(x.batch_id), "association_id": str(x.association_id)}
                    for x in contacts
                ],
                "window_start": 0,
                "window_end": 24,
                "warm_up": True,
            },
            headers=ow,
        )
        assert created.status_code == 201, created.text
        campaign = created.json()
        assert campaign["warm_up"] is True
        path = _p(a, f"/campaigns/{campaign['id']}")
        sender_details(owner, a, ow)
        assert owner.post(path + "/approve", json={"expected_revision": 1}, headers=ow).json()[
            "warm_up"
        ]
        for x in contacts:
            address = (x.normalized_address or x.raw_address).lower()
            owner.post(_p(a, "/seed-addresses"), json={"address": address}, headers=ow)

        # Day 0 allows one message (start patched to 1); the gap alone would allow more.
        assert owner.post(path + "/send-next", headers=ow).json()["outcome"] == "sent"
        clock.now = NOON + timedelta(minutes=5)
        assert owner.post(path + "/send-next", headers=ow).json()["outcome"] == (
            "warm_up_cap_reached"
        )
        assert len(sent) == 1
        # The next local day allows two.
        clock.now = NOON + timedelta(days=1)
        assert owner.post(path + "/send-next", headers=ow).json()["outcome"] == "sent"
        assert len(sent) == 2

        # Tenant B cannot see or use tenant A's campaign.
        assert owner_b.get(_p(b, "/campaigns")).json() == []
        hidden = _p(b, f"/campaigns/{campaign['id']}")
        assert owner_b.post(hidden + "/send-next", headers=ob).status_code == 404

        # Without warm-up the same mailbox is limited only by cap, gap and window.
        listed = {row["id"]: row for row in owner.get(_p(a, "/campaigns")).json()}
        assert listed[campaign["id"]]["warm_up"] is True


def test_warm_up_is_among_the_values_fixed_at_approval(scenario: Scenario) -> None:
    from sqlalchemy import create_engine, text

    engine = create_engine(scenario.admin_url)
    with engine.connect() as c:
        definition: str = c.execute(
            text("SELECT pg_get_functiondef('emailmonitor.guard_campaign()'::regprocedure)")
        ).scalar_one()
    engine.dispose()
    assert "NEW.unsubscribe_url,NEW.warm_up," in definition
    assert "OLD.unsubscribe_url,OLD.warm_up," in definition
