"""Install EmailMonitor from nothing with ``setup.py`` and sign in (document 119).

    python scripts/selfhost/install_acceptance.py [--no-build]

It runs the real setup command against a throwaway Docker project: the real image,
PostgreSQL, RabbitMQ, certificate and containers. Only the internet side is replaced:
``check_issuer.py`` stands in for the egress proxy and the sign-in service, so nothing
outside is contacted. It checks that

1. an unapproved sign-in address is refused before anything is written;
2. the setup page shows the account ID and gives no session;
3. after ``finish`` that account signs in as owner, and another account is refused;
4. all services keep running, and repeating both commands changes nothing;
5. the certificate can be renewed;
6. a backup restores into an empty database after the data is lost, and the owner
   signs in again (``ops.py backup`` and ``restore``);
7. an update backs up, migrates, starts the new version and keeps it (``ops.py upgrade``);
8. no password or key was printed.

The project, its volumes and ``deploy/compose/.env`` are removed afterwards. It refuses
to run where a ``.env`` already exists, so it can never touch a real installation.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ops  # noqa: E402

PROJECT = "em-install-check"
HOST = "issuer.example.test"
CLIENT = {"client_id": "install-check-client", "client_secret": "install-check-only"}
OVERRIDE = """\
services:
  egress-proxy:
    image: emailmonitor-app:local
    entrypoint: ["python", "/check/check_issuer.py", "/shared"]
    user: "65532:65532"
    volumes: !override
      - {here}/check_issuer.py:/check/check_issuer.py:ro
      - {shared}:/shared
    tmpfs: !override
      - /tmp:size=8m
    healthcheck:
      test: ["CMD", "test", "-s", "/shared/issuer.crt"]
      interval: 1s
      retries: 20
  api:
    environment:
      SSL_CERT_FILE: /shared/issuer.crt
    volumes:
      - {shared}:/shared:ro
"""
printed: list[str] = []


def check(what: str, good: bool) -> None:
    print(f"{'ok' if good else 'FAILED'}: {what}", flush=True)
    if not good:
        raise SystemExit(1)


def setup(*arguments: str, script: str = "setup.py") -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, str(HERE / script), *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    printed.append(result.stdout)
    if result.returncode:
        print(result.stdout[-3000:])
    return result


class Browser:
    """One visitor: keeps cookies and trusts only the new installation's own CA."""

    def __init__(self, authority: Path) -> None:
        self.context = ssl.create_default_context(cafile=str(authority))
        self.cookies: dict[str, str] = {}

    def get(self, path: str, **headers: str) -> tuple[int, http.client.HTTPMessage, str]:
        connection = http.client.HTTPSConnection(
            "localhost", 8443, context=self.context, timeout=20
        )
        cookie = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        connection.request("GET", path, headers={"Cookie": cookie, **headers})
        response = connection.getresponse()
        body = response.read().decode("utf-8", "replace")
        for line in response.headers.get_all("Set-Cookie") or []:
            name, value = line.split(";")[0].split("=", 1)
            self.cookies[name] = value
        connection.close()
        return response.status, response.headers, body

    def sign_in(self, subject: str, expected: bool = True) -> tuple[int, str]:
        status, headers, body = self.get("/api/v1/auth/start")
        if not expected and status >= 400:
            return status, body
        check("the app sends the browser to the sign-in service", status in (302, 303, 307))
        asked = {k: v[0] for k, v in parse_qs(urlsplit(headers["Location"]).query).items()}
        code = {
            "subject": subject,
            "nonce": asked["nonce"],
            "challenge": asked["code_challenge"],
        }
        packed = base64.urlsafe_b64encode(json.dumps(code).encode()).decode()
        answer = f"?state={quote(asked['state'])}&code={quote(packed)}"
        status, _, body = self.get(f"/auth/complete{answer}")
        if '<div id="root">' in body:
            # The normal app: its page finishes the sign-in with this call.
            status, _, body = self.get(f"/api/v1/auth/callback{answer}")
        return status, body

    @property
    def session(self) -> bool:
        return bool(self.cookies.get("__Host-emailmonitor_session"))


def running() -> set[str]:
    listed = subprocess.run(
        ops.compose("ps", "--services", "--status", "running"), capture_output=True, check=True
    )
    return set(listed.stdout.decode().split())


def digests(folder: Path) -> dict[str, tuple[int, int]]:
    return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in sorted(folder.iterdir())}


