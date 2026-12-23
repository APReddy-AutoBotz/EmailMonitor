#!/usr/bin/env python3
"""Start the demo with sample data on this computer (document 115, option A).

    uv run --project services/backend python scripts/demo.py

The first run also installs the screens' parts. It starts the demo server and the
screens, both for this computer only, and stops both with Ctrl+C. ``--check`` asks for a
few pages through the screens' address, then stops.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "web"
VITE = WEB / "node_modules" / "vite" / "bin" / "vite.js"
HOST, SERVER, SCREENS = "127.0.0.1", 8000, 5173
ADDRESS = f"http://{HOST}:{SCREENS}"
WAIT_SECONDS = 90


class Refused(RuntimeError):
    pass


def installed() -> bool:
    """The screens' parts are there and not older than the list they come from."""
    record = WEB / "node_modules" / ".modules.yaml"
    lock = WEB / "pnpm-lock.yaml"
    return VITE.is_file() and record.is_file() and record.stat().st_mtime >= lock.stat().st_mtime


def install(npx: str | None) -> None:
    """The project's own pnpm version, without a global install or administrator rights."""
    if npx is None:
        raise Refused("npx is missing; it comes with Node.js 24")
    manager = json.loads((WEB / "package.json").read_text(encoding="utf-8"))["packageManager"]
    print("Installing the screens. This happens once and after an update.", flush=True)
    command = [npx, "--yes", manager, "install", "--frozen-lockfile"]
    if subprocess.run(command, cwd=WEB, check=False).returncode != 0:
        raise Refused("The screens could not be installed; the reason is above")
    os.utime(WEB / "node_modules" / ".modules.yaml")


def ready(node: str | None) -> str:
    """The Node.js program, once nothing stands in the way of a start."""
    if node is None:
        raise Refused("Node.js 24 is not installed, or this window was opened before it was")
    for port in (SERVER, SCREENS):
        with socket.socket() as probe:
            if probe.connect_ex((HOST, port)) == 0:
                raise Refused(f"Port {port} is in use. Stop the other program, then try again")
    return node


def get(path: str, port: int = SCREENS) -> bytes:
    with urllib.request.urlopen(f"http://{HOST}:{port}{path}", timeout=10) as response:
        return bytes(response.read())


def wait(running: list[subprocess.Popen[bytes]], port: int) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        if any(process.poll() is not None for process in running):
            raise Refused("The demo stopped while starting; the reason is above")
        try:
            if json.loads(get("/healthz", port)) == {"status": "ok"}:
                return
        except (OSError, ValueError):
            pass
        if time.monotonic() > deadline:
            raise Refused(f"The demo did not answer within {WAIT_SECONDS} seconds")
        time.sleep(0.5)


def check() -> None:
    """The page, the sign-in and the sample contacts, as a browser would ask for them."""
    if b'id="root"' not in get("/"):
        raise Refused("The page is not the application")
    membership = json.loads(get("/api/v1/auth/session"))["memberships"][0]
    contacts = json.loads(get(f"/api/v1/organizations/{membership['organization_id']}/contacts"))
    if not contacts["items"]:
        raise Refused("The demo has no sample contacts")
    print(f"Checked: page, sign-in and {len(contacts['items'])} sample contacts.")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start the demo with sample data")
    parser.add_argument("--check", action="store_true", help="check a few pages, then stop")
    options = parser.parse_args(arguments)
    running: list[subprocess.Popen[bytes]] = []
    try:
        node = ready(shutil.which("node"))
        if not installed():
            install(shutil.which("npx"))
        source = str(ROOT / "services" / "backend" / "src")
        server = [sys.executable, "-m", "uvicorn", "emailmonitor.dev_server:app"]
        server += ["--app-dir", source, "--host", HOST, "--port", str(SERVER)]
        server += ["--log-level", "warning"]
        running.append(subprocess.Popen(server, cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"}))
        wait(running, SERVER)
        screens = [node, str(VITE), "--port", str(SCREENS), "--strictPort", "--logLevel", "warn"]
        running.append(subprocess.Popen(screens, cwd=WEB))
        wait(running, SCREENS)
        if options.check:
            check()
            return 0
        print(
            f"\nThe demo is running. Open {ADDRESS} in your browser and choose\n"
            '"Sign in with configured identity". No password is asked.\n'
            "Press Ctrl+C here to stop it.",
            flush=True,
        )
        while all(process.poll() is None for process in running):
            time.sleep(0.5)
        raise Refused("The demo stopped by itself; the reason is above")
    except Refused as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    finally:
        for process in running:
            process.terminate()
        for process in running:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
