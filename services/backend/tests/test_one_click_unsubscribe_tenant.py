"""Decision D6 part 2: one-click unsubscribe (RFC 8058) and the article 14 line.

With a public unsubscribe origin, each campaign message carries its own link. Opening
it changes nothing; confirming it (or a provider's one-click POST) suppresses that
address for that tenant only, and the next send to it is skipped.
"""

from __future__ import annotations

import os
import re
from datetime import timedelta
from email.message import EmailMessage

import pytest
from emailmonitor.reach.campaigns import build_message, source_line
from emailmonitor.reach.checks import LoginTarget
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.results.models import Filters
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_campaigns_tenant import NOON, Clock, _client, _p, _second_job, sender_details
from test_go_live_tenant import _ready_mailbox
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

PUBLIC = "https://unsubscribe.journal.example"
LINK = re.compile(re.escape(PUBLIC) + r"/api/v1/unsubscribe/([A-Za-z0-9_-]{43})")


def test_message_offers_one_click_only_with_a_link() -> None:
    plain = build_message("office@journal.example", None, "a@b.example", "S", "Body", NOON)
    assert plain["List-Unsubscribe-Post"] is None
    url = PUBLIC + "/api/v1/unsubscribe/" + "x" * 43
    linked = build_message(
        "office@journal.example",
        None,
        "a@b.example",
        "S",
        "Body",
        NOON,
        footer="Example Journals Ltd\n1 Example Street",
        source='We found your address in your published article "T".',
        unsubscribe_url=url,
    )
    assert linked["List-Unsubscribe"] == (
        f"<{url}>, <mailto:office@journal.example?subject=unsubscribe>"
    )
    assert linked["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    content = linked.get_content()
    order = ["Example Journals Ltd", "published article", "reply with", url]
    assert [content.index(part) for part in order] == sorted(content.index(p) for p in order)


def test_source_line_quotes_only_title_and_web_address() -> None:
    assert source_line("A  study\nof X", "https://doi.org/10.1/x") == (
        'We found your address in your published article "A study of X" (https://doi.org/10.1/x).'
    )
    assert source_line(None, "javascript:alert(1)") is None
    assert source_line("T", "https://x.example/a b") == (
        'We found your address in your published article "T".'
    )
    assert (
        source_line(None, "https://x.example/a") == "We found your address at https://x.example/a."
    )


def test_link_suppresses_one_address_in_one_tenant(scenario: Scenario) -> None:
    a, b = scenario.organizations
    results, job = prepared(scenario)
    jobs = [job, _second_job(results, a)]
    contacts = tuple(
        contact for j in jobs for contact in results.contacts(a, Filters(job_id=j), limit=50).items
    )
    assert len(contacts) >= 2
    sent: list[EmailMessage] = []
    clock = Clock()
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok" if isinstance(target, LoginTarget) else "x",
        "mail_sender": lambda mailbox, message: sent.append(message),
        "reach_clock": clock,
        "unsubscribe_origin": PUBLIC,
    }
    admin = create_engine(scenario.admin_url)
    try:
        with (
            _client(scenario, **parts) as owner,
            _client(scenario, **parts) as owner_b,
            _client(scenario, **parts) as stranger,
        ):
            ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
            ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
            sender_details(owner, a, ow)
            sender_details(owner_b, b, ob)
            mailbox = _ready_mailbox(owner, ow, a)
            template = owner.post(
                _p(a, "/templates"),
                json={"name": "T", "subject": "On {{article_title}}", "body": "Dear {{name}},"},
                headers=ow,
            ).json()
            recipients = [
                {"batch_id": str(x.batch_id), "association_id": str(x.association_id)}
                for x in contacts
            ]
            addresses = sorted((x.normalized_address or x.raw_address).lower() for x in contacts)
            for address in addresses:
                owner.post(_p(a, "/seed-addresses"), json={"address": address}, headers=ow)

            def campaign(name: str) -> str:
                made = owner.post(
                    _p(a, "/campaigns"),
                    json={
                        "name": name,
                        "template_id": template["id"],
                        "mailbox_id": mailbox,
                        "recipients": recipients,
                        "window_start": 9,
                        "window_end": 17,
                    },
                    headers=ow,
                ).json()
                path = _p(a, f"/campaigns/{made['id']}")
                owner.post(path + "/approve", json={"expected_revision": 1}, headers=ow)
                return path

            path = campaign("First")
            one = owner.post(path + "/send-next", headers=ow).json()
            assert one["outcome"] == "sent", one
            message = sent[-1]
            first = str(message["To"])
            found = LINK.search(str(message["List-Unsubscribe"]))
            assert found is not None and message["List-Unsubscribe-Post"]
            token = found.group(1)
            assert f"{PUBLIC}/api/v1/unsubscribe/{token}" in message.get_content()
            assert "We found your address" in message.get_content()
            with admin.connect() as c:
                stored: list[str] = list(
                    c.execute(
                        text("SELECT token_hash FROM emailmonitor.unsubscribe_links")
                    ).scalars()
                )
                assert token not in stored

            # Opening the link, signed out, changes nothing and names only the sender.
            route = f"/api/v1/unsubscribe/{token}"
            page = stranger.get(route)
            assert page.status_code == 200 and "Example Journals Ltd" in page.text
            assert first not in page.text and page.headers["cache-control"] == "no-store"

            def suppressed(org: object) -> list[tuple[str, str]]:
                with admin.connect() as c:
                    return [
                        (str(r[0]), str(r[1]))
                        for r in c.execute(
                            text(
                                "SELECT address,reason FROM emailmonitor.suppressions "
                                "WHERE organization_id=:o"
                            ),
                            {"o": org},
                        )
                    ]

            assert suppressed(a) == []
            # Bad and unknown tokens do nothing.
            assert stranger.post("/api/v1/unsubscribe/short").status_code == 404
            assert stranger.post("/api/v1/unsubscribe/" + "A" * 43).status_code == 404
            assert stranger.get("/api/v1/unsubscribe/" + "A" * 43).status_code == 404
            assert suppressed(a) == []

            # The provider's one-click POST: no sign-in, no Origin, no CSRF token.
            done = stranger.post(
                route,
                content=b"List-Unsubscribe=One-Click",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert done.status_code == 200 and "unsubscribed" in done.text
            assert suppressed(a) == [(first, "one_click")]
            assert stranger.post(route).status_code == 200
            assert suppressed(a) == [(first, "one_click")]
            assert suppressed(b) == []

            # A later campaign skips the address, even though it is a seed.
            clock.now = NOON + timedelta(minutes=5)
            later = campaign("Second")
            outcomes = []
            for step in range(len(contacts)):
                clock.now = NOON + timedelta(minutes=10 + step)
                outcomes.append(owner.post(later + "/send-next", headers=ow).json())
            assert {"outcome": "skipped_suppressed"} in [
                {"outcome": o["outcome"]} for o in outcomes
            ]
            assert first not in [str(m["To"]) for m in sent[1:]]
    finally:
        admin.dispose()


def test_one_click_suppression_needs_its_link(scenario: Scenario) -> None:
    a, _ = scenario.organizations
    admin = create_engine(scenario.admin_url)
    runtime = create_engine(os.environ["EM_TEST_DATABASE_URL"])
    try:
        owner = scenario.identities["owner"]
        with pytest.raises(DBAPIError, match="ONE_CLICK_LINK_REQUIRED"), admin.begin() as c:
            c.execute(
                text(
                    "INSERT INTO emailmonitor.suppressions(organization_id,address,reason,added_by)"
                    " VALUES(:o,'x@y.example','one_click',:who)"
                ),
                {"o": a, "who": owner},
            )
        with pytest.raises(DBAPIError, match="permission denied"), runtime.begin() as c:
            c.execute(text("SELECT token_hash FROM emailmonitor.unsubscribe_links"))
        with runtime.connect() as c:
            assert (
                c.execute(
                    text("SELECT emailmonitor.unsubscribe_by_link(:h)"), {"h": "0" * 64}
                ).scalar_one()
                is False
            )
    finally:
        runtime.dispose()
        admin.dispose()
