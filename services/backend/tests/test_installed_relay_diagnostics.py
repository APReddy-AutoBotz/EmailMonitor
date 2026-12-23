"""Closed request-local relay diagnostics; no browser or external transport."""

import ast
import asyncio
import base64
import contextlib
import io
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import operator_ui_acceptance as guest
import pytest
from installed_operator_redirects import (
    CallbackDeliveryTrace,
    InstalledDiagnostics,
    installed_relay_reason,
)
from operator_ui_protocol import ORIGIN, DiagnosticFrame, InstalledReason
from pydantic import ValidationError


def test_callback_trace_refuses_stale_and_overlapping_request_attribution() -> None:
    trace = CallbackDeliveryTrace()
    old_request, current_request, overlapping_request = object(), object(), object()
    old_generation = trace.reset()
    trace.observe(old_generation, old_request, "request_received")
    generation = trace.reset()
    trace.observe(old_generation, old_request, "fulfilled")
    assert str(trace.value) == "not_requested"
    trace.observe(generation, current_request, "asset_verified")
    assert str(trace.value) == "not_requested"
    trace.observe(generation, current_request, "request_received")
    trace.observe(generation, overlapping_request, "request_received")
    trace.observe(generation, overlapping_request, "fulfilled")
    assert str(trace.value) == "request_received"
    trace.observe(generation, current_request, "asset_verified")
    trace.observe(generation, current_request, "request_received")
    assert str(trace.value) == "asset_verified"
    trace.observe(generation, current_request, "fulfilled")
    trace.observe(generation, current_request, "asset_verified")
    assert str(trace.value) == "fulfilled"


@pytest.mark.parametrize(
    "message,reason",
    [
        ("UI diagnostic request cap exceeded", "installed_relay_request_capacity"),
        ("UI diagnostic admission cap exceeded", "installed_relay_admission_capacity"),
        ("UI diagnostic request too large", "installed_relay_request_size"),
    ],
)
def test_only_exact_owned_runtime_guard_messages_get_closed_reasons(
    message: str, reason: str
) -> None:
    error = RuntimeError(message)
    assert installed_relay_reason(error) == reason
    fixed = InstalledDiagnostics().capture(error, reason, None)
    assert fixed == {"error": "RuntimeError", "reason": reason}
    frame = DiagnosticFrame.model_validate({"kind": "failure", "stage": "keyword_worker", **fixed})
    assert frame.reason == reason and frame.installed_login_phase is None
    assert message not in json.dumps(fixed)


class OtherRuntimeError(RuntimeError):
    pass


class OtherString(str):
    pass


@pytest.mark.parametrize(
    "error",
    [
        OtherRuntimeError("UI diagnostic request cap exceeded"),
        ValueError("UI diagnostic request cap exceeded"),
        RuntimeError(OtherString("UI diagnostic request cap exceeded")),
        RuntimeError("UI diagnostic request cap exceeded", "private"),
        RuntimeError("UI diagnostic concurrency/request cap exceeded"),
        RuntimeError("Request.all_headers: UI diagnostic request cap exceeded"),
        RuntimeError(": UI diagnostic admission cap exceeded"),
        RuntimeError("UI diagnostic request too large private cookie/code/state"),
        RuntimeError("private https://example.test/?state=private"),
        RuntimeError({"cookie": "private"}),
        RuntimeError(),
    ],
)
def test_unknown_decorated_secret_or_subclass_exception_is_not_classified(error: Exception) -> None:
    assert installed_relay_reason(error) == "installed_route_relay"
    fixed = InstalledDiagnostics().capture(error, installed_relay_reason(error), None)
    assert "private" not in json.dumps(fixed)
    assert "example.test" not in json.dumps(fixed)


def owned_exchange(channel: Any) -> Any:
    """Compile the actual nested helper, keeping its real per-call wiring."""
    root = Path(__file__).resolve().parents[3]
    source = (root / "scripts/isolation/installed_operator_browser.py").read_text()
    node = next(
        item
        for item in ast.walk(ast.parse(source))
        if isinstance(item, ast.AsyncFunctionDef) and item.name == "exchange"
    )
    namespace: dict[str, Any] = {
        "channel": channel,
        "Any": Any,
        "InstalledReason": InstalledReason,
        "ORIGIN": ORIGIN,
        "json": json,
        "base64": base64,
        "installed_relay_reason": installed_relay_reason,
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), "owned-exchange", "exec"), namespace)
    return namespace["exchange"]


