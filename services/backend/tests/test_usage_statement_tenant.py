"""Monthly usage statement (WP-7.2; migration 0047): counts reconcile with the stored
records, owner and admin only, two tenants. Everything is synthetic.
"""

from __future__ import annotations

from email.message import EmailMessage

from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from sqlalchemy import create_engine, text
from test_campaigns_tenant import Clock, sender_details
from test_decisions_tenant import FakeProvider, _client, _p, _ready_mailbox, answer
from test_inbox_tenant import mail
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def test_statement_counts_find_reach_and_monitor(scenario: Scenario) -> None:
    a, b = scenario.organizations
    results, job = prepared(scenario)
    contact = results.contacts(a, Filters(job_id=job), limit=1).items[0]
    address = (contact.normalized_address or contact.raw_address).lower()
    sent: list[EmailMessage] = []
    feed: list[bytes] = []
    provider = FakeProvider([answer("question", 0.95)])
    clock = Clock()
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": clock,
        "mail_source": lambda mailbox: list(feed),
        "decision_providers": lambda organization: provider if organization == a else None,
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as admin,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        scenario.login(admin, "admin")
        scenario.login(operator, "operator")
        scenario.login(owner_b, "owner_b")
        mailbox = _ready_mailbox(owner, ow, a)
        template = owner.post(
            _p(a, "/templates"), json={"name": "T", "subject": "Hello", "body": "Body"}, headers=ow
        ).json()
        campaign = owner.post(
            _p(a, "/campaigns"),
            json={
                "name": "C",
                "template_id": template["id"],
                "mailbox_id": mailbox,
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
        owner.post(
            _p(a, "/decision-settings"),
            json={"expected_revision": 0, "provider": "jev", "acknowledge_notice": True},
            headers=ow,
        )
        feed[:] = [bytes(mail("q@x.example", "Question", "When?", Message_ID="<q@x>"))]
        owner.post(_p(a, f"/mailboxes/{mailbox}/check-now"), headers=ow)
        owner.post(_p(a, "/inbox/decide-pending"), headers=ow)

        engine = create_engine(scenario.admin_url)
        with engine.begin() as c:
            now_month: str = c.execute(
                text("SELECT to_char(now() AT TIME ZONE 'UTC','YYYY-MM')")
            ).scalar_one()
            jobs: int = c.execute(
                text(
                    "SELECT count(*) FROM emailmonitor.jobs WHERE organization_id=:o"
                    " AND to_char(created_at AT TIME ZONE 'UTC','YYYY-MM')=:m"
                ),
                {"o": a, "m": now_month},
            ).scalar_one()
            units: int = c.execute(
                text(
                    "SELECT count(*) FROM emailmonitor.resolution_accounts WHERE organization_id=:o"
                    " AND state='settled' AND to_char(period,'YYYY-MM')=:m"
                ),
                {"o": a, "m": now_month},
            ).scalar_one()
        engine.dispose()

        current = admin.get(_p(a, "/usage-statement"), params={"month": now_month})
        assert current.status_code == 200, current.text
        data = current.json()
        assert (data["find_jobs_created"], data["resolution_units_settled"]) == (jobs, units)
        assert jobs >= 1
        assert (data["inbound_messages"], data["external_decisions"]) == (1, 1)
        assert (data["decision_input_tokens"], data["active_mailboxes"]) == (120, 1)
        assert data["billing_implemented"] is False
        # The send was stamped by the fake clock (December 2026), the default month.
        december = owner.get(_p(a, "/usage-statement")).json()
        assert (december["month"], december["emails_sent"]) == ("2026-12", 1)
        assert len(sent) == 1

        file = owner.get(_p(a, "/usage-statement.csv"), params={"month": now_month})
        assert file.headers["content-type"].startswith("text/csv")
        assert f"Inbound messages stored,{data['inbound_messages']}" in file.text
        assert owner.get(_p(a, "/usage-statement"), params={"month": "2026-13"}).status_code == 422
        assert operator.get(_p(a, "/usage-statement")).status_code == 404
        assert owner_b.get(_p(a, "/usage-statement")).status_code == 404
        other = owner_b.get(_p(b, "/usage-statement"), params={"month": now_month}).json()
        assert other["emails_sent"] == other["inbound_messages"] == other["external_decisions"] == 0
