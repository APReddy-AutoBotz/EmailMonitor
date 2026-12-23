"""The setup command (document 119) without Docker: a recorder stands in for it.

``scripts/selfhost/install_acceptance.py`` runs the same command on real containers.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("selfhost_setup", ROOT / "scripts/selfhost/setup.py")
assert spec is not None and spec.loader is not None
setup = importlib.util.module_from_spec(spec)
sys.modules["selfhost_setup"] = setup
spec.loader.exec_module(setup)

CLIENT = {"client_id": "synthetic-client", "client_secret": "synthetic-secret-value"}
ORGANIZATION = "00000000-0000-4000-8000-0000000000a1"


class Docker:
    """Records commands and leaves the files the real containers would write."""

    def __init__(self, secrets: Path, volumes: str = "", fail: str = "") -> None:
        self.secrets, self.volumes, self.fail = secrets, volumes, fail
        self.calls: list[str] = []

    def __call__(self, argv: list[str], capture: bool) -> bytes:
        line = " ".join(argv)
        self.calls.append(line)
        if self.fail and self.fail in line:
            raise setup.Refused("exit 2")
        if "volume ls" in line:
            return self.volumes.encode()
        writes = {
            "local_ca.py": ["tls/ca.crt"],
            "provision logins": ["api_runtime_database_url", "api_authentication_database_url"],
            "provision registration": ["api.json"],
            "provision tenant": ["worker.json", "publisher.json"],
            "provision api": ["api.json.previous"],
        }
        for command, names in writes.items():
            if command in line:
                for name in names:
                    (self.secrets / name).parent.mkdir(exist_ok=True)
                    (self.secrets / name).write_text("{}", encoding="utf-8")
        if "bootstrap" in line:
            return json.dumps({"organization": ORGANIZATION}).encode() + b"\n"
        return b""

    def order(self, *parts: str) -> bool:
        found = [next(i for i, c in enumerate(self.calls) if part in c) for part in parts]
        return found == sorted(found)


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the Compose folder's shape, so the real ``.env`` is never touched."""
    compose = tmp_path / "compose"
    (compose / "egress-proxy").mkdir(parents=True)
    (compose / "egress-proxy" / "allowlist.txt").write_text(
        "\n".join(setup.GOOGLE_HOSTS) + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(setup.ops, "COMPOSE", compose)
    for name in ("EM_VERSION", "EM_ALLOWLIST_FILE", "EM_EXTRA_COMPOSE_FILES"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "client.json").write_text(json.dumps({"web": CLIENT}), encoding="utf-8")
    return tmp_path


def start(place: Path, docker: Docker, *extra: str) -> int:
    client = str(place / "client.json")
    arguments = ["start", "--secrets", str(place / "secrets"), "--client-file", client]
    return int(setup.main([*arguments, *extra], docker))


def finish(place: Path, docker: Docker, *extra: str) -> int:
    return int(
        setup.main(
            [
                *("finish", "--secrets", str(place / "secrets"), "--subject", "synthetic-1"),
                *("--organization-name", "Synthetic Journals", "--region", "in", *extra),
            ],
            docker,
        )
    )


def test_a_fresh_installation_runs_every_step_in_order(place: Path, capsys: Any) -> None:
    docker = Docker(place / "secrets")
    assert start(place, docker) == 0
    assert docker.order(
        *("build api", "local_ca.py", "--wait postgres", "migrate", "provision logins"),
        *("provision registration", "--wait api ingress"),
    )
    settings = setup.read_settings(place / "compose" / ".env")
    assert settings["EM_SECRETS_DIR"] == (place / "secrets").as_posix()
    admin = (place / "secrets" / "admin_database_url").read_text(encoding="ascii")
    assert settings["EM_POSTGRES_PASSWORD"] in admin
    identity = json.loads((place / "secrets" / "identity.json").read_text(encoding="utf-8"))
    assert identity["client_id"] == CLIENT["client_id"]
    assert set(identity["identity_hosts"]) == set(setup.GOOGLE_HOSTS)

    assert finish(place, docker) == 0
    assert docker.order(
        *("bootstrap", "provision tenant", "provision api", "--force-recreate api"),
        "worker-service publisher",
    )
    tenant = next(c for c in docker.calls if "provision tenant" in c)
    assert ORGANIZATION in tenant and "--live-source" not in tenant
    # No secret on a command line or on the screen.
    shown = "\n".join(docker.calls) + capsys.readouterr().out
    for name in ("EM_POSTGRES_PASSWORD", "EM_RABBITMQ_PASSWORD"):
        assert settings[name] not in shown
    assert CLIENT["client_secret"] not in shown


def test_a_second_run_changes_nothing(place: Path) -> None:
    docker = Docker(place / "secrets")
    assert start(place, docker) == 0 and finish(place, docker) == 0
    before = {path: path.read_bytes() for path in place.rglob("*") if path.is_file()}
    again = Docker(place / "secrets")
    assert start(place, again) == 0 and finish(place, again) == 0
    assert before == {path: path.read_bytes() for path in place.rglob("*") if path.is_file()}
    calls = "\n".join(again.calls)
    for command in ("local_ca.py", "bootstrap", "registration", "provision tenant"):
        assert command not in calls
    # Writing api.json again would switch off what was turned on since.
    assert "provision api" not in calls


def test_a_stopped_run_can_be_repeated(place: Path) -> None:
    assert start(place, Docker(place / "secrets", fail="migrate")) == 2
    password = setup.read_settings(place / "compose" / ".env")["EM_POSTGRES_PASSWORD"]
    docker = Docker(place / "secrets", volumes="compose_em-postgres-data\n")
    assert start(place, docker) == 0
    assert setup.read_settings(place / "compose" / ".env")["EM_POSTGRES_PASSWORD"] == password
    assert finish(place, Docker(place / "secrets", fail="provision api")) == 2
    docker = Docker(place / "secrets")
    assert finish(place, docker) == 0
    assert not any("provision tenant" in call for call in docker.calls)


def test_refusals_come_before_any_change(place: Path, capsys: Any) -> None:
    docker = Docker(place / "secrets")
    listed = place / "compose" / "egress-proxy" / "allowlist.txt"
    listed.write_text("oauth2.googleapis.com\n", encoding="utf-8")
    assert start(place, docker) == 2
    assert "accounts.google.com, www.googleapis.com" in capsys.readouterr().err
    listed.write_text("\n".join(setup.GOOGLE_HOSTS), encoding="utf-8")

    (place / "client.json").write_text(
        json.dumps({"web": {**CLIENT, "redirect_uris": ["https://example.test/"]}}),
        encoding="utf-8",
    )
    assert start(place, docker) == 2
    assert setup.CALLBACK in capsys.readouterr().err
    (place / "client.json").write_text(json.dumps(CLIENT), encoding="utf-8")

    # A database made with a password nobody has any more.
    assert start(place, Docker(place / "secrets", volumes="compose_em-postgres-data\n")) == 2
    assert not (place / "secrets").exists() and not (place / "compose" / ".env").exists()

    assert setup.main(["start", "--secrets", str(ROOT / "secrets")], docker) == 2
    assert finish(place, docker) == 2
    assert "Run start first" in capsys.readouterr().err


def test_google_sign_in_passes_with_the_committed_list() -> None:
    folder = ROOT / "deploy" / "compose" / "egress-proxy"
    listed = (folder / "allowlist.txt").read_text(encoding="utf-8").split("\n")
    assert set(setup.GOOGLE_HOSTS) <= set(listed)


def test_existing_settings_are_kept(place: Path) -> None:
    settings = place / "compose" / ".env"
    settings.write_text(
        "# mine\nEM_POSTGRES_PASSWORD=local-0123456789abcdef\n"
        "EM_RABBITMQ_PASSWORD=local-fedcba9876543210\nEM_VERSION=1.2.3",
        encoding="ascii",
    )
    docker = Docker(place / "secrets", volumes="compose_em-postgres-data\n")
    assert start(place, docker) == 0
    text = settings.read_text(encoding="utf-8")
    assert text.startswith("# mine\nEM_POSTGRES_PASSWORD=local-0123456789abcdef\n")
    assert setup.read_settings(settings)["EM_VERSION"] == "1.2.3"
    assert any("emailmonitor-app:1.2.3" in call for call in docker.calls)
    elsewhere = ["start", "--secrets", str(place / "other")]
    (place / "other").mkdir()
    (place / "other" / "identity.json").write_text("{}", encoding="utf-8")
    assert setup.main(elsewhere, docker) == 2


def test_a_live_source_needs_its_approval_reference(place: Path) -> None:
    docker = Docker(place / "secrets")
    assert start(place, docker) == 0
    assert finish(place, docker, "--pmc-cloud-approval-reference", "synthetic") == 2
    assert finish(place, docker, "--live-approval-reference", "synthetic-ref") == 0
    for command in ("provision tenant", "provision api"):
        call = next(c for c in docker.calls if command in c)
        assert "--live-source europe-pmc --live-approval-reference synthetic-ref" in call
    assert docker.order("provision api", "provision live-source", "--force-recreate api")


def test_live_reading_can_be_allowed_later(place: Path, capsys: Any) -> None:
    docker = Docker(place / "secrets")
    later = ["live-source", "--secrets", str(place / "secrets"), "--live-approval-reference", "ok"]
    assert start(place, docker) == 0
    assert setup.main(later, docker) == 2
    assert "Finish the setup first" in capsys.readouterr().err
    assert finish(place, docker) == 0
    assert not any("live-source" in call for call in docker.calls)
    assert setup.main([*later, "--pmc-cloud-approval-reference", "fast"], docker) == 0
    assert docker.order("provision live-source", "--force-recreate api worker-service publisher")
    call = next(c for c in docker.calls if "provision live-source" in c)
    assert call.endswith("--live-approval-reference ok --pmc-cloud-approval-reference fast")
