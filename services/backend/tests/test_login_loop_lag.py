"""Installed sign-in: loop lag tells a blocked event loop from a slow relay.

The installed operator login has failed on loaded runners with its 10 s budget
cancelled about 11 s late. The browser script now samples how late a 250 ms tick
runs during sign-in and reports the worst value with the login timing.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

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


def test_cgroup_pressure_reads_avg10_and_ignores_missing_files(tmp_path: Any) -> None:
    from operator_ui_protocol import LoginTiming, cgroup_pressure

    assert cgroup_pressure(tmp_path) == {}
    (tmp_path / "cpu.pressure").write_text(
        "some avg10=37.52 avg60=10.00 avg300=2.00 total=123\n"
        "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n",
        encoding="ascii",
    )
    (tmp_path / "memory.pressure").write_text(
        "some avg10=81.90 avg60=20.00 avg300=4.00 total=9\n"
        "full avg10=64.10 avg60=15.00 avg300=3.00 total=8\n",
        encoding="ascii",
    )
    values = cgroup_pressure(tmp_path)
    assert values == {"cpu_pressure_pct": 37, "memory_pressure_pct": 81, "memory_full_pct": 64}
    (tmp_path / "memory.pressure").write_text("some avg10=oops\n", encoding="ascii")
    assert cgroup_pressure(tmp_path) == {"cpu_pressure_pct": 37}

    timing = LoginTiming(clock=lambda: 1.0, pressure=lambda: values)
    timing.begin()
    trace = timing.snapshot()
    assert (trace.cpu_pressure_pct, trace.memory_pressure_pct, trace.memory_full_pct) == (
        37,
        81,
        64,
    )


def test_label_adds_pressure_when_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    import guest_outcome as guest
    from operator_ui_protocol import LoginTimingTrace

    trace = guest.Trace()
    trace.login = "callback_document"
    trace.login_timing = LoginTimingTrace(
        total_ms=17945,
        phase_ms=14115,
        callback_fulfilled_ms=541,
        loop_lag_ms=10349,
        cpu_pressure_pct=12,
        memory_pressure_pct=88,
        memory_full_pct=70,
    )
    monkeypatch.setattr(guest, "_case_trace", trace)
    assert guest.case_login_timing() == (
        "total_17945-phase_14115-fulfilled_541-lag_10349-cpu_12-mem_88-memfull_70"
    )


def test_cgroup_pids_reads_count_peak_and_refusals(tmp_path: Any) -> None:
    from operator_ui_protocol import LoginTiming, cgroup_limits, cgroup_pids

    assert cgroup_pids(tmp_path) == {}
    (tmp_path / "pids.current").write_text("117\n", encoding="ascii")
    (tmp_path / "pids.peak").write_text("128\n", encoding="ascii")
    (tmp_path / "pids.events").write_text("max 3\n", encoding="ascii")
    (tmp_path / "cpu.pressure").write_text("some avg10=4.00 avg60=0 avg300=0 total=1\n")
    assert cgroup_pids(tmp_path) == {"pids_current": 117, "pids_peak": 128, "pids_limit_hits": 3}
    values = cgroup_limits(tmp_path)
    assert values == {
        "cpu_pressure_pct": 4,
        "pids_current": 117,
        "pids_peak": 128,
        "pids_limit_hits": 3,
    }
    # Older kernels have no pids.peak; unreadable values are left out.
    (tmp_path / "pids.peak").unlink()
    (tmp_path / "pids.events").write_text("max oops\n", encoding="ascii")
    assert cgroup_pids(tmp_path) == {"pids_current": 117}

    timing = LoginTiming(clock=lambda: 1.0, pressure=lambda: values)
    timing.begin()
    trace = timing.snapshot()
    assert (trace.pids_current, trace.pids_peak, trace.pids_limit_hits) == (117, 128, 3)


def test_label_adds_task_counts_when_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    import guest_outcome as guest
    from operator_ui_protocol import LoginTimingTrace

    trace = guest.Trace()
    trace.login = "callback_document"
    trace.login_timing = LoginTimingTrace(
        total_ms=15181,
        phase_ms=14702,
        callback_fulfilled_ms=568,
        loop_lag_ms=2,
        cpu_pressure_pct=3,
        pids_current=121,
        pids_peak=128,
        pids_limit_hits=2,
    )
    monkeypatch.setattr(guest, "_case_trace", trace)
    assert guest.case_login_timing() == (
        "total_15181-phase_14702-fulfilled_568-lag_2-cpu_3-pids_121-pidspeak_128-pidsmax_2"
    )


def test_browser_script_reports_task_counts_with_pressure() -> None:
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[3] / "scripts/isolation/installed_operator_browser.py"
    ).read_text(encoding="utf-8")
    assert "LoginTiming(pressure=cgroup_limits)" in source


def test_settle_tasks_waits_for_a_steady_count_and_never_longer_than_its_limit(
    monkeypatch: Any,
) -> None:
    import operator_ui_protocol as protocol

    counts = iter([120, 118, 110])
    reads: list[int] = []

    def falling(_root: Any = None) -> dict[str, int]:
        reads.append(next(counts, 105))
        return {"pids_current": reads[-1]}

    monkeypatch.setattr(protocol, "cgroup_pids", falling)
    monkeypatch.setattr(protocol, "TASK_SETTLE_QUIET_S", 0.1)
    asyncio.run(protocol.settle_tasks())
    assert reads[:4] == [120, 118, 110, 105] and reads[-2:] == [105, 105]

    changing = iter(range(1000))
    monkeypatch.setattr(
        protocol, "cgroup_pids", lambda _root=None: {"pids_current": next(changing)}
    )
    monkeypatch.setattr(protocol, "TASK_SETTLE_LIMIT_S", 0.2)
    asyncio.run(asyncio.wait_for(protocol.settle_tasks(), timeout=2))

    monkeypatch.setattr(protocol, "cgroup_pids", lambda _root=None: {})
    asyncio.run(asyncio.wait_for(protocol.settle_tasks(), timeout=0.1))
