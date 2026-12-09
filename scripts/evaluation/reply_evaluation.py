"""Reply-decision accuracy evaluation (WP-5.3, NR-M07; documents 18 and 104).

A development tool kept outside the service package: it is never deployed.

Runs ``decide`` over a labelled set of synthetic replies with a given provider and
reports what an owner needs before trusting automatic decisions: a confusion matrix,
per-bucket precision, recall and support, coverage (how much is decided without a
person), and for each bucket the lowest threshold that reaches a target precision.

Precision is measured only over messages the pipeline decided; a message routed to
"needs a person" is never wrong, only uncovered. The sweep uses the provider's
suggested bucket and confidence, so one run answers every threshold question.

No network: the provider is passed in. ``RecordedProvider`` replays answers that a
real provider gave earlier, so a paid run is made once and re-scored offline.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from emailmonitor.monitor.decisions import (
    BUCKETS,
    DEFAULT_THRESHOLD,
    DecisionProvider,
    ProviderAnswer,
    ProviderError,
    decide,
)

KINDS = frozenset({"reply", "auto_reply", "bounce"})
LANGUAGES = frozenset({"en", "es", "fr", "de", "pt"})
ACK_PRECISION = 0.97
DECIDE_PRECISION = 0.9
MIN_DECIDED = 5
GRID = tuple(round(0.5 + step / 100, 2) for step in range(50))
MAX_ITEMS = 5000


@dataclass(frozen=True)
class Item:
    id: str
    language: str
    kind: str
    subject: str
    body: str
    expected: str


@dataclass(frozen=True)
class Scored:
    item: Item
    outcome: str
    bucket: str
    suggested: str | None
    confidence: float | None
    needs_human: float
    cost: float | None
    error: str | None


@dataclass(frozen=True)
class BucketScore:
    bucket: str
    support: int
    decided: int
    correct: int
    precision: float | None
    recall: float


@dataclass(frozen=True)
class Report:
    provider: str
    items: int
    decided: int
    correct: int
    coverage: float
    precision: float | None
    errors: dict[str, int]
    cost: float | None
    buckets: list[BucketScore]
    confusion: dict[str, dict[str, int]]
    thresholds: dict[str, float]
    decide_thresholds: dict[str, float | None]
    ack_thresholds: dict[str, float | None]
    languages: dict[str, dict[str, float | int | None]] = field(default_factory=dict)


def load_items(path: Path) -> list[Item]:
    """Loads and checks a labelled set; refuses anything malformed."""
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("items"), list):
        raise ValueError("An evaluation set is an object with an items list")
    raw = document["items"]
    if not 1 <= len(raw) <= MAX_ITEMS:
        raise ValueError("An evaluation set has 1 to 5000 items")
    seen: set[str] = set()
    items: list[Item] = []
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) != {
            "id",
            "language",
            "kind",
            "subject",
            "body",
            "expected",
        }:
            raise ValueError("Each item has exactly id, language, kind, subject, body, expected")
        if not all(isinstance(value, str) for value in entry.values()):
            raise ValueError("Item fields are strings")
        item = Item(**entry)
        if item.id in seen or not item.id:
            raise ValueError(f"Duplicate or empty id: {item.id!r}")
        if item.kind not in KINDS or item.language not in LANGUAGES:
            raise ValueError(f"Unknown kind or language in {item.id}")
        if item.expected not in BUCKETS:
            raise ValueError(f"Unknown expected bucket in {item.id}")
        if "@" in item.subject or "@" in item.body:
            raise ValueError(f"Item {item.id} contains an address; the set must hold none")
        seen.add(item.id)
        items.append(item)
    return items


def score(
    items: Iterable[Item],
    provider: DecisionProvider | None,
    thresholds: Mapping[str, float],
) -> list[Scored]:
    results: list[Scored] = []
    for item in items:
        d = decide(item.kind, item.subject, item.body, provider, thresholds, lambda: 0.0)
        results.append(
            Scored(
                item=item,
                outcome=d.outcome,
                bucket=d.bucket,
                suggested=d.suggested_bucket if d.provider != "rules" else d.bucket,
                confidence=d.confidence,
                needs_human=d.flags.get("needs_human", 0.0),
                cost=d.cost,
                error=d.error,
            )
        )
    return results


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _accepted(result: Scored, bucket: str, threshold: float) -> bool:
    """Whether ``result`` would be decided as ``bucket`` at ``threshold``."""
    if result.outcome == "provider_error" or result.suggested != bucket:
        return False
    if result.confidence is None or bucket == "needs_person":
        return False
    return result.confidence >= threshold and result.needs_human < 0.5


def lowest_threshold(
    results: Sequence[Scored], bucket: str, target: float, minimum: int = MIN_DECIDED
) -> float | None:
    """The lowest grid threshold where ``bucket`` reaches ``target`` precision.

    Requires at least ``minimum`` decided messages, so a bucket is never recommended
    on one or two lucky answers. ``None`` means no threshold qualifies.
    """
    for threshold in GRID:
        taken = [r for r in results if _accepted(r, bucket, threshold)]
        if len(taken) < minimum:
            return None
        right = sum(1 for r in taken if r.item.expected == bucket)
        if right / len(taken) >= target:
            return threshold
    return None


def report(results: Sequence[Scored], provider: str, thresholds: Mapping[str, float]) -> Report:
    decided = [r for r in results if r.outcome == "decided"]
    correct = sum(1 for r in decided if r.bucket == r.item.expected)
    support = Counter(r.item.expected for r in results)
    buckets: list[BucketScore] = []
    for name in BUCKETS:
        if name == "needs_person":
            continue
        chosen = [r for r in decided if r.bucket == name]
        right = sum(1 for r in chosen if r.item.expected == name)
        buckets.append(
            BucketScore(
                bucket=name,
                support=support.get(name, 0),
                decided=len(chosen),
                correct=right,
                precision=_ratio(right, len(chosen)),
                recall=_ratio(right, support.get(name, 0)) or 0.0,
            )
        )
    confusion: dict[str, dict[str, int]] = {}
    for r in results:
        row = confusion.setdefault(r.item.expected, {})
        row[r.bucket] = row.get(r.bucket, 0) + 1
    languages: dict[str, dict[str, float | int | None]] = {}
    for language in sorted({r.item.language for r in results}):
        mine = [r for r in results if r.item.language == language]
        took = [r for r in mine if r.outcome == "decided"]
        languages[language] = {
            "items": len(mine),
            "coverage": _ratio(len(took), len(mine)),
            "precision": _ratio(sum(1 for r in took if r.bucket == r.item.expected), len(took)),
        }
    costs = [r.cost for r in results if r.cost is not None]
    errors = Counter(r.error for r in results if r.error)
    names = [b for b in BUCKETS if b not in ("needs_person", "bounce", "out_of_office")]
    return Report(
        provider=provider,
        items=len(results),
        decided=len(decided),
        correct=correct,
        coverage=_ratio(len(decided), len(results)) or 0.0,
        precision=_ratio(correct, len(decided)),
        errors=dict(sorted(errors.items())),
        cost=round(sum(costs), 6) if costs else None,
        buckets=buckets,
        confusion={k: dict(sorted(v.items())) for k, v in sorted(confusion.items())},
        thresholds={b: float(thresholds.get(b, DEFAULT_THRESHOLD)) for b in names},
        decide_thresholds={b: lowest_threshold(results, b, DECIDE_PRECISION) for b in names},
        ack_thresholds={b: lowest_threshold(results, b, ACK_PRECISION) for b in names},
        languages=languages,
    )


def as_json(r: Report) -> dict[str, Any]:
    return {
        "provider": r.provider,
        "items": r.items,
        "decided": r.decided,
        "correct": r.correct,
        "coverage": r.coverage,
        "precision": r.precision,
        "errors": r.errors,
        "cost": r.cost,
        "buckets": [b.__dict__ for b in r.buckets],
        "confusion": r.confusion,
        "languages": r.languages,
        "thresholds": r.thresholds,
        "recommended": {
            "decide_at_precision_0_90": r.decide_thresholds,
            "auto_ack_at_precision_0_97": r.ack_thresholds,
        },
    }


def _cell(value: float | int | None) -> str:
    return "n/a" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)


def as_markdown(r: Report) -> str:
    lines = [
        f"# Reply decision evaluation: {r.provider}",
        "",
        f"Items {r.items}; decided without a person {r.decided} "
        f"(coverage {_cell(r.coverage)}); correct among decided {r.correct} "
        f"(precision {_cell(r.precision)}).",
        "",
    ]
    if r.errors:
        lines += ["Provider errors: " + ", ".join(f"{k} {v}" for k, v in r.errors.items()), ""]
    if r.cost is not None:
        lines += [f"Reported provider cost: {r.cost:.6f}", ""]
    lines += [
        "| Bucket | Support | Decided | Correct | Precision | Recall |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for b in r.buckets:
        lines.append(
            f"| {b.bucket} | {b.support} | {b.decided} | {b.correct} | "
            f"{_cell(b.precision)} | {_cell(b.recall)} |"
        )
    lines += [
        "",
        "| Bucket | Current threshold | Lowest for precision 0.90 | Lowest for 0.97 (auto-ack) |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name, current in r.thresholds.items():
        lines.append(
            f"| {name} | {_cell(current)} | {_cell(r.decide_thresholds[name])} | "
            f"{_cell(r.ack_thresholds[name])} |"
        )
    lines += ["", "| Language | Items | Coverage | Precision |", "| --- | ---: | ---: | ---: |"]
    for language, row in r.languages.items():
        lines.append(
            f"| {language} | {row['items']} | {_cell(row['coverage'])} | "
            f"{_cell(row['precision'])} |"
        )
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class RecordedProvider:
    """Replays answers recorded from an earlier provider run, keyed by item id.

    The recording maps each id to ``{"bucket", "probabilities", "flags",
    "provider_version", "cost"}`` or to ``{"error": code}``. ``decide`` gives only
    subject and text, so the replay is looked up by the minimised input.
    """

    answers: Mapping[tuple[str, str], Mapping[str, Any]]
    name: Literal["jev"] = "jev"

    def decide(self, subject: str, text: str) -> ProviderAnswer:
        recorded = self.answers.get((subject, text))
        if recorded is None:
            raise ProviderError("not_recorded")
        if "error" in recorded:
            raise ProviderError(str(recorded["error"]))
        cost = recorded.get("cost")
        return ProviderAnswer(
            bucket=str(recorded.get("bucket")),
            probabilities=dict(recorded.get("probabilities") or {}),
            flags=dict(recorded.get("flags") or {}),
            provider_version=str(recorded.get("provider_version") or "recorded"),
            cost=float(cost) if isinstance(cost, int | float) else None,
        )


def recorded_provider(items: Sequence[Item], recording: Mapping[str, Any]) -> RecordedProvider:
    from emailmonitor.monitor.decisions import minimise

    answers: dict[tuple[str, str], Mapping[str, Any]] = {}
    for item in items:
        entry = recording.get(item.id)
        if isinstance(entry, Mapping):
            answers[minimise(item.subject, item.body)] = entry
    return RecordedProvider(answers=answers)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score reply decisions on a labelled set.")
    parser.add_argument("items", type=Path, help="labelled set, e.g. fixtures/replies/eval-v1.json")
    parser.add_argument(
        "--recording",
        type=Path,
        help="recorded provider answers by item id; without it, rules only (no provider)",
    )
    parser.add_argument("--json", type=Path, help="write the JSON report here")
    parser.add_argument("--markdown", type=Path, help="write the Markdown report here")
    args = parser.parse_args(argv)
    items = load_items(args.items)
    provider: DecisionProvider | None = None
    label = "rules only (no provider)"
    if args.recording is not None:
        recording = json.loads(args.recording.read_text(encoding="utf-8"))
        if not isinstance(recording, dict):
            raise SystemExit("A recording is an object keyed by item id")
        provider = recorded_provider(items, recording)
        label = f"recorded answers from {args.recording.name}"
    result = report(score(items, provider, {}), label, {})
    if args.json is not None:
        args.json.write_text(json.dumps(as_json(result), indent=2) + "\n", encoding="utf-8")
    if args.markdown is not None:
        args.markdown.write_text(as_markdown(result), encoding="utf-8")
    sys.stdout.write(as_markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
