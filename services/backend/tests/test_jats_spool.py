"""WP-1.5d-3: shared-volume handoff to the network-none JATS parser (no network).

The worker writes a framed request and waits for the envelope; the parser daemon
answers each request once. These tests run both sides in one process on a
temporary folder: the container boundary itself (no network, no capabilities,
non-root) is the Compose file's job and is checked by ``isolation_ready``.
"""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import pytest
from emailmonitor.config import Settings
from emailmonitor.extraction.jats import parse_jats_xml
from emailmonitor.extraction.xml_retained import MAX_ENVELOPE
from emailmonitor.fetching.safety import IsolationUnavailable
from emailmonitor.parsing import jats_spool
from emailmonitor.parsing.jats_protocol import JatsExpectation, encode_input
from emailmonitor.parsing.jats_spool import REFUSED, SpoolParser, envelope, serve_once
from emailmonitor.sources import open_access_documents as registry
from emailmonitor.sources.openaccess import PmcIdentifier

PLOS = registry.BY_URL["https://synthetic.publisher.example/oa/PMC10293847.xml"]
DATA = registry.fixture_bytes(PLOS)
EXPECTED = JatsExpectation(
    requested_identifier=PLOS.identifier, content_digest=hashlib.sha256(DATA).hexdigest()
)
LIVE = Settings(
    environment="production",
    live_sources=frozenset({"europe-pmc"}),
    live_approval_reference="owner-decision-2026-11-19",
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "requests").mkdir()
    (tmp_path / "responses").mkdir()
    return tmp_path


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def daemon_sleep(root: Path, clock: Clock) -> object:
    """A worker ``sleep`` that lets the parser answer, as the other container would."""

    def sleep(seconds: float) -> None:
        clock.now += seconds
        serve_once(root)

    return sleep


def worker(root: Path, clock: Clock, sleep: object, timeout: float = 5.0) -> SpoolParser:
    return SpoolParser(root, timeout_seconds=timeout, clock=clock, sleep=sleep)  # type: ignore[arg-type]


def test_round_trip_returns_the_checked_observation_and_leaves_nothing(root: Path) -> None:
    clock = Clock()
    observed = worker(root, clock, daemon_sleep(root, clock))(LIVE, DATA, EXPECTED)
    assert observed.requested_identifier == PLOS.identifier
    assert observed.content_digest == EXPECTED.content_digest
    assert os.listdir(root / "requests") == [] and os.listdir(root / "responses") == []


def test_round_trip_with_a_real_daemon_thread(root: Path) -> None:
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            serve_once(root)
            stop.wait(0.01)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    try:
        observed = SpoolParser(root, timeout_seconds=10)(LIVE, DATA, EXPECTED)
    finally:
        stop.set()
        thread.join()
    assert observed.content_digest == EXPECTED.content_digest


def test_fixture_mode_is_also_accepted_and_other_processes_are_refused(root: Path) -> None:
    clock = Clock()
    fixture = Settings(environment="test", fixture_mode=True)
    assert worker(root, clock, daemon_sleep(root, clock))(fixture, DATA, EXPECTED)
    for settings in (Settings(environment="production"), Settings(environment="test")):
        with pytest.raises(IsolationUnavailable):
            worker(root, clock, daemon_sleep(root, clock))(settings, DATA, EXPECTED)
    assert os.listdir(root / "requests") == []


def test_no_answer_times_out_and_removes_the_request(root: Path) -> None:
    clock = Clock()

    def sleep(seconds: float) -> None:
        clock.now += seconds

    with pytest.raises(IsolationUnavailable, match="jats_parser_timeout"):
        worker(root, clock, sleep, timeout=1.0)(LIVE, DATA, EXPECTED)
    assert os.listdir(root / "requests") == []


def test_mismatched_bytes_are_refused_before_anything_is_written(root: Path) -> None:
    clock = Clock()
    with pytest.raises(ValueError):
        worker(root, clock, daemon_sleep(root, clock))(LIVE, DATA + b" ", EXPECTED)
    assert os.listdir(root / "requests") == []


def test_parser_refusal_is_a_fixed_line(root: Path) -> None:
    broken = b"<article><front>"  # not well-formed: the parser refuses it
    other = JatsExpectation(
        requested_identifier=PmcIdentifier(value="PMC1234"),
        content_digest=hashlib.sha256(broken).hexdigest(),
    )
    (root / "requests" / ("a" * 32 + ".in")).write_bytes(encode_input(broken, other))
    (root / "requests" / ("b" * 32 + ".in")).write_bytes(b"not a framed request")
    assert serve_once(root) == 2
    assert (root / "responses" / ("a" * 32 + ".out")).read_bytes() == REFUSED
    assert (root / "responses" / ("b" * 32 + ".out")).read_bytes() == REFUSED
    assert os.listdir(root / "requests") == []


