"""Saved keyword searches with an optional schedule (WP-3.2, NR-F11; migration 0038).

A member who may acquire sources saves a keyword job request under a name. "Run now"
creates an ordinary draft job from it through the same ledger as the New extraction
form, so planning, approval and start stay where they are. After the first run, the
new job asks only for articles published since the previous run (its
``publication_from`` moves forward to that date; a later saved bound is kept). The
schedule (daily or weekly) is stored with the time the next run is due. When it is
due, the scheduler (document 107) creates the same draft job as "run now"; nothing
here plans, approves or starts a job on its own. SQL repeats the role, tenant and
transition rules in the ``saved_search_guard`` trigger and row-level security.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Connection, text

from emailmonitor.config import Settings
from emailmonitor.jobs.ledger import Ledger, require_journal
from emailmonitor.jobs.models import JobRequest, canonical
from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability

Schedule = Literal["none", "daily", "weekly"]
INTERVALS = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
COLUMNS = (
    "id,organization_id,name,request,schedule,state,created_by,created_at,last_run_at,"
    "last_job_id,next_run_at,row_version"
)


class SavedSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    request: JobRequest
    schedule: Schedule = "none"

    @field_validator("name")
    @classmethod
    def trimmed(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A name is required")
        return value

    @field_validator("request")
    @classmethod
    def keyword_only(cls, value: JobRequest) -> JobRequest:
        if value.input.type != "keyword" or value.reuse is not None:
            raise ValueError("Only keyword searches without retained reuse can be saved")
        return value


class ScheduleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schedule: Schedule
    expected_revision: int = Field(ge=1)


class Archive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)


class SavedSearch(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    request: dict[str, object]
    schedule: Schedule
    state: Literal["active", "archived"]
    created_by: UUID
    created_at: datetime
    last_run_at: datetime | None
    last_job_id: UUID | None
    next_run_at: datetime | None
    row_version: int


def next_run(schedule: str, after: datetime) -> datetime | None:
    interval = INTERVALS.get(schedule)
    return None if interval is None else after + interval


def repeat_request(saved: dict[str, object], last_run_at: datetime | None) -> JobRequest:
    """The saved request, asking only for articles since the previous run."""
    request = JobRequest.model_validate(saved)
    if last_run_at is None:
        return request
    since: date = last_run_at.astimezone(UTC).date()
    filters = request.filters
    start = filters.publication_from
    if start is not None and start >= since:
        return request
    end = filters.publication_to
    if end is not None and end < since:
        # The saved window ends before the previous run: nothing newer can match it.
        raise HTTPException(409, "The saved date range ended before the previous run")
    document = request.model_dump(mode="json", exclude_none=True)
    document["filters"] = {
        # A saved window keeps its date type; otherwise "published" (first publication).
        "publication_date_type": "published",
        **document.get("filters", {}),
        "publication_from": since.isoformat(),
    }
    return JobRequest.model_validate(document)


def _row(c: Connection, org: UUID, saved_id: UUID, lock: bool) -> dict[str, object]:
    row = (
        c.execute(
            text(
                f"SELECT {COLUMNS} FROM emailmonitor.saved_searches "
                "WHERE organization_id=:org AND id=:id" + (" FOR UPDATE" if lock else "")
            ),
            {"org": org, "id": saved_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Saved search not found")
    return dict(row)


def saved_search_runner(
    database: Database,
    settings: Settings,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> Callable[[str, UUID, UUID, Capability, datetime | None], dict[str, object]]:
    """Create the saved search's draft job: "run now" and the scheduler (document 107).

    ``due_at`` is the scheduler's claim: the run happens only while the saved search is
    still active and due at exactly that time, otherwise ``taken`` (409).
    """

    def run(
        session: str,
        organization_id: UUID,
        saved_id: UUID,
        capability: Capability,
        due_at: datetime | None,
    ) -> dict[str, object]:
        with database.tenant(session, organization_id, capability) as (c, _):
            row = _row(c, organization_id, saved_id, False)
        if row["state"] != "active":
            raise HTTPException(409, "Saved search archived")
        if due_at is not None and row["next_run_at"] != due_at:
            raise HTTPException(409, "taken")
        last = row["last_run_at"]
        saved = row["request"]
        if not isinstance(saved, dict):
            raise HTTPException(409, "Saved search request unreadable")
        job_request = repeat_request(saved, last if isinstance(last, datetime) else None)
        # One job per saved search and revision: a retried click returns the same job.
        job = Ledger(database, session, settings).create(
            organization_id,
            job_request,
            f"saved-search:{saved_id}:{row['row_version']}",
            capability,
        )
        with database.tenant(session, organization_id, capability) as (c, ctx):
            current = _row(c, organization_id, saved_id, True)
            if current["row_version"] == row["row_version"]:
                now: datetime = c.execute(text("SELECT now()")).scalar_one()
                c.execute(
                    text("""
