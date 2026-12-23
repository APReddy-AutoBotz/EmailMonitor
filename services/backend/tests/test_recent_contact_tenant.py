"""An author the company emailed recently is skipped (migration 0068, document 116).

Two tenants, two journals with their own mailboxes, a fake sender and a fake clock.
Nothing is sent, and addresses come from the synthetic fixture contacts.
"""

from __future__ import annotations

import os
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta
from email.message import EmailMessage
from typing import Any
from uuid import UUID

import pytest
from api_client import APIClient
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.checks import LoginTarget
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Contact, Filters
from emailmonitor.runtime import provision
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import NOON, Clock, _client, _p, sender_details
from test_live_source_fences_tenant import caller
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


class Company:
    """Tenant A, live, with two journals that both want to write to the same author."""

    def __init__(self, scenario: Scenario) -> None:
        self.org = scenario.organizations[0]
        self.results, job = prepared(scenario)
        self.contact: Contact = self.results.contacts(self.org, Filters(job_id=job)).items[0]
        self.address = (self.contact.normalized_address or self.contact.raw_address).lower()
        self.sent: list[tuple[UUID, EmailMessage]] = []
        self.during: Any = None
        self.clock = Clock()
        self.parts = {
            "mailbox_secrets": SecretBox(bytes(32)),
            "mailbox_login": lambda target, secret: (
                "ok" if isinstance(target, LoginTarget) else "x"
            ),
            "mail_sender": self.send,
            "reach_clock": self.clock,
        }
        self.scenario = scenario

    def send(self, mailbox: UUID, message: EmailMessage) -> None:
        self.sent.append((mailbox, message))
        if self.during is not None:
            hook, self.during = self.during, None
            hook()

    def client(self, role: str) -> tuple[APIClient, dict[str, str]]:
        client = _client(self.scenario, **self.parts)
        return client, {"Origin": ORIGIN, "X-CSRF-Token": self.scenario.login(client, role)}

    def journal(self, owner: APIClient, headers: dict[str, str], name: str) -> str:
        journal = owner.post(_p(self.org, "/journals"), json={"name": name}, headers=headers)
        body = {
            "journal_id": journal.json()["id"],
            "address": f"{name.lower()}@journal.example",
            "connector": "imap_smtp",
            "imap_host": "imap.journal.example",
            "imap_port": 993,
            "smtp_host": "smtp.journal.example",
            "smtp_port": 465,
            "username": "office",
        }
        box = owner.post(_p(self.org, "/mailboxes"), json=body, headers=headers).json()
        path = _p(self.org, f"/mailboxes/{box['id']}")
        secret = {"secret": "synthetic", "expected_revision": 1}
        owner.post(path + "/secret", json=secret, headers=headers)
        ready = owner.post(path + "/check", json={"expected_revision": 2}, headers=headers)
        assert ready.json()["state"] == "ready", ready.text
        return str(box["id"])

    def campaign(
        self, owner: APIClient, headers: dict[str, str], name: str, mailbox: str, template: str
    ) -> str:
        body = {
            "name": name,
            "template_id": template,
            "mailbox_id": mailbox,
            "recipients": [
                {
                    "batch_id": str(self.contact.batch_id),
                    "association_id": str(self.contact.association_id),
                }
            ],
        }
        created = owner.post(_p(self.org, "/campaigns"), json=body, headers=headers)
        assert created.status_code == 201, created.text
        path = _p(self.org, f"/campaigns/{created.json()['id']}")
        approved = owner.post(path + "/approve", json={"expected_revision": 1}, headers=headers)
        assert approved.status_code == 200, approved.text
        return path


def ready_company(
    scenario: Scenario, *, live: bool = True
) -> tuple[Company, APIClient, dict[str, str], str, str, str]:
    company = Company(scenario)
    owner, headers = company.client("owner")
    sender_details(owner, company.org, headers)
    if live:
        admin = create_engine(scenario.admin_url)
        provision.provision_go_live(admin, company.org, "Synthetic test go-live")
        admin.dispose()
    first = company.journal(owner, headers, "Alpha")
    second = company.journal(owner, headers, "Beta")
    template = owner.post(
        _p(company.org, "/templates"),
        json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
        headers=headers,
    ).json()["id"]
    return company, owner, headers, first, second, template


def test_a_second_journal_skips_an_author_emailed_in_the_last_30_days(scenario: Scenario) -> None:
    company, owner, ow, alpha, beta, template = ready_company(scenario)
    with owner:
        one = company.campaign(owner, ow, "From Alpha", alpha, template)
        assert owner.get(one + "/recipients").json()[0]["recent_contact"] is None
        assert owner.post(one + "/send-next", headers=ow).json()["outcome"] == "sent"

        company.clock.now = NOON + timedelta(days=29)
        two = company.campaign(owner, ow, "From Beta", beta, template)
        waiting = owner.get(two + "/recipients").json()[0]
        assert waiting["state"] == "pending"
        recent = waiting["recent_contact"]
        assert (recent["campaign"], recent["journal"]) == ("From Alpha", "Alpha")
        assert recent["sent_at"].startswith("2026-12-10T12:00:00")
        assert owner.post(two + "/send-next", headers=ow).json()["outcome"] == "skipped_recent"
        after = owner.get(two + "/recipients").json()[0]
        assert after["state"] == after["outcome"] == "skipped_recent"
        assert len(company.sent) == 1

        # The database refuses it too, whatever the application does.
        three = company.campaign(owner, ow, "Direct", beta, template)
        campaign = three.rpartition("/")[2]
        database, token = company.results.database, company.results.token
        with (
            pytest.raises(DBAPIError, match="RECENTLY_CONTACTED"),
            database.tenant(token, company.org, Capability.RUN_CAMPAIGNS) as (c, _),
        ):
            c.execute(
                text("""UPDATE emailmonitor.campaign_recipients SET state='sent',outcome='sent',
message_id='<x@journal.example>',sent_at=:now WHERE campaign_id=:id"""),
                {"id": campaign, "now": company.clock.now},
            )

        # 30 full days later the author may be written to again.
        company.clock.now = NOON + timedelta(days=30)
        assert owner.get(three + "/recipients").json()[0]["recent_contact"] is None
        assert owner.post(three + "/send-next", headers=ow).json()["outcome"] == "sent"
        assert len(company.sent) == 2


