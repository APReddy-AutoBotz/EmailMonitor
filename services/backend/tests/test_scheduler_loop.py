"""The scheduler loop inside the API process (document 107). No database needed."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any

import pytest
from emailmonitor.jobs import schedules
from emailmonitor.jobs.schedules import SchedulerLoop
from emailmonitor.runtime.production_api import ProductionAPI

NOW = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)


def test_a_failed_tick_counts_an_error_and_the_loop_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[datetime] = []

    def run_due(authentication: Any, runner: Any, now: datetime) -> dict[str, int]:
        calls.append(now)
        if len(calls) == 1:
            raise RuntimeError("database unavailable")
        return {"completed": 2}

    monkeypatch.setattr(schedules, "run_due", run_due)
    loop = SchedulerLoop(object(), object(), clock=lambda: NOW)  # type: ignore[arg-type]
    assert loop.tick() == {} and loop.errors == 1
    assert loop.tick() == {"completed": 2} and loop.errors == 1
    assert loop.ticks == 2 and calls == [NOW, NOW]


def test_the_thread_ticks_until_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    ticked = threading.Event()

    def run_due(authentication: Any, runner: Any, now: datetime) -> dict[str, int]:
        ticked.set()
        return {}

    monkeypatch.setattr(schedules, "run_due", run_due)
    loop = SchedulerLoop(object(), object(), interval=1.0)  # type: ignore[arg-type]
    loop.start()
    with pytest.raises(RuntimeError, match="already started"):
        loop.start()
    assert ticked.wait(5)
    loop.stop()
    assert loop._thread is not None and not loop._thread.is_alive()


def test_the_interval_is_bounded() -> None:
    for interval in (0.5, 3601.0):
        with pytest.raises(ValueError, match="Tick interval"):
            SchedulerLoop(object(), object(), interval=interval)  # type: ignore[arg-type]


def test_the_production_api_keeps_the_scheduler_off_by_default() -> None:
    assert ProductionAPI.model_fields["scheduler"].default is False
