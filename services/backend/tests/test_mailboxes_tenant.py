"""Journals and mailboxes (WP-4.1 part 1; migration 0041) with two tenants.

Mocked providers only: the login test and the DNS lookup are fakes, and nothing
connects to a mail server. The secret used here is synthetic.
"""

from __future__ import annotations

import dataclasses
import imaplib
import logging
import smtplib
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID, uuid4

import pytest
from api_client import APIClient
from emailmonitor.api import create_app
from emailmonitor.reach import checks
from emailmonitor.reach.checks import LoginTarget, domain_warnings, imap_smtp_login
from emailmonitor.reach.secrets import SecretBox, SecretUnavailable
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

SECRET = "synthetic-app-password-7Q2x"
KEY = bytes(range(32))


def test_secrets_are_bound_to_tenant_and_mailbox() -> None:
    box, org, other, mailbox = SecretBox(KEY), uuid4(), uuid4(), uuid4()
    sealed = box.seal(org, mailbox, SECRET)
    assert SECRET.encode() not in sealed.ciphertext and len(sealed.nonce) == 12
    assert box.open(org, mailbox, sealed) == SECRET
    for org_id, mailbox_id in ((other, mailbox), (org, uuid4())):
        with pytest.raises(SecretUnavailable, match="secret_unreadable"):
            box.open(org_id, mailbox_id, sealed)
    with pytest.raises(SecretUnavailable, match="key_version_unknown"):
        SecretBox(KEY, 2).open(org, mailbox, sealed)
    assert "0, 1, 2" not in repr(box) and KEY.hex() not in repr(box)
    with pytest.raises(ValueError):
        SecretBox(b"short")


def _dns(records: Mapping[str, Sequence[str]]) -> checks.TxtLookup:
    return lambda name: records.get(name, ())


def test_domain_warnings_name_each_missing_or_weak_record() -> None:
    good = {
        "journal.example": ["v=spf1 include:mail.example -all"],
        "_dmarc.journal.example": ["v=DMARC1; p=quarantine"],
        "s1._domainkey.journal.example": ["v=DKIM1; k=rsa; p=MIIB"],
    }
    assert domain_warnings("journal.example", _dns(good), "s1") == []
    assert domain_warnings("journal.example", _dns(good), None) == ["dkim_selector_not_given"]
    weak = {
        "journal.example": ["v=spf1 +all", "v=spf1 -all"],
        "_dmarc.journal.example": ["v=DMARC1; p=none"],
    }
    assert domain_warnings("journal.example", _dns(weak), "s1") == [
        "spf_multiple_records",
        "dmarc_policy_none",
        "dkim_missing",
    ]
    assert domain_warnings("journal.example", _dns({}), "s1") == [
        "spf_missing",
        "dmarc_missing",
        "dkim_missing",
    ]
    assert domain_warnings("journal.example", None, "s1") == ["dns_check_unavailable"]

    def failing(name: str) -> Sequence[str]:
        raise LookupError(name)

    assert domain_warnings("journal.example", failing, None) == ["dns_lookup_failed"]


def PUBLIC(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]  # a fixed public answer; nothing is resolved


def test_login_check_returns_codes_and_never_the_server_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = LoginTarget("imap.journal.example", 993, "smtp.journal.example", 587, "editor")
    calls: list[str] = []

    class Imap:
        def __init__(self, *args: object, **kwargs: object) -> None:
            calls.append("imap")

        def __enter__(self) -> Imap:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def login(self, user: str, secret: str) -> None:
            if secret != SECRET:
                raise imaplib.IMAP4.error(f"bad password {secret} for {user}")

        def logout(self) -> None:
            return None

    class Smtp:
        def __init__(self, *args: object, **kwargs: object) -> None:
            calls.append("smtp")

        def __enter__(self) -> Smtp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def starttls(self, **kwargs: object) -> None:
            calls.append("starttls")

        def login(self, user: str, secret: str) -> None:
            if user != "editor":
                raise smtplib.SMTPAuthenticationError(535, b"no")

        def sendmail(self, *args: object) -> None:
            raise AssertionError("the login check never sends")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Imap)
    monkeypatch.setattr(smtplib, "SMTP", Smtp)
    assert imap_smtp_login(target, SECRET, resolve=PUBLIC) == "ok"
    assert calls == ["imap", "smtp", "starttls"]
    assert imap_smtp_login(target, "wrong", resolve=PUBLIC) == "imap_login_refused"
    other = dataclasses.replace(target, username="someone")
    assert imap_smtp_login(other, SECRET, resolve=PUBLIC) == "smtp_login_refused"


