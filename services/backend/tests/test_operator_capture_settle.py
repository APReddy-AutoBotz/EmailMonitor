"""Capture settling: browser-free bounds of the operator-ui settle wait.

The real-Chromium reproduction of the post-action refresh race lives in
``scripts/isolation/test_operator_capture_settle_chromium.py`` (local only: no CI host
job has Chromium, and the partitioned suite refuses skipped tests).
"""

import asyncio
from typing import Any

import operator_ui_acceptance as guest
import pytest


def test_settle_timeout_on_host_side_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    class HungPage:
        async def evaluate(self, *args: Any) -> bool:
            await asyncio.sleep(3600)
            return True

    monkeypatch.setattr(guest, "CAPTURE_SETTLE_TIMEOUT_MS", 0)
    monkeypatch.setattr(guest, "CAPTURE_SETTLE_HOST_MARGIN_S", 0.05)
    assert asyncio.run(guest.settle_for_capture(HungPage())) is False  # type: ignore[arg-type]


def test_capture_business_always_runs_fixed_capture_after_settle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def settle(page: Any) -> bool:
        calls.append("settle")
        return False

    async def fixed(page: Any, name: str) -> None:
        calls.append("capture:" + name)

    monkeypatch.setattr(guest, "settle_for_capture", settle)
    monkeypatch.setattr(guest, "capture_fixed_crop", fixed)
    asyncio.run(guest.capture_business(object(), "export"))  # type: ignore[arg-type]
    assert calls == ["settle", "capture:export"]
