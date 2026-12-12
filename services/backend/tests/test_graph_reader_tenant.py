"""Reading Microsoft 365 inboxes through Graph (WP-5.1; migration 0063), two tenants.

Nothing leaves the process: a mock Microsoft answers the token, delta and ``$value``
calls. Every message is synthetic and built in the test.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest
from emailmonitor.monitor.graph_reader import (
    MAX_MESSAGE_BYTES,
    GraphReader,
    first_link,
    valid_link,
)
from emailmonitor.reach.oauth import OAuthRefused
from emailmonitor.reach.secrets import SecretBox
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_inbox_tenant import NOON, mail
from test_mailbox_sender_tenant import _signed_in_mailbox
from test_oauth_mailboxes_tenant import GRAPH_BOX, REDIRECT, MockProvider, _client, _p
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

DELTA = "https://graph.microsoft.com/v1.0/me/mailFolders('inbox')/messages/delta?$deltatoken="


@dataclass
class GraphMock(MockProvider):
    """Microsoft's token endpoint (inherited) plus the Inbox delta and ``$value``."""

    inbox: dict[str, tuple[datetime, bytes]] = field(default_factory=dict)
    page_size: int = 2
    expired: set[str] = field(default_factory=set)
    downloads: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    status: int | None = None
    _generation: int = 0
    _seen: dict[str, set[str]] = field(default_factory=dict)

    def add(self, message_id: str, received: datetime, raw: bytes) -> None:
        self.inbox[message_id] = (received, raw)

    def download(self, url: str, authorization: str, max_bytes: int) -> tuple[int, bytes]:
        self.calls.append(("GET", url, {"Authorization": authorization}, None))
        if authorization != "Bearer at-graph":
            return 401, b"{}"
        if self.status is not None:
            return self.status, b"{}"
        parts = urlsplit(url)
        assert parts.hostname == "graph.microsoft.com"
        if parts.path.endswith("/$value"):
            message_id = unquote(parts.path.split("/")[-2])
            self.downloads.append(message_id)
            if message_id not in self.inbox:
                return 404, b"{}"
            raw = self.inbox[message_id][1]
            if len(raw) > max_bytes:
                raise OAuthRefused("reply_too_large")
            return 200, raw
        self.links.append(url)
        assert valid_link(url)
        query = parts.query
        if "$deltatoken=" in query:
            token = query.split("$deltatoken=")[1]
            if token in self.expired:
                return 410, b"{}"
            seen = self._seen[token]
            since = None
            offset = 0
        elif "$skiptoken=" in query:
            token, _, rest = query.split("$skiptoken=")[1].partition(".")
            seen = self._seen[token]
            offset = int(rest)
            since = None
        else:
            # First read: the 7-day filter on received time, ids and times only.
            assert "$select=receivedDateTime" in query
            value = query.split("receivedDateTime+ge+")[1]
            since = datetime.fromisoformat(value.replace("Z", "+00:00"))
            self._generation += 1
            token = f"g{self._generation}"
            seen = set()
            self._seen[token] = seen
            offset = 0
        pending = sorted(
            (
                m
                for m, (at, _) in self.inbox.items()
                if m not in seen and (since is None or at >= since)
            ),
            key=lambda m: self.inbox[m][0],
        )
        if since is not None:
            # Remember what the window excluded as already known, like Microsoft does.
            seen.update(m for m in self.inbox if m not in pending)
        page = pending[offset : offset + self.page_size]
        body: dict[str, Any] = {
            "value": [{"id": m, "receivedDateTime": self.inbox[m][0].isoformat()} for m in page]
        }
        if offset + self.page_size < len(pending):
            base = "https://graph.microsoft.com/v1.0/me/mailFolders('inbox')/messages/delta"
            body["@odata.nextLink"] = f"{base}?$skiptoken={token}.{offset + self.page_size}"
        else:
            seen.update(pending)
            body["@odata.deltaLink"] = DELTA + token
        return 200, json.dumps(body).encode()


def _raw(message_id: str, body: str = "Thank you") -> bytes:
    return bytes(mail("author@uni.example", "Re: invitation", body, Message_ID=message_id))


def _parts(mock: GraphMock, box: SecretBox) -> dict[str, Any]:
    return {
        "mailbox_secrets": box,
        "oauth_http": mock,
        "oauth_redirect_uri": REDIRECT,
        "mailbox_dns": lambda name: [],
        "reach_clock": lambda: NOON,
        "graph_reader": GraphReader(box, mock, lambda: NOON),
    }


