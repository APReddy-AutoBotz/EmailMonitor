"""Supervised publisher loop for the Compose deployment (document 96 section 3.5, WP-1.5e).

The runtime publishes in bounded ``publish-once`` passes. This loop runs one pass
every ``interval`` seconds. A pass refused while claiming because rows were briefly
locked (SQLSTATE 55P03) or lost a deadlock or serialization race (40P01, 40001) is
the documented "a later pass retries" case (document 66), so the loop continues;
more than ``max_transient`` such refusals in a row, or any other failure, stops it
with a non-zero status so the container supervisor reports it. ``publish-once`` can
deliver a message twice; claim and effect idempotency stay in SQL.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from emailmonitor.runtime.worker import ServiceConfig

TRANSIENT_CLAIM_STATES = frozenset({"sql_55p03", "sql_40p01", "sql_40001"})
DEFAULT_INTERVAL_SECONDS = 2.0
DEFAULT_MAX_TRANSIENT = 25


def transient_refusal(error: BaseException) -> bool:
    if getattr(error, "_em_publisher_stage", None) != "claim":
        return False
    claim = getattr(error, "_em_publisher_claim", None)
    if type(claim) is not str:
        return False
    fields = claim.split(".")
    return len(fields) == 3 and fields[0] == "claim_sql" and fields[1] in TRANSIENT_CLAIM_STATES


def run_loop(
    config: ServiceConfig,
    *,
    stop: threading.Event,
    interval: float = DEFAULT_INTERVAL_SECONDS,
    max_transient: int = DEFAULT_MAX_TRANSIENT,
    publish: Callable[..., int] | None = None,
    sleep: Callable[[float], object] | None = None,
) -> dict[str, int]:
    """Run until ``stop`` is set or a pass fails for good. Returns counts only."""
    if not 0.2 <= interval <= 60 or not 1 <= max_transient <= 1000:
        raise ValueError("Bounded publisher loop settings required")
    if publish is None:
        from emailmonitor.runtime.service_publisher import publish_service_once

        publish = publish_service_once
    wait = sleep if sleep is not None else stop.wait
    counts = {"passes": 0, "published": 0, "transient_refusals": 0}
    transient = 0
    while not stop.is_set():
        try:
            counts["published"] += publish(config, diagnostic=True)
            transient = 0
        except Exception as error:
            if not transient_refusal(error) or transient >= max_transient:
                raise
            transient += 1
            counts["transient_refusals"] += 1
        counts["passes"] += 1
        wait(interval)
    return counts


def main_loop(config: ServiceConfig) -> int:
    """Entrypoint body: stop cleanly on SIGTERM/SIGINT, fail on a lasting failure."""
    import signal

    stop = threading.Event()

    def request_stop(signum: int, frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    started = time.monotonic()
    counts = run_loop(config, stop=stop)
    print(
        f"publisher_loop_stopped passes={counts['passes']} published={counts['published']} "
        f"transient={counts['transient_refusals']} seconds={int(time.monotonic() - started)}"
    )
    return 0
