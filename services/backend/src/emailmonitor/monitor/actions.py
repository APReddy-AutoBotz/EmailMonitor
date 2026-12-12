"""Automatic actions after a reply decision (WP-5.4, NR-M07; migration 0045).

Only two things happen without a person, and each is written to the audit log:
an unsubscribe request or a complaint suppresses the sender's address, and a reply
that needs a person opens an item in the attention queue.

Automatic acknowledgements (WP-5.4b; migration 0049) are a separate, explicit step,
``acknowledge-pending``. They are off unless the deployment switches them on and an
owner or admin enables a rule for an answerable bucket, stating a measured precision
of at least 0.97 (WP-5.3, document 104). A reply is acknowledged only when the
provider decided it, at or above the rule's confidence, with no unsubscribe or
complaint flag. The sender must be on the seed allowlist, or the tenant switched live by
the owner (D6), and not suppressed, and the thread must not have been acknowledged
already. At most one acknowledgement goes to an address per day. Bounces, automatic
replies, unsubscribes, complaints and spam
are never acknowledged. Every attempt is recorded once and audited.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import getaddresses
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, RowMapping, text

from emailmonitor.monitor.decisions import Decision
from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.campaigns import (
    Sender,
    SendRefused,
    build_message,
    deliver,
    single_address,
)

# Settled without a person; anything else waits in the queue.
NO_PERSON_NEEDED = frozenset({"bounce", "out_of_office", "spam", "unsubscribe"})
SUPPRESSING = {"unsubscribe": "opt_out", "complaint": "complaint"}
UNSUBSCRIBE_FLAG = 0.9
Audit = Callable[[Connection, TenantContext, str, UUID], None]


@dataclass(frozen=True)
class Applied:
    suppressed: bool
    queued: bool


def suppression_reason(decision: Decision) -> str | None:
    if decision.outcome == "decided" and decision.bucket in SUPPRESSING:
        return SUPPRESSING[decision.bucket]
    if decision.flags.get("unsubscribe", 0.0) >= UNSUBSCRIBE_FLAG:
        return "opt_out"
    return None


def needs_person(decision: Decision) -> bool:
    return decision.outcome != "decided" or decision.bucket not in NO_PERSON_NEEDED


def apply_actions(
    c: Connection,
    ctx: TenantContext,
    org: UUID,
    message: UUID,
    sender: str | None,
    decision: Decision,
    audit: Audit,
) -> Applied:
    suppressed = False
    reason = suppression_reason(decision)
    if reason is not None and sender:
        suppressed = bool(
            c.execute(
                text("""
INSERT INTO emailmonitor.suppressions(organization_id,address,reason,added_by)
VALUES(:org,:address,:reason,:actor) ON CONFLICT DO NOTHING
"""),
                {"org": org, "address": sender.lower(), "reason": reason, "actor": ctx.identity_id},
            ).rowcount
        )
        if suppressed:
            audit(c, ctx, "reply.sender_suppressed", message)
    queued = False
    if needs_person(decision):
        queued = bool(
            c.execute(
                text("""
