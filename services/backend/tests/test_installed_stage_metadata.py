"""Controlled-fake metadata tests; these do not execute installed acceptance."""

import ast
import inspect
import subprocess
import textwrap
import threading
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

import pytest
import test_installed_operator_acceptance as acceptance
from installed_operator_stage import InstalledStage, Stage, report_stage


@pytest.mark.parametrize("retained_reuse", [False, True])
@pytest.mark.parametrize(
    ("observed", "stage", "expected"),
    [
        (True, "confirm", "confirm"),
        (False, "confirm", "unavailable"),
        (True, "private\ninjected=value", "unavailable"),
    ],
)
def test_operator_publisher_order_is_closed_and_case_specific(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    retained_reuse: bool,
    observed: bool,
    stage: str,
    expected: str,
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    event = threading.Event()
    if observed:
        event.set()
    original = RuntimeError("private failure")
    with pytest.raises(RuntimeError) as caught:
        with acceptance.capture_operator_publisher_order(
            event, lambda: stage, retained_reuse=retained_reuse
        ):
            raise original
    assert caught.value is original
    prefix = "reuse_publisher" if retained_reuse else "operator_publisher"
    order = "publisher_handler_observed" if observed else "publisher_handler_not_observed"
    assert output.read_text() == f"{prefix}_order={order}\n{prefix}_stage={expected}\n"
    assert "private" not in output.read_text()


def test_operator_publisher_report_failure_preserves_browser_exception(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "missing" / "output"))
    original = ValueError("original")
    with pytest.raises(ValueError) as caught:
        with acceptance.capture_operator_publisher_order(
            threading.Event(), lambda: "confirm", retained_reuse=True
        ):
            raise original
    assert caught.value is original


@pytest.mark.parametrize("retained_reuse", [False, True])
def test_both_actual_entrypoints_use_shared_guarded_journey(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, retained_reuse: bool
) -> None:
    calls: list[bool] = []

    def journey(*args: object, retained_reuse: bool = False) -> None:
        calls.append(retained_reuse)

    monkeypatch.setattr(acceptance, "installed_journey", journey)
    monkeypatch.delenv("EM_INSTALLED_STAGE_REPORT", raising=False)
    entrypoint = (
        acceptance.test_required_installed_retained_reuse_journey
        if retained_reuse
        else acceptance.test_required_installed_https_operator_journey
    )
    entrypoint(None, tmp_path)  # type: ignore[arg-type]
    assert calls == [retained_reuse]


def test_actual_journey_wires_publisher_and_browser_observation() -> None:
    tree = ast.parse(inspect.getsource(acceptance.installed_journey))
    captures = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.With)
        and any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Name)
            and item.context_expr.func.id == "capture_operator_publisher_order"
            for item in node.items
        )
    ]
    assert len(captures) == 1
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_installed"
        for node in ast.walk(captures[0])
    )
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "finite"
    ]
    assert any(
        any(keyword.arg == "publisher_diagnostics" for keyword in call.keywords) for call in calls
    )


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("retained_reuse", [False, True])
def test_actual_nested_publisher_reports_fixed_failure_stage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, enabled: bool, retained_reuse: bool
) -> None:
    tree = ast.parse(inspect.getsource(acceptance.installed_journey))
    publish = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "publish"
    )
    factory = ast.parse(
        "def factory():\n"
        "    publication_passes = 0\n"
        "    publisher_failure_stage = None\n"
        "    return publish, lambda: publisher_failure_stage\n"
    )
    factory_node = cast(ast.FunctionDef, factory.body[0])
    factory_node.body.insert(-1, publish)
    ast.fix_missing_locations(factory)
    calls: list[bool] = []
    original = RuntimeError("Installed finite service command failed")
    original._em_finite_category = "exit_nonzero"  # type: ignore[attr-defined]

    def finite(*args: object, publisher_diagnostics: bool) -> str:
        calls.append(publisher_diagnostics)
        if publisher_diagnostics:
            original._em_publisher_stage = "claim" if retained_reuse else "confirm"  # type: ignore[attr-defined]
            original._em_publisher_claim = "claim_sql.sql_55p03.export"  # type: ignore[attr-defined]
        raise original

    class Stop:
        stopped = False

        def wait(self, _: float) -> bool:
            return self.stopped

        def set(self) -> None:
            self.stopped = True

    stop = Stop()
    event = threading.Event()
    release = threading.Event()
    release.set()
    errors: list[str] = []
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true" if enabled else "false")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    namespace = dict(acceptance.__dict__)
    namespace.update(
        {
            "stop": stop,
            "release": release,
            "installed": tmp_path,
            "configs": {"publisher": tmp_path},
            "finite": finite,
            "publisher_failure_observed": event,
            "errors": errors,
            "retained_reuse": retained_reuse,
        }
    )
    exec(compile(factory, "actual-publisher", "exec"), namespace)
    worker, stage = namespace["factory"]()
    worker()
    # Diagnostics are always requested so a transient claim refusal can be
    # recognised; a run of them longer than the cap is still fatal.
    attempts = acceptance.MAX_CONSECUTIVE_TRANSIENT_REFUSALS + 1 if retained_reuse else 1
    assert calls == [True] * attempts
    assert stage() == ("claim" if retained_reuse else "confirm")
    assert event.is_set() and stop.stopped and errors == ["RuntimeError"]
    if enabled:
        assert (tmp_path / "output").read_text() == "installed_publisher_failure=exit_nonzero\n" + (
            "reuse_publisher_claim=claim_sql.sql_55p03.export\n" if retained_reuse else ""
        )
    else:
        assert not (tmp_path / "output").exists()


