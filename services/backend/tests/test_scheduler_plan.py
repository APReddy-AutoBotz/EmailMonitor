"""Scheduler skeleton (document 107): cadences, no backfill, DST and fair ticks."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfoNotFoundError

import pytest
from emailmonitor.jobs.scheduler import (
    ALLOWED,
    Cadence,
    Due,
    NotWired,
    UnwiredRunner,
    following,
    next_due,
    plan,
    run_tick,
)

T0 = datetime(2026, 12, 10, 12, 3, tzinfo=UTC)


def test_interval_cadences_align_to_fixed_slots() -> None:
    ten = Cadence("10_minutes")
    assert following(ten, T0) == datetime(2026, 12, 10, 12, 10, tzinfo=UTC)
    assert following(ten, datetime(2026, 12, 10, 12, 10, tzinfo=UTC)) == datetime(
        2026, 12, 10, 12, 20, tzinfo=UTC
    )
    assert following(Cadence("hourly"), T0) == datetime(2026, 12, 10, 13, 0, tzinfo=UTC)


def test_daily_and_weekly_follow_local_wall_time() -> None:
    kolkata = Cadence("daily", "Asia/Kolkata", time(7, 0))
    # 12:03 UTC is 17:33 IST, so the next 07:00 IST is tomorrow at 01:30 UTC.
    assert following(kolkata, T0) == datetime(2026, 12, 11, 1, 30, tzinfo=UTC)
    monday = Cadence("weekly", "Europe/London", time(9, 30), weekday=0)
    assert following(monday, T0) == datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
    # Across the March change in London, 09:30 local stays 09:30 local.
    before = following(monday, datetime(2027, 3, 22, 10, 0, tzinfo=UTC))
    assert before == datetime(2027, 3, 29, 8, 30, tzinfo=UTC)


def test_a_wall_time_skipped_by_dst_runs_just_after() -> None:
    # 02:30 does not exist in New York on 14 March 2027.
    early = Cadence("daily", "America/New_York", time(2, 30))
    due = following(early, datetime(2027, 3, 14, 5, 0, tzinfo=UTC))
    assert due == datetime(2027, 3, 14, 7, 30, tzinfo=UTC)  # 03:30 EDT


def test_missed_runs_are_due_once_and_never_backfilled() -> None:
    hourly = Cadence("hourly")
    last = T0 - timedelta(days=3)
    assert next_due(hourly, last, T0) == T0
    assert next_due(hourly, T0, T0) == datetime(2026, 12, 10, 13, 0, tzinfo=UTC)
    assert next_due(hourly, None, T0) == datetime(2026, 12, 10, 13, 0, tzinfo=UTC)
    with pytest.raises(ValueError):
        next_due(hourly, None, datetime(2026, 12, 10))


def test_cadence_validation_and_allowed_kinds() -> None:
    with pytest.raises(ZoneInfoNotFoundError):
        Cadence("daily", "Mars/Olympus")
    with pytest.raises(ValueError):
        Cadence("weekly", weekday=7)
    with pytest.raises(ValueError):
        Cadence("daily", at=time(7, 0, 30))
    assert "10_minutes" not in ALLOWED["saved_search"]
    assert "weekly" not in ALLOWED["inbox_check"]


def test_plan_is_bounded_fair_oldest_first_and_deduplicated() -> None:
    busy, quiet = uuid4(), uuid4()
    box = uuid4()
    items = [Due(T0 - timedelta(minutes=60 - n), busy, "inbox_check", uuid4()) for n in range(20)]
    items.append(Due(T0 - timedelta(minutes=1), quiet, "digest", uuid4()))
    items.append(Due(T0 + timedelta(minutes=1), quiet, "digest", uuid4()))  # not due
    items += [Due(T0 - timedelta(minutes=2), quiet, "inbox_check", box)] * 3  # duplicates
    batch = plan(items, T0, limit=10, per_tenant=5)
    assert [i.organization for i in batch].count(busy) == 5
    assert [i.organization for i in batch].count(quiet) == 2
    assert batch == sorted(batch)
    assert all(i.due_at <= T0 for i in batch)
    with pytest.raises(ValueError):
        plan(items, T0, limit=3, per_tenant=5)


def test_unwired_runner_refuses_and_a_tick_never_stops() -> None:
    org = uuid4()
    batch = [Due(T0, org, "inbox_check", uuid4()), Due(T0, org, "digest", uuid4())]
    with pytest.raises(NotWired):
        UnwiredRunner().run(batch[0])
    assert run_tick(UnwiredRunner(), batch) == {"not_wired": 2}

    class Flaky:
        def run(self, item: Due) -> str:
            if item.kind == "digest":
                raise RuntimeError("boom")
            return "ran"

    assert run_tick(Flaky(), batch) == {"failed": 1, "ran": 1}