INSERT INTO emailmonitor.attention_items(id,organization_id,inbound_message_id,updated_by)
VALUES(:id,:org,:message,:actor) ON CONFLICT(organization_id,inbound_message_id) DO NOTHING
"""),
                {"id": uuid4(), "org": org, "message": message, "actor": ctx.identity_id},
            ).rowcount
        )
        if queued:
            audit(c, ctx, "attention.opened", message)
    return Applied(suppressed=suppressed, queued=queued)


# --- Automatic acknowledgements (WP-5.4b; migration 0049) ---------------------------

ACK_BUCKETS = ("submission", "interested", "reviewer_accepts", "reviewer_declines", "question")
ACK_PRECISION = 0.97
ACK_WINDOW = timedelta(days=7)
ACK_SENDER_GAP = timedelta(days=1)
ACK_BATCH = 20
ACK_DAILY_CAP = 50
FLAG_BLOCK = 0.5
_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|sv|rv|tr|wg)\s*(\[\d+\])?\s*:\s*)+", re.I)
_MESSAGE_ID = re.compile(r"<[\x21-\x3b\x3d\x3f-\x7e]{1,900}>")


def normalized_subject(subject: str) -> str:
    """The subject without reply or forward prefixes, spaces collapsed."""
    return " ".join(_PREFIX.sub("", subject).split())


def thread_key(
    mailbox: UUID,
    sender: str,
    subject: str,
    campaign: UUID | None = None,
    association: UUID | None = None,
) -> str:
    """One key per conversation: the campaign recipient, else mailbox, sender and subject."""
    if campaign is not None and association is not None:
        basis = f"campaign:{campaign}:{association}"
    else:
        basis = f"subject:{mailbox}:{sender.lower()}:{normalized_subject(subject).lower()}"
    return hashlib.sha256(basis.encode()).hexdigest()


def acknowledgement_message(
    mailbox_address: str,
    display_name: str | None,
    recipient: str,
    original_subject: str,
    original_message_id: str,
    template_subject: str,
    template_body: str,
    now: datetime,
) -> EmailMessage:
    """A threaded plain-text reply, marked as automatic so other robots don't answer."""
    topic = normalized_subject(original_subject)
    subject = ("Re: " + topic)[:200] if topic else template_subject
    message = build_message(mailbox_address, display_name, recipient, subject, template_body, now)
    if _MESSAGE_ID.fullmatch(original_message_id):
        message["In-Reply-To"] = original_message_id
        message["References"] = original_message_id
    message["Auto-Submitted"] = "auto-replied"
    message["X-Auto-Response-Suppress"] = "All"
    return message


Skip = Literal[
    "invalid_sender",
    "flagged",
    "below_threshold",
    "suppressed",
    "not_seed",
    "thread_acknowledged",
    "recently_acknowledged",
    "template_invalid",
]


def skip_reason(
    sender: str | None,
    confidence: float | None,
    minimum: float,
    flags: dict[str, Any],
    *,
    suppressed: bool,
    seed: bool,
    thread_sent: bool,
    sender_recent: bool,
    template_fields: list[str],
) -> Skip | None:
    """Why a decided reply must not be acknowledged, checked in a fixed order."""
    if sender is None or not single_address(sender):
        return "invalid_sender"
    if any(float(flags.get(name, 0.0)) >= FLAG_BLOCK for name in ("unsubscribe", "complaint")):
        return "flagged"
    if float(flags.get("needs_human", 0.0)) >= FLAG_BLOCK:
        return "flagged"
    if confidence is None or confidence < minimum:
        return "below_threshold"
    if suppressed:
        return "suppressed"
    if not seed:
        return "not_seed"
    if thread_sent:
        return "thread_acknowledged"
    if sender_recent:
        return "recently_acknowledged"
    if template_fields:
        return "template_invalid"
    return None


class RuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bucket: Literal["submission", "interested", "reviewer_accepts", "reviewer_declines", "question"]
    enabled: bool
    template_id: UUID
    template_version: int = Field(ge=1)
    min_confidence: float = Field(ge=ACK_PRECISION, le=1.0)
    measured_precision: float = Field(ge=ACK_PRECISION, le=1.0)
    expected_revision: int = Field(ge=0)


class Rule(BaseModel):
    bucket: str
    enabled: bool
    template_id: UUID
    template_version: int
    min_confidence: float
    measured_precision: float
    revision: int
    updated_at: datetime


class Rules(BaseModel):
    available: bool
    rules: list[Rule]


class Acknowledgement(BaseModel):
    inbound_message_id: UUID
    bucket: str
    state: str
    outcome: str
    created_at: datetime


class AckResult(BaseModel):
    considered: int = 0
    sent: int = 0
    skipped: int = 0
    failed: int = 0
    stopped: str | None = None


RULE_COLUMNS = (
    "bucket,enabled,template_id,template_version,min_confidence,measured_precision,"
    "revision,updated_at"
)