def test_first_failure_survives_cleanup_stage(tmp_path: Path) -> None:
    stage = InstalledStage()
    stage.enter("api_readiness")
    stage.fail()
    stage.enter("resource_cleanup")
    stage.fail()
    output = tmp_path / "output"
    report_stage(stage, output)
    assert output.read_text() == "stage=api_readiness\n"


@pytest.mark.parametrize("value", ["private-data", "complete\nother=value", "", 1])
def test_unknown_or_injected_stage_refused(value: object, tmp_path: Path) -> None:
    stage = InstalledStage()
    with pytest.raises(ValueError):
        stage.enter(cast(Stage, value))
    stage.failure = cast(Stage, value)
    with pytest.raises(ValueError):
        report_stage(stage, tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_original_exception_and_failure_semantics_preserved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    original = AssertionError("private test value must never enter metadata")

    def failing(*args: object) -> None:
        stage = cast(InstalledStage, args[2])
        stage.enter("postconditions")
        raise original

    monkeypatch.setattr(acceptance, "installed_journey", failing)
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true")
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    with pytest.raises(AssertionError) as caught:
        acceptance.test_required_installed_https_operator_journey(None, tmp_path)  # type: ignore[arg-type]
    assert caught.value is original
    assert output.read_text() == "stage=postconditions\n"


def test_reporting_failure_does_not_replace_primary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    original = RuntimeError("original")

    def failing(*args: object) -> None:
        raise original

    monkeypatch.setattr(acceptance, "installed_journey", failing)
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "absent" / "output"))
    with pytest.raises(RuntimeError) as caught:
        acceptance.test_required_installed_https_operator_journey(None, tmp_path)  # type: ignore[arg-type]
    assert caught.value is original
    assert original.__notes__ == ["Fixed installed stage reporting failed"]


def test_success_metadata_and_default_no_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def success(*args: object) -> None:
        cast(InstalledStage, args[2]).enter("complete")

    monkeypatch.setattr(acceptance, "installed_journey", success)
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.delenv("EM_INSTALLED_STAGE_REPORT", raising=False)
    acceptance.test_required_installed_https_operator_journey(None, tmp_path)  # type: ignore[arg-type]
    assert not output.exists()
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true")
    acceptance.test_required_installed_https_operator_journey(None, tmp_path)  # type: ignore[arg-type]
    assert output.read_text() == "stage=complete\n"


@pytest.mark.parametrize("fails", [False, True])
def test_reuse_stage_reports_separately_and_preserves_original_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fails: bool
) -> None:
    original = TimeoutError("private sentinel")

    def journey(*args: object, **kwargs: object) -> None:
        assert kwargs == {"retained_reuse": True}
        stage = cast(InstalledStage, args[2])
        stage.enter("browser_execution_and_owned_cleanup" if fails else "complete")
        if fails:
            raise original

    monkeypatch.setattr(acceptance, "installed_journey", journey)
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true")
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    if fails:
        with pytest.raises(TimeoutError) as caught:
            acceptance.test_required_installed_retained_reuse_journey(None, tmp_path)  # type: ignore[arg-type]
        assert caught.value is original
        assert output.read_text() == "reuse_stage=browser_execution_and_owned_cleanup\n"
    else:
        acceptance.test_required_installed_retained_reuse_journey(None, tmp_path)  # type: ignore[arg-type]
        assert output.read_text() == "reuse_stage=complete\n"


