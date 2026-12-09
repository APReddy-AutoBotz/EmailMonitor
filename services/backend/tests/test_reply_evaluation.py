"""WP-5.3: the reply-decision evaluation harness scores correctly and offline."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pytest
from emailmonitor.monitor.decisions import ProviderAnswer, ProviderError, minimise
from emailmonitor.monitor.evaluation import (
    ACK_PRECISION,
    Item,
    as_json,
    as_markdown,
    load_items,
    lowest_threshold,
    main,
    recorded_provider,
    report,
    score,
)

SET = Path(__file__).resolve().parents[3] / "fixtures" / "replies" / "eval-v1.json"


def item(n: int, expected: str, kind: str = "reply", language: str = "en") -> Item:
    return Item(f"i{n}", language, kind, f"subject {n}", f"body {n}", expected)


@dataclass(frozen=True)
class Table:
    """Answers by subject: (bucket, confidence, needs_human) or an error code."""

    answers: Mapping[str, tuple[str, float, float] | str]
    name: Literal["jev"] = "jev"

    def decide(self, subject: str, text: str) -> ProviderAnswer:
        answer = self.answers[subject]
        if isinstance(answer, str):
            raise ProviderError(answer)
        bucket, confidence, human = answer
        return ProviderAnswer(
            bucket=bucket,
            probabilities={bucket: confidence},
            flags={"needs_human": human},
            provider_version="table",
            cost=0.001,
        )


def test_fixture_set_loads_and_is_balanced() -> None:
    items = load_items(SET)
    assert len(items) == 204
    counts: dict[str, int] = {}
    for i in items:
        counts[i.expected] = counts.get(i.expected, 0) + 1
    assert counts["out_of_office"] == counts["bounce"] == 12
    assert all(counts[b] == 20 for b in counts if b not in ("out_of_office", "bounce"))
    assert {i.language for i in items} == {"en", "es", "fr", "de", "pt"}
    assert all(i.kind == "reply" for i in items if i.expected not in ("bounce", "out_of_office"))


def test_rules_only_decides_only_bounces_and_auto_replies() -> None:
    result = report(score(load_items(SET), None, {}), "rules", {})
    assert result.decided == 24 and result.correct == 24
    assert result.precision == 1.0
    assert all(v is None for v in result.ack_thresholds.values())
    assert result.confusion["question"] == {"needs_person": 20}


def test_precision_counts_only_decided_and_recall_counts_support() -> None:
    items = [item(n, "question") for n in range(4)] + [item(9, "spam")]
    table = Table(
        {
            "subject 0": ("question", 0.95, 0.0),
            "subject 1": ("question", 0.95, 0.0),
            "subject 2": ("question", 0.5, 0.0),  # below threshold: needs a person
            "subject 3": "provider_timeout",
            "subject 9": ("question", 0.99, 0.0),  # wrong
        }
    )
    result = report(score(items, table, {}), "table", {})
    q = next(b for b in result.buckets if b.bucket == "question")
    assert (q.support, q.decided, q.correct) == (4, 3, 2)
    assert q.precision == pytest.approx(0.6667)
    assert q.recall == 0.5
    assert result.errors == {"provider_timeout": 1}
    assert result.cost == pytest.approx(0.004)
    assert result.confusion["question"]["needs_person"] == 2


def test_needs_human_flag_keeps_a_message_with_a_person() -> None:
    table = Table({"subject 0": ("spam", 0.99, 0.9)})
    [scored] = score([item(0, "spam")], table, {})
    assert scored.outcome == "needs_person"
    assert lowest_threshold([scored] * 10, "spam", 0.9) is None


def test_sweep_finds_the_lowest_threshold_reaching_the_target() -> None:
    # Ten right answers at 0.80 and above, two wrong ones at 0.70 and 0.75.
    items = [item(n, "unsubscribe") for n in range(10)] + [item(20, "spam"), item(21, "spam")]
    answers: dict[str, tuple[str, float, float] | str] = {
        f"subject {n}": ("unsubscribe", 0.80 + n / 100, 0.0) for n in range(10)
    }
    answers["subject 20"] = ("unsubscribe", 0.70, 0.0)
    answers["subject 21"] = ("unsubscribe", 0.75, 0.0)
    results = score(items, Table(answers), {})
    # At 0.50 precision is 10/12; at 0.71 it is 10/11 = 0.909; at 0.76 it is 1.0.
    assert lowest_threshold(results, "unsubscribe", 0.9) == 0.71
    assert lowest_threshold(results, "unsubscribe", ACK_PRECISION) == 0.76
    assert lowest_threshold(results, "unsubscribe", 0.9, minimum=11) == 0.71
    assert lowest_threshold(results, "unsubscribe", ACK_PRECISION, minimum=11) is None


def test_sweep_needs_enough_decided_messages() -> None:
    items = [item(n, "complaint") for n in range(4)]
    table = Table({f"subject {n}": ("complaint", 0.99, 0.0) for n in range(4)})
    assert lowest_threshold(score(items, table, {}), "complaint", 0.9) is None


def test_reports_render_and_round_trip_as_json() -> None:
    items = [item(n, "interested", language="fr" if n % 2 else "en") for n in range(6)]
    table = Table({f"subject {n}": ("interested", 0.93, 0.0) for n in range(6)})
    result = report(score(items, table, {"interested": 0.95}), "table", {"interested": 0.95})
    assert result.decided == 0 and result.coverage == 0.0
    assert result.decide_thresholds["interested"] == 0.5
    document = json.loads(json.dumps(as_json(result)))
    assert document["recommended"]["auto_ack_at_precision_0_97"]["interested"] == 0.5
    assert document["languages"]["fr"] == {"items": 3, "coverage": 0.0, "precision": None}
    text = as_markdown(result)
    assert "| interested | 0.95 | 0.50 | 0.50 |" in text


def test_recorded_answers_replay_offline(tmp_path: Path) -> None:
    items = [item(0, "submission"), item(1, "spam")]
    recording = {
        "i0": {"bucket": "submission", "probabilities": {"submission": 0.98}, "cost": 0.002},
        "i1": {"error": "refusal"},
    }
    provider = recorded_provider(items, recording)
    assert minimise("subject 0", "body 0") in provider.answers
    result = report(score(items, provider, {}), "recorded", {})
    assert result.decided == 1 and result.correct == 1
    assert result.errors == {"refusal": 1}
    path = tmp_path / "rec.json"
    path.write_text(json.dumps(recording), encoding="utf-8")
    out = tmp_path / "out.json"
    set_path = tmp_path / "set.json"
    set_path.write_text(json.dumps({"items": [i.__dict__ for i in items]}), encoding="utf-8")
    assert main([str(set_path), "--recording", str(path), "--json", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["decided"] == 1


@pytest.mark.parametrize(
    "change, message",
    [
        ({"expected": "maybe"}, "Unknown expected bucket"),
        ({"kind": "email"}, "Unknown kind"),
        ({"language": "it"}, "Unknown kind or language"),
        ({"body": "write to someone@example.org"}, "contains an address"),
        ({"extra": "x"}, "exactly id"),
    ],
)
def test_malformed_sets_are_refused(tmp_path: Path, change: dict[str, str], message: str) -> None:
    entry = {**item(0, "spam").__dict__, **change}
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [entry]}), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_items(path)


def test_duplicate_ids_are_refused(tmp_path: Path) -> None:
    entry = item(0, "spam").__dict__
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [entry, entry]}), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        load_items(path)
