"""The operator UI journey keeps headroom under its relay request budget.

CI runs of the core journey used 503 to 509 relayed requests against a former
cap of 512, so ordinary refetch timing pushed some runs over the cap. These
checks keep one shared budget across guest, host relay and receipt validators,
and keep that budget well above the last measured journey size.
"""

import re
from pathlib import Path

import operator_ui_acceptance as acceptance
import operator_ui_protocol as protocol
import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[3] / "scripts" / "isolation"
MEASURED_CORE_JOURNEY = 509


def test_budget_keeps_headroom_over_measured_journey() -> None:
    assert protocol.UI_REQUEST_CAP >= 2 * MEASURED_CORE_JOURNEY


@pytest.mark.parametrize(
    "name",
    ["operator_ui_acceptance.py", "run_operator_ui_acceptance.py", "operator_ui_protocol.py"],
)
def test_no_literal_request_cap_remains(name: str) -> None:
    text = (ROOT / name).read_text()
    assert not re.search(r"identifier\s*[<>]=?\s*512\b", text)
    assert "count <= 512" not in text
    assert "le=512" not in text


def test_request_frame_accepts_budget_and_refuses_beyond() -> None:
    frame = {
        "kind": "request",
        "url": "https://app.example.test/api/v1/session",
        "method": "GET",
        "headers": {},
    }
    protocol.RequestFrame.model_validate({**frame, "identifier": protocol.UI_REQUEST_CAP})
    with pytest.raises(ValidationError):
        protocol.RequestFrame.model_validate({**frame, "identifier": protocol.UI_REQUEST_CAP + 1})


def test_held_replay_outlasts_the_work_done_while_it_is_held() -> None:
    """An expired hold drops the replay, so the page could never re-render."""
    assert 2 * acceptance.RPC_DEADLINE < acceptance.REPLAY_HOLD_DEADLINE < 30
    text = (ROOT / "operator_ui_acceptance.py").read_text()
    assert "asyncio.wait_for(hold.wait(), timeout=REPLAY_HOLD_DEADLINE)" in text
