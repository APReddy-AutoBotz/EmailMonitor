"""Self-host operations for the production Compose profile (WP-7.1).

    python scripts/selfhost/ops.py release  --version 1.0.0
    python scripts/selfhost/ops.py backup   --secrets DIR --out DIR
    python scripts/selfhost/ops.py restore  --secrets DIR --archive DIR/em-backup-... --confirm
    python scripts/selfhost/ops.py upgrade  --secrets DIR --version 1.1.0 --backup-out DIR
    python scripts/selfhost/ops.py status   --secrets DIR

Every command runs ``docker compose`` with ``compose.yaml`` and
``compose.production.yaml``; add ``--dry-run`` to print the steps without running
them. Rules:

* Backups and the secrets folder must be outside the repository. A backup is a
  folder (mode 0700) holding ``roles.sql`` (cluster roles, needed by row-level
  security), ``database.dump`` (``pg_dump -Fc``), both mode 0600, and
  ``manifest.json`` with their SHA-256, the schema revision and the image version.
  Backups contain personal data and password hashes: keep them encrypted at rest.
* Restore goes only into a database that has no schema yet (a fresh volume), checks
  every SHA-256 first, refuses an archive whose schema revision this image does not
  know (a newer release), and then runs the image's forward migrations.
* Upgrade takes a backup first, builds the new version, stops the application
  services, migrates forward (migrations never go back), starts the new version
  and waits for the API health check. Going back means restoring the backup with
  the old version.

Nothing here reads a secret value except the database name in
``admin_database_url``; nothing is printed but steps, paths and digests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

REPOSITORY = Path(__file__).resolve().parents[2]
COMPOSE = REPOSITORY / "deploy" / "compose"
VERSIONS = REPOSITORY / "services" / "backend" / "migrations" / "versions"
APPLICATION = ("api", "ingress", "worker-service", "publisher", "parse-spool")
VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]{1,40})?$")
DATABASE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class Refused(Exception):
    """An operation was refused before anything changed."""


@dataclass
class Plan:
    """The steps of one operation; tests read them, ``--dry-run`` prints them."""

    steps: list[tuple[str, list[str]]] = field(default_factory=list)

    def add(self, label: str, argv: list[str]) -> None:
        self.steps.append((label, argv))


Run = Callable[[list[str], Path | None, bytes | None], bytes]


def run_command(argv: list[str], stdout: Path | None = None, stdin: bytes | None = None) -> bytes:
    if stdout is not None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(stdout, flags, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            subprocess.run(argv, stdout=handle, input=stdin, check=True)
        return b""
    return subprocess.run(argv, capture_output=True, input=stdin, check=True).stdout


def compose(*arguments: str, profiles: Sequence[str] = ("production",)) -> list[str]:
    argv = [
        "docker",
        "compose",
        "-f",
        str(COMPOSE / "compose.yaml"),
        "-f",
        str(COMPOSE / "compose.production.yaml"),
    ]
    # Optional parts of an installation, such as compose.mail-reading.yaml.
    for name in filter(None, os.environ.get("EM_EXTRA_COMPOSE_FILES", "").split(os.pathsep)):
        argv += ["-f", str(COMPOSE / name)]
    for profile in profiles:
        argv += ["--profile", profile]
    return argv + list(arguments)


def outside_repository(path: Path, what: str) -> Path:
    resolved = path.expanduser().resolve()
    if resolved == REPOSITORY or resolved.is_relative_to(REPOSITORY):
        raise Refused(f"{what} must be outside the repository")
    return resolved


def database_name(secrets: Path) -> str:
    url = (secrets / "admin_database_url").read_text(encoding="ascii").strip()
    name = urlsplit(url).path.lstrip("/")
    if not DATABASE.fullmatch(name):
        raise Refused("admin_database_url does not name a plain database")
    return name


def known_revisions() -> list[str]:
    return sorted(p.stem for p in VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py"))


def checked_version(value: str) -> str:
    if not VERSION.fullmatch(value):
        raise Refused("versions look like 1.2.3 or 1.2.3-rc.1")
    return value


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def psql(database: str, sql: str) -> list[str]:
    return compose(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "postgres",
        "-d",
        database,
        "-v",
        "ON_ERROR_STOP=1",
        "-At",
        "-c",
        sql,
    )


def release(version: str) -> Plan:
    plan = Plan()
    env_version = checked_version(version)
    plan.add(
        f"build emailmonitor-app:{env_version}",
        ["env", f"EM_VERSION={env_version}"] + compose("build", "api", profiles=("production",)),
    )
    return plan


def backup(secrets: Path, out: Path, run: Run, now: datetime, version: str, dry: bool) -> Path:
    secrets = outside_repository(secrets, "The secrets folder")
    out = outside_repository(out, "The backup folder")
    database = database_name(secrets)
    target = out / f"em-backup-{now:%Y%m%dT%H%M%SZ}"
    if dry:
        print(f"would write {target}/roles.sql, database.dump and manifest.json")
        return target
    revision = run(psql(database, "SELECT version_num FROM public.alembic_version"), None, None)
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    run(
        compose("exec", "-T", "postgres", "pg_dumpall", "-U", "postgres", "--roles-only"),
        target / "roles.sql",
        None,
    )
    run(
        compose("exec", "-T", "postgres", "pg_dump", "-U", "postgres", "-Fc", "-d", database),
        target / "database.dump",
        None,
    )
    manifest = {
        "format": "emailmonitor-backup-1",
        "created_at": now.isoformat(),
        "database": database,
        "schema_revision": revision.decode("ascii").strip(),
        "image_version": version,
        "files": {name: sha256(target / name) for name in ("roles.sql", "database.dump")},
    }
    path = target / "manifest.json"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    print(json.dumps({"backup": str(target), "sha256": manifest["files"]}))
    return target


def verify_archive(archive: Path) -> dict[str, object]:
    manifest = json.loads((archive / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format") != "emailmonitor-backup-1":
        raise Refused("Not an EmailMonitor backup")
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != {"roles.sql", "database.dump"}:
        raise Refused("The manifest does not list the backup files")
    for name, expected in files.items():
        if sha256(archive / name) != expected:
            raise Refused(f"{name} does not match its SHA-256; the backup is damaged")
    if manifest.get("schema_revision") not in known_revisions():
        raise Refused("The backup comes from a newer release; restore it with that release")
    return manifest  # type: ignore[no-any-return]


def restore(secrets: Path, archive: Path, run: Run, confirm: bool, dry: bool) -> Plan:
    secrets = outside_repository(secrets, "The secrets folder")
    archive = outside_repository(archive, "The backup")
    manifest = verify_archive(archive)
    database = database_name(secrets)
    if manifest["database"] != database:
        raise Refused("The backup is of another database name")
    exists = f"SELECT count(*) FROM pg_database WHERE datname='{database}'"
    plan = Plan()
    plan.add("stop the application", compose("stop", *APPLICATION))
    plan.add("check whether the database exists", psql("postgres", exists))
    plan.add(
        "create the database",
        compose("exec", "-T", "postgres", "createdb", "-U", "postgres", database),
    )
    plan.add(
        "check the database is empty",
        psql(database, "SELECT to_regclass('public.alembic_version') IS NULL"),
    )
    plan.add(
        "restore roles",
        compose(
            "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "postgres", "-q", "-f", "-"
        ),
    )
    plan.add(
        "restore data",
        compose(
            "exec",
            "-T",
            "postgres",
            "pg_restore",
            "-U",
            "postgres",
            "--exit-on-error",
            "-d",
            database,
        ),
    )
    plan.add("migrate forward", compose("run", "--rm", "migrate"))
    plan.add("start", compose("up", "-d"))
    if dry:
        return plan
    if not confirm:
        raise Refused("Restore needs --confirm")
    steps = dict(plan.steps)
    run(steps["stop the application"], None, None)
    if run(steps["check whether the database exists"], None, None).strip() == b"0":
        run(steps["create the database"], None, None)
    if run(steps["check the database is empty"], None, None).strip() != b"t":
        raise Refused("The database already has a schema; restore only into a fresh volume")
    roles = b"\n".join(
        line
        for line in (archive / "roles.sql").read_bytes().splitlines()
        # The bootstrap superuser already exists in a fresh volume.
        if not re.match(rb"^(CREATE|ALTER) ROLE postgres\b", line)
    )
    run(steps["restore roles"], None, roles)
    run(steps["restore data"], None, (archive / "database.dump").read_bytes())
    run(steps["migrate forward"], None, None)
    run(steps["start"], None, None)
    print(json.dumps({"restored": str(archive), "schema_revision": manifest["schema_revision"]}))
    return plan


def _upgrade_plan(version: str) -> Plan:
    plan = Plan()
    env = ["env", f"EM_VERSION={version}"]
    plan.add(f"build emailmonitor-app:{version}", env + compose("build", "api"))
    plan.add("stop the application", env + compose("stop", *APPLICATION))
    plan.add("migrate forward", env + compose("run", "--rm", "migrate"))
    plan.add("start the new version", env + compose("up", "-d"))
    plan.add(
        "wait for the API health check",
        env
        + compose("exec", "-T", "api", "python", "-m", "emailmonitor.runtime.healthcheck", "api"),
    )
    return plan


def main(argv: list[str] | None = None, run: Run = run_command) -> int:
    parser = argparse.ArgumentParser(prog="scripts/selfhost/ops.py")
    parser.add_argument("--dry-run", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("release")
    one.add_argument("--version", required=True)
    two = commands.add_parser("backup")
    two.add_argument("--secrets", type=Path, required=True)
    two.add_argument("--out", type=Path, required=True)
    three = commands.add_parser("restore")
    three.add_argument("--secrets", type=Path, required=True)
    three.add_argument("--archive", type=Path, required=True)
    three.add_argument("--confirm", action="store_true")
    four = commands.add_parser("upgrade")
    four.add_argument("--secrets", type=Path, required=True)
    four.add_argument("--version", required=True)
    four.add_argument("--backup-out", type=Path, required=True)
    five = commands.add_parser("status")
    five.add_argument("--secrets", type=Path, required=True)
    arguments = parser.parse_args(argv)
    now = datetime.now(UTC)
    current = os.environ.get("EM_VERSION", "local")
    try:
        if arguments.command == "release":
            plan = release(arguments.version)
        elif arguments.command == "backup":
            backup(arguments.secrets, arguments.out, run, now, current, arguments.dry_run)
            return 0
        elif arguments.command == "restore":
            plan = restore(
                arguments.secrets, arguments.archive, run, arguments.confirm, arguments.dry_run
            )
            if not arguments.dry_run:
                return 0
        elif arguments.command == "upgrade":
            version = checked_version(arguments.version)
            backup(arguments.secrets, arguments.backup_out, run, now, current, arguments.dry_run)
            plan = _upgrade_plan(version)
        else:
            plan = Plan()
            plan.add("services", compose("ps"))
            plan.add(
                "API health",
                compose(
                    "exec", "-T", "api", "python", "-m", "emailmonitor.runtime.healthcheck", "api"
                ),
            )
    except (Refused, OSError, subprocess.CalledProcessError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    for label, step in plan.steps:
        print(f"# {label}\n{' '.join(step)}")
        if arguments.dry_run:
            continue
        attempts = 20 if label.startswith("wait for") else 1
        for attempt in range(attempts):
            try:
                output = run(step, None, None)
                break
            except subprocess.CalledProcessError as error:
                if attempt + 1 == attempts:
                    print(f"failed: {label} (exit {error.returncode})", file=sys.stderr)
                    return 1
                time.sleep(6)
        if output:
            print(output.decode("utf-8", "replace").rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
