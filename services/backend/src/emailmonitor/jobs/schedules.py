"""Schedules and the scheduler's own identity (document 107; owner decisions S1 to S3).

A person turns a schedule on or off: an owner or admin, through the routes below. The
scheduler only runs what is due. Each tenant has one scheduler service principal
(migration 0051), provisioned by the deployment. For every due item the runner asks
the authentication pool for a session of that principal, bound to one organization
and valid for 5 minutes, and runs the same steps as the manual routes with it: "check
now" for the mailbox, then the pending reply decisions, then the acknowledgements
where the deployment and a rule switch them on. The database names the scheduler as
the actor of every row and audit event it writes, and its role can write nothing
else. It never sends campaign mail (S2). Inbox checks run every 10 minutes by
default, and a schedule is off until a person enables it (S3).
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from emailmonitor.jobs.scheduler import Cadence, Due, following, plan, run_tick
from emailmonitor.monitor.actions import AckResult
from emailmonitor.monitor.decision_routes import DecisionRunner
from emailmonitor.monitor.digest import SendOutcome
from emailmonitor.monitor.inbox import CheckResult
from emailmonitor.organizations.database import (
    AuthenticationDatabase,
    Database,
    TenantContext,
    digest,
)
from emailmonitor.organizations.roles import Capability

Every = Literal["10_minutes", "hourly"]
DEFAULT_EVERY: Every = "10_minutes"  # S3 (NR-M01)
COLUMNS = (
    "id,kind,mailbox_id,every,enabled,next_due_at,last_run_at,last_outcome,revision,updated_at"
)


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mailbox_id: UUID
    every: Every = DEFAULT_EVERY
    enabled: bool
    expected_revision: int = Field(ge=0)


class Schedule(BaseModel):
    id: UUID
    kind: Literal["inbox_check"]
    mailbox_id: UUID
    every: Every
    enabled: bool
    next_due_at: datetime | None
    last_run_at: datetime | None
    last_outcome: str | None
    revision: int
    updated_at: datetime


def audit(c: Connection, ctx: TenantContext, action: str, resource: UUID) -> None:
    c.execute(
        text("""INSERT INTO emailmonitor.audit_events
(organization_id,id,actor_id,action,resource_id) VALUES(:org,:id,:actor,:action,:resource)"""),
        {
            "org": ctx.organization_id,
            "id": uuid4(),
            "actor": ctx.identity_id,
            "action": action,
            "resource": resource,
        },
    )


def schedule_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}/schedules"

    def listing(c: Connection, org: UUID) -> list[Schedule]:
        return [
            Schedule.model_validate(dict(row))
            for row in c.execute(
                text(
                    f"SELECT {COLUMNS} FROM emailmonitor.schedules "
                    "WHERE organization_id=:org AND kind='inbox_check' ORDER BY mailbox_id"
                ),
                {"org": org},
            ).mappings()
        ]

    @router.get(base)
    def read(request: Request, organization_id: UUID) -> list[Schedule]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return listing(c, organization_id)

    @router.post(base)
    def change(request: Request, organization_id: UUID, body: ScheduleInput) -> list[Schedule]:
        session = csrf(request)
        with database.tenant(session, organization_id, Capability.MANAGE_SCHEDULES) as (c, ctx):
            if (
                c.execute(
                    text("""SELECT 1 FROM emailmonitor.mailboxes
WHERE organization_id=:org AND id=:id"""),
                    {"org": organization_id, "id": body.mailbox_id},
                ).first()
                is None
            ):
                raise HTTPException(404, "Mailbox not found")
            current = (
                c.execute(
                    text("""SELECT id,revision FROM emailmonitor.schedules
