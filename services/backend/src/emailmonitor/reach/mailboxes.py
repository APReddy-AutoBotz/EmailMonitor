"""Journals and their mailboxes (WP-4.1 part 1, NR-R01-R04; migration 0041).

A tenant has journals and each journal one or more mailboxes. Owner and admin add
them, store a mailbox secret and run the setup check; every member can list them.
A secret goes in once through its own route and never comes back: responses say
only whether one is stored. The request body of that route is read by hand, so a
validation error can never echo the secret. SQL repeats the role, tenant and
immutability rules (``guard_mailbox`` trigger, row-level security).

Only IMAP/SMTP mailboxes take a password here. Microsoft Graph mailboxes connect
with OAuth sign-in (``reach/oauth.py``, WP-4.1 part 2); their setup check refreshes
the stored token and confirms the signed-in account is the mailbox's own address.
Gmail mailboxes can be added but wait for owner decision D5. Nothing here sends.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import Connection, text

from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.checks import (
    LoginProbe,
    LoginTarget,
    TxtLookup,
    domain_warnings,
    is_ip_literal,
)
from emailmonitor.reach.oauth import OAuthHTTP, load_client, refresh_token_of, store_rotation
from emailmonitor.reach.oauth import check_rotating as oauth_check
from emailmonitor.reach.secrets import Sealed, SecretBox, SecretUnavailable

Connector = Literal["imap_smtp", "microsoft_graph", "gmail"]
HOST = r"^[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$"
ADDRESS = (
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
JOURNAL_COLUMNS = "id,organization_id,name,state,created_at,row_version"
MAILBOX_COLUMNS = (
    "m.id,m.organization_id,m.journal_id,m.address,m.display_name,m.connector,m.imap_host,"
    "m.imap_port,m.smtp_host,m.smtp_port,m.username,m.state,m.last_check_at,m.last_check,"
    "m.created_at,m.row_version"
)


class JournalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def trimmed(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A name is required")
        return value


class Journal(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    state: Literal["active", "archived"]
    created_at: datetime
    row_version: int


class MailboxInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    journal_id: UUID
    # The mailbox's own address, typed by the owner; never generated or guessed.
    address: str = Field(min_length=3, max_length=320, pattern=ADDRESS)
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    connector: Connector
    imap_host: str | None = Field(default=None, max_length=253, pattern=HOST)
    imap_port: Literal[993] | None = None
    smtp_host: str | None = Field(default=None, max_length=253, pattern=HOST)
    smtp_port: Literal[465, 587] | None = None
    username: str | None = Field(default=None, min_length=1, max_length=320)

    @field_validator("address", "imap_host", "smtp_host", mode="before")
    @classmethod
    def lower(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("imap_host", "smtp_host")
    @classmethod
    def named_host(cls, value: str | None) -> str | None:
        # A mail server is named, never an IP literal; the setup check also refuses
        # names that resolve to private, loopback or link-local addresses.
        if value is not None and (is_ip_literal(value) or value.rsplit(".", 1)[-1].isdigit()):
            raise ValueError("A mail server host name is required, not an IP address")
        return value

    @field_validator("display_name", "username")
    @classmethod
    def printable(cls, value: str | None) -> str | None:
        if value is not None and any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("Control characters are not allowed")
        if value is not None and any(ch in value for ch in '"<>'):
            raise ValueError("Quotes and angle brackets are not allowed")
        return value

    def servers(self) -> tuple[object, ...]:
        return (self.imap_host, self.imap_port, self.smtp_host, self.smtp_port, self.username)


class SecretInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    secret: str = Field(min_length=1, max_length=1000, repr=False)
    expected_revision: int = Field(ge=1, strict=True)


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, strict=True)


class CheckInput(Revision):
    # The DKIM selector is published by the mail provider, e.g. "selector1".
    dkim_selector: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,63}$")


class Mailbox(BaseModel):
    id: UUID
    organization_id: UUID
    journal_id: UUID
    address: str
    display_name: str | None
    connector: Connector
    imap_host: str | None
    imap_port: int | None
    smtp_host: str | None
    smtp_port: int | None
    username: str | None
    state: Literal["needs_secret", "needs_check", "ready", "disabled"]
    last_check_at: datetime | None
    last_check: dict[str, object] | None
    created_at: datetime
    row_version: int
    secret_stored: bool


def _journal(c: Connection, org: UUID, journal_id: UUID, lock: bool) -> Journal:
    row = (
        c.execute(
            text(
                f"SELECT {JOURNAL_COLUMNS} FROM emailmonitor.journals "
                "WHERE organization_id=:org AND id=:id" + (" FOR UPDATE" if lock else "")
            ),
            {"org": org, "id": journal_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Journal not found")
    return Journal.model_validate(dict(row))


def _mailboxes(c: Connection, org: UUID, mailbox_id: UUID | None, lock: bool) -> list[Mailbox]:
    # Row-level security shows secret rows to owner and admin sessions only, so for
    # other members secret_stored reads false; nobody ever gets the ciphertext.
    rows = c.execute(
        text(
            f"SELECT {MAILBOX_COLUMNS}, EXISTS(SELECT 1 FROM emailmonitor.mailbox_secrets s "
            "WHERE s.organization_id=m.organization_id AND s.mailbox_id=m.id) AS secret_stored "
            "FROM emailmonitor.mailboxes m WHERE m.organization_id=:org"
            + (" AND m.id=:id" if mailbox_id is not None else " AND m.state<>'disabled'")
            + " ORDER BY m.address LIMIT 200"
            + (" FOR UPDATE OF m" if lock else "")
        ),
        {"org": org, "id": mailbox_id},
    ).mappings()
    return [Mailbox.model_validate(dict(row)) for row in rows]


def _mailbox(c: Connection, org: UUID, mailbox_id: UUID, lock: bool) -> Mailbox:
    found = _mailboxes(c, org, mailbox_id, lock)
    if not found:
        raise HTTPException(404, "Mailbox not found")
    return found[0]


def _current(mailbox: Mailbox, expected: int) -> None:
    if mailbox.row_version != expected:
        raise HTTPException(409, "Mailbox revision conflict")
    if mailbox.state == "disabled":
        raise HTTPException(409, "Mailbox disabled")


def mailbox_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    secrets: SecretBox | None = None,
    login: LoginProbe | None = None,
    dns: TxtLookup | None = None,
    oauth_http: OAuthHTTP | None = None,
) -> APIRouter:
    router = APIRouter()
    journals = "/organizations/{organization_id}/journals"
    mailboxes = "/organizations/{organization_id}/mailboxes"

    @router.get(journals)
    def journal_list(request: Request, organization_id: UUID) -> list[Journal]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return [
                Journal.model_validate(dict(row))
                for row in c.execute(
                    text(
                        f"SELECT {JOURNAL_COLUMNS} FROM emailmonitor.journals WHERE "
                        "organization_id=:org AND state='active' ORDER BY lower(name) LIMIT 200"
                    ),
                    {"org": organization_id},
                ).mappings()
            ]

    @router.post(journals, status_code=201)
    def journal_create(request: Request, organization_id: UUID, body: JournalInput) -> Journal:
        journal_id = uuid4()
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            if c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.journals WHERE
organization_id=:org AND state='active' AND lower(name)=lower(:name))"""),
                {"org": organization_id, "name": body.name},
            ).scalar_one():
                raise HTTPException(409, "A journal with this name already exists")
            c.execute(
                text("""INSERT INTO emailmonitor.journals(id,organization_id,name,state,created_by)
VALUES(:id,:org,:name,'active',:actor)"""),
                {
                    "id": journal_id,
                    "org": organization_id,
                    "name": body.name,
                    "actor": ctx.identity_id,
                },
            )
            audit(c, ctx, "journal.created", journal_id)
            return _journal(c, organization_id, journal_id, False)

    @router.post(journals + "/{journal_id}/archive")
    def journal_archive(
        request: Request, organization_id: UUID, journal_id: UUID, body: Revision
    ) -> Journal:
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            journal = _journal(c, organization_id, journal_id, True)
            if journal.row_version != body.expected_revision:
                raise HTTPException(409, "Journal revision conflict")
            if journal.state != "active":
                raise HTTPException(409, "Journal archived")
            if c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.mailboxes WHERE
