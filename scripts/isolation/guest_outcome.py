"""Fixed future guest outcome metadata; no logs, payloads or control changes."""

import os
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Annotated, Literal, get_args

from operator_ui_protocol import (
    OUTCOME_PHASES,
    STAGES,
    BrowserFailureTrace,
    ContactSuppressionPhase,
    DiagnosticFrame,
    FocusExhaustion,
    InstalledCallbackDelivery,
    InstalledExportStep,
    InstalledLoginPhase,
    JobDeletionDialogState,
    JobDeletionPhase,
    JobDeletionReceiptState,
    KeyboardAttemptTrace,
    LoginTimingTrace,
)
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

HOST = frozenset(
    {
        "guard",
        "build",
        "create",
        "initial_validation",
        "conversation",
        "conversation_result",
        "conversation_exit",
        "final_validation",
        "cleanup_container",
        "cleanup_image",
        "complete",
    }
)


class Trace:
    def __init__(self) -> None:
        self.stage = "guard"
        self.failure: str | None = None
        self.phase = "unavailable"
        self.reason = "unknown"
        self.error = "none"
        self.login = "none"
        self.callback: InstalledCallbackDelivery | None = None
        self.login_timing: LoginTimingTrace | None = None
        self.outcome = "none"
        self.deletion: JobDeletionPhase | None = None
        self.deletion_dialog: JobDeletionDialogState | None = None
        self.deletion_receipt: JobDeletionReceiptState | None = None
        self.browser_failure: BrowserFailureTrace | None = None
        self.suppression: ContactSuppressionPhase | None = None
        self.focus: FocusExhaustion | str | None = None
        self.cleanup: set[str] = set()
        self.export: InstalledExportStep | None = None

    def label(self) -> str:
        stage = self.failure if self.failure is not None else self.stage
        if stage not in HOST or self.phase not in (*STAGES, "unavailable"):
            raise ValueError("Closed guest stages required")
        annotation = DiagnosticFrame.model_fields["reason"].annotation
        if annotation is None:
            raise ValueError("Closed guest reason annotation required")
        TypeAdapter(annotation).validate_python(self.reason, strict=True)
        if self.error not in {
            "none",
            "TimeoutError",
            "RuntimeError",
            "Error",
            "AssertionError",
            "ValueError",
            "UnexpectedError",
        }:
            raise ValueError("Closed guest error required")
        if not self.cleanup <= {"container", "image"}:
            raise ValueError("Exact owned cleanup kinds required")
        if self.login not in ("none", *get_args(InstalledLoginPhase)):
            raise ValueError("Closed installed login phase required")
        if self.callback is not None and (
            self.callback not in get_args(InstalledCallbackDelivery)
            or self.login != "callback_document"
        ):
            raise ValueError("Closed callback delivery category required")
        if self.outcome not in ("none", *OUTCOME_PHASES):
            raise ValueError("Closed outcome phase required")
        if self.deletion is not None and (
            self.deletion not in get_args(JobDeletionPhase) or self.phase != "job_deletion"
        ):
            raise ValueError("Closed job deletion phase required")
        if self.deletion_dialog is not None and (
            self.deletion_dialog not in get_args(JobDeletionDialogState)
            or self.phase != "job_deletion"
            or self.deletion not in {"cancel_dialog_job", "confirm_dialog_job"}
        ):
            raise ValueError("Closed job deletion dialog state required")
        if self.deletion_receipt is not None and (
            self.deletion_receipt not in get_args(JobDeletionReceiptState)
            or self.phase != "job_deletion"
            or self.deletion not in {"receipt_verified", "receipt_fenced", "receipt_no_purge"}
        ):
            raise ValueError("Closed job deletion receipt state required")
        if self.suppression is not None and (
            self.suppression not in get_args(ContactSuppressionPhase)
            or self.phase != "contact_suppression"
        ):
            raise ValueError("Closed contact suppression phase required")
        focus = "none"
        attempt = ""
        if isinstance(self.focus, FocusExhaustion):
            value = FocusExhaustion.model_validate(self.focus.model_dump())
            flags = "".join(
                "1" if flag is True else "0" if flag is False else "u"
                for flag in (
                    value.target_focused,
                    value.document_focused,
                    value.modal_open,
                    value.target_disabled,
                    value.target_in_dialog,
                    value.active_in_target_dialog,
                    value.target_inert,
                    value.target_tab_stop,
                )
            )
            focus = (
                f"{value.active_kind}.{value.target_kind or 'none'}."
                f"{value.active_control or 'none'}.{flags}"
            )
            if isinstance(value.attempt_trace, KeyboardAttemptTrace):
                observed = value.attempt_trace
                # Summarize existing passive observations, never export event arrays.
                # A truncated trace cannot establish absence after its capture cap.
                parts = [f"tabs{observed.tabs}", f"truncated{int(observed.truncated)}"]
                for kind, label in (
                    ("heading_focus", "heading"),
                    ("target_detached", "detached"),
                    ("target_replaced", "replaced"),
                ):
                    events = [event for event in observed.events if event.kind == kind]
                    first = str(events[0].tab) if events else "none"
                    parts.append(f"{label}{len(events)}at{first}")
                attempt = "-attempt_" + ".".join(parts)
            elif value.attempt_trace == "unavailable":
                attempt = "-attempt_unavailable"
        elif self.focus == "unavailable":
            focus = "unavailable"
        elif self.focus is not None:
            raise ValueError("Closed focus categories required")
        cleanup = "both" if len(self.cleanup) == 2 else next(iter(self.cleanup), "none")
        export = ""
        if self.export is not None:
            export_step = InstalledExportStep.model_validate(self.export.model_dump())
            if self.phase != "export_preview":
                raise ValueError("Export step requires its exact failure phase")
            export = "-export_" + export_step.phase + "." + (export_step.format or "none")
        callback = "-callback_" + self.callback if self.callback is not None else ""
        deletion = "-deletion_" + self.deletion if self.deletion is not None else ""
        deletion_dialog = (
            "-deletion_dialog_" + self.deletion_dialog if self.deletion_dialog is not None else ""
        )
        deletion_receipt = (
            "-deletion_receipt_" + self.deletion_receipt
            if self.deletion_receipt is not None
            else ""
        )
        browser_failure = ""
        if self.browser_failure is not None:
            browser_value = BrowserFailureTrace.model_validate(self.browser_failure.model_dump())
            line = (
                str(browser_value.source_line) if browser_value.source_line is not None else "none"
            )
            flags = "".join(
                "1" if flag is True else "0" if flag is False else "u"
                for flag in (
                    browser_value.browser_connected,
                    browser_value.page_closed,
                    browser_value.receiver_done,
                )
            )
            browser_failure = (
                f"-browser_{browser_value.exception}.{browser_value.cause}."
                f"{browser_value.source_function}.{line}.{flags}.{browser_value.admitted}."
                f"{int(browser_value.cleanup_replaced)}.{int(browser_value.request_limit_refused)}"
                f".crash_{int(browser_value.page_crashed)}"
                + "".join(
                    f".{name}_{'u' if value is None else value}"
                    for name, value in (
                        ("oom", browser_value.oom_kills),
                        ("peak", browser_value.memory_peak_mib),
                        ("pidsmax", browser_value.pids_limit_hits),
                    )
                )
            )
        suppression = "-suppression_" + self.suppression if self.suppression is not None else ""
        return (
            f"{stage}-phase_{self.phase}-error_{self.error}-reason_{self.reason}-cleanup_{cleanup}"
            f"-login_{self.login}"
            f"-outcome_{self.outcome}-focus_{focus}{attempt}{export}{callback}{deletion}"
            f"{deletion_dialog}{deletion_receipt}{suppression}{browser_failure}"
        )


