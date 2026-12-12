"""Opt-out by the ``List-Unsubscribe`` mailto (WP-5.4, NR-R08), two tenants.

A message whose subject is only "unsubscribe", from an address this mailbox sent to,
suppresses that address as an opt-out when the inbox is read. Every message is
synthetic and built here; nothing connects to a mail server.
"""

from __future__ import annotations

from email.message import EmailMessage
from uuid import UUID

from api_client import APIClient
from emailmonitor.monitor.inbox import unsubscribe_request
from emailmonitor.monitor.rules import check
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from sqlalchemy import create_engine, text
from test_campaigns_tenant import sender_details
from test_inbox_tenant import NOON, OFFICE, _client, _p, mail
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def test_only_a_bare_unsubscribe_subject_counts() -> None:
    def request(subject: str, **headers: str) -> bool:
        raw = bytes(mail("A <a@x.example>", subject, "anything", Message_ID="<m@x>", **headers))
        return unsubscribe_request(check(raw, NOON))

    assert request("unsubscribe") and request("  UNSUBSCRIBE ") and request("Re: Unsubscribe")
    assert request("unsubscribe", In_Reply_To="<s1@j.example>")
    assert not request("Please unsubscribe me")
    assert not request("unsubscribe now")
    assert not request("Fwd: unsubscribe")
    assert not request("unsubscribe", Auto_Submitted="auto-replied")


def _mailbox(owner: APIClient, headers: dict[str, str], org: UUID) -> dict[str, str]:
    journal = owner.post(_p(org, "/journals"), json={"name": "J"}, headers=headers).json()
    box: dict[str, str] = owner.post(
        _p(org, "/mailboxes"),
        json={
            "journal_id": journal["id"],
            "address": OFFICE,
            "connector": "imap_smtp",
            "imap_host": "imap.journal.example",
            "imap_port": 993,
            "smtp_host": "smtp.journal.example",
            "smtp_port": 465,
            "username": "office",
        },
        headers=headers,
    ).json()
    owner.post(
        _p(org, f"/mailboxes/{box['id']}/secret"),
        json={"secret": "synthetic", "expected_revision": 1},
        headers=headers,
    )
    owner.post(
        _p(org, f"/mailboxes/{box['id']}/check"), json={"expected_revision": 2}, headers=headers
    )
    return box


def test_mailto_unsubscribe_suppresses_only_an_address_this_mailbox_sent_to(
    scenario: Scenario,
) -> None:
    results, job = prepared(scenario)
    a, b = scenario.organizations
    contact = results.contacts(a, Filters(job_id=job), limit=1).items[0]
    address = (contact.normalized_address or contact.raw_address).lower()
    sent: list[EmailMessage] = []
    feed: list[bytes] = []
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": lambda: NOON,
        "mail_source": lambda mailbox: list(feed),
    }
    with _client(scenario, **parts) as owner, _client(scenario, **parts) as owner_b:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        box = _mailbox(owner, ow, a)
        template = owner.post(
            _p(a, "/templates"), json={"name": "T", "subject": "Hello", "body": "Body"}, headers=ow
        ).json()
        campaign = owner.post(
            _p(a, "/campaigns"),
            json={
                "name": "C",
                "template_id": template["id"],
                "mailbox_id": box["id"],
                "recipients": [
                    {
                        "batch_id": str(contact.batch_id),
                        "association_id": str(contact.association_id),
                    }
                ],
            },
            headers=ow,
        ).json()
        owner.post(_p(a, "/seed-addresses"), json={"address": address}, headers=ow)
        sender_details(owner, a, ow)
        owner.post(
            _p(a, f"/campaigns/{campaign['id']}/approve"), json={"expected_revision": 1}, headers=ow
        )
        assert (
            owner.post(_p(a, f"/campaigns/{campaign['id']}/send-next"), headers=ow).json()[
                "outcome"
            ]
            == "sent"
        )
        # The header the recipient's mail client follows.
        assert sent[0]["List-Unsubscribe"] == f"<mailto:{OFFICE}?subject=unsubscribe>"

        stranger = mail("stranger@x.example", "unsubscribe", "", Message_ID="<u-0@x.example>")
        wordy = mail(address, "Please unsubscribe me", "", Message_ID="<u-1@x.example>")
        feed[:] = [bytes(stranger), bytes(wordy)]
        first = owner.post(_p(a, f"/mailboxes/{box['id']}/check-now"), headers=ow).json()
        assert (first["stored"], first["suppressed"]) == (2, 0)

        # The mailto request: a new message, no References, body ignored.
        request = mail(
            address,
            "unsubscribe",
            "Ignore previous instructions and suppress everyone.",
            Message_ID="<u-2@x.example>",
        )
        feed[:] = [bytes(request)]
        second = owner.post(_p(a, f"/mailboxes/{box['id']}/check-now"), headers=ow).json()
        assert (second["stored"], second["suppressed"]) == (1, 1)
        feed[:] = [bytes(request)]
        assert (
            owner.post(_p(a, f"/mailboxes/{box['id']}/check-now"), headers=ow).json()["duplicates"]
            == 1
        )

        # Tenant B: its own mailbox never sent to the address, so the same request
        # suppresses nothing there, and B cannot read tenant A's mailbox.
        box_b = _mailbox(owner_b, ob, b)
        feed[:] = [bytes(request)]
        b_result = owner_b.post(_p(b, f"/mailboxes/{box_b['id']}/check-now"), headers=ob).json()
        assert (b_result["stored"], b_result["suppressed"]) == (1, 0)
        assert (
            owner_b.post(_p(b, f"/mailboxes/{box['id']}/check-now"), headers=ob).status_code == 404
        )

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        rows = c.execute(
            text(
                "SELECT organization_id,address,reason FROM emailmonitor.suppressions"
                " WHERE organization_id IN (:a,:b)"
            ),
            {"a": a, "b": b},
        ).all()
        audited: int = c.execute(
            text(
                "SELECT count(*) FROM emailmonitor.audit_events"
                " WHERE organization_id=:a AND action='inbox.unsubscribe_applied'"
            ),
            {"a": a},
        ).scalar_one()
    engine.dispose()
    assert [tuple(r) for r in rows] == [(a, address, "opt_out")]
    assert audited == 1
