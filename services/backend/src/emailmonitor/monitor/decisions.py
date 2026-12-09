"""Reply decisions (WP-5.2, NR-M04-M06; document 18; migration 0044).

Rules decide first: a bounce or an automatic reply is settled without any provider.
Every other message goes to the tenant's decision provider only when an owner or
admin switched it on, acknowledged that reply text leaves the deployment, and the
deployment has a provider for that tenant. The provider sees a minimised input
(quoted history and signatures removed, truncated) and answers typed questions:
one bucket and yes/no flags. Below the bucket's threshold, or on any provider
error, the message goes to "needs a person"; nothing is guessed. The provider's
answer only picks a bucket and flags from fixed lists: it cannot change settings,
recipients or actions (NR-M09).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

BUCKETS: dict[str, str] = {
    "submission": "Sends or offers a manuscript for submission.",
    "interested": "Interested and wants details.",
    "reviewer_accepts": "Accepts an invitation to review.",
    "reviewer_declines": "Declines an invitation to review.",
    "question": "Asks a question that needs an answer.",
    "unsubscribe": "Not interested, or asks to stop receiving email.",
    "out_of_office": "An out-of-office or other automatic reply.",
    "bounce": "A delivery failure report.",
    "complaint": "Complains about the email or the sender.",
    "spam": "Spam or irrelevant to the journal.",
    "needs_person": "None of these fits, or it is unclear.",
}
FLAGS: dict[str, str] = {
    "needs_human": "A person should read this message.",
    "has_question": "The message contains a question.",
    "manuscript": "The message mentions or attaches a manuscript.",
    "unsubscribe": "The sender asks to unsubscribe or stop receiving email.",
    "reviewer_accepts": "The sender accepts a review invitation.",
    "reviewer_declines": "The sender declines a review invitation.",
    "complaint": "The sender complains.",
}
DEFAULT_THRESHOLD = 0.9
MAX_INPUT_CHARS = 4000
NOTICE = (
    "When the external decision provider is on, the subject and the shortened text of "
    "each reply (quoted history and signatures removed) are sent to OpenRouter and "
    "TypeSafe (Jev) for classification. Addresses and attachments are not sent."
)
Outcome = Literal["decided", "needs_person", "provider_error"]

_QUOTED = re.compile(r"^\s*>")
_ATTRIBUTION = re.compile(r"^\s*(On .{0,300}wrote:|-{2,}\s*Original Message\s*-{2,})\s*$", re.I)
_SIGNATURE = re.compile(r"^--\s*$")
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


class ProviderError(Exception):
    """A provider failure, named by a short code (stored; never the provider text)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code if re.fullmatch(r"[a-z0-9_]{1,64}", code) else "provider_failed"


@dataclass(frozen=True)
class ProviderAnswer:
    bucket: str
    probabilities: Mapping[str, float]
    flags: Mapping[str, float]
    provider_version: str
    input_tokens: int | None = None
    cost: float | None = None


class DecisionProvider(Protocol):
    @property
    def name(self) -> Literal["jev"]: ...

    def decide(self, subject: str, text: str) -> ProviderAnswer: ...


@dataclass(frozen=True)
class Decision:
    provider: Literal["rules", "jev"]
    outcome: Outcome
    bucket: str
    suggested_bucket: str | None = None
    confidence: float | None = None
    flags: dict[str, float] = field(default_factory=dict)
    probabilities: dict[str, float] = field(default_factory=dict)
    provider_version: str | None = None
    input_chars: int = 0
    input_tokens: int | None = None
    cost: float | None = None
    latency_ms: int | None = None
    error: str | None = None


def minimise(subject: str, body: str, limit: int = MAX_INPUT_CHARS) -> tuple[str, str]:
    """Drops quoted history, signatures and addresses; truncates to ``limit``."""
    kept: list[str] = []
    for line in body.splitlines():
        if _ATTRIBUTION.match(line) or _SIGNATURE.match(line):
            break
        if _QUOTED.match(line):
            continue
        kept.append(line.rstrip())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    text = _ADDRESS.sub("[address]", text)
    return _ADDRESS.sub("[address]", subject)[:300], text[:limit]


def by_rules(kind: str) -> Decision | None:
    if kind == "bounce":
        return Decision(provider="rules", outcome="decided", bucket="bounce", confidence=1.0)
    if kind == "auto_reply":
        return Decision(provider="rules", outcome="decided", bucket="out_of_office", confidence=1.0)
    return None