_current: ContextVar[Trace | None] = ContextVar("owned_guest_outcome", default=None)
_first_failure: tuple[str, str, str] | None = None
_case_trace: Trace | None = None


class _ExportSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    format: Literal["xlsx", "csv"]
    state: Literal["queued", "running", "ready", "failed", "revoked", "expired"]
    attempts: int = Field(ge=0, le=3)
    lease_present: bool
    lease_active: bool
    pending: bool
    confirmed: bool
    delivered: bool


class _PublisherSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    publisher_started: bool
    publisher_alive: bool
    publisher_stop_requested: bool
    publisher_failed: bool
    publisher_completed_pass: bool
    exports: Literal["unavailable"] | Annotated[list[_ExportSnapshot], Field(max_length=2)]


_case_export_snapshot: _PublisherSnapshot | None = None


def record_export_snapshot(fields: object) -> None:
    """Keep only fixed categories from the existing owned, failure-only snapshot."""
    global _case_export_snapshot
    _case_export_snapshot = None
    try:
        value = _PublisherSnapshot.model_validate(fields)
        if isinstance(value.exports, list) and len({row.format for row in value.exports}) != len(
            value.exports
        ):
            return
        _case_export_snapshot = value
    except Exception:
        pass


def case_export_snapshot() -> str:
    try:
        if _case_export_snapshot is None:
            return "unavailable"
        value = _PublisherSnapshot.model_validate(_case_export_snapshot.model_dump(warnings=False))
        flags = "".join(
            "1" if bit else "0"
            for bit in (
                value.publisher_started,
                value.publisher_alive,
                value.publisher_stop_requested,
                value.publisher_failed,
                value.publisher_completed_pass,
            )
        )
        if value.exports == "unavailable":
            csv = "sql_unavailable"
        else:
            if len({row.format for row in value.exports}) != len(value.exports):
                return "unavailable"
            row = next((row for row in value.exports if row.format == "csv"), None)
            if row is None:
                csv = "csv_missing"
            else:
                bits = "".join(
                    "1" if bit else "0"
                    for bit in (
                        row.lease_present,
                        row.lease_active,
                        row.pending,
                        row.confirmed,
                        row.delivered,
                    )
                )
                csv = f"csv_{row.state}.{row.attempts}.{bits}"
        return "p" + flags + "." + csv
    except Exception:
        return "unavailable"