WHERE organization_id=:org AND kind='inbox_check' AND mailbox_id=:mailbox FOR UPDATE"""),
                    {"org": organization_id, "mailbox": body.mailbox_id},
                )
                .mappings()
                .first()
            )
            revision = 0 if current is None else int(current["revision"])
            if revision != body.expected_revision:
                raise HTTPException(409, "The schedule changed; reload it")
            values = {
                "org": organization_id,
                "mailbox": body.mailbox_id,
                "every": body.every,
                "enabled": body.enabled,
                # The first run is the next slot after now; a disabled schedule has none.
                "due": following(Cadence(body.every), clock()) if body.enabled else None,
                "actor": ctx.identity_id,
            }
            if current is None:
                schedule = uuid4()
                c.execute(
                    text("""INSERT INTO emailmonitor.schedules(organization_id,id,kind,mailbox_id,
every,enabled,next_due_at,created_by,updated_by)
VALUES(:org,:id,'inbox_check',:mailbox,:every,:enabled,:due,:actor,:actor)"""),
                    {**values, "id": schedule},
                )
            else:
                schedule = UUID(str(current["id"]))
                c.execute(
                    text("""UPDATE emailmonitor.schedules SET every=:every,enabled=:enabled,
next_due_at=:due,revision=revision+1,updated_by=:actor,updated_at=now()
WHERE organization_id=:org AND id=:id"""),
                    {**values, "id": schedule},
                )
            audit(c, ctx, "schedule.changed", schedule)
            return listing(c, organization_id)

    return router


def due_items(authentication: AuthenticationDatabase, limit: int = 1000) -> list[Due]:
    """Due schedules across tenants: identifiers and due times only."""
    with authentication.transaction() as c:
        return [
            Due(row["next_due_at"], row["organization_id"], row["kind"], row["schedule_id"])
            for row in c.execute(
                text("SELECT * FROM emailmonitor.due_schedules(:limit)"), {"limit": limit}
            ).mappings()
        ]


@dataclass(frozen=True)
class SchedulerRunner:
    """Runs one due schedule as that tenant's scheduler principal."""

    authentication: AuthenticationDatabase
    database: Database
    check_mailbox: Callable[[str, UUID, UUID], CheckResult]
    decisions: DecisionRunner
    acknowledge: Callable[[str, UUID], AckResult] | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    # WP-6.2: the manager digest, sent like "send now" (``monitor.digest.digest_sender``).
    send_digest: Callable[[str, UUID, Capability], list[SendOutcome]] | None = None
    # WP-3.2: a due saved search's draft job, as "run now" creates it.
    run_saved_search: (
        Callable[[str, UUID, UUID, Capability, datetime | None], dict[str, object]] | None
    ) = None

    @contextmanager
    def session(self, organization: UUID) -> Iterator[str]:
        value = secrets.token_urlsafe(32)
        with self.authentication.transaction() as c:
            c.execute(
                text("SELECT emailmonitor.establish_scheduler_session(:org,:token,:csrf)"),
                {
                    "org": organization,
                    "token": digest(value),
                    "csrf": digest(secrets.token_urlsafe(32)),
                },
            )
        try:
            yield value
        finally:
            with self.database.transaction() as c:
                c.execute(
                    text("SELECT emailmonitor.revoke_session(:token)"), {"token": digest(value)}
                )

    def run(self, item: Due) -> str:
        if item.kind == "saved_search":
            return self.saved_search(item)
        if item.kind not in ("inbox_check", "digest"):
            return "unsupported"
        capability = (
            Capability.CHECK_INBOX if item.kind == "inbox_check" else Capability.SEND_DIGEST
        )
        with self.session(item.organization) as session:
            with self.database.tenant(session, item.organization, capability) as (c, _):
                row = (
                    c.execute(
                        text("""SELECT mailbox_id,every,next_due_at FROM emailmonitor.schedules
WHERE organization_id=:org AND id=:id AND enabled AND next_due_at<=now() FOR UPDATE"""),
                        {"org": item.organization, "id": item.target},
                    )
                    .mappings()
                    .first()
                )
                if row is None or row["next_due_at"] != item.due_at:
                    return "taken"  # disabled, changed or run by another tick meanwhile
                # Claimed: the next slot is set before running, so a crash never repeats
                # a run, and a long outage is caught up once, not backfilled.
                cadence = Cadence(row["every"])
                if item.kind == "digest":
                    hour = c.execute(
                        text("""SELECT hour_utc FROM emailmonitor.digest_settings
WHERE organization_id=:org"""),
                        {"org": item.organization},
                    ).scalar()
                    cadence = Cadence(row["every"], "UTC", time(int(hour or 0), 0))
                c.execute(
                    text("""UPDATE emailmonitor.schedules SET next_due_at=:next,last_run_at=now()
WHERE organization_id=:org AND id=:id"""),
                    {
                        "org": item.organization,
                        "id": item.target,
                        "next": following(cadence, self.clock()),
                    },
                )
            outcome = (
                self.steps(session, item.organization, UUID(str(row["mailbox_id"])))
                if item.kind == "inbox_check"
                else self.digest(session, item.organization)
            )
            with self.database.tenant(session, item.organization, capability) as (c, ctx):
                c.execute(
                    text("""UPDATE emailmonitor.schedules SET last_outcome=:outcome
WHERE organization_id=:org AND id=:id"""),
                    {"org": item.organization, "id": item.target, "outcome": outcome},
                )
                audit(c, ctx, "schedule.ran", item.target)
            return outcome

    def steps(self, session: str, organization: UUID, mailbox: UUID) -> str:
        try:
            self.check_mailbox(session, organization, mailbox)
        except HTTPException as error:
            return {
                404: "mailbox_missing",
                409: "mailbox_not_ready",
                503: "reading_off",
            }.get(error.status_code, "check_refused")
        self.decisions.pending(session, organization)
        if self.acknowledge is not None:
            try:
                self.acknowledge(session, organization)
            except HTTPException:
                pass  # acknowledgements are off for this deployment
        return "completed"

    def saved_search(self, item: Due) -> str:
        """Create the draft job; the saved search itself records the run and next due."""
        if self.run_saved_search is None:
            return "unsupported"
        with self.session(item.organization) as session:
            try:
                self.run_saved_search(
                    session,
                    item.organization,
                    item.target,
                    Capability.RUN_SAVED_SEARCH,
                    item.due_at,
                )
                outcome = "draft_created"
            except HTTPException as error:
                if error.status_code == 409 and error.detail == "taken":
                    return "taken"
                outcome = {409: "saved_search_refused", 404: "saved_search_missing"}.get(
                    error.status_code, "saved_search_refused"
                )
            with self.database.tenant(session, item.organization, Capability.RUN_SAVED_SEARCH) as (
                c,
                ctx,
            ):
                audit(c, ctx, "schedule.ran", item.target)
            return outcome

    def digest(self, session: str, organization: UUID) -> str:
        if self.send_digest is None:
            return "sending_off"
        try:
            results = self.send_digest(session, organization, Capability.SEND_DIGEST)
        except HTTPException as error:
            return {409: "digest_not_ready", 503: "sending_off"}.get(
                error.status_code, "digest_refused"
            )
        outcomes = {result.outcome for result in results}
        for outcome in ("sent", "already_sent", "skipped_not_seed"):
            if outcome in outcomes:
                return outcome
        return "no_recipients"