def operations(*arguments: str) -> None:
    check(f"ops {arguments[0]}", setup(*arguments, script="ops.py").returncode == 0)


def settled(what: str) -> None:
    """Running, and not restarted by Docker since it was started."""
    time.sleep(6)
    ids = subprocess.run(
        ops.compose("ps", "-q", *ops.APPLICATION), capture_output=True, check=True
    ).stdout.split()
    counts = subprocess.run(
        ["docker", "inspect", "-f", "{{.RestartCount}} {{.State.Running}}", *ids],
        capture_output=True,
        check=True,
    ).stdout.split(b"\n")[:-1]
    check(what, counts == [b"0 true"] * len(ops.APPLICATION))


def images() -> set[str]:
    listed = subprocess.run(
        ops.compose("ps", "--format", "{{.Service}} {{.Image}}"), capture_output=True, check=True
    )
    return {
        line.split()[1]
        for line in listed.stdout.decode().splitlines()
        if line.split()[0] in ops.APPLICATION
    }


def lifecycle(work: Path, secrets: Path, owner: Browser, build: bool) -> None:
    """Lose the database, get it back, then update."""
    folder = ("--secrets", str(secrets))
    operations("status", *folder)
    operations("backup", *folder, "--out", str(work / "backups"))
    (archive,) = (work / "backups").iterdir()
    subprocess.run(ops.compose("rm", "--stop", "--force", "postgres"), check=True)
    subprocess.run(["docker", "volume", "rm", f"{PROJECT}_em-postgres-data"], check=True)
    subprocess.run(ops.compose("up", "-d", "--wait", "postgres"), check=True)
    owner.cookies.clear()
    status, _ = owner.sign_in("synthetic-owner", expected=False)
    check("without its database the app lets nobody in", status != 200 and not owner.session)
    operations("restore", *folder, "--archive", str(archive), "--confirm")
    subprocess.run(ops.compose("up", "-d", "--wait"), capture_output=True, check=False)
    owner.cookies.clear()
    owner.sign_in("synthetic-owner")
    check("after the restore the owner signs in", owner.session)
    settled("after the restore every service keeps running")

    newer = "9.9.9-check"
    if not build:
        subprocess.run(
            ["docker", "tag", "emailmonitor-app:local", f"emailmonitor-app:{newer}"], check=True
        )
    operations(
        *("upgrade", *folder, "--version", newer, "--backup-out", str(work / "backups")),
        *([] if build else ["--no-build"]),
    )
    check("the update took its own backup", len(list((work / "backups").iterdir())) == 2)
    check("every part runs the new version", images() == {f"emailmonitor-app:{newer}"})
    owner.cookies.clear()
    owner.sign_in("synthetic-owner")
    check("after the update the owner signs in", owner.session)
    settled("after the update every service keeps running")


