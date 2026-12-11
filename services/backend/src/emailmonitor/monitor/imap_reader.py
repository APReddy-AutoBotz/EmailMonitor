"""IMAP reader for "check now" and the 10-minute schedule (WP-5.1, NR-M01).

A deployment has no reader until the owner approves outbound connections to mail
servers (document 108). When it has one, a check:

1. loads, in the tenant's session, the mailbox's IMAP host, port and user name, the
   sealed login (through ``mailbox_reader_secret``) and the read cursor;
2. outside any database transaction, connects through the deployment's egress proxy
   (``proxied_imap``: one ``CONNECT host:993`` tunnel; the proxy's allowlist and its
   refusal of private addresses apply) or, where there is no proxy, refuses a host
   that resolves to anything but public addresses; logs in over TLS (certificate
   checks apply), opens INBOX
   **read-only**, and fetches with ``BODY.PEEK[]`` so no message is marked as read,
   moved or deleted;
3. hands at most ``MAX_BATCH`` messages to the message store, oldest first, and the
   store saves the new cursor in the same transaction as the messages.

The first read of a mailbox, or one after the server changed its UIDVALIDITY, takes
only messages from the last ``FIRST_READ_DAYS`` days. Messages over
``MAX_RAW_BYTES`` are counted as unreadable and never downloaded. Only IMAP with a
stored password or app password is read here; Microsoft Graph and Gmail use OAuth
and are not read yet. Failures are short codes, never account details or text.
"""

from __future__ import annotations

import imaplib
import re
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import Connection, text

from emailmonitor.fetching.egress import EgressProxy
from emailmonitor.organizations.database import TenantContext
from emailmonitor.reach.checks import (
    LoginProbe,
    LoginTarget,
    Resolver,
    public_mail_host,
    system_resolver,
)
from emailmonitor.reach.secrets import Sealed, SecretBox, SecretUnavailable

FOLDER = "INBOX"
FIRST_READ_DAYS = 7
MAX_BATCH = 500
MAX_RAW_BYTES = 10 * 1024 * 1024
TIMEOUT_SECONDS = 30.0
_SIZE = re.compile(rb"RFC822\.SIZE (\d+)")


class ReadFailed(Exception):
    """A short code such as ``imap_login_refused``; never account details."""


class IMAPClient(Protocol):
    def login(self, user: str, password: str) -> Any: ...
    def select(self, mailbox: str = ..., readonly: bool = ...) -> Any: ...
    def response(self, code: str) -> Any: ...
    def uid(self, command: str, *args: str) -> Any: ...
    def logout(self) -> Any: ...


IMAPFactory = Callable[[str, int, ssl.SSLContext, float], IMAPClient]


def imap_ssl(host: str, port: int, context: ssl.SSLContext, timeout: float) -> IMAPClient:
    return imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=timeout)


MAX_PROXY_REPLY_BYTES = 8192


def tunnel(raw: socket.socket, host: str, port: int) -> None:
    """Ask the egress proxy for one tunnel to ``host:port``; read only its reply."""
    authority = f"{host}:{port}"
    raw.sendall(f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode("ascii"))
    reply = bytearray()
    # Byte by byte up to the blank line, so no TLS bytes are consumed here.
    while not reply.endswith(b"\r\n\r\n"):
        if len(reply) >= MAX_PROXY_REPLY_BYTES:
            raise ReadFailed("egress_proxy_reply_denied")
        chunk = raw.recv(1)
        if not chunk:
            raise ReadFailed("egress_proxy_reply_denied")
        reply.extend(chunk)
    parts = bytes(reply).split(b"\r\n", 1)[0].split(b" ", 2)
    if len(parts) < 2 or not parts[0].startswith(b"HTTP/1."):
        raise ReadFailed("egress_proxy_reply_denied")
    if parts[1] != b"200":
        raise ReadFailed("egress_proxy_refused")


