"""Routes for reply decisions and the tenant's decision settings (WP-5.2; migration 0044).

The provider call runs outside any database transaction: the message is read in one
transaction and the decision stored in another, so a slow provider holds no locks.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, RowMapping, text
from sqlalchemy.exc import IntegrityError

from emailmonitor.monitor.actions import apply_actions
from emailmonitor.monitor.decisions import (
    BUCKETS,
    NOTICE,
    Decision,
    DecisionProvider,
    ProviderAnswer,
    ProviderError,
    decide,
)
from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability

# The deployment's provider for a tenant, or None (the default everywhere).
ProviderFor = Callable[[UUID], DecisionProvider | None]
PENDING_BATCH = 50


class Usage(BaseModel):
    decisions: int
    input_tokens: int
    cost: float


class DecisionSettings(BaseModel):
    provider: Literal["rules", "jev"]
    revision: int
    thresholds: dict[str, float]
    notice: str
    notice_acknowledged_at: datetime | None
    external_available: bool
    usage_this_month: Usage


class SettingsChange(BaseModel):
    expected_revision: int = Field(ge=0)
    provider: Literal["rules", "jev"]
    acknowledge_notice: bool = False
    thresholds: dict[str, float] = Field(default_factory=dict)


class StoredDecision(BaseModel):
    id: UUID
    inbound_message_id: UUID
    attempt: int
    provider: str
    provider_version: str | None
    outcome: str
    bucket: str
    suggested_bucket: str | None
    confidence: float | None
    flags: dict[str, float]
    probabilities: dict[str, float]
    input_chars: int
    input_tokens: int | None
    cost: float | None
    latency_ms: int | None
    error: str | None
    decided_at: datetime


class PendingResult(BaseModel):
    considered: int
    decided: int
    needs_person: int
    provider_errors: int


DECISION_COLUMNS = (
    "id,inbound_message_id,attempt,provider,provider_version,outcome,bucket,suggested_bucket,"
    "confidence,flags,probabilities,input_chars,input_tokens,cost,latency_ms,error,decided_at"
)


def _settings_row(c: Connection, org: UUID) -> RowMapping | None:
    return (
        c.execute(
            text("""SELECT provider,revision,thresholds,notice_acknowledged_at
FROM emailmonitor.decision_settings WHERE organization_id=:org"""),
            {"org": org},
        )
        .mappings()
        .first()
    )


def _effective(
    row: RowMapping | None, org: UUID, providers: ProviderFor
) -> tuple[DecisionProvider | None, dict[str, float]]:
    if row is None:
        return None, {}
    thresholds = {str(k): float(v) for k, v in dict(row["thresholds"] or {}).items()}
    if row["provider"] != "jev":
        return None, thresholds
    return providers(org), thresholds


def _spent_today(c: Connection, org: UUID) -> float:
    spent: object = c.execute(
        text("""SELECT COALESCE(sum(cost),0) FROM emailmonitor.reply_decisions
WHERE organization_id=:org
AND decided_at>=date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"""),
        {"org": org},
    ).scalar_one()
    return float(str(spent))


class _CapReached:
    @property
    def name(self) -> Literal["jev"]:
        return "jev"

    def decide(self, subject: str, text: str) -> ProviderAnswer:
        raise ProviderError("cost_cap_reached")


def _store(c: Connection, ctx: TenantContext, org: UUID, message: UUID, d: Decision) -> UUID:
    attempt: int = c.execute(
        text("""SELECT coalesce(max(attempt),0)+1 FROM emailmonitor.reply_decisions
WHERE organization_id=:org AND inbound_message_id=:message"""),
        {"org": org, "message": message},
    ).scalar_one()
    decision_id = uuid4()
    c.execute(
        text("""
INSERT INTO emailmonitor.reply_decisions(id,organization_id,inbound_message_id,attempt,provider,
provider_version,outcome,bucket,suggested_bucket,confidence,flags,probabilities,input_chars,
input_tokens,cost,latency_ms,error,decided_by)
VALUES(:id,:org,:message,:attempt,:provider,:version,:outcome,:bucket,:suggested,:confidence,
CAST(:flags AS jsonb),CAST(:probabilities AS jsonb),:chars,:tokens,:cost,:latency,:error,:actor)
"""),
        {
            "id": decision_id,
            "org": org,
            "message": message,
            "attempt": attempt,
            "provider": d.provider,
            "version": d.provider_version,
            "outcome": d.outcome,
            "bucket": d.bucket,
            "suggested": d.suggested_bucket,
            "confidence": d.confidence,
            "flags": json.dumps(d.flags),
            "probabilities": json.dumps(d.probabilities),
            "chars": d.input_chars,
            "tokens": d.input_tokens,
            "cost": d.cost,
            "latency": d.latency_ms,
            "error": d.error,
            "actor": ctx.identity_id,
        },
    )
    return decision_id


def _latest(c: Connection, org: UUID, message: UUID) -> str | None:
    value = c.execute(
        text("""SELECT outcome FROM emailmonitor.reply_decisions