UPDATE emailmonitor.saved_searches SET last_run_at=now(),last_job_id=:job,next_run_at=:next
WHERE organization_id=:org AND id=:id
"""),
                    {
                        "org": organization_id,
                        "id": saved_id,
                        "job": job,
                        "next": next_run(str(current["schedule"]), now),
                    },
                )
                audit(c, ctx, "saved_search.run", saved_id)
            elif current["last_job_id"] != job:
                raise HTTPException(409, "Saved search changed; refresh and run again")
        return {"job_id": str(job), "state": "draft", "since": job_request.filters.publication_from}

    return run


def saved_search_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    settings: Settings,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}/saved-searches"

    @router.get(base)
    def listing(request: Request, organization_id: UUID) -> list[SavedSearch]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return [
                SavedSearch.model_validate(dict(row))
                for row in c.execute(
                    text(
                        f"SELECT {COLUMNS} FROM emailmonitor.saved_searches "
                        "WHERE organization_id=:org AND state='active' "
                        "ORDER BY lower(name) LIMIT 200"
                    ),
                    {"org": organization_id},
                ).mappings()
            ]

    @router.post(base, status_code=201)
    def create(request: Request, organization_id: UUID, body: SavedSearchInput) -> SavedSearch:
        saved_id = uuid4()
        stored = canonical(body.request.model_dump(mode="json", exclude_none=True))
        with database.tenant(csrf(request), organization_id, Capability.ACQUIRE_SOURCE) as (
            c,
            ctx,
        ):
            if c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.saved_searches
WHERE organization_id=:org AND state='active' AND lower(name)=lower(:name))"""),
                {"org": organization_id, "name": body.name},
            ).scalar_one():
                raise HTTPException(409, "A saved search with this name already exists")
            require_journal(c, organization_id, body.request)
            now: datetime = c.execute(text("SELECT now()")).scalar_one()
            c.execute(
                text("""
INSERT INTO emailmonitor.saved_searches(id,organization_id,name,request,schedule,state,created_by,
next_run_at) VALUES(:id,:org,:name,CAST(:request AS jsonb),:schedule,'active',:actor,:next)
"""),
                {
                    "id": saved_id,
                    "org": organization_id,
                    "name": body.name,
                    "request": stored,
                    "schedule": body.schedule,
                    "actor": ctx.identity_id,
                    "next": next_run(body.schedule, now),
                },
            )
            audit(c, ctx, "saved_search.created", saved_id)
            return SavedSearch.model_validate(_row(c, organization_id, saved_id, False))

    run_saved = saved_search_runner(database, settings, audit)

    @router.post(base + "/{saved_id}/run", status_code=201)
    def run(request: Request, organization_id: UUID, saved_id: UUID) -> dict[str, object]:
        return run_saved(csrf(request), organization_id, saved_id, Capability.ACQUIRE_SOURCE, None)

    @router.post(base + "/{saved_id}/schedule")
    def reschedule(
        request: Request, organization_id: UUID, saved_id: UUID, body: ScheduleChange
    ) -> SavedSearch:
        with database.tenant(csrf(request), organization_id, Capability.ACQUIRE_SOURCE) as (
            c,
            ctx,
        ):
            row = _row(c, organization_id, saved_id, True)
            if row["row_version"] != body.expected_revision:
                raise HTTPException(409, "Saved search revision conflict")
            if row["state"] != "active":
                raise HTTPException(409, "Saved search archived")
            now: datetime = c.execute(text("SELECT now()")).scalar_one()
            c.execute(
                text("""UPDATE emailmonitor.saved_searches SET schedule=:schedule,next_run_at=:next
WHERE organization_id=:org AND id=:id"""),
                {
                    "org": organization_id,
                    "id": saved_id,
                    "schedule": body.schedule,
                    "next": next_run(body.schedule, now),
                },
            )
            audit(c, ctx, "saved_search.scheduled", saved_id)
            return SavedSearch.model_validate(_row(c, organization_id, saved_id, False))

    @router.post(base + "/{saved_id}/archive")
    def archive(
        request: Request, organization_id: UUID, saved_id: UUID, body: Archive
    ) -> SavedSearch:
        with database.tenant(csrf(request), organization_id, Capability.ACQUIRE_SOURCE) as (
            c,
            ctx,
        ):
            row = _row(c, organization_id, saved_id, True)
            if row["row_version"] != body.expected_revision:
                raise HTTPException(409, "Saved search revision conflict")
            if row["state"] != "active":
                raise HTTPException(409, "Saved search archived")
            c.execute(
                text("""UPDATE emailmonitor.saved_searches SET state='archived',next_run_at=NULL
WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": saved_id},
            )
            audit(c, ctx, "saved_search.archived", saved_id)
            return SavedSearch.model_validate(_row(c, organization_id, saved_id, False))

    return router