def test_owner_sets_the_number_of_days_for_one_company(scenario: Scenario) -> None:
    company, owner, ow, alpha, beta, template = ready_company(scenario)
    other = scenario.organizations[1]
    operator, op = company.client("operator")
    owner_b, ob = company.client("owner_b")
    rule = _p(company.org, "/recontact-rule")
    with owner, operator, owner_b:
        assert operator.get(rule).json() == {"days": 30, "revision": 0}
        change = {"expected_revision": 0, "days": 90}
        assert operator.post(rule, json=change, headers=op).status_code == 404
        assert owner_b.get(rule).status_code == 404
        assert owner_b.post(rule, json=change, headers=ob).status_code == 404
        for days in (-1, 366, "30", 1.5, None):
            refused = owner.post(rule, json={**change, "days": days}, headers=ow)
            assert refused.status_code == 422
        assert owner.post(rule, json=change, headers=ow).json() == {"days": 90, "revision": 1}
        assert owner.post(rule, json=change, headers=ow).status_code == 409
        assert owner_b.get(_p(other, "/recontact-rule")).json() == {"days": 30, "revision": 0}

        one = company.campaign(owner, ow, "One", alpha, template)
        assert owner.post(one + "/send-next", headers=ow).json()["outcome"] == "sent"
        company.clock.now = NOON + timedelta(days=89)
        two = company.campaign(owner, ow, "Two", beta, template)
        assert owner.get(two + "/recipients").json()[0]["recent_contact"] is not None

        # Tenant B asks about the same address: it learns nothing and is not held back.
        book_b, _ = caller(scenario, 1)
        question = text("SELECT emailmonitor.recent_contact(:org,:address,:now)")
        values = {"address": company.address, "now": company.clock.now}
        with book_b.database.tenant(book_b.token, other, Capability.READ_ORGANIZATION) as (c, _):
            assert c.execute(question, {**values, "org": other}).scalar_one() is None
        with (
            pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"),
            book_b.database.tenant(book_b.token, other, Capability.READ_ORGANIZATION) as (c, _),
        ):
            c.execute(question, {**values, "org": company.org})

        # 0 switches the rule off for this company.
        off = owner.post(rule, json={"expected_revision": 1, "days": 0}, headers=ow)
        assert off.json() == {"days": 0, "revision": 2}
        assert owner.get(two + "/recipients").json()[0]["recent_contact"] is None
        assert owner.post(two + "/send-next", headers=ow).json()["outcome"] == "sent"


def test_own_test_addresses_can_be_emailed_again(scenario: Scenario) -> None:
    company, owner, ow, alpha, beta, template = ready_company(scenario, live=False)
    with owner:
        seed = {"address": company.address}
        assert owner.post(_p(company.org, "/seed-addresses"), json=seed, headers=ow).is_success
        for name, mailbox in (("One", alpha), ("Two", beta)):
            path = company.campaign(owner, ow, name, mailbox, template)
            assert owner.get(path + "/recipients").json()[0]["recent_contact"] is None
            assert owner.post(path + "/send-next", headers=ow).json()["outcome"] == "sent"
        assert len(company.sent) == 2


def test_two_journals_sending_at_the_same_moment_send_once(scenario: Scenario) -> None:
    company, owner, ow, alpha, beta, template = ready_company(scenario)
    other, ot = company.client("operator")
    with owner, other, ThreadPoolExecutor(1) as pool:
        one = company.campaign(owner, ow, "One", alpha, template)
        two = company.campaign(owner, ow, "Two", beta, template)
        started: list[Future[Any]] = []

        def meanwhile() -> None:
            # Alpha's message is being handed over; Beta tries now and has to wait.
            started.append(pool.submit(other.post, two + "/send-next", headers=ot))
            with pytest.raises(TimeoutError):
                started[0].result(timeout=1)

        company.during = meanwhile
        assert owner.post(one + "/send-next", headers=ow).json()["outcome"] == "sent"
        assert started[0].result(timeout=20).json()["outcome"] == "skipped_recent"
        assert len(company.sent) == 1


def test_the_rule_is_written_only_through_a_checked_session(scenario: Scenario) -> None:
    runtime = create_engine(os.environ["EM_TEST_DATABASE_URL"])
    insert = text(
        "INSERT INTO emailmonitor.recontact_rules(organization_id,days,updated_by) "
        "VALUES(:org,0,:actor)"
    )
    values = {"org": scenario.organizations[0], "actor": scenario.identities["owner"]}
    with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"), runtime.begin() as c:
        c.execute(insert, values)
    runtime.dispose()
    admin = create_engine(scenario.admin_url)
    with admin.connect() as c:
        assert not c.execute(
            text(
                "SELECT has_table_privilege('emailmonitor_runtime',"
                "'emailmonitor.recontact_rules','DELETE')"
            )
        ).scalar_one()
    admin.dispose()