def run_due(
    authentication: AuthenticationDatabase,
    runner: SchedulerRunner,
    now: datetime,
    limit: int = 50,
    per_tenant: int = 5,
) -> dict[str, int]:
    """One tick: a fair, bounded batch of what is due, each item on its own."""
    return run_tick(runner, plan(due_items(authentication), now, limit, per_tenant))


class SchedulerLoop:
    """Run ``run_due`` once a minute on a daemon thread, off unless configured.

    The API process owns it, so the scheduler uses exactly the composition (pools,
    providers and switches) the manual routes use. Ticks never overlap; a failed tick
    only counts an error and the next minute tries again. ``stop`` waits for the
    current tick, so a shutdown never cuts a run in half.
    """

    def __init__(
        self,
        authentication: AuthenticationDatabase,
        runner: SchedulerRunner,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        interval: float = 60.0,
    ) -> None:
        if not 1.0 <= interval <= 3600.0:
            raise ValueError("Tick interval is 1 second to 1 hour")
        self.authentication = authentication
        self.runner = runner
        self.clock = clock
        self.interval = interval
        self.ticks = 0
        self.errors = 0
        self.last: dict[str, int] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> dict[str, int]:
        try:
            self.last = run_due(self.authentication, self.runner, self.clock())
        except Exception:
            # Fixed count only: never a URL, a statement or a tenant's data in a log.
            self.errors += 1
            self.last = {}
        self.ticks += 1
        return self.last

    def _run(self) -> None:
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self.interval)

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("Scheduler loop already started")
        self._thread = threading.Thread(
            target=self._run, name="emailmonitor-scheduler", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 30.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
