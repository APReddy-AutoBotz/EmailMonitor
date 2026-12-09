"""The attention queue (WP-5.4, NR-M08; migration 0045).

Lists the replies that need a person per journal and mailbox, with age, latest
bucket, assignee and status; a person assigns an item and marks it replied or
closed. The first move out of "open" records the first human response time.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability

Status = Literal["open", "replied", "closed"]
ASSIGNABLE_ROLES = ("owner", "admin", "operator")

ITEM_QUERY = """
SELECT a.id,a.inbound_message_id,m.mailbox_id,b.journal_id,m.subject,m.from_address,m.received_at,
 d.bucket,d.suggested_bucket,a.status,a.assignee_id,a.opened_at,a.first_response_at,a.revision,
 CAST(extract(epoch FROM (now()-a.opened_at)) AS bigint) AS age_seconds
FROM emailmonitor.attention_items a
JOIN emailmonitor.inbound_messages m
 ON m.organization_id=a.organization_id AND m.id=a.inbound_message_id
JOIN emailmonitor.mailboxes b ON b.organization_id=m.organization_id AND b.id=m.mailbox_id
LEFT JOIN LATERAL (SELECT bucket,suggested_bucket FROM emailmonitor.reply_decisions r
  WHERE r.organization_id=a.organization_id AND r.inbound_message_id=a.inbound_message_id
  ORDER BY attempt DESC LIMIT 1) d ON true
WHERE a.organization_id=:org
"""


class AttentionItem(BaseModel):
    id: UUID
    inbound_message_id: UUID
    mailbox_id: UUID
    journal_id: UUID
    subject: str
    from_address: str | None
    received_at: datetime
    bucket: str | None
    suggested_bucket: str | None
    status: Status
    assignee_id: UUID | None
    opened_at: datetime
    first_response_at: datetime | None
    revision: int
    age_seconds: int


class ItemChange(BaseModel):
    expected_revision: int = Field(ge=1)
    status: Status
    assignee_id: UUID | None = None


def attention_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}"

    def one(c: Connection, org: UUID, item: UUID) -> AttentionItem:
        row = c.execute(text(ITEM_QUERY + " AND a.id=:id"), {"org": org, "id": item}).mappings()
        found = row.first()
        if found is None:
            raise HTTPException(404, "Item not found")
        return AttentionItem.model_validate(dict(found))

    @router.get(base + "/attention")
    def listing(
        request: Request,
        organization_id: UUID,
        status: Status | None = "open",
        mailbox_id: UUID | None = None,
        journal_id: UUID | None = None,
        assignee_id: UUID | None = None,
        limit: int = Query(default=100, ge=1, le=200),
    ) -> list[AttentionItem]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return [
                AttentionItem.model_validate(dict(row))
                for row in c.execute(
                    text(
                        ITEM_QUERY + " AND (CAST(:status AS text) IS NULL OR a.status=:status)"
                        " AND (CAST(:mailbox AS uuid) IS NULL OR m.mailbox_id=:mailbox)"
                        " AND (CAST(:journal AS uuid) IS NULL OR b.journal_id=:journal)"
                        " AND (CAST(:assignee AS uuid) IS NULL OR a.assignee_id=:assignee)"
                        " ORDER BY a.opened_at, a.id LIMIT :limit"
                    ),
                    {
                        "org": organization_id,
                        "status": status,
                        "mailbox": mailbox_id,
                        "journal": journal_id,
                        "assignee": assignee_id,
                        "limit": limit,
                    },
                ).mappings()
            ]

    @router.post(base + "/attention/{item}")
    def change(
        request: Request, organization_id: UUID, item: UUID, update: ItemChange
    ) -> AttentionItem:
        session = csrf(request)
        with database.tenant(session, organization_id, Capability.CHECK_INBOX) as (c, ctx):
            current = one(c, organization_id, item)
            if current.revision != update.expected_revision:
                raise HTTPException(409, "The item changed; reload it")
            if update.assignee_id is not None:
                role = c.execute(
                    text("""SELECT role FROM emailmonitor.memberships
WHERE organization_id=:org AND identity_id=:id AND status='active'"""),
                    {"org": organization_id, "id": update.assignee_id},
                ).scalar()
                if role not in ASSIGNABLE_ROLES:
                    raise HTTPException(422, "Assign the item to an owner, admin or operator")
            c.execute(
                text("""
UPDATE emailmonitor.attention_items SET status=:status,assignee_id=:assignee,revision=revision+1,
updated_by=:actor,updated_at=now(),
first_response_at=CASE WHEN first_response_at IS NULL AND :status<>'open' THEN now()
  ELSE first_response_at END
WHERE organization_id=:org AND id=:id
"""),
                {
                    "org": organization_id,
                    "id": item,
                    "status": update.status,
                    "assignee": update.assignee_id,
                    "actor": ctx.identity_id,
                },
            )
            audit(c, ctx, f"attention.{update.status}", item)
            return one(c, organization_id, item)

    return router
