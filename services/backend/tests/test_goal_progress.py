"""Goal progress view (WP-3.1): pure projection and committed contract."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from emailmonitor.progress.goal import GoalProgress, project_goal
from jsonschema import Draft202012Validator, FormatChecker

ORG = UUID("00000000-0000-4000-8000-000000000001")
JOB = UUID("00000000-0000-4000-8000-000000000002")
START = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def goal(**changes: object) -> GoalProgress:
    values: dict[str, object] = {
        "state": "running",
        "options": {"target_contacts": 100, "time_budget_minutes": 30},
        "found": 25,
        "examined": 40,
        "started": START,
        "ended": None,
        "now": START + timedelta(minutes=5),
        "stop": None,
    }
    values.update(changes)
    return project_goal(
        ORG,
        JOB,
        values["state"],  # type: ignore[arg-type]
        4,
        1,
        values["options"],  # type: ignore[arg-type]
        values["found"],  # type: ignore[arg-type]
        values["examined"],  # type: ignore[arg-type]
        values["started"],  # type: ignore[arg-type]
        values["ended"],  # type: ignore[arg-type]
        values["now"],  # type: ignore[arg-type]
        values["stop"],  # type: ignore[arg-type]
    )


def test_running_goal_reports_yield_and_the_nearer_estimate() -> None:
    result = goal()
    assert (result.contacts_found, result.articles_examined, result.yield_percent) == (25, 40, 62)
    assert result.elapsed_seconds == 300.0
    # 75 more contacts at 5 per minute is 900 s; the budget leaves 1500 s; the nearer wins.
    assert result.eta_seconds == 900.0
    assert goal(options={"target_contacts": 100, "time_budget_minutes": 10}).eta_seconds == 300.0


def test_estimate_only_while_active_and_without_a_stop() -> None:
    assert goal(found=0, options={"target_contacts": 5}).eta_seconds is None
    assert goal(options={}).eta_seconds is None
    assert goal(stop="target_reached").eta_seconds is None
    ended = START + timedelta(minutes=7)
    done = goal(state="completed_partial", ended=ended, stop="target_reached")
    assert done.eta_seconds is None and done.elapsed_seconds == 420.0
    assert done.stop_reason == "target_reached"
    assert goal(stop="user_cancelled").stop_reason is None
    assert goal(started=None).elapsed_seconds is None and goal(examined=0).yield_percent is None


def test_out_of_range_or_mistyped_goal_options_are_not_reported() -> None:
    odd = goal(options={"target_contacts": "100", "time_budget_minutes": 0})
    assert (odd.target_contacts, odd.time_budget_minutes, odd.eta_seconds) == (None, None, None)
    assert goal(options={"target_contacts": True}).target_contacts is None


def test_committed_goal_schema_and_example_match_runtime() -> None:
    root = Path(__file__).resolve().parents[3]
    schema = json.loads((root / "contracts/progress-goal.schema.json").read_text())
    raw = (root / "contracts/examples/progress-goal.json").read_text()
    assert schema == GoalProgress.model_json_schema()
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(json.loads(raw))
    assert GoalProgress.model_validate_json(raw) == goal()
