"""Installed sign-in: loop lag tells a blocked event loop from a slow relay.

The installed operator login has failed on loaded runners with its 10 s budget
cancelled about 11 s late. The browser script now samples how late a 250 ms tick
runs during sign-in and reports the worst value with the login timing.
"""

from __future__ import annotations

import asyncio
import time

import pytest


def test_timing_keeps_the_worst_lag_since_the_login_began() -> None:
    from operator_ui_protocol import LoginTiming

    now = [100.0]
    timing = LoginTiming(clock=lambda: now[0])
    timing.begin()
    assert timing.snapshot().loop_lag_ms is None
    timing.lag(0.004)
    timing.lag(1.25)
    timing.lag(0.010)
    timing.lag(-0.001)  # a tick that ran early counts as on time
    assert timing.snapshot().loop_lag_ms == 1250
    timing.lag(120.0)
    assert timing.snapshot().loop_lag_ms == 60000  # bounded like the other timings
    timing.begin()
    assert timing.snapshot().loop_lag_ms is None


def test_sampler_sees_a_blocking_call() -> None:
    from operator_ui_protocol import LoginTiming, sample_loop_lag

    async def scenario() -> int | None:
        timing = LoginTiming()
        timing.begin()
        sampler = asyncio.create_task(sample_loop_lag(timing, tick=0.02))
        await asyncio.sleep(0.05)
        time.sleep(0.3)  # the kind of call that would delay a timeout's cancellation
        await asyncio.sleep(0.05)
        sampler.cancel()
        await asyncio.gather(sampler, return_exceptions=True)
        return timing.snapshot().loop_lag_ms

    lag = asyncio.run(scenario())
    assert lag is not None and lag >= 200


def test_label_adds_lag_only_when_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    import guest_outcome as guest
    from operator_ui_protocol import LoginTimingTrace

    trace = guest.Trace()
    trace.login = "callback_document"
    trace.login_timing = LoginTimingTrace(total_ms=21400, phase_ms=20800, callback_fulfilled_ms=700)
    monkeypatch.setattr(guest, "_case_trace", trace)
    assert guest.case_login_timing() == "total_21400-phase_20800-fulfilled_700"
    trace.login_timing = LoginTimingTrace(
        total_ms=21400, phase_ms=20800, callback_fulfilled_ms=700, loop_lag_ms=10900
    )
    assert guest.case_login_timing() == "total_21400-phase_20800-fulfilled_700-lag_10900"


def test_browser_script_samples_during_sign_in_and_stops() -> None:
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[3] / "scripts/isolation/installed_operator_browser.py"
    ).read_text(encoding="utf-8")
    start = source.index("lag_sampler = asyncio.create_task(sample_loop_lag(login_timing))")
    assert start < source.index('checkpoint("assets_session")')
    assert "lag_sampler.cancel()" in source[source.rindex("    finally:\n        if lag_sampler") :]
