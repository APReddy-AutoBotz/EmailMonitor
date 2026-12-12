"""Decision D6: sender details, the legal footer and go-live, per tenant.

Until the deployment operator switches a tenant live (`provision go-live`, on the owner's
go-ahead), its campaign mail still goes only to seed addresses. Going live lifts that for
that tenant alone; no application login can switch a tenant live or take it back.
"""

from __future__ import annotations

import os
from email.message import EmailMessage
from uuid import UUID

import pytest
from api_client import APIClient
from emailmonitor.reach.checks import LoginTarget
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from emailmonitor.runtime import provision
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import Clock, _client, _p, _second_job, sender_details
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

INSERT = "INSERT INTO emailmonitor.tenant_go_live(organization_id,reference) VALUES(:o,:r)"
PROFILE = {
    "expected_revision": 0,
    "legal_name": "Example Journals Ltd",
    "postal_address": "1 Example Street\nExample Town EX1 2MP",
}


def _ready_mailbox(owner: APIClient, ow: dict[str, str], org: UUID) -> str:
    journal = owner.post(_p(org, "/journals"), json={"name": "J"}, headers=ow).json()
    mailbox = owner.post(
        _p(org, "/mailboxes"),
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
        _p(org, f"/mailboxes/{mailbox['id']}/secret"),
        json={"secret": "synthetic", "expected_revision": 1},
        headers=ow,
    )
    ready = owner.post(
        _p(org, f"/mailboxes/{mailbox['id']}/check"), json={"expected_revision": 2}, headers=ow
    )
    assert ready.json()["state"] == "ready", ready.text
    return str(mailbox["id"])


def test_go_live_lifts_the_seed_list_for_one_tenant_only(scenario: Scenario) -> None:
    a, b = scenario.organizations
    results, job = prepared(scenario)
    jobs = [job, _second_job(results, a)]
    contacts = tuple(
        contact for j in jobs for contact in results.contacts(a, Filters(job_id=j), limit=50).items
    )
    assert len(contacts) >= 2
    sent: list[EmailMessage] = []
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok" if isinstance(target, LoginTarget) else "x",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": Clock(),
    }
    admin = create_engine(scenario.admin_url)
    try:
        with (
            _client(scenario, **parts) as owner,
            _client(scenario, **parts) as operator,
            _client(scenario, **parts) as owner_b,
        ):
            ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
            op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
            ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
            profile = _p(a, "/sending-profile")

            # Nothing entered yet, not live. An operator cannot enter sender details;
            # tenant B neither reads nor writes tenant A's.
            empty = owner.get(profile).json()
            assert empty == {
                "legal_name": None,
                "postal_address": None,
                "revision": 0,
                "live": False,
                "live_at": None,
            }
            assert operator.get(profile).status_code == 200
            assert operator.post(profile, json=PROFILE, headers=op).status_code == 404
            assert owner_b.get(profile).status_code == 404
            assert owner_b.post(profile, json=PROFILE, headers=ob).status_code == 404
            bad = {**PROFILE, "legal_name": "Example\nBcc: x"}
            assert owner.post(profile, json=bad, headers=ow).status_code == 422
            short = {**PROFILE, "postal_address": "Nowhere"}
            assert owner.post(profile, json=short, headers=ow).status_code == 422

            saved = owner.post(profile, json=PROFILE, headers=ow)
            assert saved.status_code == 200, saved.text
            assert saved.json()["revision"] == 1 and saved.json()["live"] is False
            assert owner.post(profile, json=PROFILE, headers=ow).status_code == 409
            assert owner_b.get(_p(b, "/sending-profile")).json()["revision"] == 0

            mailbox = _ready_mailbox(owner, ow, a)
            template = operator.post(
                _p(a, "/templates"),
                json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
                headers=op,
            ).json()
            created = operator.post(
                _p(a, "/campaigns"),
                json={
                    "name": "Go-live",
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
            assert created.status_code == 201, created.text
            path = _p(a, f"/campaigns/{created.json()['id']}")
            approved = owner.post(path + "/approve", json={"expected_revision": 1}, headers=ow)
            assert approved.status_code == 200, approved.text

            # Not live and no seeds: nobody is written to.
            assert operator.post(path + "/send-next", headers=op).json()["outcome"] == (
                "skipped_not_seed"
            )
            assert sent == []

            # Go-live needs the owner's reference, an active tenant with sender details,
            # and happens once. Tenant B has no sender details, so it is refused.
            with pytest.raises(provision.Refused, match="go_live_reference_required"):
                provision.provision_go_live(admin, a, " x ")
            with pytest.raises(provision.Refused, match="sending_profile_required"):
                provision.provision_go_live(admin, b, "Owner approval 2026-12-12")
            live = provision.provision_go_live(admin, a, "Owner approval 2026-12-12")
            assert live["live"] is True and live["organization"] == str(a)
            with pytest.raises(provision.Refused, match="already_live"):
                provision.provision_go_live(admin, a, "Owner approval 2026-12-12")

            assert owner.get(profile).json()["live"] is True
            assert owner_b.get(_p(b, "/sending-profile")).json()["live"] is False
            with admin.connect() as c:
                assert c.execute(
                    text("SELECT emailmonitor.may_receive(:o, 'someone@else.example')"), {"o": a}
                ).scalar_one()
                assert not c.execute(
                    text("SELECT emailmonitor.may_receive(:o, 'someone@else.example')"), {"o": b}
                ).scalar_one()

            # Live: the next recipient is written to without being a seed, and the
            # message carries the sender details above the opt-out line.
            one = operator.post(path + "/send-next", headers=op).json()
            assert one["outcome"] == "sent", one
            assert len(sent) == 1
            content = sent[0].get_content()
            assert "Example Journals Ltd\n1 Example Street\nExample Town EX1 2MP\n" in content
            assert content.index("Example Journals Ltd") < content.index("unsubscribe")
    finally:
        admin.dispose()


def test_go_live_cannot_be_written_by_the_application_or_changed(scenario: Scenario) -> None:
    a, _ = scenario.organizations
    admin = create_engine(scenario.admin_url)
    runtime = create_engine(os.environ["EM_TEST_DATABASE_URL"])
    try:
        with pytest.raises(DBAPIError, match="permission denied"), runtime.begin() as c:
            c.execute(
                text(INSERT),
                {"o": a, "r": "x y z"},
            )
        with admin.begin() as c:
            c.execute(
                text(INSERT),
                {"o": a, "r": "test"},
            )
        for statement in (
            "UPDATE emailmonitor.tenant_go_live SET reference='other' WHERE organization_id=:o",
            "DELETE FROM emailmonitor.tenant_go_live WHERE organization_id=:o",
        ):
            with pytest.raises(DBAPIError, match="GO_LIVE_IMMUTABLE"), admin.begin() as c:
                c.execute(text(statement), {"o": a})
    finally:
        runtime.dispose()
        admin.dispose()


def test_sender_details_helper_is_idempotent(scenario: Scenario) -> None:
    a, _ = scenario.organizations
    with _client(scenario) as owner:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        sender_details(owner, a, ow)
        sender_details(owner, a, ow)
        assert owner.get(_p(a, "/sending-profile")).json()["revision"] == 1