def test_reuse_reporting_error_does_not_replace_original(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    original = RuntimeError("original")

    def failing(*args: object, **kwargs: object) -> None:
        raise original

    monkeypatch.setattr(acceptance, "installed_journey", failing)
    monkeypatch.setenv("EM_INSTALLED_STAGE_REPORT", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "absent" / "output"))
    with pytest.raises(RuntimeError) as caught:
        acceptance.test_required_installed_retained_reuse_journey(None, tmp_path)  # type: ignore[arg-type]
    assert caught.value is original
    assert original.__notes__ == ["Fixed installed reuse stage reporting failed"]


@pytest.mark.parametrize("mode", ["queued", "invalid", "unavailable"])
def test_reuse_export_snapshot_is_fixed_and_failure_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str
) -> None:
    import test_installed_xml_acceptance as xml

    def states(*args: object) -> list[dict[str, object]]:
        if mode == "unavailable":
            raise RuntimeError("private sentinel")
        return [
            {
                "format": "csv" if mode == "queued" else "private sentinel",
                "state": "queued",
                "attempts": 0,
                "lease_present": False,
                "lease_active": False,
                "pending": True,
                "confirmed": False,
                "delivered": False,
            }
        ]

    monkeypatch.setattr(xml, "owned_export_states", states)
    output = tmp_path / "output"
    acceptance.report_reuse_export_failure(
        "private sentinel", uuid4(), uuid4(), None, threading.Event(), False, True, output
    )
    expected = {
        "queued": "p00001.csv_queued.0.00100",
        "invalid": "unavailable",
        "unavailable": "p00001.sql_unavailable",
    }[mode]
    assert output.read_text() == "reuse_export_snapshot=" + expected + "\n"
    assert "private sentinel" not in output.read_text()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (subprocess.TimeoutExpired("private command", 20), "deadline"),
        (RuntimeError("Bounded installed publication receipt missing"), "invalid_receipt"),
        (RuntimeError("private sentinel"), "other"),
    ],
)
def test_publisher_failure_is_closed_and_preserves_first(
    tmp_path: Path, error: Exception, expected: str
) -> None:
    output = tmp_path / "output"
    acceptance.report_publisher_failure(error, output)
    acceptance.report_publisher_failure(RuntimeError("private later failure"), output)
    assert output.read_text() == "installed_publisher_failure=" + expected + "\n"
    assert "private" not in output.read_text()


@pytest.mark.parametrize(
    ("status", "stdout", "stderr", "expected"),
    [
        (1, b"", b"", "exit_nonzero"),
        (0, b"a" * 1025, b"", "stdout_limit"),
        (0, b"", b"a" * 1025, "stderr_limit"),
    ],
)
def test_finite_failure_categories_preserve_exception(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    status: int,
    stdout: bytes,
    stderr: bytes,
    expected: str,
) -> None:
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess([], status, stdout, stderr),
    )
    with pytest.raises(RuntimeError, match="^Installed finite service command failed$") as caught:
        acceptance.finite(tmp_path, "publish-once", tmp_path / "private")
    assert vars(caught.value)["_em_finite_category"] == expected
    output = tmp_path / "output"
    acceptance.report_publisher_failure(caught.value, output)
    assert output.read_text() == "installed_publisher_failure=" + expected + "\n"


