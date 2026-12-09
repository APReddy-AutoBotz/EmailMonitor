"""Security review fixes for mailbox, campaign and inbox code (document 102).

Pure checks: nothing connects, resolves names on the network or sends mail.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from emailmonitor.monitor.inbox import MAX_RAW_BYTES
from emailmonitor.monitor.rules import check
from emailmonitor.reach.campaigns import build_message, single_address
from emailmonitor.reach.checks import LoginTarget, imap_smtp_login, public_mail_host
from emailmonitor.reach.mailboxes import MailboxInput
from emailmonitor.reach.secrets import SecretBox
from pydantic import ValidationError
from test_decisions_tenant import _client, _p, _ready_mailbox
from test_inbox_tenant import mail
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
JOURNAL = "00000000-0000-4000-8000-000000000001"


def resolver(answers: dict[str, list[str]]):  # type: ignore[no-untyped-def]
    def resolve(host: str, port: int) -> list[str]:
        if host not in answers:
            raise OSError("synthetic unresolved")
        return answers[host]

    return resolve


@pytest.mark.parametrize(
    ("host", "answers", "expected"),
    [
        ("imap.journal.example", ["93.184.216.34"], None),
        ("imap.journal.example", ["2606:2800:220:1:248:1893:25c8:1946"], None),
        ("127.0.0.1", ["127.0.0.1"], "mail_host_ip_literal"),
        ("[::1]", ["::1"], "mail_host_ip_literal"),
        ("imap.journal.example", ["127.0.0.1"], "mail_host_not_public"),
        ("imap.journal.example", ["10.0.0.5"], "mail_host_not_public"),
        ("imap.journal.example", ["172.17.0.1"], "mail_host_not_public"),
        ("imap.journal.example", ["192.168.1.1"], "mail_host_not_public"),
        ("imap.journal.example", ["169.254.169.254"], "mail_host_not_public"),
        ("imap.journal.example", ["100.64.0.1"], "mail_host_not_public"),
        ("imap.journal.example", ["::1"], "mail_host_not_public"),
        ("imap.journal.example", ["fd00::1"], "mail_host_not_public"),
        ("imap.journal.example", ["fe80::1%eth0"], "mail_host_not_public"),
        ("imap.journal.example", ["93.184.216.34", "10.0.0.5"], "mail_host_not_public"),
        ("imap.journal.example", [], "mail_host_unresolved"),
        ("unknown.journal.example", [], "mail_host_unresolved"),
    ],
)
def test_mail_hosts_must_be_public(host: str, answers: list[str], expected: str | None) -> None:
    table = {} if host == "unknown.journal.example" else {host: answers}
    assert public_mail_host(host, 993, resolver(table)) == expected


def test_login_probe_refuses_private_host_before_connecting() -> None:
    target = LoginTarget("imap.journal.example", 993, "smtp.journal.example", 465, "office")
    resolve = resolver(
        {"imap.journal.example": ["93.184.216.34"], "smtp.journal.example": ["10.1.2.3"]}
    )
    # No socket is opened: the refusal comes before any connection.
    assert imap_smtp_login(target, "synthetic", resolve=resolve) == "mail_host_not_public"


@pytest.mark.parametrize("host", ["127.0.0.1", "169.254.169.254", "10.0.0.1", "mail.123"])
def test_mailbox_input_refuses_ip_literal_hosts(host: str) -> None:
    with pytest.raises(ValidationError):
        MailboxInput.model_validate(
            {
                "journal_id": JOURNAL,
                "address": "office@journal.example",
                "connector": "imap_smtp",
                "imap_host": host,
                "imap_port": 993,
                "smtp_host": "smtp.journal.example",
                "smtp_port": 465,
                "username": "office",
            }
        )


@pytest.mark.parametrize(
    ("address", "ok"),
    [
        ("alex.chen@example.org", True),
        ("a+tag@sub.example.org", True),
        ("a@example.org, b@example.org", False),
        ("a@example.org;b@example.org", False),
        ("Alex <a@example.org>", False),
        ("a@example.org\r\nbcc: b@example.org", False),
        ("a@example.org b@example.org", False),
        ('"a,b"@example.org', False),
        ("a@localhost", False),
        ("", False),
    ],
)
def test_campaign_recipient_is_one_plain_address(address: str, ok: bool) -> None:
    assert single_address(address) is ok


def test_built_message_has_exactly_the_one_recipient() -> None:
    message = build_message("office@journal.example", "Office", "a@example.org", "Hi", "Body", NOW)
    assert message.get_all("To") == ["a@example.org"]
    assert message["Cc"] is None and message["Bcc"] is None


def test_future_dated_reply_keeps_the_time_it_was_read() -> None:
    future = mail("a@x.example", "Re: hi", "Thanks", Message_ID="<f1@x.example>")
    del future["Date"]
    future["Date"] = "Fri, 01 Jan 2100 00:00:00 +0000"
    assert check(bytes(future), NOW).received_at == NOW
    past = mail("a@x.example", "Re: hi", "Thanks", Message_ID="<p1@x.example>")
    assert check(bytes(past), NOW).received_at < NOW + timedelta(days=1)


def test_oversized_message_is_counted_not_parsed(scenario: Scenario) -> None:
    a, _ = scenario.organizations
    feed: list[bytes] = [
        b"Subject: big\r\n\r\n" + b"x" * (MAX_RAW_BYTES + 1),
        bytes(mail("a@x.example", "Hello", "Fine", Message_ID="<ok-1@x.example>")),
    ]
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "reach_clock": lambda: NOW,
        "mail_source": lambda mailbox: list(feed),
    }
    with _client(scenario, **parts) as owner:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        mailbox = _ready_mailbox(owner, ow, a)
        result = owner.post(_p(a, f"/mailboxes/{mailbox}/check-now"), headers=ow).json()
        assert (result["fetched"], result["stored"], result["unreadable"]) == (2, 1, 1)