def reset_case_trace() -> None:
    global _case_trace, _case_export_snapshot
    _case_trace = None
    _case_export_snapshot = None


def case_categories() -> tuple[str, str]:
    if _case_trace is None:
        return "unavailable", "unavailable"
    _case_trace.label()  # Revalidate, including mutated nested models.
    return _case_trace.failure or _case_trace.stage, _case_trace.phase


def case_worker_failure_details() -> tuple[str, str, str, str]:
    if _case_trace is None:
        return "unavailable", "unavailable", "unavailable", "unavailable"
    _case_trace.label()  # Revalidate every closed category before export.
    if _case_trace.phase not in {"keyword_worker", "url_worker"}:
        raise ValueError("Worker failure detail requires its exact phase")
    return (
        _case_trace.error,
        _case_trace.reason,
        _case_trace.login,
        _case_trace.callback or "none",
    )


def _login_timing(trace: Trace | None) -> str:
    if trace is None:
        return "unavailable"
    trace.label()
    if trace.login not in {"callback_document", "callback_session"} or trace.login_timing is None:
        return "unavailable"
    value = LoginTimingTrace.model_validate(trace.login_timing.model_dump())
    fulfilled = (
        str(value.callback_fulfilled_ms) if value.callback_fulfilled_ms is not None else "none"
    )
    extra = "".join(
        f"-{label}_{number}"
        for label, number in (
            ("lag", value.loop_lag_ms),
            ("cpu", value.cpu_pressure_pct),
            ("mem", value.memory_pressure_pct),
            ("memfull", value.memory_full_pct),
            ("pids", value.pids_current),
            ("pidspeak", value.pids_peak),
            ("pidsmax", value.pids_limit_hits),
        )
        if number is not None
    )
    return f"total_{value.total_ms}-phase_{value.phase_ms}-fulfilled_{fulfilled}{extra}"


