"""Manager digest (WP-6.2, NR-M11; migration 0046).

The digest is the dashboard's headline numbers for the last completed period (a day
ending at the chosen UTC hour, or the last full hour) plus the oldest replies still
waiting for a person. It is built from the same ``dashboard.compute`` as the screen,
so the two always agree for the same period. Sending is off by default, needs a
sender (none in any deployment until go-live), goes from the chosen ready mailbox,
and until go-live reaches only the owner's seed addresses: SQL refuses any other.
Each period is sent at most once per recipient. "Send now" sends the last completed
period. Saving enabled settings also keeps the organization's digest schedule in step
(document 107): the scheduler then sends each period as it completes, through the same
``digest_sender`` as "send now", as the tenant's scheduler principal.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Connection, RowMapping, text
from sqlalchemy.exc import DBAPIError

from emailmonitor.jobs.scheduler import Cadence, following
from emailmonitor.monitor.dashboard import Dashboard, MailboxNumbers, compute
from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.campaigns import Sender, build_message

Frequency = Literal["daily", "hourly"]
OLDEST_ITEMS = 5
_ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def period(frequency: Frequency, hour_utc: int, now: datetime) -> tuple[datetime, datetime]:
    """The last completed period at ``now``."""
    now = now.astimezone(UTC)
    if frequency == "hourly":
        end = now.replace(minute=0, second=0, microsecond=0)
        return end - timedelta(hours=1), end
    end = now.replace(hour=hour_utc, minute=0, second=0, microsecond=0)
    if end > now:
        end -= timedelta(days=1)
    return end - timedelta(days=1), end


def _clean(value: str, limit: int) -> str:
    cleaned = " ".join(_CONTROL.sub(" ", value).split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def _hours(seconds: int | None) -> str:
    return "none" if seconds is None else f"{seconds / 3600:.1f} h"


def _line(label: str, n: MailboxNumbers) -> str:
    rate = "n/a" if n.reply_rate is None else f"{n.reply_rate * 100:.1f}%"
    return (
        f"{label}: sent {n.sent}, bounced {n.bounced}, replies {n.replies} (reply rate {rate}), "
        f"answered by a person {n.answered_by_person}, waiting {n.waiting} "
        f"(oldest {_hours(n.oldest_waiting_seconds)}), median first response "
        f"{_hours(n.median_first_response_seconds)}"
    )


def compose(
    board: Dashboard, oldest: list[tuple[str, str, int]], organization: str
) -> tuple[str, str]:
    """Subject and plain-text body. ``oldest`` is (mailbox, subject, age seconds)."""
    subject = (
        f"Reply digest {board.start:%Y-%m-%d %H:%M} to {board.end:%Y-%m-%d %H:%M} UTC: "
        f"{board.totals.replies} replies, {board.totals.waiting} waiting"
    )
    lines = [
        f"Reply digest for {_clean(organization, 100)}",
        f"Period (UTC): {board.start:%Y-%m-%d %H:%M} to {board.end:%Y-%m-%d %H:%M}",
        "",
        _line("All mailboxes", board.totals),
    ]
    if board.totals.buckets:
        lines.append(
            "Buckets: " + ", ".join(f"{k} {v}" for k, v in sorted(board.totals.buckets.items()))
        )
    lines.append("")
    lines += [
        _line(f"{row.journal_name} <{row.address}>", row)
        for row in board.mailboxes
        if row.sent or row.replies or row.bounced or row.waiting
    ]
    if oldest:
        lines += ["", "Oldest replies waiting for a person:"]
        lines += [
            f"- {_hours(age)} · {mailbox} · {_clean(title, 120)}" for mailbox, title, age in oldest
        ]
    lines += ["", "Message subjects are quoted as received; nothing in them was acted on."]
    return subject, "\n".join(lines)


def oldest_waiting(
    c: Connection, org: UUID, limit: int = OLDEST_ITEMS
) -> list[tuple[str, str, int]]:
    return [
        (str(r[0]), str(r[1]), int(r[2]))
        for r in c.execute(
            text("""
SELECT b.address,m.subject,CAST(extract(epoch FROM (now()-a.opened_at)) AS bigint)
FROM emailmonitor.attention_items a
JOIN emailmonitor.inbound_messages m ON m.organization_id=a.organization_id
 AND m.id=a.inbound_message_id