def _client(s: Scenario, **parts: Any) -> APIClient:
    return APIClient(
        create_app(
            SETTINGS.model_copy(update={"identity_stub": True}),
            dataclasses.replace(s.foundation, **parts),
        ),
        base_url=ORIGIN,
    )


def _path(org: UUID, suffix: str) -> str:
    return f"/api/v1/organizations/{org}{suffix}"


def test_mailboxes_store_secrets_check_and_disable_per_tenant(
    scenario: Scenario, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    a, b = scenario.organizations
    seen: list[tuple[LoginTarget, str]] = []

    def login(target: LoginTarget, secret: str) -> str:
        seen.append((target, secret))
        return "ok"

    dns = _dns(
        {"journal.example": ["v=spf1 -all"], "_dmarc.journal.example": ["v=DMARC1; p=reject"]}
    )
    parts: dict[str, Any] = {
        "mailbox_secrets": SecretBox(KEY),
        "mailbox_login": login,
        "mailbox_dns": dns,
    }
    replies: list[str] = []
    with (
        _client(scenario, **parts) as admin,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as owner_b,
    ):
        ad = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(admin, "admin")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}

        journal = admin.post(
            _path(a, "/journals"), json={"name": " Synthetic Journal "}, headers=ad
        )
        assert journal.status_code == 201, journal.text
        journal_id = journal.json()["id"]
        assert (
            operator.post(_path(a, "/journals"), json={"name": "X"}, headers=op).status_code == 404
        )
        body = {
            "journal_id": journal_id,
            "address": "Editor@Journal.Example",
            "display_name": "Editorial office",
            "connector": "imap_smtp",
            "imap_host": "imap.journal.example",
            "imap_port": 993,
            "smtp_host": "smtp.journal.example",
            "smtp_port": 587,
            "username": "editor",
        }
        created = admin.post(_path(a, "/mailboxes"), json=body, headers=ad)
        assert created.status_code == 201, created.text
        box = created.json()
        assert (box["address"], box["state"], box["secret_stored"]) == (
            "editor@journal.example",
            "needs_secret",
            False,
        )
        assert admin.post(_path(a, "/mailboxes"), json=body, headers=ad).status_code == 409
        oauth = {"journal_id": journal_id, "address": "o@journal.example", "connector": "gmail"}
        assert (
            admin.post(
                _path(a, "/mailboxes"), json={**oauth, "imap_host": "x.example"}, headers=ad
            ).status_code
            == 422
        )
        assert admin.post(_path(a, "/mailboxes"), json=oauth, headers=ad).status_code == 201
        assert (
            operator.post(
                _path(a, "/mailboxes"), json={**body, "address": "p@journal.example"}, headers=op
            ).status_code
            == 404
        )

        secret_path = _path(a, f"/mailboxes/{box['id']}/secret")
        too_long = admin.post(
            secret_path, json={"secret": SECRET * 100, "expected_revision": 1}, headers=ad
        )
        assert too_long.status_code == 422
        replies.append(too_long.text)
        refused = operator.post(
            secret_path, json={"secret": SECRET, "expected_revision": 1}, headers=op
        )
        assert refused.status_code == 404
        replies.append(refused.text)
        hidden = owner_b.post(
            _path(b, f"/mailboxes/{box['id']}/secret"),
            json={"secret": SECRET, "expected_revision": 1},
            headers=ob,
        )
        assert hidden.status_code == 404
        replies.append(hidden.text)
        stored = admin.post(
            secret_path, json={"secret": SECRET, "expected_revision": 1}, headers=ad
        )
        assert stored.status_code == 200, stored.text
        replies.append(stored.text)
        assert stored.json()["state"] == "needs_check" and stored.json()["secret_stored"]

        check = admin.post(
            _path(a, f"/mailboxes/{box['id']}/check"),
            json={"expected_revision": 2, "dkim_selector": "s1"},
            headers=ad,
        )
        assert check.status_code == 200, check.text
        replies.append(check.text)
        checked = check.json()
        assert checked["state"] == "ready"
        assert checked["last_check"] == {
            "login": "ok",
            "domain": "journal.example",
            "warnings": ["dkim_missing"],
        }
        assert [(t.username, s) for t, s in seen] == [("editor", SECRET)]

        # Members read mailboxes without secrets; tenant B sees none of A's.
        listed = operator.get(_path(a, "/mailboxes"))
        replies.append(listed.text)
        assert {row["address"] for row in listed.json()} == {
            "editor@journal.example",
            "o@journal.example",
        }
        assert all(row["secret_stored"] is False for row in listed.json())
        assert owner_b.get(_path(a, "/mailboxes")).status_code == 404
        assert owner_b.get(_path(b, "/mailboxes")).json() == []
        assert (
            owner_b.post(
                _path(b, f"/mailboxes/{box['id']}/check"), json={"expected_revision": 3}, headers=ob
            ).status_code
            == 404
        )

        disabled = admin.post(
            _path(a, f"/mailboxes/{box['id']}/disable"), json={"expected_revision": 3}, headers=ad
        )
        assert disabled.status_code == 200 and disabled.json()["state"] == "disabled"
        again = admin.post(secret_path, json={"secret": SECRET, "expected_revision": 4}, headers=ad)
        assert again.status_code == 409

    # The secret appears in no reply, log line or console output.
    output = capsys.readouterr()
    for blob in (*replies, caplog.text, output.out, output.err):
        assert SECRET not in blob

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        row: bytes = c.execute(
            text("SELECT ciphertext FROM emailmonitor.mailbox_secrets WHERE mailbox_id=:id"),
            {"id": box["id"]},
        ).scalar_one()
        assert SECRET.encode() not in bytes(row)
        actions: list[str] = list(
            c.execute(
                text(
                    "SELECT action FROM emailmonitor.audit_events WHERE resource_id=:id ORDER BY 1"
                ),
                {"id": box["id"]},
            ).scalars()
        )
        assert set(actions) >= {"mailbox.created", "mailbox.secret_stored", "mailbox.checked"}
    # Without a tenant session the runtime role sees no secret row and cannot write one.
    with engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_runtime"))
        assert c.execute(text("SELECT count(*) FROM emailmonitor.mailbox_secrets")).scalar() == 0
    with pytest.raises(DBAPIError, match="MAILBOX_DELETE_DENIED"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(text("DELETE FROM emailmonitor.mailboxes WHERE id=:id"), {"id": box["id"]})
    with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(
            text("UPDATE emailmonitor.mailboxes SET address='x@y.example' WHERE id=:id"),
            {"id": box["id"]},
        )
    engine.dispose()


def test_unconfigured_secret_storage_refuses_without_echo(scenario: Scenario) -> None:
    a, _ = scenario.organizations
    with _client(scenario) as admin:
        ad = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(admin, "admin")}
        journal = admin.post(_path(a, "/journals"), json={"name": "J"}, headers=ad).json()
        box = admin.post(
            _path(a, "/mailboxes"),
            json={"journal_id": journal["id"], "address": "e@j.example", "connector": "gmail"},
            headers=ad,
        ).json()
        reply = admin.post(
            _path(a, f"/mailboxes/{box['id']}/secret"),
            json={"secret": SECRET, "expected_revision": 1},
            headers=ad,
        )
        assert reply.status_code == 503 and SECRET not in reply.text
        check = admin.post(
            _path(a, f"/mailboxes/{box['id']}/check"), json={"expected_revision": 1}, headers=ad
        )
        assert check.json()["last_check"]["login"] == "oauth_sign_in_required"
        assert check.json()["last_check"]["warnings"] == ["dns_check_unavailable"]
        assert check.json()["state"] == "needs_check"