WHERE organization_id=:org AND inbound_message_id=:message ORDER BY attempt DESC LIMIT 1"""),
        {"org": org, "message": message},
    ).scalar()
    return None if value is None else str(value)


@dataclass(frozen=True)
class DecisionRunner:
    """Decides one stored message, or every pending one, for a tenant session."""

    one: Callable[[str, UUID, UUID], Decision | None]
    pending: Callable[[str, UUID], PendingResult]


def decision_runner(
    database: Database,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    providers: ProviderFor = lambda organization: None,
    daily_cost_cap: float | None = None,
) -> DecisionRunner:
    """The decision step, shared by the routes and the scheduler."""

    def run_one(session: str, org: UUID, message: UUID) -> Decision | None:
        with database.tenant(session, org, Capability.CHECK_INBOX) as (c, _):
            row = (
                c.execute(
                    text("""SELECT kind,subject,body_text,from_address
FROM emailmonitor.inbound_messages
WHERE organization_id=:org AND id=:id"""),
                    {"org": org, "id": message},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise HTTPException(404, "Message not found")
            if _latest(c, org, message) in ("decided", "needs_person"):
                return None
            provider, thresholds = _effective(_settings_row(c, org), org, providers)
            if (
                provider is not None
                and daily_cost_cap is not None
                and _spent_today(c, org) >= daily_cost_cap
            ):
                # Over the tenant's daily spend: no external call; a person decides.
                provider = _CapReached()
        decision = decide(
            str(row["kind"]), str(row["subject"]), str(row["body_text"]), provider, thresholds
        )
        try:
            with database.tenant(session, org, Capability.CHECK_INBOX) as (c, ctx):
                _store(c, ctx, org, message, decision)
                audit(c, ctx, "reply.decided", message)
                sender = row["from_address"]
                apply_actions(
                    c, ctx, org, message, None if sender is None else str(sender), decision, audit
                )
        except IntegrityError as error:
            raise HTTPException(409, "Another decision was stored at the same time") from error
        return decision

    def decide_pending(session: str, organization_id: UUID) -> PendingResult:
        with database.tenant(session, organization_id, Capability.CHECK_INBOX) as (c, _):
            pending = [
                row[0]
                for row in c.execute(
                    text("""
SELECT m.id FROM emailmonitor.inbound_messages m
LEFT JOIN LATERAL (SELECT outcome FROM emailmonitor.reply_decisions d
  WHERE d.organization_id=m.organization_id AND d.inbound_message_id=m.id
  ORDER BY attempt DESC LIMIT 1) last ON true
WHERE m.organization_id=:org AND (last.outcome IS NULL OR last.outcome='provider_error')
ORDER BY m.received_at LIMIT :limit
"""),
                    {"org": organization_id, "limit": PENDING_BATCH},
                )
            ]
        result = PendingResult(
            considered=len(pending), decided=0, needs_person=0, provider_errors=0
        )
        for message in pending:
            decision = run_one(session, organization_id, message)
            if decision is None:
                continue
            result.decided += decision.outcome == "decided"
            result.needs_person += decision.outcome == "needs_person"
            result.provider_errors += decision.outcome == "provider_error"
        return result

    return DecisionRunner(run_one, decide_pending)


def decision_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    providers: ProviderFor = lambda organization: None,
    daily_cost_cap: float | None = None,
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}"
    runner = decision_runner(database, audit, providers, daily_cost_cap)
    run_one = runner.one

    def settings_view(c: Connection, org: UUID) -> DecisionSettings:
        row = _settings_row(c, org)
        usage = (
            c.execute(
                text("""SELECT count(*) AS decisions, coalesce(sum(input_tokens),0) AS input_tokens,
