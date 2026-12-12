"""Health metrics for self-hosted installations (WP-7.1, document 99).

A small, dependency-free counter set in the Prometheus text format. It counts HTTP
requests by method and status class, and reports readiness, uptime and the build
version. It never records paths, query strings, identities, organizations or any
content, so it holds no tenant data. The production API serves it at ``/metrics`` only
when ``metrics_token`` is configured, and only to a request with that bearer token.
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Metrics:
    def __init__(
        self,
        version: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.version = (version or os.environ.get("EM_VERSION") or "unknown")[:64]
        self.clock = clock
        self.started = clock()
        self._lock = threading.Lock()
        self._requests: dict[tuple[str, str], int] = {}

    def observe(self, method: str, status: int) -> None:
        verb = method if method in METHODS else "OTHER"
        status_class = f"{status // 100}xx" if 100 <= status <= 599 else "other"
        with self._lock:
            key = (verb, status_class)
            self._requests[key] = self._requests.get(key, 0) + 1

    def render(self, ready: bool) -> str:
        with self._lock:
            requests = sorted(self._requests.items())
        lines = [
            "# HELP emailmonitor_build_info The running build.",
            "# TYPE emailmonitor_build_info gauge",
            f'emailmonitor_build_info{{version="{_label(self.version)}"}} 1',
            "# HELP emailmonitor_ready Whether the API's database dependencies are ready.",
            "# TYPE emailmonitor_ready gauge",
            f"emailmonitor_ready {1 if ready else 0}",
            "# HELP emailmonitor_uptime_seconds Seconds since this process started.",
            "# TYPE emailmonitor_uptime_seconds gauge",
            f"emailmonitor_uptime_seconds {max(0.0, self.clock() - self.started):.0f}",
            "# HELP emailmonitor_http_requests_total HTTP requests by method and status class.",
            "# TYPE emailmonitor_http_requests_total counter",
        ]
        lines += [
            f'emailmonitor_http_requests_total{{method="{m}",status="{s}"}} {n}'
            for (m, s), n in requests
        ]
        return "\n".join(lines) + "\n"


class MetricsMiddleware:
    """Counts every HTTP response by method and status class; nothing else."""

    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = [500]

        async def counted(message: Message) -> None:
            if message["type"] == "http.response.start":
                status[0] = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, counted)
        finally:
            self.metrics.observe(str(scope.get("method", "")), status[0])


def load_metrics_token(path: Path) -> str:
    """The scrape token: 32 to 128 URL-safe characters in one file."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256:
        raise ValueError("Metrics token file required")
    try:
        token = path.read_text(encoding="ascii").strip()
    except UnicodeDecodeError:
        raise ValueError("Metrics token file invalid") from None
    if not 32 <= len(token) <= 128 or not all(ch.isalnum() or ch in "-_" for ch in token):
        raise ValueError("Metrics token file invalid")
    return token


def authorized(header: str | None, token: str) -> bool:
    if header is None or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[len("Bearer ") :].encode(), token.encode())


def install_metrics(application: FastAPI, token: str, ready: Callable[[], bool]) -> Metrics:
    """Count every response and serve ``GET /metrics`` to the scrape token only.

    Without the token the route answers 404, as for any unknown path, so its
    existence is not disclosed. Responses are never cached.
    """
    metrics = Metrics()
    application.add_middleware(MetricsMiddleware, metrics=metrics)

    @application.get("/metrics", include_in_schema=False)
    def metrics_text(request: Request) -> PlainTextResponse:
        if not authorized(request.headers.get("authorization"), token):
            return PlainTextResponse(
                '{"detail":"Not Found"}',
                status_code=404,
                media_type="application/json",
                headers={"Cache-Control": "no-store"},
            )
        return PlainTextResponse(
            metrics.render(ready()),
            media_type=CONTENT_TYPE,
            headers={"Cache-Control": "no-store"},
        )

    return metrics