def acknowledgement_runner(
    database: Database,
    audit: Audit,
    sender: Sender | None = None,
    enabled: bool = False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Callable[[str, UUID], AckResult]:
    """The acknowledge step for one tenant session, shared by the route and the scheduler."""
    available = enabled and sender is not None

    def candidates(c: Connection, org: UUID, since: datetime) -> list[RowMapping]:
        return list(
            c.execute(
                text("""
SELECT m.id FROM emailmonitor.inbound_messages m
JOIN LATERAL (SELECT bucket,outcome,provider FROM emailmonitor.reply_decisions d
  WHERE d.organization_id=m.organization_id AND d.inbound_message_id=m.id
  ORDER BY attempt DESC LIMIT 1) d ON true
JOIN emailmonitor.acknowledgement_rules r
  ON r.organization_id=m.organization_id AND r.bucket=d.bucket AND r.enabled
WHERE m.organization_id=:org AND m.kind IN ('reply','other') AND m.received_at>=:since
  AND d.outcome='decided' AND d.provider<>'rules'
  AND NOT EXISTS(SELECT 1 FROM emailmonitor.acknowledgements a
    WHERE a.organization_id=m.organization_id AND a.inbound_message_id=m.id)
ORDER BY m.received_at, m.stored_at, m.id LIMIT :limit
"""),
                {"org": org, "since": since, "limit": ACK_BATCH},
            ).mappings()
        )

    def acknowledge_one(session: str, org: UUID, message: UUID, now: datetime) -> str:
        with database.tenant(session, org, Capability.CHECK_INBOX) as (c, ctx):
            row = (
                c.execute(
                    text("""
SELECT m.mailbox_id,m.message_id,m.from_address,m.subject,m.campaign_id,m.association_id,
 d.bucket,d.confidence,d.flags,r.min_confidence,r.template_id,r.template_version
FROM emailmonitor.inbound_messages m
JOIN LATERAL (SELECT bucket,outcome,provider,confidence,flags FROM emailmonitor.reply_decisions d
  WHERE d.organization_id=m.organization_id AND d.inbound_message_id=m.id
  ORDER BY attempt DESC LIMIT 1) d ON true
JOIN emailmonitor.acknowledgement_rules r
  ON r.organization_id=m.organization_id AND r.bucket=d.bucket AND r.enabled
WHERE m.organization_id=:org AND m.id=:id AND m.kind IN ('reply','other')
  AND d.outcome='decided' AND d.provider<>'rules'
"""),
                    {"org": org, "id": message},
                )
                .mappings()
                .first()
            )
            if row is None:
                return "taken"
            address = None if row["from_address"] is None else str(row["from_address"]).lower()
            key = thread_key(
                row["mailbox_id"],
                address or "",
                str(row["subject"]),
                row["campaign_id"],
                row["association_id"],
            )
            # One conversation at a time: a second run waits, then sees the record.
            c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
            if c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.acknowledgements
WHERE organization_id=:org AND inbound_message_id=:id)"""),
                {"org": org, "id": message},
            ).scalar_one():
                return "taken"
            # Counted on the database clock, which also stamps created_at.
            sent_today = c.execute(
                text("""SELECT count(*) FROM emailmonitor.acknowledgements
WHERE organization_id=:org AND state='sent'
AND created_at>=date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"""),
                {"org": org},
            ).scalar_one()
            if sent_today >= ACK_DAILY_CAP:
                return "daily_cap_reached"
            mailbox = (
                c.execute(
                    text("""SELECT address,display_name,state FROM emailmonitor.mailboxes
