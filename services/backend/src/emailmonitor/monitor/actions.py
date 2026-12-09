"""Automatic actions after a reply decision (WP-5.4, NR-M07; migration 0045).

Only two things happen without a person, and each is written to the audit log:
an unsubscribe request or a complaint suppresses the sender's address, and a reply
that needs a person opens an item in the attention queue. Automatic acknowledgements
are not sent here: they stay off until a bucket's measured precision reaches 0.97
(WP-5.3) and the owner switches sending on.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from emailmonitor.monitor.decisions import Decision
from emailmonitor.organizations.database import TenantContext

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
