"""The IMAP reader (WP-5.1; migration 0056) against a fake IMAP server, with two tenants.

Nothing connects to a mail server: the reader is given a fake client factory and a
fake resolver. Every message is synthetic and built in the test.
"""

from __future__ import annotations

import dataclasses
import imaplib
import ssl
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from api_client import APIClient
from emailmonitor.api import create_app
from emailmonitor.monitor.imap_reader import MAX_RAW_BYTES, IMAPReader
from emailmonitor.reach.secrets import SecretBox
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_inbox_tenant import NOON, OFFICE, mail
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

PUBLIC = "93.184.216.34"
KEY = SecretBox(bytes(32))


class FakeIMAP:
    """One INBOX: uid -> (internal date, raw). Records what the reader asked for."""

    def __init__(self, server: FakeServer) -> None:
        self.server = server
        self.selected_readonly: bool | None = None

    def login(self, user: str, password: str) -> Any:
        if (user, password) != ("office", "synthetic"):
            raise imaplib.IMAP4.error("authentication failed")
        return "OK", [b"logged in"]

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> Any:
        self.selected_readonly = readonly
        self.server.readonly.append(readonly)
        return "OK", [str(len(self.server.messages)).encode()]

    def response(self, code: str) -> Any:
        assert code == "UIDVALIDITY"
        return code, [str(self.server.validity).encode()]

    def uid(self, command: str, *args: str) -> Any:
        self.server.commands.append((command, *args))
        uids = sorted(self.server.messages)
        if command == "SEARCH" and args[0] == "SINCE":
            since = datetime.strptime(args[1], "%d-%b-%Y").replace(tzinfo=UTC)
            found = [u for u in uids if self.server.messages[u][0] >= since]
            return "OK", [" ".join(map(str, found)).encode()]
        if command == "SEARCH" and args[0] == "UID":
            low = int(args[1].split(":")[0])
            # RFC 3501: "n:*" always includes the highest UID, even below n.
            found = sorted({u for u in uids if u >= low} | ({uids[-1]} if uids else set()))
            return "OK", [" ".join(map(str, found)).encode()]
        if command == "FETCH":
            uid, what = int(args[0]), args[1]
            raw = self.server.messages[uid][1]
            if what == "(RFC822.SIZE)":
                size = self.server.sizes.get(uid, len(raw))
                return "OK", [f"1 (UID {uid} RFC822.SIZE {size})".encode()]
            assert what == "(BODY.PEEK[])", what  # never marks a message as read
            self.server.downloaded.append(uid)
            return "OK", [(f"1 (UID {uid} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        raise AssertionError(command)

    def logout(self) -> Any:
        self.server.logouts += 1
        return "BYE", [b""]


@dataclasses.dataclass
class FakeServer:
    validity: int = 7
    messages: dict[int, tuple[datetime, bytes]] = dataclasses.field(default_factory=dict)
    sizes: dict[int, int] = dataclasses.field(default_factory=dict)
    commands: list[tuple[str, ...]] = dataclasses.field(default_factory=list)
    readonly: list[bool] = dataclasses.field(default_factory=list)
    downloaded: list[int] = dataclasses.field(default_factory=list)
    hosts: list[tuple[str, int]] = dataclasses.field(default_factory=list)
    logouts: int = 0

    def connect(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> FakeIMAP:
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        self.hosts.append((host, port))
        return FakeIMAP(self)

    def add(self, uid: int, when: datetime, message_id: str, subject: str = "Question") -> None:
        raw = bytes(mail("someone@x.example", subject, "Body", Message_ID=message_id))
        self.messages[uid] = (when, raw)


def _p(org: UUID, suffix: str) -> str:
    return f"/api/v1/organizations/{org}{suffix}"


def _client(s: Scenario, reader: IMAPReader) -> APIClient:
    parts: dict[str, Any] = {
        "mailbox_secrets": KEY,
        "mailbox_login": lambda target, secret: "ok",
        "reach_clock": lambda: NOON,
        "mail_reader": reader,
    }
    return APIClient(
        create_app(
            SETTINGS.model_copy(update={"identity_stub": True}),
            dataclasses.replace(s.foundation, **parts),
        ),
        base_url=ORIGIN,
    )


def _ready_mailbox(client: APIClient, org: UUID, headers: dict[str, str], user: str) -> str:
    journal = client.post(_p(org, "/journals"), json={"name": "J"}, headers=headers).json()
    box = client.post(
        _p(org, "/mailboxes"),
        json={
            "journal_id": journal["id"],
            "address": OFFICE,
            "connector": "imap_smtp",
            "imap_host": "imap.journal.example",
            "imap_port": 993,
            "smtp_host": "smtp.journal.example",
            "smtp_port": 465,
            "username": user,
        },
        headers=headers,
    ).json()
    client.post(
        _p(org, f"/mailboxes/{box['id']}/secret"),
        json={"secret": "synthetic", "expected_revision": 1},
        headers=headers,
    )
    checked = client.post(
        _p(org, f"/mailboxes/{box['id']}/check"), json={"expected_revision": 2}, headers=headers
    )
    assert checked.json()["state"] == "ready", checked.text
    return str(box["id"])


def test_reader_reads_new_messages_once_without_marking_them(scenario: Scenario) -> None:
    a, b = scenario.organizations
    server = FakeServer()
    server.add(1, NOON - timedelta(days=30), "<old@x.example>")
    server.add(2, NOON - timedelta(days=2), "<two@x.example>")
    server.add(3, NOON - timedelta(hours=3), "<three@x.example>")
    server.add(4, NOON - timedelta(hours=1), "<big@x.example>")
    server.sizes[4] = MAX_RAW_BYTES + 1
    reader = IMAPReader(KEY, server.connect, lambda host, port: [PUBLIC], lambda: NOON)
    with (
        _client(scenario, reader) as owner,
        _client(scenario, reader) as operator,
        _client(scenario, reader) as viewer,
        _client(scenario, reader) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        vw = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(viewer, "viewer")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        box = _ready_mailbox(owner, a, ow, "office")
        path = _p(a, f"/mailboxes/{box}/check-now")
        assert viewer.post(path, headers=vw).status_code == 404
        assert owner_b.post(_p(b, f"/mailboxes/{box}/check-now"), headers=ob).status_code == 404
        assert server.hosts == []  # refused before any connection

        # First read: only the last 7 days; the oversized message is never downloaded.
        # An operator may check a mailbox although it cannot see the secret row.
        first = operator.post(path, headers=op)
        assert first.status_code == 200, first.text
        assert (first.json()["fetched"], first.json()["stored"]) == (3, 2)
        assert first.json()["unreadable"] == 1
        assert server.hosts == [("imap.journal.example", 993)]
        assert server.downloaded == [2, 3] and set(server.readonly) == {True}
        assert server.commands[0] == ("SEARCH", "SINCE", "03-Dec-2026")

        # Next read asks only for newer UIDs, and "5:*" returning 4 is ignored.
        again = owner.post(path, headers=ow).json()
        assert (again["fetched"], again["stored"]) == (0, 0)
        server.add(5, NOON, "<five@x.example>")
        newer = owner.post(path, headers=ow).json()
        assert (newer["fetched"], newer["stored"], newer["duplicates"]) == (1, 1, 0)
        assert server.downloaded == [2, 3, 5]
        assert ("SEARCH", "UID", "5:*") in server.commands

        # A new UIDVALIDITY starts over from the 7-day window; the store keeps one copy.
        server.validity = 8
        reset = owner.post(path, headers=ow).json()
        assert (reset["fetched"], reset["stored"], reset["duplicates"]) == (4, 0, 3)
        assert server.logouts == 4

        ids = {row["message_id"] for row in viewer.get(_p(a, "/inbox")).json()}
        assert ids == {"<two@x.example>", "<three@x.example>", "<five@x.example>"}
        assert owner_b.get(_p(b, "/inbox")).json() == []

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        rows = c.execute(
            text(
                "SELECT organization_id,uid_validity,last_uid"
                " FROM emailmonitor.mailbox_read_cursors WHERE organization_id IN (:a,:b)"
            ),
            {"a": a, "b": b},
        ).all()
        assert [tuple(r) for r in rows] == [(a, 8, 5)]
    with pytest.raises(DBAPIError, match="READ_CURSOR_IMMUTABLE"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(
            text("DELETE FROM emailmonitor.mailbox_read_cursors WHERE organization_id=:a"), {"a": a}
        )
    engine.dispose()


def test_reader_failures_are_codes_and_tenants_stay_apart(scenario: Scenario) -> None:
    a, b = scenario.organizations
    server = FakeServer()
    server.add(1, NOON, "<one@x.example>")
    private = IMAPReader(KEY, server.connect, lambda host, port: ["10.0.0.5"], lambda: NOON)
    public = IMAPReader(KEY, server.connect, lambda host, port: [PUBLIC], lambda: NOON)
    with (
        _client(scenario, public) as owner,
        _client(scenario, private) as owner_private,
        _client(scenario, public) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        ox = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_private, "owner")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        wrong = _ready_mailbox(owner, a, ow, "someone-else")
        refused = owner.post(_p(a, f"/mailboxes/{wrong}/check-now"), headers=ow)
        assert refused.status_code == 502
        assert refused.json()["detail"].endswith("imap_login_refused")
        assert "synthetic" not in refused.text
        inside = owner_private.post(_p(a, f"/mailboxes/{wrong}/check-now"), headers=ox)
        assert inside.status_code == 502 and "imap_login_refused" not in inside.text
        assert len(server.hosts) == 1  # the private address was never connected to

        mine = _ready_mailbox(owner_b, b, ob, "office")
        read = owner_b.post(_p(b, f"/mailboxes/{mine}/check-now"), headers=ob).json()
        assert read["stored"] == 1
        assert owner.get(_p(a, "/inbox")).json() == []

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        cursors: list[object] = list(
            c.execute(
                text(
                    "SELECT organization_id FROM emailmonitor.mailbox_read_cursors"
                    " WHERE organization_id IN (:a,:b)"
                ),
                {"a": a, "b": b},
            )
            .scalars()
            .all()
        )
        assert cursors == [b]
    engine.dispose()


def test_proxy_tunnel_asks_for_one_host_and_port_only() -> None:
    import socket
    import threading

    from emailmonitor.monitor.imap_reader import ReadFailed, tunnel

    for status, error in ((b"200 Connection established", None), (b"403 Forbidden", "refused")):
        app, proxy = socket.socketpair()
        seen: list[bytes] = []

        def answer(
            proxy: socket.socket = proxy, status: bytes = status, seen: list[bytes] = seen
        ) -> None:
            data = b""
            while not data.endswith(b"\r\n\r\n"):
                data += proxy.recv(1)
            seen.append(data)
            proxy.sendall(b"HTTP/1.1 " + status + b"\r\n\r\n* OK IMAP ready\r\n")

        thread = threading.Thread(target=answer)
        thread.start()
        if error is None:
            tunnel(app, "imap.journal.example", 993)
            # Nothing after the blank line was consumed: the server greeting is still there.
            assert app.recv(64) == b"* OK IMAP ready\r\n"
        else:
            with pytest.raises(ReadFailed, match="egress_proxy_refused"):
                tunnel(app, "imap.journal.example", 993)
        thread.join(timeout=5)
        assert seen == [
            b"CONNECT imap.journal.example:993 HTTP/1.1\r\nHost: imap.journal.example:993\r\n\r\n"
        ]
        app.close()
        proxy.close()


def test_setup_check_logs_in_to_imap_only() -> None:
    from emailmonitor.monitor.imap_reader import imap_login
    from emailmonitor.reach.checks import LoginTarget

    server = FakeServer()
    probe = imap_login(server.connect, lambda host, port: [PUBLIC])
    target = LoginTarget("imap.journal.example", 993, "smtp.journal.example", 465, "office")
    assert probe(target, "synthetic") == "ok"
    assert probe(target, "wrong") == "imap_login_refused"
    # Nothing selected or read, and no SMTP host was ever connected to.
    assert server.commands == [] and server.readonly == []
    assert server.hosts == [("imap.journal.example", 993)] * 2 and server.logouts == 2
    private = imap_login(server.connect, lambda host, port: ["10.0.0.5"])
    assert private(target, "synthetic") != "ok" and len(server.hosts) == 2