WHERE organization_id=:org AND id=:id"""),
                    {"org": org, "id": row["mailbox_id"]},
                )
                .mappings()
                .one()
            )
            if mailbox["state"] != "ready":
                return "mailbox_not_ready"
            checks = c.execute(
                text("""SELECT
 EXISTS(SELECT 1 FROM emailmonitor.suppressions WHERE organization_id=:org AND address=:address),
 emailmonitor.may_receive(:org, :address),
 EXISTS(SELECT 1 FROM emailmonitor.acknowledgements
   WHERE organization_id=:org AND thread_key=:key AND state='sent'),
 EXISTS(SELECT 1 FROM emailmonitor.acknowledgements a JOIN emailmonitor.inbound_messages m
   ON m.organization_id=a.organization_id AND m.id=a.inbound_message_id
   WHERE a.organization_id=:org AND a.state='sent' AND lower(m.from_address)=:address
   AND a.created_at>=now()-CAST(:gap AS interval))"""),
                {
                    "org": org,
                    "address": address,
                    "key": key,
                    "gap": f"{int(ACK_SENDER_GAP.total_seconds())} seconds",
                },
            ).one()
            version = (
                c.execute(
                    text("""SELECT subject,body,merge_fields
FROM emailmonitor.message_template_versions
WHERE organization_id=:org AND template_id=:template AND version=:version"""),
                    {
                        "org": org,
                        "template": row["template_id"],
                        "version": row["template_version"],
                    },
                )
                .mappings()
                .one()
            )
            reason = skip_reason(
                address,
                None if row["confidence"] is None else float(row["confidence"]),
                float(row["min_confidence"]),
                dict(row["flags"]),
                suppressed=bool(checks[0]),
                seed=bool(checks[1]),
                thread_sent=bool(checks[2]),
                sender_recent=bool(checks[3]),
                template_fields=list(version["merge_fields"]),
            )
            record = {
                "id": uuid4(),
                "org": org,
                "message": message,
                "bucket": row["bucket"],
                "key": key,
                "actor": ctx.identity_id,
            }

            def store(state: str, outcome: str, message_id: str | None = None) -> None:
                c.execute(
                    text("""INSERT INTO emailmonitor.acknowledgements(id,organization_id,
inbound_message_id,bucket,thread_key,state,outcome,message_id,created_by)
VALUES(:id,:org,:message,:bucket,:key,:state,:outcome,:message_id,:actor)"""),
                    {**record, "state": state, "outcome": outcome, "message_id": message_id},
                )

            if reason is not None or address is None or sender is None:
                store("skipped", reason or "invalid_sender")
                audit(c, ctx, "reply.acknowledgement_skipped", message)
                return "skipped"
            reply = acknowledgement_message(
                str(mailbox["address"]),
                mailbox["display_name"],
                address,
                str(row["subject"]),
                str(row["message_id"]),
                str(version["subject"]),
                str(version["body"]),
                now,
            )
            if [a.lower() for _, a in getaddresses(reply.get_all("To", []))] != [address]:
                store("skipped", "invalid_sender")
                audit(c, ctx, "reply.acknowledgement_skipped", message)
                return "skipped"
            try:
                deliver(sender, c, org, row["mailbox_id"], reply)
            except SendRefused as error:
                code = str(error.args[0]) if error.args else "send_refused"
                code = code if re.fullmatch(r"[a-z0-9_]{1,64}", code) else "send_refused"
                store("failed", code)
                audit(c, ctx, "reply.acknowledgement_failed", message)
                return "failed"
            store("sent", "sent", str(reply["Message-ID"]))
            audit(c, ctx, "reply.acknowledged", message)
            return "sent"

    def acknowledge_pending(session: str, organization_id: UUID) -> AckResult:
        if not available:
            raise HTTPException(409, "Automatic acknowledgements are off for this deployment")
        now = clock()
        with database.tenant(session, organization_id, Capability.CHECK_INBOX) as (c, _):
            pending = [r["id"] for r in candidates(c, organization_id, now - ACK_WINDOW)]
        result = AckResult(considered=len(pending))
        for message in pending:
            outcome = acknowledge_one(session, organization_id, message, now)
            if outcome in ("daily_cap_reached", "mailbox_not_ready"):
                result.stopped = outcome if result.stopped is None else result.stopped
                if outcome == "daily_cap_reached":
                    break
                continue
            result.sent += outcome == "sent"
            result.skipped += outcome == "skipped"
            result.failed += outcome == "failed"
        return result

    return acknowledge_pending


def acknowledgement_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Audit,
    sender: Sender | None = None,
    enabled: bool = False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> APIRouter:
    """Routes for acknowledgement rules and the explicit acknowledge step."""
    router = APIRouter()
    base = "/organizations/{organization_id}"
    available = enabled and sender is not None

    @router.get(base + "/acknowledgement-rules")
    def read_rules(request: Request, organization_id: UUID) -> Rules:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            rows = c.execute(
                text(
                    f"SELECT {RULE_COLUMNS} FROM emailmonitor.acknowledgement_rules "
                    "WHERE organization_id=:org ORDER BY bucket"
                ),
                {"org": organization_id},
            ).mappings()
            return Rules(available=available, rules=[Rule.model_validate(dict(r)) for r in rows])

    @router.post(base + "/acknowledgement-rules")
    def set_rule(request: Request, organization_id: UUID, body: RuleInput) -> Rules:
        session = csrf(request)
        if body.enabled and not available:
            raise HTTPException(409, "Automatic acknowledgements are off for this deployment")
        with database.tenant(session, organization_id, Capability.MANAGE_DECISIONS) as (c, ctx):
            fields = c.execute(
                text("""SELECT merge_fields FROM emailmonitor.message_template_versions