coalesce(sum(cost),0) AS cost FROM emailmonitor.reply_decisions
WHERE organization_id=:org AND provider<>'rules' AND decided_at>=date_trunc('month', now())"""),
                {"org": org},
            )
            .mappings()
            .one()
        )
        return DecisionSettings(
            provider="rules" if row is None else row["provider"],
            revision=0 if row is None else int(str(row["revision"])),
            thresholds={} if row is None else dict(row["thresholds"]),
            notice=NOTICE,
            notice_acknowledged_at=None if row is None else row["notice_acknowledged_at"],
            external_available=providers(org) is not None,
            usage_this_month=Usage(
                decisions=int(usage["decisions"]),
                input_tokens=int(usage["input_tokens"]),
                cost=float(usage["cost"]),
            ),
        )

    @router.get(base + "/decision-settings")
    def read_settings(request: Request, organization_id: UUID) -> DecisionSettings:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return settings_view(c, organization_id)

    @router.post(base + "/decision-settings")
    def change_settings(
        request: Request, organization_id: UUID, change: SettingsChange
    ) -> DecisionSettings:
        unknown = set(change.thresholds) - set(BUCKETS)
        if unknown or any(not 0.5 <= v <= 1.0 for v in change.thresholds.values()):
            raise HTTPException(422, "Thresholds are per known bucket, between 0.5 and 1")
        session = csrf(request)
        with database.tenant(session, organization_id, Capability.MANAGE_DECISIONS) as (c, ctx):
            row = _settings_row(c, organization_id)
            revision = 0 if row is None else int(str(row["revision"]))
            if revision != change.expected_revision:
                raise HTTPException(409, "The settings changed; reload them")
            acknowledged = row is not None and row["notice_acknowledged_at"] is not None
            if change.provider == "jev":
                if providers(organization_id) is None:
                    raise HTTPException(
                        409, "No external decision provider is switched on for this deployment"
                    )
                if not (acknowledged or change.acknowledge_notice):
                    raise HTTPException(409, "Acknowledge the external data notice first")
            ack = change.acknowledge_notice and not acknowledged
            values = {
                "org": organization_id,
                "provider": change.provider,
                "thresholds": json.dumps(change.thresholds),
                "actor": ctx.identity_id,
                "ack": ack,
            }
            if row is None:
                c.execute(
                    text("""
INSERT INTO emailmonitor.decision_settings(organization_id,provider,thresholds,updated_by,
notice_acknowledged_by,notice_acknowledged_at)
VALUES(:org,:provider,CAST(:thresholds AS jsonb),:actor,
CASE WHEN :ack THEN CAST(:actor AS uuid) END, CASE WHEN :ack THEN now() END)
"""),
                    values,
                )
            else:
                c.execute(
                    text("""
UPDATE emailmonitor.decision_settings SET provider=:provider,thresholds=CAST(:thresholds AS jsonb),
revision=revision+1,updated_by=:actor,updated_at=now(),
notice_acknowledged_by=CASE WHEN :ack THEN CAST(:actor AS uuid) ELSE notice_acknowledged_by END,
notice_acknowledged_at=CASE WHEN :ack THEN now() ELSE notice_acknowledged_at END
WHERE organization_id=:org
"""),
                    values,
                )
            audit(c, ctx, "decision_settings.changed", organization_id)
            return settings_view(c, organization_id)

    @router.post(base + "/inbox/{message}/decide")
    def decide_one(request: Request, organization_id: UUID, message: UUID) -> StoredDecision:
        session = csrf(request)
        if run_one(session, organization_id, message) is None:
            raise HTTPException(409, "This message already has a decision")
        return history(request, organization_id, message)[0]

    @router.post(base + "/inbox/decide-pending")
    def decide_pending(request: Request, organization_id: UUID) -> PendingResult:
        session = csrf(request)
        return runner.pending(session, organization_id)

    @router.get(base + "/inbox/{message}/decisions")
    def history(request: Request, organization_id: UUID, message: UUID) -> list[StoredDecision]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            rows = [
                StoredDecision.model_validate(dict(row))
                for row in c.execute(
                    text(
                        f"SELECT {DECISION_COLUMNS} FROM emailmonitor.reply_decisions "
                        "WHERE organization_id=:org AND inbound_message_id=:message "
                        "ORDER BY attempt DESC"
                    ),
                    {"org": organization_id, "message": message},
                ).mappings()
            ]
        return rows

    return router
