"""Start the live-article reader from the real application image (documents 95 and 99).

Builds the image from ``app.Dockerfile`` and starts the ``parse-spool`` service exactly
as the production Compose files define it, in a project of its own with its own volume.
It must stay up and answer a request, and it must refuse to start when one more
application variable reaches it. Unit tests cannot see what the image itself sets.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy" / "compose"
PROJECT = "em-parse-spool-check"
PROBE = """
import pathlib, sys, time
root = pathlib.Path("/run/em-parse-spool")
name = "a" * 32
staged = root / "requests" / (name + ".tmp")
staged.write_bytes(b"not a request")
staged.rename(root / "requests" / (name + ".in"))
answer = root / "responses" / (name + ".out")
for _ in range(100):
    if answer.is_file():
        sys.exit(0)
    time.sleep(0.1)
sys.exit(3)
"""


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    files = ("-f", str(COMPOSE / "compose.yaml"), "-f", str(COMPOSE / "compose.production.yaml"))
    environment = dict(
        os.environ,
        EM_POSTGRES_PASSWORD="image-check",
        EM_RABBITMQ_PASSWORD="image-check",
        EM_SECRETS_DIR=str(ROOT / "deploy"),
        EM_VERSION="0.0.0-check",
    )
    done = subprocess.run(
        ["docker", "compose", "-p", PROJECT, *files, "--profile", "production", *args],
        capture_output=True,
        text=True,
        env=environment,
        timeout=900,
        check=False,
    )
    if check and done.returncode != 0:
        raise SystemExit(f"docker compose {args[0]} failed:\n{done.stderr[-2000:]}")
    return done


def main() -> None:
    try:
        compose("build", "api")
        compose("up", "-d", "--no-deps", "parse-spool")
        time.sleep(3)
        logs = compose("logs", "--no-color", "parse-spool").stdout
        if "parse-spool" not in compose("ps", "--services", "--status", "running").stdout:
            raise SystemExit(f"parse-spool did not stay up:\n{logs[-1000:]}")
        probe = compose("exec", "-T", "parse-spool", "python", "-c", PROBE, check=False)
        if probe.returncode != 0:
            raise SystemExit(f"parse-spool gave no answer (exit {probe.returncode})")
        refused = compose(
            "run", "--rm", "--no-deps", "-e", "EM_WORKER_CONFIG=x", "parse-spool", check=False
        )
        if refused.returncode != 1 or "JATS_PARSER_REFUSED" not in refused.stderr + refused.stdout:
            raise SystemExit("parse-spool accepted another application variable")
    finally:
        compose("down", "--volumes", "--timeout", "5", check=False)
    print("PASS: parse-spool starts from the application image, answers, and refuses EM_ settings")


if __name__ == "__main__":
    main()