def test_output_key_is_closed(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        report_stage(
            InstalledStage(),
            tmp_path / "output",
            cast(Literal["stage", "reuse_stage"], "other\ninjected"),
        )
    assert not (tmp_path / "output").exists()


def _publisher_under_test(
    module: Any, enclosing: Any, finite: Any, publish_limit: int
) -> tuple[Any, Any]:
    """Build the actual nested ``publish`` loop of an installed journey with fakes."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(enclosing)))
    publish = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "publish"
    )
    factory = ast.parse(
        "def factory():\n"
        "    publication_passes = 0\n"
        "    publisher_failure_stage = None\n"
        "    return publish, lambda: (publication_passes, publisher_failure_stage)\n"
    )
    factory_node = cast(ast.FunctionDef, factory.body[0])
    factory_node.body.insert(-1, publish)
    ast.fix_missing_locations(factory)

    class Stop:
        waits = 0
        stopped = False

        def wait(self, _: float) -> bool:
            self.waits += 1
            return self.stopped or self.waits > publish_limit

        def set(self) -> None:
            self.stopped = True

    stop = Stop()
    release = threading.Event()
    release.set()
    errors: list[str] = []
    namespace = dict(module.__dict__)
    namespace.update(
        {
            "stop": stop,
            "release": release,
            "installed": Path("."),
            "configs": {"publisher": Path(".")},
            "finite": finite,
            "publisher_failure_observed": threading.Event(),
            "errors": errors,
            "retained_reuse": False,
        }
    )
    exec(compile(factory, "actual-publisher", "exec"), namespace)
    worker, state = namespace["factory"]()
    return (lambda: worker()), (lambda: (state(), stop.stopped, errors))


def _claim_refusal(state: str) -> RuntimeError:
    error = RuntimeError("Installed finite service command failed")
    error._em_finite_category = "exit_nonzero"  # type: ignore[attr-defined]
    error._em_publisher_stage = "claim"  # type: ignore[attr-defined]
    error._em_publisher_claim = f"claim_sql.{state}.export"  # type: ignore[attr-defined]
    return error


@pytest.mark.parametrize("state", ["sql_55p03", "sql_40p01", "sql_40001"])
@pytest.mark.parametrize("module_name", ["operator", "xml"])
def test_transient_claim_refusal_does_not_stop_the_publisher(state: str, module_name: str) -> None:
    """CI 47505882569: one 55P03 claim refusal stopped the publisher for good and the
    export never became ready (export_preview ready_wait TimeoutError)."""
    import test_installed_xml_acceptance as xml_acceptance

    module, enclosing = (
        (acceptance, acceptance.installed_journey)
        if module_name == "operator"
        else (xml_acceptance, xml_acceptance.test_installed_controlled_xml_operator)
    )
    replies: list[object] = [_claim_refusal(state), _claim_refusal(state), "published=1"]

    def finite(*args: object, publisher_diagnostics: bool) -> str:
        assert publisher_diagnostics is True
        reply = replies.pop(0) if replies else "published=0"
        if isinstance(reply, BaseException):
            raise reply
        return cast(str, reply)

    worker, observed = _publisher_under_test(module, enclosing, finite, publish_limit=5)
    worker()
    (passes, stage), stopped, errors = observed()
    assert passes == 3 and stage is None and errors == [] and not stopped


@pytest.mark.parametrize("state", ["sql_em017", "sql_42501", "sql_57014"])
def test_other_claim_refusals_still_stop_the_publisher(state: str) -> None:
    def finite(*args: object, publisher_diagnostics: bool) -> str:
        raise _claim_refusal(state)

    worker, observed = _publisher_under_test(
        acceptance, acceptance.installed_journey, finite, publish_limit=5
    )
    worker()
    (passes, stage), stopped, errors = observed()
    assert passes == 0 and stage == "claim" and stopped and errors == ["RuntimeError"]


def test_transient_refusals_reset_after_a_successful_pass() -> None:
    cap = acceptance.MAX_CONSECUTIVE_TRANSIENT_REFUSALS
    replies: list[object] = [_claim_refusal("sql_55p03")] * cap + ["published=0"]
    replies += [_claim_refusal("sql_55p03")] * cap + ["published=0"]

    def finite(*args: object, publisher_diagnostics: bool) -> str:
        reply = replies.pop(0) if replies else "published=0"
        if isinstance(reply, BaseException):
            raise reply
        return cast(str, reply)

    worker, observed = _publisher_under_test(
        acceptance, acceptance.installed_journey, finite, publish_limit=2 * cap + 3
    )
    worker()
    (passes, _), stopped, errors = observed()
    assert not stopped and errors == [] and passes == 3


def test_transient_classifier_is_closed() -> None:
    ok = _claim_refusal("sql_55p03")
    assert acceptance.transient_publisher_refusal(ok)
    for stage, claim in [
        ("confirm", "claim_sql.sql_55p03.export"),
        ("claim", "authority_or_cleanup.sql_55p03.export"),
        ("claim", "claim_sql.sql_55p03"),
        ("claim", None),
    ]:
        error = RuntimeError()
        error._em_publisher_stage = stage  # type: ignore[attr-defined]
        error._em_publisher_claim = claim  # type: ignore[attr-defined]
        assert not acceptance.transient_publisher_refusal(error)
