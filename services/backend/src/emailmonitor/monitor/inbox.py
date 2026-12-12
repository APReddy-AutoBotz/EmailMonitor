"""Inbox ingestion and the message store (WP-5.1, NR-M01-M03; migration 0043).

"Check now" reads new messages for one mailbox from the mail source passed in and
stores each once per Message-ID. Rules mark bounces, automatic replies and real
attachments; a reply or bounce is linked to the campaign message it answers. A
failed delivery suppresses the bounced address, but only an address this tenant
actually sent to, so a forged report cannot reach anything else. A message whose
subject is only "unsubscribe" (what the ``List-Unsubscribe`` mailto asks for) from an
address this mailbox sent to suppresses that address as an opt-out at once (NR-R08,
WP-5.4). The source is
passed in: tests replay synthetic mailboxes. A deployment reads real mail only
through ``IMAPReader`` (``imap_reader.py``), which it gets only once the owner
approves outbound connections to mail servers; until then "check now" is refused.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import Connection, text

from emailmonitor.monitor.graph_reader import GraphBatch, GraphReader
from emailmonitor.monitor.imap_reader import IMAPReader, ReadBatch, ReadFailed
from emailmonitor.monitor.rules import Checked, check
from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability

# Raw RFC 5322 messages newer than the source's own cursor for this mailbox.
MailSource = Callable[[UUID], Iterable[bytes]]
MAX_BATCH = 500
# Larger messages are counted as unreadable instead of being parsed in memory.
MAX_RAW_BYTES = 10 * 1024 * 1024
Kind = Literal["reply", "bounce", "auto_reply", "other"]
LIST_COLUMNS = (
    "id,mailbox_id,message_id,received_at,from_address,subject,kind,has_attachments,"
    "bounce_action,bounced_address,campaign_id,association_id"
)


class InboundSummary(BaseModel):
    id: UUID
    mailbox_id: UUID
    message_id: str
    received_at: datetime
    from_address: str | None
    subject: str
    kind: Kind
    has_attachments: bool
    bounce_action: str | None
    bounced_address: str | None
    campaign_id: UUID | None
    association_id: UUID | None


class InboundMessage(InboundSummary):
    body_text: str


class CheckResult(BaseModel):
    fetched: int
    stored: int
    duplicates: int
    unreadable: int
    bounces: int
    auto_replies: int
    matched: int
    suppressed: int


def _match(c: Connection, org: UUID, checked: Checked) -> tuple[UUID | None, UUID | None]:
    if not checked.references:
        return None, None
    row = c.execute(
        text("""SELECT campaign_id,association_id FROM emailmonitor.campaign_recipients
WHERE organization_id=:org AND message_id = ANY(:ids) LIMIT 1"""),
        {"org": org, "ids": list(checked.references)},
    ).first()
    return (None, None) if row is None else (row[0], row[1])


def store(
    c: Connection, ctx: TenantContext, org: UUID, mailbox: UUID, checked: Checked
) -> tuple[bool, bool, bool]:
    """Stores one message; returns (stored, matched, suppressed)."""
    campaign, association = _match(c, org, checked)
    inserted = c.execute(
        text("""
INSERT INTO emailmonitor.inbound_messages(id,organization_id,mailbox_id,message_id,received_at,
from_address,subject,kind,has_attachments,bounce_action,bounced_address,campaign_id,association_id,
body_text,stored_by)
VALUES(:id,:org,:mailbox,:message_id,:received,:sender,:subject,:kind,:attachments,:action,:bounced,
:campaign,:association,:body,:actor)
ON CONFLICT(organization_id,mailbox_id,message_id) DO NOTHING
"""),
        {
            "id": uuid4(),
            "org": org,
            "mailbox": mailbox,
            "message_id": checked.message_id,
            "received": checked.received_at,
            "sender": checked.from_address,
            "subject": checked.subject,
            "kind": checked.kind,
            "attachments": checked.has_attachments,
            "action": checked.bounce_action,
            "bounced": checked.bounced_address,
            "campaign": campaign,
            "association": association,
            "body": checked.body_text,
            "actor": ctx.identity_id,
        },
    ).rowcount
    suppressed = False
    if inserted and checked.kind == "bounce" and checked.bounce_action == "failed":
        address = checked.bounced_address
        sent_to = (
            address is not None
            and c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.campaign_recipients
WHERE organization_id=:org AND address=:address AND state='sent')"""),
                {"org": org, "address": address},
            ).scalar_one()
        )
        if sent_to:
            suppressed = bool(
                c.execute(
                    text("""
INSERT INTO emailmonitor.suppressions(organization_id,address,reason,added_by)
VALUES(:org,:address,'bounce',:actor) ON CONFLICT DO NOTHING
"""),
                    {"org": org, "address": address, "actor": ctx.identity_id},
                ).rowcount
            )
    if inserted and not suppressed and unsubscribe_request(checked):
        suppressed = opt_out(c, ctx, org, mailbox, checked.from_address)
    return bool(inserted), campaign is not None, suppressed