def exercise(work: Path, build: bool) -> None:
    secrets = work / "secrets"
    client = work / "client.json"
    client.write_text(json.dumps(CLIENT), encoding="utf-8")
    first = [
        *("start", "--secrets", str(secrets), "--client-file", str(client)),
        *("--issuer", f"https://{HOST}"),
    ]
    refused = setup(*first)
    check(
        "an unapproved sign-in address is refused before anything is written",
        refused.returncode == 2
        and HOST in refused.stdout
        and not secrets.exists()
        and not (ops.COMPOSE / ".env").exists(),
    )
    allowed = work / "allowlist.txt"
    allowed.write_text(HOST + "\n", encoding="utf-8")
    os.environ["EM_ALLOWLIST_FILE"] = os.path.relpath(allowed, ops.COMPOSE / "egress-proxy")
    if not build:
        first.append("--no-build")
    check("setup start", setup(*first).returncode == 0)

    authority = secrets / "tls" / "ca.crt"
    visitor = Browser(authority)
    check("the setup page is served over HTTPS", "no owner yet" in visitor.get("/")[2])
    status, body = visitor.sign_in("synthetic-owner")
    check("the setup page shows the account ID", status == 200 and "synthetic-owner" in body)
    check("the setup page gives no session", not visitor.session)

    last = [
        *("finish", "--secrets", str(secrets), "--issuer", f"https://{HOST}"),
        *("--subject", "synthetic-owner", "--organization-name", "Synthetic Journals"),
        *("--region", "in"),
    ]
    check("setup finish", setup(*last).returncode == 0)
    owner = Browser(authority)
    status, body = owner.sign_in("synthetic-owner")
    if not owner.session:
        print(status, body[:300])
    check("the owner signs in", owner.session)
    status, _, body = owner.get(
        "/api/v1/auth/session", **{"x-emailmonitor-ui": "session", "Sec-Fetch-Site": "same-origin"}
    )
    check("the owner belongs to the new organization", status == 200 and '"owner"' in body)
    stranger = Browser(authority)
    status, _ = stranger.sign_in("synthetic-stranger")
    check("another account is refused", status == 403 and not stranger.session)

    services = {"postgres", "rabbitmq", "egress-proxy", "api", "ingress"} | {
        *("worker-service", "publisher", "parse-spool")
    }
    check("every service runs", services <= running())
    before = digests(secrets)
    check("setup finish again", setup(*last).returncode == 0)
    check(
        "setup start again", setup(*first, *([] if not build else ["--no-build"])).returncode == 0
    )
    check("repeating both changes no file", digests(secrets) == before)
    owner.cookies.clear()
    owner.sign_in("synthetic-owner")
    check("the owner still signs in", owner.session)

    old = ssl.get_server_certificate(("localhost", 8443))
    renewed = setup("renew-certificate", "--secrets", str(secrets))
    check("setup renew-certificate", renewed.returncode == 0)
    check("the new certificate is served", ssl.get_server_certificate(("localhost", 8443)) != old)
    check("the app answers with it", owner.get("/healthz")[0] == 200)
    check("every service still runs", services <= running())

    allowed_later = [
        *("live-source", "--secrets", str(secrets)),
        *("--live-approval-reference", "synthetic-approval"),
    ]
    check("setup live-source", setup(*allowed_later).returncode == 0)
    settled("with live reading allowed every service keeps running")
    before = digests(secrets)
    check("setup live-source again", setup(*allowed_later).returncode == 0)
    check("repeating it changes no file", digests(secrets) == before)
    owner.cookies.clear()
    owner.sign_in("synthetic-owner")
    check("the owner still signs in", owner.session)

    lifecycle(work, secrets, owner, build)

    settings = (ops.COMPOSE / ".env").read_text(encoding="utf-8")
    hidden = re.findall(r"^EM_[A-Z]+_PASSWORD=(\S+)$", settings, re.MULTILINE)
    everything = "".join(printed)
    check(
        "no secret was printed",
        len(hidden) == 2
        and not any(value in everything for value in [*hidden, CLIENT["client_secret"]])
        and "PRIVATE KEY" not in everything,
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="scripts/selfhost/install_acceptance.py")
    parser.add_argument("--no-build", action="store_true")
    options = parser.parse_args()
    if (ops.COMPOSE / ".env").exists():
        print("refused: deploy/compose/.env exists; this computer has an installation")
        return 2
    work = Path(tempfile.mkdtemp(prefix="em-install-"))
    shared = work / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    work.chmod(0o755)
    override = work / "override.yaml"
    override.write_text(OVERRIDE.format(here=HERE, shared=shared), encoding="utf-8")
    os.environ.update(COMPOSE_PROJECT_NAME=PROJECT, EM_EXTRA_COMPOSE_FILES=str(override))
    try:
        exercise(work, not options.no_build)
    except BaseException:
        if (ops.COMPOSE / ".env").exists():
            subprocess.run(ops.compose("ps", "-a"), check=False)
            subprocess.run(ops.compose("logs", "--tail", "40", "api", "migrate"), check=False)
        raise
    finally:
        if (ops.COMPOSE / ".env").exists():
            subprocess.run(
                ops.compose(
                    *("down", "--volumes", "--timeout", "10"),
                    profiles=("production", "production-provision"),
                ),
                capture_output=True,
                check=False,
            )
            (ops.COMPOSE / ".env").unlink()
        # The files belong to the containers' user, so a container removes them.
        subprocess.run(
            [
                *("docker", "run", "--rm", "--network", "none", "--user", "0:0"),
                *("-v", f"{work}:/work", "--entrypoint", "rm", "emailmonitor-app:local"),
                *("-rf", "/work/secrets", "/work/shared"),
            ],
            capture_output=True,
            check=False,
        )
        shutil.rmtree(work, ignore_errors=True)
    print("The fresh installation works from start to finish.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