def _probability(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ProviderError("invalid_answer")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ProviderError("invalid_answer")
    return number


def decide(
    kind: str,
    subject: str,
    body: str,
    provider: DecisionProvider | None,
    thresholds: Mapping[str, float],
    monotonic: Callable[[], float] = time.monotonic,
) -> Decision:
    """The decision for one stored message; never raises for provider failures."""
    ruled = by_rules(kind)
    if ruled is not None:
        return ruled
    short_subject, text = minimise(subject, body)
    size = len(short_subject) + len(text)
    if provider is None:
        return Decision(provider="rules", outcome="needs_person", bucket="needs_person")
    started = monotonic()
    try:
        answer = provider.decide(short_subject, text)
        if answer.bucket not in BUCKETS:
            raise ProviderError("invalid_answer")
        probabilities = {
            str(k): _probability(v) for k, v in answer.probabilities.items() if k in BUCKETS
        }
        flags = {str(k): _probability(v) for k, v in answer.flags.items() if k in FLAGS}
    except ProviderError as error:
        return Decision(
            provider=provider.name,
            outcome="provider_error",
            bucket="needs_person",
            input_chars=size,
            latency_ms=int((monotonic() - started) * 1000),
            error=error.code,
        )
    confidence = probabilities.get(answer.bucket, 0.0)
    threshold = float(thresholds.get(answer.bucket, DEFAULT_THRESHOLD))
    confident = (
        answer.bucket != "needs_person"
        and confidence >= threshold
        and flags.get("needs_human", 0.0) < 0.5
    )
    return Decision(
        provider=provider.name,
        outcome="decided" if confident else "needs_person",
        bucket=answer.bucket if confident else "needs_person",
        suggested_bucket=answer.bucket,
        confidence=confidence,
        flags=flags,
        probabilities=probabilities,
        provider_version=answer.provider_version[:200] or None,
        input_chars=size,
        input_tokens=answer.input_tokens,
        cost=answer.cost,
        latency_ms=int((monotonic() - started) * 1000),
    )


# --- Jev through the OpenRouter Decisions API (alpha; document 93 section 7) ---------

JEV_ENDPOINT = "https://openrouter.ai/api/alpha/decisions"
JEV_MODEL = "typesafe/jev-1.14"
Post = Callable[[dict[str, Any]], Mapping[str, Any]]


def jev_request(subject: str, text: str, model: str = JEV_MODEL) -> dict[str, Any]:
    questions: dict[str, Any] = {
        "bucket": {
            "type": "choice",
            "instructions": "Which category best describes this reply to a journal's email?",
            "criteria": dict(BUCKETS),
        }
    }
    for name, description in FLAGS.items():
        questions[f"flag_{name}"] = {"type": "noul", "instructions": description}
    return {"model": model, "state": {"subject": subject, "message": text}, "questions": questions}


@dataclass(frozen=True)
class JevProvider:
    """Calls Jev through ``post``, which sends JSON and returns the parsed body.

    ``post`` raises ``ProviderError`` for transport failures and HTTP errors. No
    deployment wires one until the owner approves the external data flow.
    """

    post: Post
    model: str = JEV_MODEL
    name: Literal["jev"] = "jev"

    def decide(self, subject: str, text: str) -> ProviderAnswer:
        body = self.post(jev_request(subject, text, self.model))
        answers = body.get("answers")
        if not isinstance(answers, Mapping):
            raise ProviderError("invalid_answer")
        choice = answers.get("bucket")
        if not isinstance(choice, Mapping) or choice.get("type") == "refusal":
            raise ProviderError("refusal")
        if choice.get("type") != "choice" or not isinstance(choice.get("probabilities"), Mapping):
            raise ProviderError("invalid_answer")
        flags: dict[str, float] = {}
        for name in FLAGS:
            answer = answers.get(f"flag_{name}")
            if isinstance(answer, Mapping) and answer.get("type") == "noul":
                flags[name] = _probability(answer.get("noul"))
        usage = body.get("usage")
        tokens = usage.get("input_tokens") if isinstance(usage, Mapping) else None
        cost = usage.get("cost") if isinstance(usage, Mapping) else None
        return ProviderAnswer(
            bucket=str(choice.get("choice")),
            probabilities=dict(choice["probabilities"]),
            flags=flags,
            provider_version=str(body.get("model") or self.model),
            input_tokens=tokens if isinstance(tokens, int) and tokens >= 0 else None,
            cost=float(cost) if isinstance(cost, int | float) and cost >= 0 else None,
        )