def unsubscribe_request(checked: Checked) -> bool:
    """A reply that is only the opt-out request the ``List-Unsubscribe`` mailto asks for.

    The subject must be the single word "unsubscribe" (any case, surrounding spaces
    and one "Re:" allowed). Bounces and automatic replies never count. The body is
    not read: message text is data, never an instruction.
    """
    # A mail client following the mailto writes a new message (no References), so
    # "other" counts as well as "reply".
    if checked.kind not in ("reply", "other") or checked.from_address is None:
        return False
    subject = " ".join(checked.subject.split()).casefold()
    if subject.startswith("re:"):
        subject = subject[3:].strip()
    return subject == "unsubscribe"


def opt_out(
    c: Connection, ctx: TenantContext, org: UUID, mailbox: UUID, address: str | None
) -> bool:
    """Suppresses ``address`` as an opt-out, but only if this mailbox sent to it.

    The address is the message's own sender, compared with the send log; a stranger
    writing "unsubscribe" adds nothing.
    """
    sent_here = (
        address is not None
        and c.execute(
            text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.campaign_recipients r
JOIN emailmonitor.campaigns k ON k.organization_id=r.organization_id AND k.id=r.campaign_id
WHERE r.organization_id=:org AND r.address=:address AND r.state='sent'
AND k.mailbox_id=:mailbox)"""),
            {"org": org, "address": address, "mailbox": mailbox},
        ).scalar_one()
    )
    if not sent_here:
        return False
    return bool(
        c.execute(
            text("""
INSERT INTO emailmonitor.suppressions(organization_id,address,reason,added_by)
VALUES(:org,:address,'opt_out',:actor) ON CONFLICT DO NOTHING
"""),
            {"org": org, "address": address, "actor": ctx.identity_id},
        ).rowcount
    )


def mailbox_checker(
    database: Database,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    source: MailSource | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    reader: IMAPReader | None = None,
    graph_reader: GraphReader | None = None,
) -> Callable[[str, UUID, UUID], CheckResult]:
    """Runs "check now" for one tenant session; the route and the scheduler share it."""

    def check_mailbox(session: str, organization_id: UUID, mailbox_id: UUID) -> CheckResult:
        with database.tenant(session, organization_id, Capability.CHECK_INBOX) as (c, _):
            found = c.execute(
                text(
                    "SELECT state,connector FROM emailmonitor.mailboxes "
                    "WHERE organization_id=:org AND id=:id"
                ),
                {"org": organization_id, "id": mailbox_id},
            ).first()
        if found is None:
            raise HTTPException(404, "Mailbox not found")
        state, connector = found
        if state != "ready":
            raise HTTPException(409, "The mailbox has not passed its check")
        batch: ReadBatch | None = None
        graph_batch: GraphBatch | None = None
        raws: Iterable[bytes | None]
        if connector == "microsoft_graph" and graph_reader is not None:
            # Microsoft 365 through Graph (document 108); outside any transaction too.
            try:
                with database.tenant(session, organization_id, Capability.CHECK_INBOX) as (c, _):
                    graph_plan = graph_reader.plan(c, organization_id, mailbox_id)
                graph_batch = graph_reader.fetch(organization_id, mailbox_id, graph_plan)
            except ReadFailed as error:
                raise HTTPException(502, f"The mailbox could not be read: {error}") from None
            raws = graph_batch.messages
        elif reader is not None:
            # The connection to the mail server runs outside any database transaction.
            try:
                with database.tenant(session, organization_id, Capability.CHECK_INBOX) as (c, _):
                    plan = reader.plan(c, organization_id, mailbox_id)
                batch = reader.fetch(organization_id, mailbox_id, plan)
            except ReadFailed as error:
                raise HTTPException(502, f"The mailbox could not be read: {error}") from None
            raws = batch.messages
        elif source is not None:
            raws = source(mailbox_id)
        else:
            raise HTTPException(503, "Reading mail is not switched on for this deployment")
        result = CheckResult(
            fetched=0,
            stored=0,
            duplicates=0,
            unreadable=0,
            bounces=0,
            auto_replies=0,
            matched=0,
            suppressed=0,
        )
        checked: list[Checked] = []
        for raw in raws:
            result.fetched += 1
            if result.fetched > MAX_BATCH:
                break
            if not isinstance(raw, bytes) or len(raw) > MAX_RAW_BYTES:
                # Too large to parse safely here; counted, never stored or logged.
                result.unreadable += 1
                continue
            try:
                checked.append(check(raw, clock()))
            except Exception:  # one malformed message must not stop the batch
                result.unreadable += 1
        with database.tenant(session, organization_id, Capability.CHECK_INBOX) as (c, ctx):
            for item in checked:
                stored, matched, suppressed = store(c, ctx, organization_id, mailbox_id, item)
                if not stored:
                    result.duplicates += 1
                    continue
                result.stored += 1
                result.bounces += item.kind == "bounce"
                result.auto_replies += item.kind == "auto_reply"
                result.matched += matched
                result.suppressed += suppressed
                if suppressed and item.kind != "bounce":
                    audit(c, ctx, "inbox.unsubscribe_applied", mailbox_id)
            if batch is not None and reader is not None:
                reader.save(c, ctx, mailbox_id, batch)
            if graph_batch is not None and graph_reader is not None:
                graph_reader.save(c, ctx, mailbox_id, graph_batch)
            audit(c, ctx, "inbox.checked", mailbox_id)
        return result

    return check_mailbox


def inbox_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    source: MailSource | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    reader: IMAPReader | None = None,
    graph_reader: GraphReader | None = None,
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}"

    check_mailbox = mailbox_checker(database, audit, source, clock, reader, graph_reader)

    @router.post(base + "/mailboxes/{mailbox_id}/check-now")
    def check_now(request: Request, organization_id: UUID, mailbox_id: UUID) -> CheckResult:
        session = csrf(request)
        return check_mailbox(session, organization_id, mailbox_id)

    @router.get(base + "/inbox")
    def listing(
        request: Request,
        organization_id: UUID,
        mailbox_id: UUID | None = None,
        kind: Kind | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = Query(default=100, ge=1, le=200),
    ) -> list[InboundSummary]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return [
                InboundSummary.model_validate(dict(row))
                for row in c.execute(
                    text(
                        f"SELECT {LIST_COLUMNS} FROM emailmonitor.inbound_messages "
                        "WHERE organization_id=:org AND (CAST(:mailbox AS uuid) IS NULL OR "
                        "mailbox_id=:mailbox) AND (CAST(:kind AS text) IS NULL OR kind=:kind) "
                        "AND (CAST(:start AS timestamptz) IS NULL OR received_at>=:start) "
                        "AND (CAST(:end AS timestamptz) IS NULL OR received_at<:end) "
                        "ORDER BY received_at DESC LIMIT :limit"
                    ),
                    {
                        "org": organization_id,
                        "mailbox": mailbox_id,
                        "kind": kind,
                        "start": start,
                        "end": end,
                        "limit": limit,
                    },
                ).mappings()
            ]

    @router.get(base + "/inbox/{message}")
    def detail(request: Request, organization_id: UUID, message: UUID) -> InboundMessage:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            row = (
                c.execute(
                    text(
                        f"SELECT {LIST_COLUMNS},body_text FROM emailmonitor.inbound_messages "
                        "WHERE organization_id=:org AND id=:id"
                    ),
                    {"org": organization_id, "id": message},
                )
                .mappings()
                .first()
            )
        if row is None:
            raise HTTPException(404, "Message not found")
        return InboundMessage.model_validate(dict(row))

    return router
