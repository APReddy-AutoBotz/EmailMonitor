"""Self-host lifecycle dry run: install, backup, restore into a fresh cluster, upgrade.

    python scripts/selfhost/dry_run.py --mode docker     # CI: the pinned postgres image
    python scripts/selfhost/dry_run.py --mode local --bin /usr/lib/postgresql/16/bin

It drives the real ``ops.backup`` and ``ops.restore`` code. A ``Run`` adapter turns
each ``docker compose exec -T postgres <tool>`` step into the same tool run in a
throwaway PostgreSQL cluster. ``compose run --rm migrate`` becomes the real Alembic
forward migration, and ``stop`` and ``up`` are recorded but not run.

1. **Install the previous release:** a fresh cluster migrated to ``--from-revision``,
   with synthetic rows for two tenants (no real data: fixed made-up names).
2. **Back up** with ``ops.backup``: roles, ``pg_dump -Fc`` and a SHA-256 manifest.
3. **Restore into a second, fresh cluster** with ``ops.restore --confirm``, which
   restores roles and data and migrates forward to this release's head: the upgrade.
4. **Check:** the head revision, every seeded row unchanged, row-level security
   still forced and hiding tenant rows from the runtime role without a session, a
   second restore into the now non-empty database refused, and a damaged or newer
   archive refused before anything runs.

Everything happens in temporary folders and clusters that are removed afterwards.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ops  # noqa: E402

IMAGE = (
    "postgres:17.11-bookworm@sha256:"
    "3645570cccdfa447589da9f57dd740faa29b30938e861289a5574b6ca6b03826"
)
PASSWORD = "selfhost-dry-run-only"
DATABASE = "emailmonitor"
BACKEND = ops.REPOSITORY / "services" / "backend"
TENANTS = (
    ("00000000-0000-4000-8000-0000000000a1", "Synthetic Journal Group A"),
    ("00000000-0000-4000-8000-0000000000b2", "Synthetic Journal Group B"),
)
SEEDED = (
    ("identities", "SELECT id,issuer,subject FROM emailmonitor.identities ORDER BY id"),
    ("organizations", "SELECT id,display_name,status FROM emailmonitor.organizations ORDER BY id"),
    (
        "memberships",
        "SELECT organization_id,identity_id,role,status FROM emailmonitor.memberships "
        "ORDER BY organization_id,identity_id",
    ),
)


class DryRunFailed(Exception):
    pass


@dataclass
class Cluster:
    """One throwaway PostgreSQL cluster reached through ``tool``."""

    name: str
    port: int
    stop: Callable[[], None]
    tool: Callable[[list[str], bytes | None], bytes]

    def url(self, database: str = DATABASE) -> str:
        return f"postgresql+pg8000://postgres:{PASSWORD}@127.0.0.1:{self.port}/{database}"

    def sql(self, sql: str, database: str = DATABASE) -> str:
        argv = ["psql", "-U", "postgres", "-d", database, "-v", "ON_ERROR_STOP=1", "-At", "-c"]
        return self.tool(argv + [sql], None).decode().strip()


def _wait(check: Callable[[], bool], what: str) -> None:
    for _ in range(60):
        if check():
            return
        time.sleep(1)
    raise DryRunFailed(f"{what} did not become ready")


def docker_cluster(name: str, port: int) -> Cluster:
    container = f"em-dry-run-{name}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            container,
            "-e",
            f"POSTGRES_PASSWORD={PASSWORD}",
            "-p",
            f"127.0.0.1:{port}:5432",
            IMAGE,
        ],
        capture_output=True,
        check=True,
    )

    def tool(argv: list[str], stdin: bytes | None) -> bytes:
        return subprocess.run(
            ["docker", "exec", "-i", container, *argv],
            input=stdin,
            capture_output=True,
            check=True,
        ).stdout

    def ready() -> bool:
        probe = subprocess.run(
            ["docker", "exec", container, "pg_isready", "-U", "postgres", "-h", "127.0.0.1"],
            capture_output=True,
            check=False,
        )
        return probe.returncode == 0

    _wait(ready, container)
    return Cluster(name, port, lambda: _quiet(["docker", "rm", "-f", container]), tool)


def local_cluster(name: str, port: int, bindir: Path, root: Path) -> Cluster:
    data = root / name
    secret = root / f"{name}.pw"
    secret.write_text(PASSWORD)
    run_as: list[str] = []
    if os.geteuid() == 0:  # initdb refuses root; use the postgres account
        shutil.chown(root, "postgres")
        shutil.chown(secret, "postgres")
        run_as = ["runuser", "-u", "postgres", "--"]
    subprocess.run(
        [
            *run_as,
            str(bindir / "initdb"),
            "-D",
            str(data),
            "-U",
            "postgres",
            "-A",
            "scram-sha-256",
            f"--pwfile={secret}",
        ],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        [
            *run_as,
            str(bindir / "pg_ctl"),
            "-D",
            str(data),
            "-l",
            str(root / f"{name}.log"),
            "-o",
            f"-p {port} -k {root} -c listen_addresses=127.0.0.1",
            "-w",
            "start",
        ],
        capture_output=True,
        check=True,
    )
    environment = {**os.environ, "PGPASSWORD": PASSWORD, "PGHOST": "127.0.0.1", "PGPORT": str(port)}

    def tool(argv: list[str], stdin: bytes | None) -> bytes:
        return subprocess.run(
            [str(bindir / argv[0]), *argv[1:]],
            input=stdin,
            capture_output=True,
            check=True,
            env=environment,
        ).stdout

    def stop() -> None:
        _quiet([*run_as, str(bindir / "pg_ctl"), "-D", str(data), "-m", "immediate", "stop"])

    return Cluster(name, port, stop, tool)


def _quiet(argv: list[str]) -> None:
    subprocess.run(argv, capture_output=True, check=False)


def migrate(cluster: Cluster, revision: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=BACKEND,
        env={
            **os.environ,
            "EM_MIGRATION_DATABASE_URL": cluster.url(),
            "PYTHONPATH": str(BACKEND / "src"),
        },
        capture_output=True,
        check=True,
    )


def seed(cluster: Cluster) -> None:
    """Synthetic tenants, written by the superuser with triggers paused (setup only)."""
    statements = ["SET session_replication_role = replica"]
    for number, (organization, name) in enumerate(TENANTS, start=1):
        for role in ("owner", "operator"):
            identity = f"00000000-0000-4000-9000-00000000{number}{len(role):03d}"
            statements += [
                "INSERT INTO emailmonitor.identities(id,issuer,subject) VALUES("
                f"'{identity}','https://issuer.invalid','synthetic-{number}-{role}')",
            ]
            if role == "owner":
                statements.append(
                    "INSERT INTO emailmonitor.organizations(id,display_name,status,region) "
                    f"VALUES('{organization}','{name}','active','eu')"
                )
            statements.append(
                "INSERT INTO emailmonitor.memberships(organization_id,identity_id,role,status) "
                f"VALUES('{organization}','{identity}','{role}','active')"
            )
    # The tenants' service logins, bound to this cluster's role numbers. The other
    # cluster creates its roles in another order, so the same numbers mean other roles.
    for number, (organization, _) in enumerate(TENANTS, start=1):
        for kind in ("worker", "publisher"):
            login = f"em_{kind}_synthetic{number}"
            statements += [
                f"CREATE ROLE {login} LOGIN IN ROLE emailmonitor_{kind}",
                "INSERT INTO emailmonitor.service_principals"
                "(id,organization_id,login_oid,login_name,kind,active) "
                f"SELECT gen_random_uuid(),'{organization}',oid,rolname,'{kind}',true "
                f"FROM pg_roles WHERE rolname='{login}'",
            ]
    cluster.sql("; ".join(statements))


def fingerprints(cluster: Cluster) -> dict[str, str]:
    return {
        name: cluster.sql(f"SELECT md5(coalesce(string_agg(t::text, '|'), '')) FROM ({q}) t")
        for name, q in SEEDED
    }


@dataclass
class Adapter:
    """``ops.Run`` for one target cluster: compose steps become local equivalents."""

    target: Cluster
    log: list[str] = field(default_factory=list)

    def __call__(self, argv: list[str], stdout: Path | None, stdin: bytes | None) -> bytes:
        if argv[:2] != ["docker", "compose"]:
            raise DryRunFailed("unexpected command: " + argv[0])
        rest = argv[argv.index("production") + 1 :]
        if rest[:3] == ["exec", "-T", "postgres"]:
            self.log.append("exec " + rest[3])
            output = self.target.tool(rest[3:], stdin)
        elif rest[:3] == ["run", "--rm", "migrate"]:
            self.log.append("migrate head")
            migrate(self.target, "head")
            output = b""
        elif rest[:1] in (["stop"], ["up"]):
            self.log.append(rest[0] + " (recorded, not run)")
            output = b""
        else:
            raise DryRunFailed("unexpected compose step: " + " ".join(rest[:2]))
        if stdout is not None:
            descriptor = os.open(stdout, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(output)
            return b""
        return output


def check(condition: bool, what: str, results: dict[str, object]) -> None:
    results[what] = bool(condition)
    if not condition:
        raise DryRunFailed(what)


def dry_run(
    make: Callable[[str, int], Cluster], from_revision: str, work: Path
) -> dict[str, object]:
    head = ops.known_revisions()[-1]
    results: dict[str, object] = {"from_revision": from_revision, "head": head}
    secrets = work / "secrets"
    secrets.mkdir(mode=0o700)
    (secrets / "admin_database_url").write_text(f"postgresql://postgres@postgres/{DATABASE}\n")
    backups = work / "backups"
    backups.mkdir(mode=0o700)
    source = make("source", 55431)
    target: Cluster | None = None
    try:
        source.sql(f"CREATE DATABASE {DATABASE}", "postgres")
        migrate(source, from_revision)
        seed(source)
        before = fingerprints(source)
        check(
            all(v != "d41d8cd98f00b204e9800998ecf8427e" for v in before.values()), "seeded", results
        )

        archive = ops.backup(
            secrets, backups, Adapter(source), datetime.now(UTC), "dry-run", dry=False
        )
        manifest = json.loads((archive / "manifest.json").read_text())
        check(manifest["schema_revision"] == from_revision, "backup_records_revision", results)
        check(
            all((archive / n).stat().st_mode & 0o077 == 0 for n in ("roles.sql", "database.dump")),
            "backup_files_private",
            results,
        )

        target = make("target", 55432)
        adapter = Adapter(target)
        ops.restore(secrets, archive, adapter, confirm=True, dry=False)
        results["restore_steps"] = adapter.log
        check(
            target.sql("SELECT version_num FROM public.alembic_version") == head,
            "upgraded_to_head",
            results,
        )
        check(fingerprints(target) == before, "rows_unchanged", results)
        check(target.sql(ops.UNBOUND) == "0", "service_logins_reconnected", results)
        bound = "SELECT string_agg(login_oid::text,',' ORDER BY login_name) FROM "
        bound += "emailmonitor.service_principals"
        check(source.sql(bound) != target.sql(bound), "login_numbers_had_changed", results)
        forced = target.sql(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='emailmonitor' AND c.relkind='r' AND c.relrowsecurity "
            "AND c.relforcerowsecurity"
        )
        check(int(forced) >= 20, "row_level_security_forced", results)
        hidden = target.sql(
            "SET ROLE emailmonitor_runtime; SELECT count(*) FROM emailmonitor.memberships"
        )
        check(hidden.splitlines()[-1] == "0", "runtime_sees_no_rows_without_session", results)

        try:
            ops.restore(secrets, archive, Adapter(target), confirm=True, dry=False)
        except ops.Refused:
            results["second_restore_refused"] = True
        else:
            check(False, "second_restore_refused", results)

        damaged = backups / "damaged"
        shutil.copytree(archive, damaged)
        with (damaged / "database.dump").open("ab") as handle:
            handle.write(b"x")
        newer = backups / "newer"
        shutil.copytree(archive, newer)
        changed = json.loads((newer / "manifest.json").read_text())
        changed["schema_revision"] = "9999_from_the_future"
        (newer / "manifest.json").write_text(json.dumps(changed))
        for name, path in (("damaged_archive_refused", damaged), ("newer_archive_refused", newer)):
            try:
                ops.verify_archive(path)
            except ops.Refused:
                results[name] = True
            else:
                check(False, name, results)
        results["outcome"] = "passed"
        return results
    finally:
        source.stop()
        if target is not None:
            target.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts/selfhost/dry_run.py")
    parser.add_argument("--mode", choices=("docker", "local"), required=True)
    parser.add_argument("--bin", type=Path, help="PostgreSQL bin folder for --mode local")
    parser.add_argument("--from-revision", default="0045_attention_queue")
    args = parser.parse_args(argv)
    if args.from_revision not in ops.known_revisions():
        parser.error("--from-revision must be a known migration revision")
    with tempfile.TemporaryDirectory(prefix="em-dry-run-") as folder:
        work = Path(folder)
        os.chmod(work, 0o755)
        if args.mode == "docker":
            make: Callable[[str, int], Cluster] = docker_cluster
        else:
            if args.bin is None:
                parser.error("--mode local needs --bin")
            clusters = work / "clusters"
            clusters.mkdir()
            make = lambda name, port: local_cluster(name, port, args.bin, clusters)  # noqa: E731
        try:
            results = dry_run(make, args.from_revision, work)
        except (DryRunFailed, ops.Refused, subprocess.CalledProcessError) as error:
            detail = (
                error.stderr.decode(errors="replace")[-2000:]
                if isinstance(error, subprocess.CalledProcessError) and error.stderr
                else str(error)
            )
            print(
                json.dumps({"outcome": "failed", "reason": type(error).__name__, "detail": detail})
            )
            return 1
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