@pytest.mark.parametrize(
    ("failure_point", "reason"),
    [
        (1, "installed_relay_capacity_timeout"),
        (2, "installed_relay_reply_timeout"),
    ],
)
def test_actual_channel_timeout_preserves_error_and_releases_capacity(
    monkeypatch: pytest.MonkeyPatch, failure_point: int, reason: str
) -> None:
    async def exercise() -> None:
        channel = guest.Channel()
        original_wait_for = asyncio.wait_for
        original_error = TimeoutError("private synthetic data")
        deadlines: list[float] = []

        async def controlled(awaitable: Any, timeout: float) -> Any:
            deadlines.append(timeout)
            if len(deadlines) == failure_point:
                if hasattr(awaitable, "close"):
                    awaitable.close()
                elif hasattr(awaitable, "cancel"):
                    awaitable.cancel()
                raise original_error
            return await original_wait_for(awaitable, timeout)

        monkeypatch.setattr(asyncio, "wait_for", controlled)
        operation: list[InstalledReason] = ["installed_route_relay"]
        with contextlib.redirect_stdout(io.StringIO()), pytest.raises(TimeoutError) as caught:
            await owned_exchange(channel)({}, operation)
        assert caught.value is original_error
        assert operation == [reason]
        assert guest.RPC_DEADLINE == 10.0 and all(0 <= value <= 10 for value in deadlines)
        assert channel.admitted == 0 and not channel.pending and channel.capacity._value == 8
        frame = DiagnosticFrame.model_validate(
            {
                "kind": "failure",
                "stage": "keyword_worker",
                "error": "TimeoutError",
                "reason": operation[0],
            }
        )
        assert "private" not in frame.model_dump_json()

    asyncio.run(exercise())


@pytest.mark.parametrize("marker", [None, "private\ninjected=value", 1])
def test_unrecognized_timeout_marker_remains_generic(marker: object) -> None:
    error = TimeoutError("private")
    if marker is not None:
        error._em_relay_wait = marker  # type: ignore[attr-defined]
    assert installed_relay_reason(error) == "installed_route_relay"


def test_concurrent_requests_keep_exact_exception_and_local_reason_with_first_capture() -> None:
    async def exercise() -> None:
        ready = [asyncio.Event(), asyncio.Event()]
        failures = [
            RuntimeError("UI diagnostic admission cap exceeded"),
            RuntimeError("private unclassified"),
        ]

        class Channel:
            async def request(self, message: dict[str, Any]) -> dict[str, Any]:
                index = json.loads(message["body"])["index"]
                await ready[index].wait()
                raise failures[index]

        exchange = owned_exchange(Channel())
        operations: list[list[InstalledReason]] = [
            ["installed_route_relay"],
            ["installed_route_relay"],
        ]
        tasks = [
            asyncio.create_task(exchange({"index": index}, operations[index])) for index in range(2)
        ]
        diagnostics = InstalledDiagnostics()
        for index in (1, 0):
            ready[index].set()
            with pytest.raises(RuntimeError) as caught:
                await tasks[index]
            assert caught.value is failures[index]
            diagnostics.capture(caught.value, operations[index][0], None)
        assert operations == [["installed_relay_admission_capacity"], ["installed_route_relay"]]
        assert diagnostics.first is not None
        assert diagnostics.first.reason == "installed_route_relay"

    asyncio.run(exercise())


@pytest.mark.parametrize("status", [200, 400, 422, 500])
def test_outer_status_guard_is_distinct_without_changing_response_or_exception(status: int) -> None:
    async def exercise() -> None:
        class Channel:
            async def request(self, message: dict[str, Any]) -> dict[str, Any]:
                return {"status": status, "body": base64.b64encode(b'{"actual":true}').decode()}

        exchange = owned_exchange(Channel())
        operation: list[InstalledReason] = ["installed_route_relay"]
        if status == 200:
            assert await exchange({}, operation) == {"actual": True}
            assert operation == ["installed_route_relay"]
        else:
            with pytest.raises(RuntimeError, match="^Installed HTTPS relay failed$") as caught:
                await exchange({}, operation)
            assert type(caught.value) is RuntimeError
            assert operation == ["installed_relay_outer_status"]
            fixed = InstalledDiagnostics().capture(caught.value, operation[0], None)
            assert (
                DiagnosticFrame.model_validate(
                    {"kind": "failure", "stage": "keyword_worker", **fixed}
                ).reason
                == "installed_relay_outer_status"
            )

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "reason",
    [
        "installed_relay_request_capacity private",
        "installed_relay_outer_status=500",
        "https://example.test/?state=private",
        "private-cookie",
    ],
)
def test_arbitrary_relay_reasons_or_extra_fields_are_refused(reason: str) -> None:
    with pytest.raises(ValidationError):
        DiagnosticFrame.model_validate(
            {
                "kind": "failure",
                "stage": "keyword_worker",
                "error": "RuntimeError",
                "reason": reason,
            }
        )
    with pytest.raises(ValidationError):
        DiagnosticFrame.model_validate(
            {
                "kind": "failure",
                "stage": "keyword_worker",
                "error": "RuntimeError",
                "reason": "installed_relay_outer_status",
                "message": reason,
            }
        )