WHERE organization_id=:org AND template_id=:template AND version=:version"""),
                {
                    "org": organization_id,
                    "template": body.template_id,
                    "version": body.template_version,
                },
            ).scalar_one_or_none()
            if fields is None:
                raise HTTPException(404, "Template version not found")
            if list(fields):
                raise HTTPException(422, "An acknowledgement template cannot use merge fields")
            current = c.execute(
                text("""SELECT revision FROM emailmonitor.acknowledgement_rules
WHERE organization_id=:org AND bucket=:bucket FOR UPDATE"""),
                {"org": organization_id, "bucket": body.bucket},
            ).scalar_one_or_none()
            if (current or 0) != body.expected_revision:
                raise HTTPException(409, "The rule changed; reload it")
            values = {
                "org": organization_id,
                "bucket": body.bucket,
                "enabled": body.enabled,
                "template": body.template_id,
                "version": body.template_version,
                "minimum": body.min_confidence,
                "measured": body.measured_precision,
                "actor": ctx.identity_id,
            }
            if current is None:
                c.execute(
                    text("""INSERT INTO emailmonitor.acknowledgement_rules(organization_id,bucket,
enabled,template_id,template_version,min_confidence,measured_precision,updated_by)
VALUES(:org,:bucket,:enabled,:template,:version,:minimum,:measured,:actor)"""),
                    values,
                )
            else:
                c.execute(
                    text("""UPDATE emailmonitor.acknowledgement_rules SET enabled=:enabled,
template_id=:template,template_version=:version,min_confidence=:minimum,
measured_precision=:measured,revision=revision+1,updated_by=:actor,updated_at=now()
WHERE organization_id=:org AND bucket=:bucket"""),
                    values,
                )
            audit(c, ctx, "acknowledgement_rule.changed", organization_id)
        return read_rules(request, organization_id)

    @router.get(base + "/acknowledgements")
    def listed(request: Request, organization_id: UUID) -> list[Acknowledgement]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return [
                Acknowledgement.model_validate(dict(row))
                for row in c.execute(
                    text("""SELECT inbound_message_id,bucket,state,outcome,created_at
FROM emailmonitor.acknowledgements WHERE organization_id=:org
ORDER BY created_at DESC, id LIMIT 100"""),
                    {"org": organization_id},
                ).mappings()
            ]

    pending = acknowledgement_runner(database, audit, sender, enabled, clock)

    @router.post(base + "/inbox/acknowledge-pending")
    def acknowledge_pending(request: Request, organization_id: UUID) -> AckResult:
        session = csrf(request)
        return pending(session, organization_id)

    return router
