"""Microsoft 365 reader for "check now" and the 10-minute schedule (WP-5.1, NR-M01).

The Graph counterpart of ``imap_reader`` for mailboxes signed in with Microsoft
(document 106), off unless the deployment has both Microsoft mail and mail reading
switched on (document 108). A check:

1. loads, in the tenant's session, the mailbox's sealed refresh token and the
   tenant's sealed app secret (``mailbox_sender_secret``) and the delta cursor;
2. outside any database transaction, refreshes the access token and walks the
   Inbox's message delta through the egress proxy (only ``graph.microsoft.com``),
   asking for ids and received times only, then downloads each new message's MIME
   with ``GET /me/messages/{id}/$value``. Nothing is marked as read, moved or deleted:
   only ``Mail.Read`` calls are made;
3. hands at most ``MAX_BATCH`` messages to the message store, and the store saves the
   next delta or page link in the same transaction as the messages, with any refresh
   token Microsoft rotated (migration 0062).

The first read, or one after Microsoft expired the delta state (410), takes only
messages received in the last ``FIRST_READ_DAYS`` days. A message over
``MAX_MESSAGE_BYTES`` (the proxy transport's ceiling) is counted as unreadable.
Gmail is never read: its app asks for ``gmail.send`` only (decision D5). Failures are
short codes, never account details, provider text or message text.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import quote, urlsplit
from uuid import UUID

from sqlalchemy import Connection, text

from emailmonitor.monitor.imap_reader import FIRST_READ_DAYS, MAX_BATCH, ReadFailed
from emailmonitor.organizations.database import TenantContext
from emailmonitor.reach.oauth import (
    Client,
    OAuthRefused,
    client_slot,
    refresh,
    refresh_token_of,
    store_rotation,
)
from emailmonitor.reach.secrets import Sealed, SecretBox, SecretUnavailable

GRAPH = "https://graph.microsoft.com"
LINK_PREFIX = GRAPH + "/v1.0/me/mailFolders"
MAX_LINK = 2048
MAX_PAGE_BYTES = 1024 * 1024
MAX_MESSAGE_BYTES = 1024 * 1024
MAX_PAGES = 100


class GraphHTTP(Protocol):
    """``OAuthHTTP`` plus a bounded GET for delta pages and message bodies."""

    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]: ...

    def download(self, url: str, authorization: str, max_bytes: int) -> tuple[int, bytes]:
        """GET ``url`` on a Microsoft host; ``OAuthRefused('reply_too_large')`` past
        ``max_bytes``."""
        ...


def first_link(now: datetime) -> str:
    since = (now - timedelta(days=FIRST_READ_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        LINK_PREFIX
        + "/inbox/messages/delta?$select=receivedDateTime&$filter=receivedDateTime+ge+"
        + since
    )


def valid_link(link: object) -> bool:
    """A delta or next-page link from Microsoft, before it is followed or stored."""
    if not isinstance(link, str) or not link.startswith(LINK_PREFIX) or len(link) > MAX_LINK:
        return False
    parts = urlsplit(link)
    return (
        parts.scheme == "https"
        and parts.hostname == "graph.microsoft.com"
        and parts.port is None
        and not parts.username
        and not parts.fragment
        and all(0x21 <= ord(ch) <= 0x7E for ch in link)
    )


@dataclass(frozen=True)
class GraphPlan:
    client: Client = field(repr=False)
    sealed: Sealed = field(repr=False)
    secret_row_version: int
    link: str | None


@dataclass
class GraphBatch:
    # None stands for a message that was too large or could not be fetched.
    messages: list[bytes | None]
    link: str
    rotation: tuple[int, str, str] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class GraphReader:
    secrets: SecretBox
    http: GraphHTTP
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def plan(self, c: Connection, organization_id: UUID, mailbox_id: UUID) -> GraphPlan:
        row = (
            c.execute(
                text("SELECT * FROM emailmonitor.mailbox_sender_secret(:org,:id)"),
                {"org": organization_id, "id": mailbox_id},
            )
            .mappings()
            .first()
        )
        if row is None or row["connector"] != "microsoft_graph":
            raise ReadFailed("connector_not_readable")
        try:
            app_secret = self.secrets.open(
                organization_id,
                client_slot("microsoft_graph"),
                Sealed(
                    int(row["client_key_version"]),
                    bytes(row["client_nonce"]),
                    bytes(row["client_ciphertext"]),
                ),
            )
        except SecretUnavailable as error:
            raise ReadFailed(str(error)) from None
        link = c.execute(
            text(
                "SELECT link FROM emailmonitor.mailbox_delta_cursors "
                "WHERE organization_id=:org AND mailbox_id=:id"
            ),
            {"org": organization_id, "id": mailbox_id},
        ).scalar()
        return GraphPlan(
            Client("microsoft_graph", str(row["client_id"]), str(row["directory"]), app_secret),
            Sealed(int(row["key_version"]), bytes(row["nonce"]), bytes(row["ciphertext"])),
            int(row["secret_row_version"]),
            link if valid_link(link) else None,
        )

    def fetch(self, organization_id: UUID, mailbox_id: UUID, plan: GraphPlan) -> GraphBatch:
        try:
            token = refresh_token_of(self.secrets.open(organization_id, mailbox_id, plan.sealed))
        except SecretUnavailable as error:
            raise ReadFailed(str(error)) from None
        if token is None:
            raise ReadFailed("secret_unavailable")
        try:
            tokens = refresh(self.http, plan.client, token)
        except OAuthRefused as refused:
            raise ReadFailed(refused.code) from None
        rotation = (
            (plan.secret_row_version, token, tokens.refresh_token)
            if tokens.refresh_token is not None and tokens.refresh_token != token
            else None
        )
        del token
        bearer = "Bearer " + tokens.access_token
        try:
            ids, link = self._delta(bearer, plan.link)
            messages = [self._message(bearer, message_id) for message_id in ids]
        except OAuthRefused as refused:
            raise ReadFailed(refused.code) from None
        return GraphBatch(messages, link, rotation)

    def _page(self, bearer: str, link: str) -> tuple[int, dict[str, object]]:
        status, body = self.http.download(link, bearer, MAX_PAGE_BYTES)
        if status != 200:
            return status, {}
        try:
            parsed = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise OAuthRefused("invalid_reply") from None
        if not isinstance(parsed, dict):
            raise OAuthRefused("invalid_reply")
        return status, parsed

    def _delta(self, bearer: str, start: str | None) -> tuple[list[str], str]:
        link = start or first_link(self.clock())
        restarted = start is None
        ids: list[str] = []
        for _ in range(MAX_PAGES):
            status, page = self._page(bearer, link)
            if status == 410 and not restarted and not ids:
                # Microsoft expired the delta state: start again from the last 7 days.
                link, restarted = first_link(self.clock()), True
                continue
            if status != 200:
                raise OAuthRefused(_status_code(status))
            values = page.get("value")
            if not isinstance(values, list):
                raise OAuthRefused("invalid_reply")
            for item in values:
                if not isinstance(item, dict) or "@removed" in item:
                    continue
                message_id = item.get("id")
                if isinstance(message_id, str) and 1 <= len(message_id) <= 512:
                    ids.append(message_id)
            following = page.get("@odata.nextLink")
            final = page.get("@odata.deltaLink")
            if valid_link(final):
                assert isinstance(final, str)
                return ids[:MAX_BATCH], final
            if not valid_link(following):
                raise OAuthRefused("invalid_reply")
            assert isinstance(following, str)
            link = following
            if len(ids) >= MAX_BATCH:
                # Resume from this page next time; the store keeps each Message-ID once.
                return ids[:MAX_BATCH], link
        return ids[:MAX_BATCH], link

    def _message(self, bearer: str, message_id: str) -> bytes | None:
        url = GRAPH + "/v1.0/me/messages/" + quote(message_id, safe="") + "/$value"
        try:
            status, body = self.http.download(url, bearer, MAX_MESSAGE_BYTES)
        except OAuthRefused as refused:
            if refused.code == "reply_too_large":
                return None
            raise
        if status == 404:  # deleted between the delta and the download
            return None
        if status != 200:
            raise OAuthRefused(_status_code(status))
        return body

    def save(self, c: Connection, ctx: TenantContext, mailbox_id: UUID, batch: GraphBatch) -> None:
        c.execute(
            text("""INSERT INTO emailmonitor.mailbox_delta_cursors
(organization_id,mailbox_id,link,updated_by) VALUES(:org,:id,:link,:actor)
ON CONFLICT(organization_id,mailbox_id) DO UPDATE SET
 link=EXCLUDED.link,updated_at=now(),updated_by=EXCLUDED.updated_by"""),
            {
                "org": ctx.organization_id,
                "id": mailbox_id,
                "link": batch.link,
                "actor": ctx.identity_id,
            },
        )
        if batch.rotation is not None:
            store_rotation(c, self.secrets, ctx.organization_id, mailbox_id, *batch.rotation)


def _status_code(status: int) -> str:
    codes = {401: "auth_failed", 403: "read_forbidden", 404: "folder_unavailable"}
    if status == 429:
        return "rate_limited"
    return codes.get(status, "provider_unavailable" if status >= 500 else "read_refused")
