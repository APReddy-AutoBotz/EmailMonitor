"""Goal-driven job progress (WP-3.1, NR-F01, F09): what a goal job has found so far.

The stop itself is decided in SQL when the next item is claimed (migration
``0036_goal_stops``). This view only reports it: contacts found (accepted and
review-waiting associations, the count the stop uses; with
``count_new_contacts_only`` only addresses not exported or sent to before the job,
migration ``0054_known_contacts``), articles examined, the yield,
the time since the job started (pauses included, as the stop counts it), and a
naive estimate of the time left when the job is still running.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from emailmonitor.progress.models import JobState

ACTIVE = frozenset({"queued", "running", "pausing", "paused"})
StopReason = Literal["quota_exhausted", "target_reached", "time_budget_reached"]
STOP_REASONS: dict[str, StopReason] = {
    "quota_exhausted": "quota_exhausted",
    "target_reached": "target_reached",
    "time_budget_reached": "time_budget_reached",
}


class GoalProgress(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    view_version: Literal["goal-progress-v1"] = "goal-progress-v1"
    organization_id: UUID
    job_id: UUID
    state: JobState
    revision: int = Field(ge=1)
    generation: int = Field(ge=1)
    target_contacts: int | None = Field(default=None, ge=1, le=10000)
    time_budget_minutes: int | None = Field(default=None, ge=1, le=1440)
    contacts_found: int = Field(ge=0, le=5000000)
    articles_examined: int = Field(ge=0, le=10000)
    yield_percent: int | None = Field(default=None, ge=0)
    elapsed_seconds: float | None = Field(default=None, ge=0)
    eta_seconds: float | None = Field(default=None, ge=0)
    stop_reason: StopReason | None = None
    contacts_basis: Literal[
        "accepted_and_review_needed_associations",
        "new_accepted_and_review_needed_associations",
    ] = "accepted_and_review_needed_associations"
    elapsed_includes_pauses: Literal[True] = True


def _bounded(value: object, low: int, high: int) -> int | None:
    return value if type(value) is int and low <= value <= high else None


def project_goal(
    organization: UUID,
    job: UUID,
    state: JobState,
    revision: int,
    generation: int,
    options: dict[str, object],
    contacts_found: int,
    articles_examined: int,
    started_at: datetime | None,
    ended_at: datetime | None,
    now: datetime,
    stop_reason: str | None,
) -> GoalProgress:
    target = _bounded(options.get("target_contacts"), 1, 10000)
    budget = _bounded(options.get("time_budget_minutes"), 1, 1440)
    elapsed: float | None = None
    if started_at is not None:
        end = now if state in ACTIVE or ended_at is None else ended_at
        elapsed = max(0.0, (end - started_at).total_seconds())
    eta: float | None = None
    if state in ACTIVE and elapsed is not None and stop_reason is None:
        estimates: list[float] = []
        if target is not None and 0 < contacts_found < target and elapsed > 0:
            estimates.append((target - contacts_found) * elapsed / contacts_found)
        if budget is not None:
            estimates.append(max(0.0, budget * 60 - elapsed))
        eta = round(min(estimates), 1) if estimates else None
    return GoalProgress(
        organization_id=organization,
        job_id=job,
        state=state,
        revision=revision,
        generation=generation,
        target_contacts=target,
        time_budget_minutes=budget,
        contacts_found=contacts_found,
        articles_examined=articles_examined,
        yield_percent=contacts_found * 100 // articles_examined if articles_examined else None,
        elapsed_seconds=None if elapsed is None else round(elapsed, 1),
        eta_seconds=eta,
        stop_reason=STOP_REASONS.get(stop_reason or ""),
        contacts_basis=(
            "new_accepted_and_review_needed_associations"
            if options.get("count_new_contacts_only") is True
            else "accepted_and_review_needed_associations"
        ),
    )