organization_id=:org AND journal_id=:id AND state<>'disabled')"""),
                {"org": organization_id, "id": journal_id},
            ).scalar_one():
                raise HTTPException(409, "Disable the journal's mailboxes first")
            c.execute(
                text("""UPDATE emailmonitor.journals SET state='archived'
WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": journal_id},
            )
            audit(c, ctx, "journal.archived", journal_id)
            return _journal(c, organization_id, journal_id, False)

    @router.get(mailboxes)
    def mailbox_list(request: Request, organization_id: UUID) -> list[Mailbox]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return _mailboxes(c, organization_id, None, False)

    @router.post(mailboxes, status_code=201)
    def mailbox_create(request: Request, organization_id: UUID, body: MailboxInput) -> Mailbox:
        servers = body.servers()
        if body.connector == "imap_smtp" and any(value is None for value in servers):
            raise HTTPException(422, "IMAP and SMTP servers, ports and user name are required")
        if body.connector != "imap_smtp" and any(value is not None for value in servers):
            raise HTTPException(422, "OAuth mailboxes take no server settings")
        mailbox_id = uuid4()
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            if _journal(c, organization_id, body.journal_id, False).state != "active":
                raise HTTPException(409, "Journal archived")
            if c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.mailboxes WHERE
organization_id=:org AND address=:address AND state<>'disabled')"""),
                {"org": organization_id, "address": body.address},
            ).scalar_one():
                raise HTTPException(409, "This mailbox is already connected")
            c.execute(
                text("""