def test_graph_reader_reads_inbox_delta_once_per_message(scenario: Scenario) -> None:
    a, b = scenario.organizations
    mock = GraphMock(accounts={"graph": GRAPH_BOX})
    mock.add("AAA=old", NOON - timedelta(days=30), _raw("<old@x.example>"))
    mock.add("AAA=two", NOON - timedelta(days=2), _raw("<two@x.example>"))
    mock.add("AAA/three", NOON - timedelta(hours=3), _raw("<three@x.example>"))
    mock.add("AAA=big", NOON - timedelta(hours=2), b"x" * (MAX_MESSAGE_BYTES + 1))
    box = SecretBox(bytes(32))
    parts = _parts(mock, box)
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as viewer,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        vw = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(viewer, "viewer")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        mailbox = _signed_in_mailbox(owner, ow, a)
        path = _p(a, f"/mailboxes/{mailbox}/check-now")
        assert viewer.post(path, headers=vw).status_code == 404
        assert owner_b.post(_p(b, f"/mailboxes/{mailbox}/check-now"), headers=ob).status_code == 404
        assert mock.links == []

        # First read: the last 7 days over two pages; the oversized message is counted
        # as unreadable. An operator can check without seeing any secret.
        first = operator.post(path, headers=op)
        assert first.status_code == 200, first.text
        result = first.json()
        assert (result["fetched"], result["stored"], result["unreadable"]) == (3, 2, 1)
        assert mock.links[0] == first_link(NOON)
        assert "receivedDateTime+ge+2026-12-03T12:00:00Z" in mock.links[0]
        assert sorted(mock.downloads) == ["AAA/three", "AAA=big", "AAA=two"]
        # Only reads: every Graph call is a GET; no PATCH, move or delete exists here.
        graph = [c for c in mock.calls if urlsplit(c[1]).hostname == "graph.microsoft.com"]
        assert {c[0] for c in graph} == {"GET"}
        assert all("at-graph" not in result_value for result_value in map(str, result.values()))

        # Next read follows the stored delta link and finds nothing new.
        again = owner.post(path, headers=ow).json()
        assert (again["fetched"], again["stored"]) == (0, 0)
        assert mock.links[-1].startswith(DELTA)

        # A new message arrives; only it is downloaded.
        mock.add("AAA=four", NOON, _raw("<four@x.example>"))
        newer = owner.post(path, headers=ow).json()
        assert (newer["fetched"], newer["stored"]) == (1, 1)
        assert mock.downloads[-1] == "AAA=four"

        # Microsoft expires the delta state (410): start again from 7 days; the store
        # keeps one copy of each message.
        mock.expired.add(mock.links[-1].split("$deltatoken=")[1])
        reset = owner.post(path, headers=ow).json()
        assert reset["stored"] == 0 and reset["duplicates"] == 3, reset

        # Provider refusals are short codes.
        mock.status = 429
        limited = owner.post(path, headers=ow)
        assert limited.status_code == 502 and limited.json()["detail"].endswith("rate_limited")
        mock.status = None

        ids = {row["message_id"] for row in viewer.get(_p(a, "/inbox")).json()}
        assert ids == {"<two@x.example>", "<three@x.example>", "<four@x.example>"}
        assert owner_b.get(_p(b, "/inbox")).json() == []

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        rows = c.execute(
            text(
                "SELECT organization_id,link FROM emailmonitor.mailbox_delta_cursors"
                " WHERE organization_id IN (:a,:b)"
            ),
            {"a": a, "b": b},
        ).all()
        assert len(rows) == 1 and rows[0][0] == a and rows[0][1].startswith(DELTA)
    with pytest.raises(DBAPIError, match="READ_CURSOR_IMMUTABLE"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(
            text("DELETE FROM emailmonitor.mailbox_delta_cursors WHERE organization_id=:a"),
            {"a": a},
        )
    with pytest.raises(DBAPIError, match="mailbox_delta_cursors"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(
            text(
                "UPDATE emailmonitor.mailbox_delta_cursors SET link='https://evil.example/x'"
                " WHERE organization_id=:a"
            ),
            {"a": a},
        )
    engine.dispose()


def test_graph_reader_is_off_for_gmail_and_without_the_switch(scenario: Scenario) -> None:
    a, _ = scenario.organizations
    mock = GraphMock(accounts={"graph": GRAPH_BOX})
    box = SecretBox(bytes(32))
    parts = _parts(mock, box)
    parts["graph_reader"] = None
    with _client(scenario, **parts) as owner:
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        mailbox = _signed_in_mailbox(owner, ow, a)
        off = owner.post(_p(a, f"/mailboxes/{mailbox}/check-now"), headers=ow)
        assert off.status_code == 503, off.text
        assert mock.links == []


def test_links_from_microsoft_are_checked_before_use() -> None:
    assert valid_link(DELTA + "abc")
    assert valid_link(first_link(NOON))
    for bad in (
        "https://graph.microsoft.com.evil.example/v1.0/me/mailFolders/x",
        "http://graph.microsoft.com/v1.0/me/mailFolders/x",
        "https://graph.microsoft.com:444/v1.0/me/mailFolders/x",
        "https://graph.microsoft.com/v1.0/me/messages/x",
        "https://graph.microsoft.com/v1.0/me/mailFolders/x y",
        "https://graph.microsoft.com/v1.0/me/mailFolders/" + "x" * 2048,
        None,
        42,
    ):
        assert not valid_link(bad), bad