def test_daemon_ignores_names_that_are_not_requests_and_never_follows_links(
    root: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    secret = tmp_path_factory.mktemp("outside") / "secret.xml"
    secret.write_bytes(encode_input(DATA, EXPECTED))
    for name in (".tmp", "x.in", "A" * 32 + ".in", "c" * 31 + ".in", "d" * 32 + ".out"):
        (root / "requests" / name).write_bytes(b"x")
    os.symlink(secret, root / "requests" / ("e" * 32 + ".in"))
    assert serve_once(root) == 1
    # the link was removed and answered with a refusal, never read
    assert (root / "responses" / ("e" * 32 + ".out")).read_bytes() == REFUSED
    assert sorted(os.listdir(root / "requests")) == sorted(
        [".tmp", "x.in", "A" * 32 + ".in", "c" * 31 + ".in", "d" * 32 + ".out"]
    )


def test_oversized_request_is_refused_without_parsing(root: Path) -> None:
    (root / "requests" / ("f" * 32 + ".in")).write_bytes(b"x" * (jats_spool.MAX_REQUEST + 1))
    assert serve_once(root) == 1
    assert (root / "responses" / ("f" * 32 + ".out")).read_bytes() == REFUSED


class Forger:
    """Stands in for a compromised parser: answers with ``reply`` instead of parsing."""

    def __init__(self, root: Path, clock: Clock, reply: bytes | None, link: Path | None = None):
        self.root, self.clock, self.reply, self.link = root, clock, reply, link

    def __call__(self, seconds: float) -> None:
        self.clock.now += seconds
        for entry in os.listdir(self.root / "requests"):
            if entry.endswith(".in"):
                target = self.root / "responses" / entry.replace(".in", ".out")
                if self.link is not None:
                    os.symlink(self.link, target)
                else:
                    assert self.reply is not None
                    target.write_bytes(self.reply)
                os.unlink(self.root / "requests" / entry)


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (REFUSED, "jats_parser_refused"),
        (b"{}\n", "jats_parser_output_invalid"),
        (b"x" * (MAX_ENVELOPE + 1), "jats_parser_output_invalid"),
        (b"", "jats_parser_output_invalid"),
    ],
)
def test_worker_trusts_only_a_matching_envelope(root: Path, reply: bytes, reason: str) -> None:
    clock = Clock()
    with pytest.raises(IsolationUnavailable, match=reason):
        worker(root, clock, Forger(root, clock, reply))(LIVE, DATA, EXPECTED)
    assert os.listdir(root / "responses") == []


def test_worker_refuses_an_envelope_for_other_bytes(root: Path) -> None:
    forged = parse_jats_xml(DATA, PLOS.identifier).model_copy(update={"content_digest": "0" * 64})
    clock = Clock()
    with pytest.raises(IsolationUnavailable, match="jats_parser_output_invalid"):
        worker(root, clock, Forger(root, clock, envelope(forged)))(LIVE, DATA, EXPECTED)


def test_worker_never_follows_a_response_link(
    root: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    clock = Clock()
    elsewhere = tmp_path_factory.mktemp("outside") / "reply"
    elsewhere.write_bytes(REFUSED)
    with pytest.raises(IsolationUnavailable, match="jats_parser_output_invalid"):
        worker(root, clock, Forger(root, clock, None, link=elsewhere))(LIVE, DATA, EXPECTED)
    assert elsewhere.read_bytes() == REFUSED and os.listdir(root / "responses") == []


def test_missing_spool_is_isolation_unavailable(tmp_path: Path) -> None:
    clock = Clock()
    with pytest.raises(IsolationUnavailable, match="jats_spool_unavailable"):
        worker(tmp_path / "absent", clock, lambda _: None)(LIVE, DATA, EXPECTED)


def test_waits_are_bounded(root: Path) -> None:
    for timeout, poll in ((0, 0.05), (301, 0.05), (5, 0), (5, 2)):
        with pytest.raises(ValueError):
            SpoolParser(root, timeout_seconds=timeout, poll_seconds=poll)


def test_only_the_image_version_may_be_an_application_variable() -> None:
    ready = jats_spool.environment_ready
    assert ready({"PATH": "/usr/bin"})
    for version in ("local", "1.2.0", "1.2.0-rc.1"):
        assert ready({"PATH": "/usr/bin", "EM_VERSION": version})
    for value in ("", "a b", "1.0.0\n", "postgresql://u:p@postgres/db", "x" * 65):
        assert not ready({"EM_VERSION": value})
    for name in ("EM_WORKER_CONFIG", "EM_DATABASE_URL", "EM_VERSION_URL", "EM_"):
        assert not ready({"EM_VERSION": "local", name: "x"})


def test_daemon_refuses_to_start_outside_its_container(monkeypatch: pytest.MonkeyPatch) -> None:
    # This test process has a network interface other than lo, or capabilities,
    # or EM_ variables; any one is enough to refuse.
    monkeypatch.setenv("EM_WORKER_CONFIG", "x")
    assert jats_spool.isolation_ready() is False
    with pytest.raises(SystemExit):
        jats_spool.main([])
    with pytest.raises(SystemExit):
        jats_spool.main(["--root", "/tmp"])
