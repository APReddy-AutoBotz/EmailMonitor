"""Scheduler skeleton: cadences and the per-tick plan (document 107; WP-3.2, WP-5.1, WP-6.2).

Pure logic, no database and no authority. It answers two questions for the future
scheduler service:

* **When is a schedule next due?** ``next_due`` works in the schedule's own time
  zone, so "daily at 07:00" stays at 07:00 local across daylight-saving changes. It
  never backfills: after downtime, a schedule that missed several runs is due once,
  now, and then returns to its cadence.
* **What runs in this tick?** ``plan`` takes the due items and returns a bounded,
  fair batch: at most ``per_tenant`` items per organization, at most ``limit`` in
  total, oldest first, so one busy tenant cannot starve the others.

Running an item needs a tenant session that no human holds. That is the service
identity designed in document 107, and it is deliberately not built here:
``UnwiredRunner`` refuses every item.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

Kind = Literal["inbox_check", "decide_pending", "acknowledge_pending", "digest", "saved_search"]
Every = Literal["10_minutes", "hourly", "daily", "weekly"]
KINDS: tuple[Kind, ...] = (
    "inbox_check",
    "decide_pending",
    "acknowledge_pending",
    "digest",
    "saved_search",
)
# The cadences each kind may use (NR-D03, NR-M01, NR-M11, NR-F11).
ALLOWED: dict[Kind, frozenset[Every]] = {
    "inbox_check": frozenset({"10_minutes", "hourly"}),
    "decide_pending": frozenset({"10_minutes", "hourly"}),
    "acknowledge_pending": frozenset({"10_minutes", "hourly"}),
    "digest": frozenset({"hourly", "daily"}),
    "saved_search": frozenset({"daily", "weekly"}),
}
INTERVAL = {"10_minutes": timedelta(minutes=10), "hourly": timedelta(hours=1)}


@dataclass(frozen=True)
class Cadence:
    every: Every
    zone: str = "UTC"
    at: time = time(7, 0)  # daily and weekly only
    weekday: int = 0  # weekly only; Monday is 0

    def __post_init__(self) -> None:
        ZoneInfo(self.zone)  # raises for an unknown zone
        if not 0 <= self.weekday <= 6:
            raise ValueError("weekday is 0 (Monday) to 6 (Sunday)")
        if self.at.tzinfo is not None or self.at.second or self.at.microsecond:
            raise ValueError("at is a local wall time in whole minutes")


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("Timezone-aware times required")
    return moment.astimezone(UTC)


def _local(day: datetime, at: time, zone: ZoneInfo) -> datetime:
    """``at`` on ``day``'s date in ``zone``; a wall time skipped by DST moves forward."""
    naive = datetime.combine(day.date(), at)
    candidate = naive.replace(tzinfo=zone)
    # A time inside a spring-forward gap does not round-trip; use the instant after.
    if candidate.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != naive:
        candidate = (naive + timedelta(hours=1)).replace(tzinfo=zone)
    return candidate.astimezone(UTC)


def following(cadence: Cadence, after: datetime) -> datetime:
    """The first scheduled instant strictly after ``after``."""
    after = _aware(after)
    if cadence.every in INTERVAL:
        step = INTERVAL[cadence.every]
        epoch = datetime(2000, 1, 3, tzinfo=UTC)  # a Monday; slots align to it
        slots = (after - epoch) // step + 1
        return epoch + slots * step
    zone = ZoneInfo(cadence.zone)
    local = after.astimezone(zone)
    for offset in range(0, 15):
        day = local + timedelta(days=offset)
        if cadence.every == "weekly" and day.weekday() != cadence.weekday:
            continue
        instant = _local(day, cadence.at, zone)
        if instant > after:
            return instant
    raise AssertionError("unreachable: a weekly slot exists within 15 days")


def next_due(cadence: Cadence, last_run: datetime | None, now: datetime) -> datetime:
    """When the schedule is next due. A missed run is due now, once, never backfilled."""
    now = _aware(now)
    if last_run is None:
        return following(cadence, now)
    due = following(cadence, _aware(last_run))
    return now if due <= now else due


@dataclass(frozen=True, order=True)
class Due:
    due_at: datetime
    organization: UUID
    kind: Kind
    target: UUID  # the schedule row: a mailbox, digest setting or saved search


def plan(items: Iterable[Due], now: datetime, limit: int = 50, per_tenant: int = 5) -> list[Due]:
    """A bounded, fair batch of due items for one tick, oldest first."""
    if not 1 <= per_tenant <= limit <= 1000:
        raise ValueError("1 <= per_tenant <= limit <= 1000")
    now = _aware(now)
    taken: Counter[UUID] = Counter()
    seen: set[tuple[UUID, str, UUID]] = set()
    batch: list[Due] = []
    for item in sorted(items):
        if _aware(item.due_at) > now or item.kind not in KINDS:
            continue
        key = (item.organization, item.kind, item.target)
        if key in seen or taken[item.organization] >= per_tenant:
            continue
        seen.add(key)
        taken[item.organization] += 1
        batch.append(item)
        if len(batch) == limit:
            break
    return batch


class ScheduledRunner(Protocol):
    def run(self, item: Due) -> str: ...


class NotWired(Exception):
    """Scheduled work needs the service identity of document 107, not built yet."""


@dataclass(frozen=True)
class UnwiredRunner:
    def run(self, item: Due) -> str:
        raise NotWired(item.kind)


def run_tick(runner: ScheduledRunner, batch: Sequence[Due]) -> dict[str, int]:
    """Runs a planned batch; one item's failure never stops the others."""
    outcomes: Counter[str] = Counter()
    for item in batch:
        try:
            outcomes[runner.run(item)] += 1
        except NotWired:
            outcomes["not_wired"] += 1
        except Exception:  # noqa: BLE001 - counted, never raised into the tick
            outcomes["failed"] += 1
    return dict(sorted(outcomes.items()))
