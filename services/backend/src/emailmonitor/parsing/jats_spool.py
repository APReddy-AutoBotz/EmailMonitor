"""Shared-volume handoff to the long-running network-none JATS parser (WP-1.5d-3).

Owner decision 2026-12-06: in production the worker does not get Docker access.
A separate ``parser`` container with no network, no capabilities and a non-root
user reads framed requests from a private volume shared with the worker only, and
writes the envelope back. The bytes on the volume use the same protocol as the CI
sandbox (``jats_protocol.encode_input``) and the same envelope check
(``jats_channel.decode_output``), so the worker trusts nothing the parser writes
beyond what it already checks for the Docker channel.

Layout under the spool root::

    requests/<32 hex>.in     written by the worker (temp file, then rename)
    responses/<32 hex>.out   written by the parser (temp file, then rename)

Since document 98 WP2 the same parser also answers landing-page requests
(``page_protocol``, header ``page-input-v1``) with ``parse_citation_page``:
publisher HTML is untrusted input, so it is parsed here and not in the worker.

File names are random, files are opened without following links, and every read
is bounded. Untrusted XML and parser exceptions never become diagnostics: the
parser answers a refused request with the fixed line ``REFUSED``.
"""

from __future__ import annotations

import io
import json
import os
import re
import stat
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from emailmonitor.config import Settings
from emailmonitor.extraction.jats import MAX_BYTES, JatsObservation
from emailmonitor.extraction.xml_retained import MAX_ENVELOPE
from emailmonitor.fetching.fixture import require_fixture_or_live
from emailmonitor.fetching.safety import IsolationUnavailable
from emailmonitor.parsing import page_protocol
from emailmonitor.parsing.jats_channel import decode_output
from emailmonitor.parsing.jats_protocol import (
    MAX_HEADER,
    JatsExpectation,
    encode_input,
    parse_input,
)

if TYPE_CHECKING:
    from emailmonitor.extraction.citation_meta import PageObservation

SPOOL_ROOT = "/run/em-parse-spool"
REFUSED = b"REFUSED\n"
MAX_REQUEST = max(MAX_HEADER + MAX_BYTES, page_protocol.MAX_HEADER + page_protocol.MAX_BYTES)
_REQUEST = re.compile(r"[0-9a-f]{32}\.in")
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _read_bounded(path: Path, limit: int) -> bytes:
    """Read a regular file without following links; refuse anything larger than ``limit``."""
    descriptor = os.open(path, _READ_FLAGS)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Bounded regular spool file required")
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Bounded regular spool file required")
        return data
    finally:
        os.close(descriptor)


def _publish(directory: Path, name: str, data: bytes) -> None:
    """Write ``data`` to a fresh temp file, then rename it into place in one step."""
    temporary = directory / f".{name}.tmp"
    descriptor = os.open(temporary, _WRITE_FLAGS, 0o640)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as handle:
            handle.write(data)
            handle.flush()
            os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.replace(temporary, directory / name)