INSERT INTO emailmonitor.mailboxes(id,organization_id,journal_id,address,display_name,connector,
imap_host,imap_port,smtp_host,smtp_port,username,state,created_by)
VALUES(:id,:org,:journal,:address,:display,:connector,:imap_host,:imap_port,:smtp_host,:smtp_port,
:username,'needs_secret',:actor)
"""),
                {
                    "id": mailbox_id,
                    "org": organization_id,
                    "journal": body.journal_id,
                    "address": body.address,
                    "display": body.display_name,
                    "connector": body.connector,
                    "imap_host": body.imap_host,
                    "imap_port": body.imap_port,
                    "smtp_host": body.smtp_host,
                    "smtp_port": body.smtp_port,
                    "username": body.username,
                    "actor": ctx.identity_id,
                },
            )
            audit(c, ctx, "mailbox.created", mailbox_id)
            return _mailbox(c, organization_id, mailbox_id, False)

    @router.post(mailboxes + "/{mailbox_id}/secret")
    async def mailbox_secret(request: Request, organization_id: UUID, mailbox_id: UUID) -> Mailbox:
        # Parsed by hand: a FastAPI validation error would echo the submitted value.
        try:
            body = SecretInput.model_validate(json.loads(await request.body()))
        except (ValueError, ValidationError):
            raise HTTPException(
                422, "Send a secret of 1 to 1000 characters and the mailbox revision"
            ) from None
        if secrets is None:
            raise HTTPException(503, "Mailbox secret storage is not configured")
        sealed = secrets.seal(organization_id, mailbox_id, body.secret)
        revision = body.expected_revision
        del body
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            mailbox = _mailbox(c, organization_id, mailbox_id, True)
            _current(mailbox, revision)
            if mailbox.connector != "imap_smtp":
                raise HTTPException(409, "This mailbox connects with OAuth sign-in")
            c.execute(
                text("""
INSERT INTO emailmonitor.mailbox_secrets
(organization_id,mailbox_id,key_version,nonce,ciphertext,created_by)
VALUES(:org,:id,:version,:nonce,:ciphertext,:actor)
ON CONFLICT(organization_id,mailbox_id) DO UPDATE
SET key_version=EXCLUDED.key_version,nonce=EXCLUDED.nonce,ciphertext=EXCLUDED.ciphertext
"""),
                {
                    "org": organization_id,
                    "id": mailbox_id,
                    "version": sealed.key_version,
                    "nonce": sealed.nonce,
                    "ciphertext": sealed.ciphertext,
                    "actor": ctx.identity_id,
                },
            )
            c.execute(
                text("""UPDATE emailmonitor.mailboxes SET state='needs_check',last_check=NULL,