def case_login_timing() -> str:
    """Export only bounded timing already captured for callback navigation."""
    return _login_timing(_case_trace)


def case_export_category() -> str:
    if _case_trace is None or _case_trace.export is None:
        return "unavailable"
    _case_trace.label()
    value = InstalledExportStep.model_validate(_case_trace.export.model_dump())
    if _case_trace.phase != "export_preview":
        raise ValueError("Export step requires its exact failure phase")
    return value.phase + "." + (value.format or "none")


def guest_stage(stage: str) -> None:
    if stage not in HOST:
        raise ValueError("Closed host stage required")
    trace = _current.get()
    if trace is not None:
        trace.stage = stage


def guest_failure(cleanup: str | None = None) -> None:
    trace = _current.get()
    if trace is not None:
        if trace.failure is None:
            trace.failure = trace.stage
        if cleanup is not None:
            if cleanup not in {"container", "image"}:
                raise ValueError("Exact owned cleanup kind required")
            trace.cleanup.add(cleanup)


def guest_frame(frame: DiagnosticFrame) -> None:
    trace = _current.get()
    if trace is not None:
        # Revalidate even constructed/mutated models; export only closed enums.
        fixed = DiagnosticFrame.model_validate(frame.model_dump())
        trace.phase = fixed.stage
        if fixed.kind == "failure":
            trace.reason, trace.error = fixed.reason, fixed.error or "none"
            trace.login = fixed.installed_login_phase or "none"
            trace.callback = fixed.installed_callback_delivery
            trace.login_timing = fixed.installed_login_timing
            trace.outcome = fixed.outcome_phase or "none"
            trace.deletion = fixed.job_deletion_phase
            trace.deletion_dialog = fixed.job_deletion_dialog_state
            trace.deletion_receipt = fixed.job_deletion_receipt_state
            trace.browser_failure = fixed.browser_failure_trace
            trace.suppression = fixed.contact_suppression_phase
            trace.focus = fixed.focus_exhaustion
            trace.export = fixed.installed_export_step


def observed_guest[**P, T](function: Callable[P, T]) -> Callable[P, T]:
    @wraps(function)
    def observed(*args: P.args, **kwargs: P.kwargs) -> T:
        global _first_failure, _case_trace
        trace = Trace()
        token = _current.set(trace)
        primary: BaseException | None = None
        try:
            return function(*args, **kwargs)
        except BaseException as error:
            primary = error
            guest_failure()
            raise
        finally:
            _current.reset(token)
            if (
                os.environ.get("EM_GUEST_OUTCOME_REPORT") == "true"
                or os.environ.get("EM_XML_CASE_OUTCOME_REPORT") == "true"
            ):
                try:
                    label = trace.label()
                    if os.environ.get("EM_XML_CASE_OUTCOME_REPORT") == "true":
                        if _case_trace is None or _case_trace.failure is None:
                            _case_trace = trace
                    if os.environ.get("EM_GUEST_OUTCOME_REPORT") == "true":
                        target = os.environ["GITHUB_OUTPUT"]
                        timing = _login_timing(trace)
                        if _first_failure is not None and _first_failure[0] == target:
                            label = _first_failure[1]
                            timing = _first_failure[2]
                        elif trace.failure is not None:
                            _first_failure = (target, label, timing)
                        with Path(target).open("a", encoding="ascii") as output:
                            output.write("guest_outcome=" + label + "\n")
                            if timing != "unavailable":
                                output.write("guest_login_timing=" + timing + "\n")
                except Exception:
                    if primary is None:
                        raise
                    primary.add_note("Fixed guest outcome reporting unavailable")

    return observed