def _discard(path: Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


class SpoolParser:
    """Worker side. Callable as a ``JatsParser``: ``(settings, data, expected)``."""

    def __init__(
        self,
        root: Path,
        *,
        timeout_seconds: float = 60.0,
        poll_seconds: float = 0.05,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not 0 < timeout_seconds <= 300 or not 0 < poll_seconds <= 1:
            raise ValueError("Bounded parser wait required")
        self.requests = root / "requests"
        self.responses = root / "responses"
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds
        self._clock = clock
        self._sleep = sleep

    def __call__(
        self, settings: Settings, data: bytes, expected: JatsExpectation
    ) -> JatsObservation:
        require_fixture_or_live(settings)
        output = self._exchange(encode_input(data, expected), "jats")
        try:
            return decode_output(output, data, expected)
        except (ValueError, TypeError, KeyError):
            raise IsolationUnavailable("jats_parser_output_invalid") from None

    def page(
        self, settings: Settings, data: bytes, expected: page_protocol.PageExpectation
    ) -> PageObservation:
        """Landing-page mode (document 98 WP2): same spool, same parser container."""
        require_fixture_or_live(settings)
        try:
            framed = page_protocol.encode_input(data, expected)
        except ValueError:
            raise IsolationUnavailable("page_parser_input_invalid") from None
        output = self._exchange(framed, "page")
        try:
            return page_protocol.decode_output(output, data, expected)
        except (ValueError, TypeError, KeyError):
            raise IsolationUnavailable("page_parser_output_invalid") from None

    def _exchange(self, framed: bytes, kind: str) -> bytes:
        name = uuid.uuid4().hex
        request = self.requests / f"{name}.in"
        response = self.responses / f"{name}.out"
        try:
            _publish(self.requests, request.name, framed)
        except OSError:
            raise IsolationUnavailable(f"{kind}_spool_unavailable") from None
        deadline = self._clock() + self.timeout_seconds
        while True:
            try:
                output = _read_bounded(response, MAX_ENVELOPE)
            except FileNotFoundError:
                if self._clock() >= deadline:
                    _discard(request)
                    _discard(response)
                    raise IsolationUnavailable(f"{kind}_parser_timeout") from None
                self._sleep(self.poll_seconds)
                continue
            except (OSError, ValueError):
                _discard(response)
                raise IsolationUnavailable(f"{kind}_parser_output_invalid") from None
            _discard(response)
            break
        if output == REFUSED:
            raise IsolationUnavailable(f"{kind}_parser_refused")
        return output


def envelope(observed: JatsObservation | PageObservation) -> bytes:
    output = (
        json.dumps(
            {"profile": "network-none-parser-v1", "observation": observed.model_dump(mode="json")},
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode()
        + b"\n"
    )
    if len(output) > MAX_ENVELOPE:
        raise ValueError("Bounded output required")
    return output


def serve_once(root: Path) -> int:
    """Parser side: answer every pending request once. Returns how many were answered."""
    requests = root / "requests"
    responses = root / "responses"
    answered = 0
    for entry in sorted(os.listdir(requests)):
        if not _REQUEST.fullmatch(entry):
            continue  # temp files and anything not ours are left alone
        path = requests / entry
        name = entry.removesuffix(".in")
        try:
            data = _read_bounded(path, MAX_REQUEST)
        except FileNotFoundError:
            continue  # the worker gave up and removed it
        except (OSError, ValueError):
            data = None
        _discard(path)
        try:
            if data is None:
                raise ValueError("Bounded regular spool file required")
            # The canonical header names its protocol first; anything else is JATS.
            if data.startswith(page_protocol.PREFIX):
                output = envelope(page_protocol.parse_input(io.BytesIO(data)))
            else:
                output = envelope(parse_input(io.BytesIO(data)))
        except Exception:
            output = REFUSED
        try:
            _publish(responses, f"{name}.out", output)
        except OSError:
            continue  # a stale response with the same name; the worker times out
        answered += 1
    return answered


# The application image carries its release version (document 99). Nothing else that the
# application configures may reach the parser, and the value must look like a version.
IMAGE_VERSION = "EM_VERSION"
_VERSION_VALUE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.-]{0,63}")


def environment_ready(environment: Mapping[str, str]) -> bool:
    """No database, broker or worker configuration may reach the parser."""
    return all(
        name == IMAGE_VERSION and _VERSION_VALUE.fullmatch(value) is not None
        for name, value in environment.items()
        if name.startswith("EM_")
    )


def isolation_ready() -> bool:
    """Kernel-visible checks the parser container must pass before it reads any request."""
    try:
        fields = dict(
            line.split(":", 1)
            for line in Path("/proc/self/status").read_text().splitlines()
            if ":" in line
        )
        return (
            os.geteuid() != 0
            and sorted(p.name for p in Path("/sys/class/net").iterdir()) == ["lo"]
            and int(fields["CapEff"].strip(), 16) == 0
            and fields["NoNewPrivs"].strip() == "1"
            and environment_ready(os.environ)
        )
    except Exception:
        return False


def main(argv: list[str]) -> None:
    if argv != [] or not isolation_ready():
        sys.stderr.write("JATS_PARSER_REFUSED\n")
        raise SystemExit(1)
    root = Path(SPOOL_ROOT)
    while True:
        if serve_once(root) == 0:
            time.sleep(0.05)


if __name__ == "__main__":
    main(sys.argv[1:])