last_check_at=NULL WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": mailbox_id},
            )
            audit(c, ctx, "mailbox.secret_stored", mailbox_id)
            return _mailbox(c, organization_id, mailbox_id, False)

    @router.post(mailboxes + "/{mailbox_id}/check")
    def mailbox_check(
        request: Request, organization_id: UUID, mailbox_id: UUID, body: CheckInput
    ) -> Mailbox:
        session = csrf(request)
        with database.tenant(session, organization_id, Capability.MANAGE_MAILBOXES) as (c, _):
            mailbox = _mailbox(c, organization_id, mailbox_id, False)
            _current(mailbox, body.expected_revision)
            # An OAuth mailbox's newest token may be a rotation stored after a send
            # (migration 0062); the function returns it, still sealed.
            stored = (
                c.execute(
                    text(
                        """SELECT key_version,nonce,ciphertext FROM emailmonitor.mailbox_secrets
WHERE organization_id=:org AND mailbox_id=:id"""
                        if mailbox.connector == "imap_smtp"
                        else """SELECT key_version,nonce,ciphertext,secret_row_version
FROM emailmonitor.mailbox_oauth_secret(:org,:id)"""
                    ),
                    {"org": organization_id, "id": mailbox_id},
                )
                .mappings()
                .first()
            )
            client = None
            if mailbox.connector != "imap_smtp" and secrets is not None:
                try:
                    client = load_client(c, secrets, organization_id, mailbox.connector)
                except SecretUnavailable:
                    client = None
        result: dict[str, object] = {}
        rotation: tuple[int, str, str] | None = None
        if mailbox.connector != "imap_smtp" and stored is None:
            result["login"] = "oauth_sign_in_required"
        elif mailbox.connector != "imap_smtp" and stored is not None:
            if secrets is None:
                result["login"] = "secret_storage_not_configured"
            elif oauth_http is None or client is None:
                result["login"] = "oauth_not_configured"
            else:
                try:
                    refresh_token = refresh_token_of(
                        secrets.open(
                            organization_id,
                            mailbox_id,
                            Sealed(
                                int(stored["key_version"]),
                                bytes(stored["nonce"]),
                                bytes(stored["ciphertext"]),
                            ),
                        )
                    )
                except SecretUnavailable as error:
                    result["login"] = str(error)
                else:
                    if refresh_token is None:
                        result["login"] = "oauth_sign_in_required"
                    else:
                        result["login"], rotated = oauth_check(
                            oauth_http, client, refresh_token, mailbox.address
                        )
                        if rotated is not None and rotated != refresh_token:
                            rotation = (
                                int(stored["secret_row_version"]),
                                refresh_token,
                                rotated,
                            )
                        del rotated
                    del refresh_token
        elif stored is None:
            result["login"] = "secret_missing"
        elif secrets is None:
            result["login"] = "secret_storage_not_configured"
        elif login is None:
            result["login"] = "login_check_not_configured"
        else:
            try:
                secret = secrets.open(
                    organization_id,
                    mailbox_id,
                    Sealed(
                        int(stored["key_version"]),
                        bytes(stored["nonce"]),
                        bytes(stored["ciphertext"]),
                    ),
                )
            except SecretUnavailable as error:
                result["login"] = str(error)
            else:
                target = LoginTarget(
                    str(mailbox.imap_host),
                    int(mailbox.imap_port or 0),
                    str(mailbox.smtp_host),
                    int(mailbox.smtp_port or 0),
                    str(mailbox.username),
                )
                result["login"] = login(target, secret)
                del secret
        result["domain"] = mailbox.address.rpartition("@")[2]
        result["warnings"] = domain_warnings(str(result["domain"]), dns, body.dkim_selector)
        ready = result["login"] == "ok"
        with database.tenant(session, organization_id, Capability.MANAGE_MAILBOXES) as (c, ctx):
            current = _mailbox(c, organization_id, mailbox_id, True)
            _current(current, body.expected_revision)
            c.execute(
                text("""UPDATE emailmonitor.mailboxes SET state=:state,last_check_at=now(),
last_check=CAST(:check AS jsonb) WHERE organization_id=:org AND id=:id"""),
                {
                    "org": organization_id,
                    "id": mailbox_id,
                    "state": "ready" if ready else "needs_check",
                    "check": json.dumps(result),
                },
            )
            if rotation is not None and secrets is not None:
                store_rotation(c, secrets, organization_id, mailbox_id, *rotation)
            audit(c, ctx, "mailbox.checked", mailbox_id)
            return _mailbox(c, organization_id, mailbox_id, False)

    @router.post(mailboxes + "/{mailbox_id}/disable")
    def mailbox_disable(
        request: Request, organization_id: UUID, mailbox_id: UUID, body: Revision
    ) -> Mailbox:
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            mailbox = _mailbox(c, organization_id, mailbox_id, True)
            _current(mailbox, body.expected_revision)
            c.execute(
                text("""UPDATE emailmonitor.mailboxes SET state='disabled'
WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": mailbox_id},
            )
            audit(c, ctx, "mailbox.disabled", mailbox_id)
            return _mailbox(c, organization_id, mailbox_id, False)

    return router