JOIN emailmonitor.mailboxes b ON b.organization_id=m.organization_id AND b.id=m.mailbox_id
WHERE a.organization_id=:org AND a.status='open' ORDER BY a.opened_at, a.id LIMIT :limit
"""),
            {"org": org, "limit": limit},
        )
    ]


class DigestSettings(BaseModel):
    enabled: bool
    frequency: Frequency
    hour_utc: int
    mailbox_id: UUID | None
    recipients: list[str]
    revision: int


class DigestChange(BaseModel):
    expected_revision: int = Field(ge=0)
    enabled: bool = False
    frequency: Frequency = "daily"
    hour_utc: int = Field(default=7, ge=0, le=23)
    mailbox_id: UUID | None = None
    recipients: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("recipients")
    @classmethod
    def typed(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip().lower() for v in values]
        if any(not _ADDRESS.fullmatch(v) or len(v) > 320 for v in cleaned):
            raise ValueError("Enter each recipient address exactly")
        return list(dict.fromkeys(cleaned))


class Preview(BaseModel):
    start: datetime
    end: datetime
    subject: str
    body: str
    totals: MailboxNumbers


class SendOutcome(BaseModel):
    recipient: str
    outcome: Literal["sent", "already_sent", "skipped_not_seed"]


def _settings(c: Connection, org: UUID) -> RowMapping | None:
    return (
        c.execute(
            text("""SELECT enabled,frequency,hour_utc,mailbox_id,recipients,revision
FROM emailmonitor.digest_settings WHERE organization_id=:org"""),
            {"org": org},
        )
        .mappings()
        .first()
    )


def _view(row: RowMapping | None) -> DigestSettings:
    if row is None:
        return DigestSettings(
            enabled=False, frequency="daily", hour_utc=7, mailbox_id=None, recipients=[], revision=0
        )
    return DigestSettings.model_validate(dict(row))


def build(c: Connection, org: UUID, s: DigestSettings, now: datetime) -> Preview:
    start, end = period(s.frequency, s.hour_utc, now)
    board = compute(c, org, start, end, "hour" if s.frequency == "hourly" else "day")
    name = c.execute(
        text("SELECT display_name FROM emailmonitor.organizations WHERE id=:org"),
        {"org": org},
    ).scalar()
    subject, body = compose(board, oldest_waiting(c, org), str(name or ""))
    return Preview(start=start, end=end, subject=subject, body=body, totals=board.totals)


def digest_sender(
    database: Database,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    sender: Sender | None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Callable[[str, UUID, Capability], list[SendOutcome]]:
    """Send the last completed period once per recipient: "send now" and the scheduler."""

    def send(session: str, organization_id: UUID, capability: Capability) -> list[SendOutcome]:
        with database.tenant(session, organization_id, capability) as (c, ctx):
            s = _view(_settings(c, organization_id))
            if not s.enabled:
                raise HTTPException(409, "The digest is switched off")
            if sender is None:
                raise HTTPException(503, "Sending is not switched on for this deployment")
            box = (
                c.execute(
                    text("""SELECT address,display_name,state FROM emailmonitor.mailboxes
WHERE organization_id=:org AND id=:id"""),
                    {"org": organization_id, "id": s.mailbox_id},
                )
                .mappings()
                .one()
            )
            if box["state"] != "ready":
                raise HTTPException(409, "The digest mailbox has not passed its check")
            built = build(c, organization_id, s, clock())
            seeds = {
                str(row[0])
                for row in c.execute(
                    text(
                        "SELECT address FROM emailmonitor.seed_addresses WHERE organization_id=:o"
                    ),
                    {"o": organization_id},
                )
            }
            results: list[SendOutcome] = []
            for recipient in s.recipients:
                if recipient not in seeds:
                    results.append(SendOutcome(recipient=recipient, outcome="skipped_not_seed"))
                    continue
                message = build_message(
                    str(box["address"]),
                    None if box["display_name"] is None else str(box["display_name"]),
                    recipient,
                    built.subject,
                    built.body,
                    clock(),
                )
                try:
                    with c.begin_nested():
                        inserted = c.execute(
                            text("""
INSERT INTO emailmonitor.digest_sends(id,organization_id,period_start,period_end,recipient,
message_id,sent_by) VALUES(:id,:org,:start,:end,:recipient,:message_id,:actor)
ON CONFLICT(organization_id,period_end,recipient) DO NOTHING
"""),
                            {
                                "id": uuid4(),
                                "org": organization_id,
                                "start": built.start,
                                "end": built.end,
                                "recipient": recipient,
                                "message_id": str(message["Message-ID"]),
                                "actor": ctx.identity_id,
                            },
                        ).rowcount
                except DBAPIError as error:
                    raise HTTPException(409, "The recipient is not a seed address") from error
                if not inserted:
                    results.append(SendOutcome(recipient=recipient, outcome="already_sent"))
                    continue
                assert s.mailbox_id is not None
                sender(s.mailbox_id, message)
                results.append(SendOutcome(recipient=recipient, outcome="sent"))
            audit(c, ctx, "digest.sent", organization_id)
            return results

    return send


def next_digest(frequency: Frequency, hour_utc: int, now: datetime) -> datetime:
    """When the next period completes: the top of the hour, or ``hour_utc`` UTC."""
    return following(Cadence(frequency, "UTC", time(hour_utc, 0)), now)


def sync_schedule(
    c: Connection, ctx: TenantContext, org: UUID, s: DigestChange, now: datetime
) -> None:
    """Keep the one digest schedule in step with the settings just saved."""
    rows = (
        c.execute(
            text("""SELECT id,mailbox_id,enabled FROM emailmonitor.schedules
