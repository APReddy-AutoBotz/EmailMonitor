"""How long the whole company leaves an author alone after an email (document 116).

The rule is one number per organization: 30 days unless its owner or an admin sets
another one, and 0 switches it off. The database applies it (migration 0068,
``recent_contact``) just before each send and again when the send is recorded.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability

DEFAULT_DAYS = 30


class RecontactRule(BaseModel):
    days: int
    revision: int


class RecontactRuleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)
    days: int = Field(ge=0, le=365, strict=True)


class RecentContact(BaseModel):
    """The latest email from any campaign of the company that is recent enough to count."""

    sent_at: datetime
    campaign: str
    journal: str


def read_rule(c: Connection, org: UUID) -> RecontactRule:
    row = c.execute(
        text("""SELECT days,row_version FROM emailmonitor.recontact_rules
WHERE organization_id=:org"""),
        {"org": org},
    ).first()
    if row is None:
        return RecontactRule(days=DEFAULT_DAYS, revision=0)
    return RecontactRule(days=int(row[0]), revision=int(row[1]))


def recent_contact(c: Connection, org: UUID, address: str, now: datetime) -> bool:
    """True when the address must be left alone now; locks it until the transaction ends."""
    found: datetime | None = c.execute(
        text("SELECT emailmonitor.recent_contact(:org,:address,:now)"),
        {"org": org, "address": address, "now": now},
    ).scalar_one()
    return found is not None


def recent_contacts(
    c: Connection, org: UUID, campaign_id: UUID, now: datetime
) -> dict[UUID, RecentContact]:
    """For a campaign's waiting recipients: who in the company emailed them last, and when."""
    rule = read_rule(c, org)
    if rule.days == 0:
        return {}
    rows = c.execute(
        text("""
SELECT DISTINCT ON (p.association_id) p.association_id,r.sent_at,k.name AS campaign,
j.name AS journal
FROM emailmonitor.campaign_recipients p
JOIN emailmonitor.campaign_recipients r ON r.organization_id=p.organization_id
AND r.address=p.address AND r.state='sent'
AND r.sent_at>CAST(:now AS timestamptz)-make_interval(days=>CAST(:days AS integer))
JOIN emailmonitor.campaigns k ON k.organization_id=r.organization_id AND k.id=r.campaign_id
JOIN emailmonitor.mailboxes m ON m.organization_id=k.organization_id AND m.id=k.mailbox_id
JOIN emailmonitor.journals j ON j.organization_id=m.organization_id AND j.id=m.journal_id
WHERE p.organization_id=:org AND p.campaign_id=:id AND p.state='pending'
AND NOT EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
WHERE s.organization_id=p.organization_id AND s.address=p.address)
ORDER BY p.association_id,r.sent_at DESC"""),
        {"org": org, "id": campaign_id, "now": now, "days": rule.days},
    ).mappings()
    return {row["association_id"]: RecentContact.model_validate(dict(row)) for row in rows}


def recontact_rule_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> APIRouter:
    router = APIRouter()
    path = "/organizations/{organization_id}/recontact-rule"

    @router.get(path)
    def read(request: Request, organization_id: UUID) -> RecontactRule:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return read_rule(c, organization_id)

    @router.post(path)
    def change(
        request: Request, organization_id: UUID, update: RecontactRuleChange
    ) -> RecontactRule:
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            current = read_rule(c, organization_id)
            if current.revision != update.expected_revision:
                raise HTTPException(409, "The waiting time changed; reload it")
            values = {
                "org": organization_id,
                "days": update.days,
                "actor": ctx.identity_id,
                "version": current.revision + 1,
            }
            if current.revision == 0:
                c.execute(
                    text("""INSERT INTO emailmonitor.recontact_rules
(organization_id,days,updated_by) VALUES(:org,:days,:actor)"""),
                    values,
                )
            else:
                c.execute(
                    text("""UPDATE emailmonitor.recontact_rules SET days=:days,updated_by=:actor,
updated_at=now(),row_version=:version WHERE organization_id=:org"""),
                    values,
                )
            audit(c, ctx, "recontact_rule.changed", organization_id)
            return read_rule(c, organization_id)

    return router
