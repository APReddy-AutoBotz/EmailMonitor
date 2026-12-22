"""WP-1.5e: publisher loop, ingress relay and provisioning (Compose file: tests/).

Static and in-process checks run everywhere. The provisioning SQL case needs the
disposable PostgreSQL that CI provisions (``EM_TEST_ADMIN_DATABASE_URL``).
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from emailmonitor.runtime import provision
from emailmonitor.runtime.publisher_loop import run_loop, transient_refusal
from emailmonitor.runtime.tcp_relay import Relay, serve

# ------------------------------------------------------------- publisher loop


class Refusal(Exception):
    def __init__(self, stage: str, claim: str | None) -> None:
        super().__init__("Service publication failed")
        self._em_publisher_stage = stage
        self._em_publisher_claim = claim


@pytest.mark.parametrize(
    ("stage", "claim", "transient"),
    [
        ("claim", "claim_sql.sql_55p03.export", True),
        ("claim", "claim_sql.sql_40p01.event", True),
        ("claim", "claim_sql.sql_40001.export", True),
        ("claim", "claim_sql.sql_23505.export", False),
        ("claim", "claim_sql.sql_55p03", False),
        ("publish", "claim_sql.sql_55p03.export", False),
        ("claim", None, False),
    ],
)
def test_only_claim_lock_races_are_transient(
    stage: str, claim: str | None, transient: bool
) -> None:
    assert transient_refusal(Refusal(stage, claim)) is transient
    assert transient_refusal(ValueError("x")) is False


def test_loop_retries_transient_refusals_and_stops_on_request() -> None:
    stop = threading.Event()
    script: list[object] = [2, Refusal("claim", "claim_sql.sql_55p03.export"), 1, 0]

    def publish(config: object, *, diagnostic: bool) -> int:
        assert diagnostic is True
        item = script.pop(0)
        if not script:
            stop.set()
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, int)
        return item

    waits: list[float] = []
    counts = run_loop(object(), stop=stop, publish=publish, sleep=waits.append)  # type: ignore[arg-type]
    assert counts == {"passes": 4, "published": 3, "transient_refusals": 1}
    assert waits == [2.0] * 4


def test_loop_fails_on_a_lasting_or_other_failure() -> None:
    def other(config: object, *, diagnostic: bool) -> int:
        raise Refusal("publish", None)

    with pytest.raises(Refusal):
        run_loop(object(), stop=threading.Event(), publish=other, sleep=lambda _: None)  # type: ignore[arg-type]

    def locked(config: object, *, diagnostic: bool) -> int:
        raise Refusal("claim", "claim_sql.sql_55p03.export")

    calls: list[float] = []
    with pytest.raises(Refusal):
        run_loop(
            object(),  # type: ignore[arg-type]
            stop=threading.Event(),
            max_transient=3,
            publish=locked,
            sleep=calls.append,
        )
    assert len(calls) == 3
    with pytest.raises(ValueError, match="Bounded"):
        run_loop(object(), stop=threading.Event(), interval=0.0)  # type: ignore[arg-type]


# ------------------------------------------------------------- ingress relay


async def until(condition: Callable[[], bool]) -> None:
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("relay state not reached")


def test_relay_forwards_bytes_both_ways_and_caps_connections() -> None:
    async def scenario() -> tuple[bytes, int]:
        async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            data = await reader.read(100)
            writer.write(b"api:" + data)
            await writer.drain()
            writer.close()

        upstream = await asyncio.start_server(echo, "127.0.0.1", 0)
        port = upstream.sockets[0].getsockname()[1]
        relay = Relay("127.0.0.1", port, max_connections=1, idle_seconds=5)
        stop = asyncio.Event()
        listener = await asyncio.start_server(relay.handle, "127.0.0.1", 0)
        relay_port = listener.sockets[0].getsockname()[1]
        async with upstream, listener:
            reader, writer = await asyncio.open_connection("127.0.0.1", relay_port)
            writer.write(b"hello")
            await writer.drain()
            reply = await asyncio.wait_for(reader.read(100), timeout=5)
            writer.close()
            await until(lambda: not relay.slots.locked())
            # With the only slot held, a second connection is closed at once.
            held_reader, held_writer = await asyncio.open_connection("127.0.0.1", relay_port)
            await until(relay.slots.locked)
            extra_reader, extra_writer = await asyncio.open_connection("127.0.0.1", relay_port)
            assert await asyncio.wait_for(extra_reader.read(10), timeout=5) == b""
            extra_writer.close()
            held_writer.close()
            stop.set()
        return reply, relay.refused

    reply, refused = asyncio.run(scenario())
    assert reply == b"api:hello"
    assert refused >= 1


def test_relay_target_is_fixed_and_settings_are_bounded() -> None:
    import inspect

    from emailmonitor.runtime import tcp_relay

    assert (tcp_relay.TARGET_HOST, tcp_relay.TARGET_PORT) == ("api", 8443)
    assert "argv" not in inspect.getsource(tcp_relay) and "environ" not in inspect.getsource(
        tcp_relay
    )
    with pytest.raises(ValueError):
        Relay(max_connections=0)
    assert callable(serve)


# --------------------------------------------------------------- provisioning


def test_secrets_folder_inside_the_repository_is_refused(tmp_path: Path) -> None:
    with pytest.raises(provision.Refused, match="secrets_inside_repository"):
        provision.secrets_dir(provision.REPOSITORY / "tmp-secrets")
    assert not (provision.REPOSITORY / "tmp-secrets").exists()
    assert provision.secrets_dir(tmp_path / "s") == (tmp_path / "s").resolve()


def test_secret_files_are_new_and_private(tmp_path: Path) -> None:
    target = tmp_path / "worker.json"
    provision.write_secret(target, "{}")
    if sys.platform != "win32":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(provision.Refused, match="exists_worker.json"):
        provision.write_secret(target, "{}")
    assert target.read_text(encoding="utf-8") == "{}"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+pg8000://postgres:x@127.0.0.1:5432/postgres",
        "postgresql://postgres:x@postgres:5432/postgres",
        "postgresql+pg8000://postgres:x@postgres:5433/postgres",
        "postgresql+pg8000://postgres:x@postgres:5432/Bad-Name",
        "postgresql+pg8000://postgres:x@postgres:5432/postgres?sslmode=disable",
    ],
)
def test_admin_url_must_name_the_compose_database(url: str) -> None:
    with pytest.raises(provision.Refused, match="admin_url_invalid"):
        provision.database_name(url)


def test_login_names_and_groups_are_closed() -> None:
    class NoSQL:
        def execute(self, *args: object, **kwargs: object) -> object:
            raise AssertionError("no SQL for a refused name")

    for login, group in (
        ("em_api; DROP ROLE x", "emailmonitor_runtime"),
        ("postgres", "emailmonitor_runtime"),
        ("em_api", "pg_read_server_files"),
        ("em_worker_ABCDEF12", "emailmonitor_worker"),
    ):
        with pytest.raises(provision.Refused, match="login_name_invalid"):
            provision.ensure_login(NoSQL(), login, group)


def test_cli_refusal_never_prints_a_url(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    url = tmp_path / "admin"
    url.write_text("postgresql+pg8000://postgres:synthetic-pass@127.0.0.1:5432/postgres")
    code = provision.main(
        ["logins", "--admin-url-file", str(url), "--secrets", str(tmp_path / "out")]
    )
    output = capsys.readouterr()
    assert code == 2 and json.loads(output.out) == {"refused": "admin_url_invalid"}
    assert "synthetic-pass" not in output.out + output.err


def test_mail_key_is_created_once_and_needs_no_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    assert provision.main(["mail-key", "--secrets", str(out)]) == 0
    key = (out / "mailbox_master_key").read_text(encoding="ascii")
    assert len(bytes.fromhex(key.strip())) == 32
    assert key.strip() not in capsys.readouterr().out
    # Never overwritten: stored logins can only be opened with the key that sealed them.
    assert provision.main(["mail-key", "--secrets", str(out)]) == 2
    assert (out / "mailbox_master_key").read_text(encoding="ascii") == key
    assert provision.main(["logins", "--secrets", str(out)]) == 2


# ------------------------------------------------------- provisioning SQL (CI)


@pytest.fixture
def admin_url() -> str:
    value = os.environ.get("EM_TEST_ADMIN_DATABASE_URL")
    if not value:
        pytest.skip("Disposable PostgreSQL (EM_TEST_ADMIN_DATABASE_URL) required")
    return value


def test_two_tenants_get_separate_principals_and_configs(admin_url: str, tmp_path: Path) -> None:
    from emailmonitor.runtime.identity_bootstrap import bootstrap_owner
    from emailmonitor.runtime.production_config import ProductionServiceConfig
    from sqlalchemy import create_engine, text

    run = uuid4().hex[:8]
    issuer = "https://accounts.google.com"
    organizations = [
        UUID(
            str(
                bootstrap_owner(
                    admin_url,
                    issuer=issuer,
                    subject=f"{tag}-{run}",
                    name=f"Tenant {tag} {run}",
                    region="eu",
                )["organization"]
            )
        )
        for tag in ("A", "B")
    ]
    database = admin_url.rsplit("/", 1)[1]
    compose_url = f"postgresql+pg8000://unused:unused@postgres:5432/{database}"
    assert provision.database_name(compose_url) == database
    engine = create_engine(admin_url)
    written: list[dict[str, object]] = []
    try:
        for index, organization in enumerate(organizations):
            out = tmp_path / f"tenant-{index}"
            out.mkdir()
            written.append(
                provision.provision_tenant(
                    engine,
                    out,
                    organization,
                    database=database,
                    broker_url="pyamqp://em_broker:synthetic@rabbitmq:5672//",
                    # The second tenant is a live one (WP-1.5d-3).
                    live_sources=["europe-pmc"] if index else [],
                    approval="owner-decision-2026-11-19" if index else None,
                    identity=None,
                    public_origin="https://localhost:8443",
                    pmc_cloud_approval="owner-decision-2026-12-22" if index else None,
                )
            )
            configs = {
                kind: ProductionServiceConfig.model_validate_json(
                    (out / f"{kind}.json").read_text(encoding="utf-8")
                )
                for kind in ("worker", "publisher")
            }
            assert {c.organization for c in configs.values()} == {organization}
            worker, publisher = configs["worker"], configs["publisher"]
            if index:
                assert worker.live_sources == publisher.live_sources == {"europe-pmc"}
                assert worker.egress_proxy == "http://egress-proxy:3128"
                assert worker.parser_spool == "/run/em-parse-spool"
                assert worker.pmc_cloud_approval_reference == "owner-decision-2026-12-22"
            else:
                assert worker.pmc_cloud_approval_reference is None
                assert worker.live_sources == frozenset() and worker.egress_proxy is None
            assert publisher.egress_proxy is None and publisher.parser_spool is None
            assert publisher.pmc_cloud_approval_reference is None
            assert not (out / "api.json").exists()
        # The PMC Cloud Service is only an addition to live Europe PMC (document 113).
        with pytest.raises(provision.Refused, match="pmc_cloud_needs_live_source"):
            provision.provision_tenant(
                engine,
                tmp_path / "tenant-0",
                organizations[0],
                database=database,
                broker_url="pyamqp://em_broker:synthetic@rabbitmq:5672//",
                live_sources=[],
                approval=None,
                identity=None,
                public_origin="https://localhost:8443",
                pmc_cloud_approval="owner-decision-2026-12-22",
            )
        # Running it again for the same tenant is refused; nothing is rotated.
        with pytest.raises(provision.Refused, match="login_exists_worker"):
            provision.provision_tenant(
                engine,
                tmp_path / "tenant-0",
                organizations[0],
                database=database,
                broker_url="pyamqp://em_broker:synthetic@rabbitmq:5672//",
                live_sources=[],
                approval=None,
                identity=None,
                public_origin="https://localhost:8443",
            )
        with engine.begin() as connection:
            for result, organization in zip(written, organizations, strict=True):
                rows = connection.execute(
                    text(
                        "SELECT p.organization_id, p.kind, r.rolsuper, r.rolbypassrls "
                        "FROM emailmonitor.service_principals p "
                        "JOIN pg_roles r ON r.oid = p.login_oid WHERE p.id IN (:w, :p)"
                    ),
                    {
                        "w": UUID(str(result["worker_principal"])),
                        "p": UUID(str(result["publisher_principal"])),
                    },
                ).all()
                assert sorted((r[0], r[1], r[2], r[3]) for r in rows) == [
                    (organization, "publisher", False, False),
                    (organization, "worker", False, False),
                ]
            # Tenant A's worker principal is not a principal of tenant B.
            crossed: int = connection.execute(
                text(
                    "SELECT count(*) FROM emailmonitor.service_principals "
                    "WHERE id=:w AND organization_id=:other"
                ),
                {"w": UUID(str(written[0]["worker_principal"])), "other": organizations[1]},
            ).scalar_one()
            assert crossed == 0
            # Each tenant gets its own scheduler identity (document 107, S1), a
            # member of that tenant only, with the scheduler role only.
            schedulers = [UUID(str(result["scheduler_identity"])) for result in written]
            assert len(set(schedulers)) == 2
            for scheduler, organization in zip(schedulers, organizations, strict=True):
                held = connection.execute(
                    text(
                        "SELECT organization_id, role, status FROM emailmonitor.memberships "
                        "WHERE identity_id=:id"
                    ),
                    {"id": scheduler},
                ).all()
                assert [tuple(row) for row in held] == [(organization, "scheduler", "active")]
        # Each generated login really is that tenant's service identity (the
        # `check` command): connect with it and compare the organisation.
        from urllib.parse import urlsplit

        # `provision api` binds exactly these active principals (WP-7.2).
        with engine.begin() as connection:
            listed = {
                (row[0], row[1], row[2])
                for row in connection.execute(text(provision.ACTIVE_PRINCIPALS)).all()
            }
        for result, organization in zip(written, organizations, strict=True):
            for kind in ("worker", "publisher"):
                principal = UUID(str(result[f"{kind}_principal"]))
                assert (organization, kind, principal) in listed
        from emailmonitor.runtime.database import ServiceDatabase

        admin = urlsplit(admin_url)
        for index, organization in enumerate(organizations):
            for kind in ("worker", "publisher"):
                config = ProductionServiceConfig.model_validate_json(
                    (tmp_path / f"tenant-{index}" / f"{kind}.json").read_text(encoding="utf-8")
                )
                reachable = config.database_url.replace(
                    "@postgres:5432/", f"@{admin.hostname}:{admin.port or 5432}/"
                )
                service = ServiceDatabase(reachable, config.process)
                try:
                    assert service.organization == organization
                finally:
                    service.engine.dispose()
    finally:
        # Shared CI database: leave no service principal or login behind (the
        # restore exercises require only their own two tenants' authority).
        with engine.begin() as connection:
            for result in written:
                for key in ("worker_principal", "publisher_principal"):
                    principal = UUID(str(result[key]))
                    for table in ("admission_requests", "source_resource_requests"):
                        connection.execute(
                            text(
                                f"DELETE FROM emailmonitor.{table} WHERE service_delegation IN "
                                "(SELECT id FROM emailmonitor.service_delegations "
                                "WHERE principal_id=:id)"
                            ),
                            {"id": principal},
                        )
                    for table, column in (
                        ("service_audit", "principal_id"),
                        ("service_delegations", "principal_id"),
                        ("service_principals", "id"),
                    ):
                        connection.execute(
                            text(f"DELETE FROM emailmonitor.{table} WHERE {column}=:id"),
                            {"id": principal},
                        )
            for organization in organizations:
                for kind in ("worker", "publisher"):
                    connection.exec_driver_sql(
                        f"DROP ROLE IF EXISTS em_{kind}_{organization.hex[:8]}"
                    )
        engine.dispose()