WHERE organization_id=:org AND kind='digest' FOR UPDATE"""),
            {"org": org},
        )
        .mappings()
        .all()
    )
    keep = s.mailbox_id if s.enabled else None
    for row in rows:
        if row["enabled"] and row["mailbox_id"] != keep:
            c.execute(
                text("""UPDATE emailmonitor.schedules SET enabled=false,revision=revision+1,
updated_by=:actor,updated_at=now() WHERE organization_id=:org AND id=:id"""),
                {"org": org, "id": row["id"], "actor": ctx.identity_id},
            )
    if keep is None:
        return
    due = next_digest(s.frequency, s.hour_utc, now)
    same = next((row for row in rows if row["mailbox_id"] == keep), None)
    values = {
        "org": org,
        "mailbox": keep,
        "every": s.frequency,
        "due": due,
        "actor": ctx.identity_id,
    }
    if same is None:
        c.execute(
            text("""INSERT INTO emailmonitor.schedules(organization_id,id,kind,mailbox_id,every,
enabled,next_due_at,created_by,updated_by) VALUES(:org,:id,'digest',:mailbox,:every,true,:due,
:actor,:actor)"""),
            {**values, "id": uuid4()},
        )
    else:
        c.execute(
            text("""UPDATE emailmonitor.schedules SET every=:every,enabled=true,next_due_at=:due,
revision=revision+1,updated_by=:actor,updated_at=now() WHERE organization_id=:org AND id=:id"""),
            {**values, "id": same["id"]},
        )


def digest_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    sender: Sender | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}"

    send = digest_sender(database, audit, sender, clock)

    @router.get(base + "/digest-settings")
    def read(request: Request, organization_id: UUID) -> DigestSettings:
        with database.tenant(token(request), organization_id, Capability.MANAGE_DIGEST) as (c, _):
            return _view(_settings(c, organization_id))

    @router.post(base + "/digest-settings")
    def change(request: Request, organization_id: UUID, update: DigestChange) -> DigestSettings:
        if update.enabled and (update.mailbox_id is None or not update.recipients):
            raise HTTPException(422, "Choose a mailbox and at least one recipient")
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_DIGEST) as (c, ctx):
            current = _view(_settings(c, organization_id))
            if current.revision != update.expected_revision:
                raise HTTPException(409, "The settings changed; reload them")
            values = {
                "org": organization_id,
                "enabled": update.enabled,
                "frequency": update.frequency,
                "hour": update.hour_utc,
                "mailbox": update.mailbox_id,
                "recipients": update.recipients,
                "actor": ctx.identity_id,
            }
            if current.revision == 0:
                c.execute(
                    text("""
INSERT INTO emailmonitor.digest_settings(organization_id,enabled,frequency,hour_utc,mailbox_id,
recipients,updated_by) VALUES(:org,:enabled,:frequency,:hour,:mailbox,:recipients,:actor)
"""),
                    values,
                )
            else:
                c.execute(
                    text("""
UPDATE emailmonitor.digest_settings SET enabled=:enabled,frequency=:frequency,hour_utc=:hour,
mailbox_id=:mailbox,recipients=:recipients,revision=revision+1,updated_by=:actor,updated_at=now()
WHERE organization_id=:org
"""),
                    values,
                )
            sync_schedule(c, ctx, organization_id, update, clock())
            audit(c, ctx, "digest.settings_changed", organization_id)
            return _view(_settings(c, organization_id))

    @router.get(base + "/digest/preview")
    def preview(request: Request, organization_id: UUID) -> Preview:
        with database.tenant(token(request), organization_id, Capability.MANAGE_DIGEST) as (c, _):
            return build(c, organization_id, _view(_settings(c, organization_id)), clock())

    @router.post(base + "/digest/send-now")
    def send_now(request: Request, organization_id: UUID) -> list[SendOutcome]:
        return send(csrf(request), organization_id, Capability.MANAGE_DIGEST)

    return router