def test_static_and_nonstatic_calls_keep_one_existing_request_local_operation_list() -> None:
    root = Path(__file__).resolve().parents[3]
    source = (root / "scripts/isolation/installed_operator_browser.py").read_text()
    calls = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "exchange"
    ]
    assert len(calls) == 2
    assert all(
        len(node.args) == 2 and ast.dump(node.args[1]) == "Name(id='operation', ctx=Load())"
        for node in calls
    )
    assert 'operation: list[InstalledReason] = ["installed_route_headers"]' in source


def test_actual_channel_envelope_guard_keeps_class_and_cleanup() -> None:
    from test_operator_ui_protocol import _owned_channel

    async def exercise() -> None:
        channel = _owned_channel()
        with pytest.raises(RuntimeError, match="^UI diagnostic request too large$") as caught:
            await channel.request({"body": "x" * 32768})
        assert type(caught.value) is RuntimeError
        assert installed_relay_reason(caught.value) == "installed_relay_request_size"
        assert channel.identifier == 1 and channel.admitted == 0
        assert not channel.pending and channel.capacity._value == 8

    asyncio.run(exercise())


def pipe_stdin(monkeypatch: pytest.MonkeyPatch) -> int:
    """Give the harness its own stdin and a fresh, not yet started reader thread."""
    read_end, write_end = os.pipe()
    stream = os.fdopen(read_end, "rb")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=stream))
    monkeypatch.setattr(guest, "HOST_READER", ThreadPoolExecutor(max_workers=1))
    return write_end


def test_replies_keep_arriving_when_no_further_thread_can_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The browser container has a task limit. A reader that needs a new thread for a
    # later reply would end there, and every open request would time out.
    write_end = pipe_stdin(monkeypatch)

    async def exercise() -> None:
        channel = guest.Channel()
        reader = asyncio.create_task(channel.read())
        await asyncio.sleep(0.05)

        def refused(_thread: threading.Thread) -> None:
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(threading.Thread, "start", refused)
        for index in range(1, 2001):
            request = asyncio.create_task(channel.request({"kind": "request"}))
            await asyncio.sleep(0)
            os.write(write_end, json.dumps({"kind": "reply", "identifier": index}).encode() + b"\n")
            assert (await request)["identifier"] == index
        assert not reader.done()
        reader.cancel()
        os.close(write_end)

    monkeypatch.setattr(guest, "UI_REQUEST_CAP", 5000)
    with contextlib.redirect_stdout(io.StringIO()):
        asyncio.run(exercise())


def test_a_stopped_reader_is_named_instead_of_timing_out(monkeypatch: pytest.MonkeyPatch) -> None:
    write_end = pipe_stdin(monkeypatch)

    async def exercise() -> None:
        channel = guest.Channel()
        reader = asyncio.create_task(channel.read())
        operation: list[InstalledReason] = ["installed_route_relay"]
        waiting = asyncio.create_task(owned_exchange(channel)({}, operation))
        await asyncio.sleep(0)
        os.close(write_end)
        with pytest.raises(RuntimeError, match="^UI reply reader stopped$"):
            await waiting
        assert operation == ["installed_relay_reader_stopped"]
        with pytest.raises(RuntimeError, match="^Bounded UI reply missing$"):
            await reader
        with pytest.raises(RuntimeError, match="^UI reply reader stopped$"):
            await channel.request({"kind": "request"})
        assert channel.admitted == 0 and not channel.pending and channel.capacity._value == 8

    with contextlib.redirect_stdout(io.StringIO()):
        asyncio.run(exercise())