class _ProxiedIMAP(imaplib.IMAP4_SSL):
    def __init__(
        self, proxy: EgressProxy, host: str, port: int, context: ssl.SSLContext, timeout: float
    ) -> None:
        self._egress = proxy  # set before the base class connects
        super().__init__(host, port, ssl_context=context, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        raw = socket.create_connection((self._egress.host, self._egress.port), timeout)
        try:
            tunnel(raw, self.host, self.port)
            wrapped: socket.socket = self.ssl_context.wrap_socket(raw, server_hostname=self.host)
            return wrapped
        except BaseException:
            raw.close()
            raise


def proxied_imap(proxy: EgressProxy) -> IMAPFactory:
    """IMAP over TLS inside a tunnel through the deployment's egress proxy."""

    def connect(host: str, port: int, context: ssl.SSLContext, timeout: float) -> IMAPClient:
        return _ProxiedIMAP(proxy, host, port, context, timeout)

    return connect


@dataclass(frozen=True)
class ReadPlan:
    host: str
    port: int
    username: str
    sealed: Sealed = field(repr=False)
    uid_validity: int | None
    last_uid: int


@dataclass
class ReadBatch:
    # None stands for a message that was too large or could not be fetched.
    messages: list[bytes | None]
    uid_validity: int
    last_uid: int


def _ok(reply: Any, code: str) -> list[Any]:
    status, data = reply
    if status != "OK":
        raise ReadFailed(code)
    return list(data or [])


@dataclass(frozen=True)
class IMAPReader:
    secrets: SecretBox
    connect: IMAPFactory = imap_ssl
    # None only with ``proxied_imap``: the proxy resolves and refuses private addresses.
    resolve: Resolver | None = system_resolver
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def plan(self, c: Connection, organization_id: UUID, mailbox_id: UUID) -> ReadPlan:
        mailbox = (
            c.execute(
                text(
                    "SELECT connector,imap_host,imap_port,username FROM emailmonitor.mailboxes "
                    "WHERE organization_id=:org AND id=:id"
                ),
                {"org": organization_id, "id": mailbox_id},
            )
            .mappings()
            .first()
        )
        if mailbox is None or mailbox["connector"] != "imap_smtp":
            raise ReadFailed("connector_not_readable")
        sealed = (
            c.execute(
                text("SELECT * FROM emailmonitor.mailbox_reader_secret(:org,:id)"),
                {"org": organization_id, "id": mailbox_id},
            )
            .mappings()
            .first()
        )
        if sealed is None:
            raise ReadFailed("secret_missing")
        cursor = (
            c.execute(
                text(
                    "SELECT uid_validity,last_uid FROM emailmonitor.mailbox_read_cursors "
                    "WHERE organization_id=:org AND mailbox_id=:id AND folder=:folder"
                ),
                {"org": organization_id, "id": mailbox_id, "folder": FOLDER},
            )
            .mappings()
            .first()
        )
        return ReadPlan(
            str(mailbox["imap_host"]),
            int(mailbox["imap_port"] or 993),
            str(mailbox["username"]),
            Sealed(int(sealed["key_version"]), bytes(sealed["nonce"]), bytes(sealed["ciphertext"])),
            None if cursor is None else int(cursor["uid_validity"]),
            0 if cursor is None else int(cursor["last_uid"]),
        )

    def fetch(self, organization_id: UUID, mailbox_id: UUID, plan: ReadPlan) -> ReadBatch:
        if self.resolve is not None:
            refused = public_mail_host(plan.host, plan.port, self.resolve)
            if refused is not None:
                raise ReadFailed(refused)
        try:
            secret = self.secrets.open(organization_id, mailbox_id, plan.sealed)
        except SecretUnavailable as error:
            raise ReadFailed(str(error)) from None
        try:
            client = self.connect(
                plan.host, plan.port, ssl.create_default_context(), TIMEOUT_SECONDS
            )
        except (TimeoutError, OSError, ssl.SSLError):
            raise ReadFailed("imap_unreachable") from None
        try:
            try:
                client.login(plan.username, secret)
            except imaplib.IMAP4.error:
                raise ReadFailed("imap_login_refused") from None
            finally:
                del secret
            return self._read(client, plan)
        except (TimeoutError, OSError, ssl.SSLError, imaplib.IMAP4.abort):
            raise ReadFailed("imap_unreachable") from None
        except imaplib.IMAP4.error:
            raise ReadFailed("imap_protocol_error") from None
        finally:
            try:
                client.logout()
            except Exception:  # the connection may already be gone
                pass

    def _read(self, client: IMAPClient, plan: ReadPlan) -> ReadBatch:
        _ok(client.select(FOLDER, readonly=True), "imap_folder_unavailable")
        _, values = client.response("UIDVALIDITY")
        try:
            validity = int(values[0])
        except (TypeError, ValueError, IndexError):
            raise ReadFailed("imap_uidvalidity_missing") from None
        if plan.uid_validity == validity and plan.last_uid > 0:
            found = _ok(client.uid("SEARCH", "UID", f"{plan.last_uid + 1}:*"), "imap_search_failed")
            after = plan.last_uid
        else:
            since = (self.clock() - timedelta(days=FIRST_READ_DAYS)).strftime("%d-%b-%Y")
            found = _ok(client.uid("SEARCH", "SINCE", since), "imap_search_failed")
            after = 0
        # "n:*" always matches the newest message, even one already read.
        uids = sorted(
            {int(u) for part in found if part for u in bytes(part).split() if int(u) > after}
        )[:MAX_BATCH]
        messages: list[bytes | None] = []
        for uid in uids:
            messages.append(self._message(client, uid))
        return ReadBatch(messages, validity, uids[-1] if uids else max(after, plan.last_uid))

    def _message(self, client: IMAPClient, uid: int) -> bytes | None:
        sized = _ok(client.uid("FETCH", str(uid), "(RFC822.SIZE)"), "imap_fetch_failed")
        size = next((int(m.group(1)) for part in sized if (m := _SIZE.search(_bytes(part)))), None)
        if size is None or size > MAX_RAW_BYTES:
            return None
        data = _ok(client.uid("FETCH", str(uid), "(BODY.PEEK[])"), "imap_fetch_failed")
        for part in data:
            if isinstance(part, tuple) and len(part) == 2 and isinstance(part[1], bytes):
                return part[1] if len(part[1]) <= MAX_RAW_BYTES else None
        return None

    def save(self, c: Connection, ctx: TenantContext, mailbox_id: UUID, batch: ReadBatch) -> None:
        c.execute(
            text("""INSERT INTO emailmonitor.mailbox_read_cursors
(organization_id,mailbox_id,folder,uid_validity,last_uid,updated_by)
VALUES(:org,:id,:folder,:validity,:last,:actor)
ON CONFLICT(organization_id,mailbox_id,folder) DO UPDATE SET
 uid_validity=EXCLUDED.uid_validity,last_uid=EXCLUDED.last_uid,
 updated_at=now(),updated_by=EXCLUDED.updated_by"""),
            {
                "org": ctx.organization_id,
                "id": mailbox_id,
                "folder": FOLDER,
                "validity": batch.uid_validity,
                "last": batch.last_uid,
                "actor": ctx.identity_id,
            },
        )


def _bytes(part: Any) -> bytes:
    if isinstance(part, tuple):
        return b" ".join(p for p in part if isinstance(p, bytes))
    return part if isinstance(part, bytes) else b""


def imap_login(connect: IMAPFactory, resolve: Resolver | None = system_resolver) -> LoginProbe:
    """The setup check with IMAP only (decision M3): no SMTP connection until sending
    goes live. Logs in and out; selects nothing and reads nothing."""

    def probe(target: LoginTarget, secret: str) -> str:
        if resolve is not None:
            refused = public_mail_host(target.imap_host, target.imap_port, resolve)
            if refused is not None:
                return refused
        try:
            client = connect(
                target.imap_host, target.imap_port, ssl.create_default_context(), TIMEOUT_SECONDS
            )
        except ReadFailed as error:
            return str(error)
        except (TimeoutError, OSError, ssl.SSLError):
            return "imap_unreachable"
        try:
            client.login(target.username, secret)
        except imaplib.IMAP4.error:
            return "imap_login_refused"
        except (TimeoutError, OSError, ssl.SSLError):
            return "imap_unreachable"
        finally:
            try:
                client.logout()
            except Exception:  # the connection may already be gone
                pass
        return "ok"

    return probe
