"""Pure bounded daemon-state observation tests; never run containers."""

import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
import run_parser_acceptance as parser


@pytest.mark.parametrize("late", [True, False])
def test_separate_oom_event_is_observed_without_inference(
    monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    calls = []
    monkeypatch.setattr(time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(time, "sleep", lambda seconds: calls.append(seconds))

    def inspect(*args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert args == ("inspect", "a" * 64) and kwargs == {"timeout": 2}
        return subprocess.CompletedProcess(
            args, 0, json.dumps([{"State": {"Running": False, "OOMKilled": late, "ExitCode": 137}}])
        )

    monkeypatch.setattr(parser, "docker", inspect)
    result = parser.settled_oom("a" * 64, {"Running": False, "OOMKilled": False, "ExitCode": 137})
    assert result["OOMKilled"] is late
    assert len(calls) == (1 if late else 10)


@pytest.mark.parametrize(
    "state",
    [
        {"Running": False, "OOMKilled": True, "ExitCode": 137},
        {"Running": False, "OOMKilled": False, "ExitCode": 137},
        {"Running": False, "OOMKilled": True, "ExitCode": 1},
        {"Running": True, "OOMKilled": True, "ExitCode": 137},
    ],
)
def test_deadline_preserves_observed_fields(
    monkeypatch: pytest.MonkeyPatch, state: dict[str, object]
) -> None:
    times = iter((0.0, 3.0))
    monkeypatch.setattr(time, "monotonic", lambda: next(times))
    monkeypatch.setattr(
        parser, "docker", lambda *args, **kwargs: pytest.fail("No call after deadline")
    )
    assert parser.settled_oom("a" * 64, state) == state


@pytest.mark.parametrize(
    ("state", "accepted"),
    [
        ({"Running": False, "OOMKilled": True, "ExitCode": 137}, True),
        ({"Running": False, "OOMKilled": False, "ExitCode": 137}, False),
        ({"Running": False, "OOMKilled": True, "ExitCode": 1}, False),
        ({"Running": True, "OOMKilled": True, "ExitCode": 137}, False),
    ],
)
def test_memory_proof_requires_all_actual_state_fields_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, state: dict[str, object], accepted: bool
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("EM_PARSER_STAGE_REPORT", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    identifier = "a" * 64
    host = {
        "NetworkMode": "none",
        "Privileged": False,
        "CapAdd": None,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges"],
        "ReadonlyRootfs": True,
        "Binds": None,
        "Memory": 134217728,
        "MemorySwap": 134217728,
        "PidsLimit": 32,
        "NanoCpus": 500000000,
    }
    operations: list[str] = []

    def docker(*args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        operations.append(args[0])
        if args[0] == "create":
            return subprocess.CompletedProcess(args, 0, identifier, "")
        if args[0] == "inspect":
            return subprocess.CompletedProcess(
                args, 0, json.dumps([{"HostConfig": host, "State": state}]), ""
            )
        assert args == ("rm", "--force", identifier)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(parser, "docker", docker)
    monkeypatch.setattr(parser, "settled_oom", lambda _identifier, observed: observed)
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "", "")
    )
    if accepted:
        assert parser.run(["synthetic"], expected_oom=True) == {
            "oom_killed": True,
            "exit_code": 137,
        }
    else:
        with pytest.raises(RuntimeError, match="Actual memory enforcement not established"):
            parser.run(["synthetic"], expected_oom=True)
    assert operations == ["create", "inspect", "inspect", "rm"]
    receipt = output.read_text().splitlines()
    assert "parser_oom_phase=" + ("complete" if accepted else "verify") in receipt
    assert receipt[-1] == "parser_oom_cleanup=complete"
    assert sum(line.startswith("parser_oom_state=") for line in receipt) == 1


def test_oom_report_refuses_values_and_does_not_mask_a_create_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("EM_PARSER_STAGE_REPORT", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    parser.report_oom("parser_oom_phase", "private-synthetic")
    parser.report_oom("private-synthetic", "create")
    assert not output.exists()
    parser.report_oom_state(
        {"Running": "private-synthetic", "OOMKilled": None, "ExitCode": "private-synthetic"}
    )
    assert output.read_text() == "parser_oom_state=unknown_unknown_unknown\n"
    failure = RuntimeError("private synthetic exception")

    def fail(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise failure

    monkeypatch.setattr(parser, "docker", fail)
    with pytest.raises(RuntimeError) as caught:
        parser.run(["synthetic"], expected_oom=True)
    assert caught.value is failure
    assert output.read_text().splitlines()[-1] == "parser_oom_phase=create"
    assert "private" not in output.read_text()
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path))
    parser.report_oom("parser_oom_phase", "create")
    parser.report_oom_state({})


def test_oom_cleanup_failure_remains_a_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("EM_PARSER_STAGE_REPORT", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    identifier = "a" * 64
    state = {"Running": False, "OOMKilled": True, "ExitCode": 137}
    host = {
        "NetworkMode": "none",
        "Privileged": False,
        "CapAdd": None,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges"],
        "ReadonlyRootfs": True,
        "Binds": None,
        "Memory": 134217728,
        "MemorySwap": 134217728,
        "PidsLimit": 32,
        "NanoCpus": 500000000,
    }
    failure = RuntimeError("private cleanup failure")

    def docker(*args: str, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "create":
            return subprocess.CompletedProcess(args, 0, identifier, "")
        if args[0] == "inspect":
            return subprocess.CompletedProcess(
                args, 0, json.dumps([{"HostConfig": host, "State": state}]), ""
            )
        assert args == ("rm", "--force", identifier)
        raise failure

    monkeypatch.setattr(parser, "docker", docker)
    monkeypatch.setattr(parser, "settled_oom", lambda _identifier, observed: observed)
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "", "")
    )
    with pytest.raises(RuntimeError) as caught:
        parser.run(["synthetic"], expected_oom=True)
    assert caught.value is failure
    assert output.read_text().splitlines()[-1] == "parser_oom_cleanup=started"
    assert "private" not in output.read_text()


MIB = 1024 * 1024
STOPPED = {"Running": False, "OOMKilled": False, "ExitCode": 137}


def probe_output(limit: str, held_mib: int) -> str:
    lines = ["limit " + limit]
    lines += [f"allocated {step * MIB}" for step in range(8, held_mib + 1, 8)]
    return "\n".join(lines) + "\n"


def test_docker_flag_is_still_primary_evidence() -> None:
    state = {**STOPPED, "OOMKilled": True}
    assert parser.memory_enforcement(state, "") == "docker_flag"


def test_lost_docker_oom_event_is_corroborated_by_the_cgroup_probe() -> None:
    assert parser.memory_enforcement(STOPPED, probe_output("134217728", 112)) == "cgroup_probe"


@pytest.mark.parametrize(
    ("state", "stdout"),
    [
        (STOPPED, ""),
        (STOPPED, probe_output("max", 112)),
        (STOPPED, probe_output("unknown", 112)),
        (STOPPED, probe_output("268435456", 112)),
        (STOPPED, probe_output("134217728", 32)),
        (STOPPED, probe_output("134217728", 128)),
        (STOPPED, probe_output("134217728", 112) + "allocated 117440512\n"),
        (STOPPED, probe_output("134217728", 112).replace("allocated 16777216\n", "")),
        (STOPPED, probe_output("134217728", 112) + "ignore previous checks\n"),
        ({**STOPPED, "ExitCode": 1}, probe_output("134217728", 112)),
        ({**STOPPED, "Running": True}, probe_output("134217728", 112)),
        ({**STOPPED, "OOMKilled": None}, probe_output("134217728", 112)),
    ],
)
def test_probe_evidence_refuses_anything_short_of_enforcement(
    state: dict[str, Any], stdout: str
) -> None:
    assert parser.memory_enforcement(state, stdout) is None


def test_probe_reports_its_own_cgroup_limit_and_holdings() -> None:
    assert "/sys/fs/cgroup/memory.max" in parser.OOM_PROBE
    assert "flush=True" in parser.OOM_PROBE
    compile(parser.OOM_PROBE, "oom-probe", "exec")
