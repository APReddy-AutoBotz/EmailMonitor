"""Manager dashboard (WP-6.1, NR-M10): numbers reconcile with the send log and the
message store in a synthetic scenario; two tenants. Nothing is really sent or read.
"""

from __future__ import annotations

import io
import zipfile
from datetime import timedelta
from email.message import EmailMessage
from uuid import UUID

from api_client import APIClient
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from sqlalchemy import create_engine, text
from test_campaigns_tenant import Clock, _second_job, sender_details
from test_decisions_tenant import _client, _p, _ready_mailbox
from test_inbox_tenant import NOON, bounce, mail
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

DAY = {"start": "2026-12-10T00:00:00Z", "end": "2026-12-11T00:00:00Z"}


def test_dashboard_reconciles_with_send_log_and_store(scenario: Scenario) -> None:
    a, b = scenario.organizations
    results, job = prepared(scenario)
    jobs = [job, _second_job(results, a)]
    contacts = [c for j in jobs for c in results.contacts(a, Filters(job_id=j), limit=1).items]
    addresses = [(c.normalized_address or c.raw_address).lower() for c in contacts]
    sent: list[EmailMessage] = []
    feeds: dict[UUID, list[bytes]] = {}
    clock = Clock()
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": clock,
        "mail_source": lambda mailbox: list(feeds.get(mailbox, [])),
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as viewer,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        scenario.login(viewer, "viewer")
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        scenario.login(owner_b, "owner_b")
        first = _ready_mailbox(owner, ow, a)
        second = _ready_mailbox(owner, ow, a, "K", "editor@other-journal.example")
        template = owner.post(
            _p(a, "/templates"), json={"name": "T", "subject": "Hello", "body": "Body"}, headers=ow
        ).json()
        campaign = owner.post(
            _p(a, "/campaigns"),
            json={
                "name": "C",
                "template_id": template["id"],
                "mailbox_id": first,
                "recipients": [
                    {"batch_id": str(c.batch_id), "association_id": str(c.association_id)}
                    for c in contacts
                ],
            },
            headers=ow,
        ).json()
        for address in addresses:
            owner.post(_p(a, "/seed-addresses"), json={"address": address}, headers=ow)
        sender_details(owner, a, ow)
        owner.post(
            _p(a, f"/campaigns/{campaign['id']}/approve"), json={"expected_revision": 1}, headers=ow
        )
        # Document 121: two people send one email each.
        senders: dict[str, str] = {}
        for client, headers, who in ((owner, ow, "owner"), (operator, op, "operator")):
            outcome = client.post(_p(a, f"/campaigns/{campaign['id']}/send-next"), headers=headers)
            senders[str(sent[-1]["To"]).lower()] = str(scenario.identities[who])
            assert outcome.json()["outcome"] == "sent", outcome.text
            clock.now += timedelta(minutes=2)
        by_address = {str(m["To"]).lower(): str(m["Message-ID"]) for m in sent}
        one, two = addresses
        feeds[UUID(first)] = [
            bytes(
                mail(
                    one,
                    "Re: Hello",
                    "Tell me more",
                    Message_ID="<r@x>",
                    In_Reply_To=by_address[one],
                )
            ),
            bytes(
                mail(
                    one,
                    "Away",
                    "Away",
                    Message_ID="<o@x>",
                    Auto_Submitted="auto-replied",
                    References=by_address[one],
                )
            ),
            bounce(by_address[two], two),
            bytes(mail("s@x.example", "Hi", "Unrelated", Message_ID="<s@x>")),
        ]
        feeds[UUID(second)] = [bytes(mail("q@x.example", "Q", "A question", Message_ID="<q@x>"))]
        for box in (first, second):
            assert owner.post(_p(a, f"/mailboxes/{box}/check-now"), headers=ow).status_code == 200
        assert owner.post(_p(a, "/inbox/decide-pending"), headers=ow).json()["considered"] == 5
        queue = {i["subject"]: i for i in owner.get(_p(a, "/attention")).json()}
        stray = queue["Hi"]
        owner.post(
            _p(a, f"/attention/{stray['id']}"),
            json={"expected_revision": 1, "status": "replied"},
            headers=ow,
        )

        board = viewer.get(_p(a, "/reply-dashboard"), params=DAY)
        assert board.status_code == 200, board.text
        data = board.json()
        rows = {row["mailbox_id"]: row for row in data["mailboxes"]}
        m1, m2, totals = rows[first], rows[second], data["totals"]
        assert (m1["sent"], m1["bounced"], m1["replies"], m1["matched_replies"]) == (2, 1, 2, 1)
        assert m1["reply_rate"] == 0.5 and m1["buckets"] == {"needs_person": 2}
        assert (m1["answered_by_person"], m1["waiting"], m1["auto_acknowledged"]) == (1, 1, 0)
        assert m1["median_first_response_seconds"] is not None
        assert (m2["sent"], m2["replies"], m2["reply_rate"], m2["waiting"]) == (0, 1, None, 1)
        assert (totals["sent"], totals["replies"], totals["waiting"]) == (2, 3, 2)
        assert data["trend"] == [{"start": "2026-12-10T00:00:00Z", "sent": 2, "replies": 3}]
        assert data["time_zone"] == "UTC"
        # WP-6.1: days counted in another time zone start at that zone's midnight.
        kolkata = viewer.get(
            _p(a, "/reply-dashboard"), params={**DAY, "zone": "Asia/Kolkata"}
        ).json()
        assert kolkata["time_zone"] == "Asia/Kolkata"
        assert kolkata["trend"] == [{"start": "2026-12-09T18:30:00Z", "sent": 2, "replies": 3}]
        # Waiting time runs on between the two requests, so only it may grow.
        waited = kolkata["totals"].pop("oldest_waiting_seconds")
        assert waited >= totals["oldest_waiting_seconds"]
        assert kolkata["totals"] == {
            k: v for k, v in totals.items() if k != "oldest_waiting_seconds"
        }
        for zone in ("Mars/Olympus", "UTC'; SELECT 1; --", "../etc/localtime"):
            assert (
                viewer.get(_p(a, "/reply-dashboard"), params={**DAY, "zone": zone}).status_code
                == 422
            )
        hourly = viewer.get(
            _p(a, "/reply-dashboard"), params={**DAY, "granularity": "hour"}
        ).json()["trend"]
        assert sum(p["sent"] for p in hourly) == 2 and sum(p["replies"] for p in hourly) == 3
        only = viewer.get(_p(a, "/reply-dashboard"), params={**DAY, "mailbox_id": second}).json()
        assert [r["mailbox_id"] for r in only["mailboxes"]] == [second]
        assert only["totals"]["sent"] == 0
        # Drill-down: the inbox list for the same period and mailbox gives the same replies.
        listed = viewer.get(_p(a, "/inbox"), params={**DAY, "mailbox_id": first}).json()
        assert sum(r["kind"] in ("reply", "other") for r in listed) == m1["replies"]
        earlier = viewer.get(
            _p(a, "/reply-dashboard"),
            params={"start": "2026-12-01T00:00:00Z", "end": "2026-12-02T00:00:00Z"},
        ).json()
        assert earlier["totals"]["sent"] == 0 and earlier["trend"] == []
        too_long = {"start": "2026-11-01T00:00:00Z", "end": "2026-12-10T00:00:00Z"}
        assert (
            viewer.get(
                _p(a, "/reply-dashboard"), params={**too_long, "granularity": "hour"}
            ).status_code
            == 422
        )
        workbook = viewer.get(_p(a, "/reply-dashboard.xlsx"), params=DAY)
        assert workbook.status_code == 200
        names = zipfile.ZipFile(io.BytesIO(workbook.content)).namelist()
        assert "xl/worksheets/sheet1.xml" in names
        sheet = zipfile.ZipFile(io.BytesIO(workbook.content)).read("xl/worksheets/sheet1.xml")
        assert b"Bucket: needs_person" in sheet
        # Per person: each reply and bounce counts for whoever sent that email.
        name = _p(a, f"/people/{senders[one]}/name")
        assert (
            owner.post(
                name, json={"expected_revision": 0, "name": "Test Person"}, headers=ow
            ).status_code
            == 200
        )
        seen = owner.get(_p(a, "/reply-dashboard"), params=DAY).json()
        assert seen["people_shown"] == "everyone"
        people = {row["identity_id"]: row for row in seen["people"]}
        assert set(people) == set(senders.values())
        assert people[senders[one]] == {
            "identity_id": senders[one],
            "name": "Test Person",
            "sent": 1,
            "bounced": 0,
            "replies": 1,
            "reply_rate": 1.0,
            "buckets": {"needs_person": 1},
        }
        other = people[senders[two]]
        assert (other["sent"], other["bounced"], other["replies"]) == (1, 1, 0)
        assert (other["name"], other["reply_rate"], other["buckets"]) == (None, 0.0, {})
        for number in ("sent", "bounced"):
            assert sum(row[number] for row in people.values()) == totals[number]
        assert sum(row["replies"] for row in people.values()) == totals["matched_replies"]
        # Without a leading role you see only yourself, also in the file.
        assert (data["people_shown"], data["people"]) == ("own", [])
        mine = operator.get(_p(a, "/reply-dashboard"), params=DAY).json()
        assert mine["people_shown"] == "own"
        assert [row["identity_id"] for row in mine["people"]] == [
            str(scenario.identities["operator"])
        ]
        assert mine["totals"]["sent"] == 2

        def staff(client: APIClient) -> bytes:
            file = client.get(_p(a, "/reply-dashboard.xlsx"), params=DAY).content
            return zipfile.ZipFile(io.BytesIO(file)).read("xl/worksheets/sheet2.xml")

        assert b"Test Person" in staff(owner) and b"Test Person" not in staff(viewer)
        # An email sent before the app recorded senders counts for nobody in particular.
        admin = create_engine(scenario.admin_url)
        with admin.begin() as c:
            c.execute(text("SET LOCAL session_replication_role=replica"))
            c.execute(
                text(
                    "UPDATE emailmonitor.campaign_recipients SET sent_by=NULL "
                    "WHERE organization_id=:o AND sent_by=:who"
                ),
                {"o": a, "who": scenario.identities["operator"]},
            )
        admin.dispose()
        old = owner.get(_p(a, "/reply-dashboard"), params=DAY).json()["people"]
        assert [(row["identity_id"], row["sent"]) for row in old] == [
            (str(scenario.identities["owner"]), 1),
            (None, 1),
        ]
        assert operator.get(_p(a, "/reply-dashboard"), params=DAY).json()["people"] == []
        assert b"(sender not recorded)" in staff(owner)
        elsewhere = owner.get(
            _p(a, "/reply-dashboard"), params={**DAY, "mailbox_id": second}
        ).json()
        assert elsewhere["people"] == []
        # Tenant B sees only its own (empty) numbers.
        assert owner_b.get(_p(a, "/reply-dashboard"), params=DAY).status_code == 404
        assert owner_b.get(_p(b, "/reply-dashboard"), params=DAY).json()["mailboxes"] == []
        assert owner_b.get(_p(b, "/reply-dashboard"), params=DAY).json()["people"] == []

    # The second way: count straight from the send log and the store.
    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        sent_log: int = c.execute(
            text(
                "SELECT count(*) FROM emailmonitor.campaign_recipients WHERE organization_id=:o"
                " AND state='sent' AND sent_at>=:s AND sent_at<:e"
            ),
            {"o": a, "s": NOON.replace(hour=0), "e": NOON.replace(hour=0) + timedelta(days=1)},
        ).scalar_one()
        stored = c.execute(
            text(
                "SELECT count(*) FILTER (WHERE kind IN ('reply','other')),"
                " count(*) FILTER (WHERE kind='bounce' AND bounce_action='failed')"
                " FROM emailmonitor.inbound_messages WHERE organization_id=:o"
            ),
            {"o": a},
        ).one()
    engine.dispose()
    assert (sent_log, len(sent)) == (totals["sent"], totals["sent"])
    assert tuple(stored) == (totals["replies"], totals["bounced"])
