"""Install EmailMonitor on a new computer or server (document 119).

    python scripts/selfhost/setup.py start  --secrets DIR --client-file client.json
    (sign in at https://localhost:8443 and copy the account ID)
    python scripts/selfhost/setup.py finish --secrets DIR --subject ID \\
        --organization-name "Name" --region in

``start`` makes the passwords, the secrets folder and the certificate, builds the
image, creates the database and opens the setup page of document 118. ``finish`` makes
the account that signed in the owner, creates the organization and its services, and
starts everything. ``renew-certificate`` replaces the 90-day server certificate.
``live-source`` allows live article reading later, on the owner's approval (document 126).

It replaces the manual steps 1 to 7 of document 95 and runs the same commands in the
same containers. Rules:

* It needs only Python and Docker, on Windows or Linux.
* A step that is already done is skipped, so a run that stopped can be repeated.
  Existing passwords, keys and logins are never changed.
* It never prints a secret and never opens a new internet address: if the sign-in
  service is not on the approved list, it stops before changing anything.
* Email, mailbox reading and the external decision provider stay off. A live article
  source is on only with an approval reference given to ``finish``
  or ``live-source``.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import secrets as random
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ops  # noqa: E402

ORIGIN = "https://localhost:8443"
CALLBACK = f"{ORIGIN}/auth/complete"
GOOGLE = "https://accounts.google.com"
GOOGLE_HOSTS = ("accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com")
# The unprivileged user every application container runs as (app.Dockerfile).
CONTAINER_USER = 65532
SETTING = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
PLAIN_PASSWORD = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
SERVICES = ("api", "ingress", "parse-spool", "worker-service", "publisher")
# These read their configuration only when they start.
RELOADED = ("api", "worker-service", "publisher")
Refused = ops.Refused
Docker = Callable[[list[str], bool], bytes]


def run_docker(argv: list[str], capture: bool) -> bytes:
    """Run one command; ``capture`` returns its output instead of showing it."""
    result = subprocess.run(argv, stdout=subprocess.PIPE if capture else None, check=False)
    output = result.stdout or b""
    if result.returncode != 0:
        # The one-off commands print a fixed reason such as {"refused": "..."}.
        reason = output.decode("utf-8", "replace").strip().splitlines()[-1:]
        raise Refused(f"exit {result.returncode} {''.join(reason)}".strip())
    return output


def read_settings(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            found = SETTING.match(line.strip())
            if found:
                values[found[1]] = found[2].strip().strip("'\"")
    return values


def write_private(path: Path, data: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(data)


def add_settings(path: Path, secrets: Path, volume_exists: Callable[[], bool]) -> dict[str, str]:
    """Complete ``deploy/compose/.env``; a value that is already there is kept."""
    values = read_settings(path)
    folder = secrets.as_posix()
    if "'" in folder or "\n" in folder:
        raise Refused("The secrets folder's name must not contain a quote")
    if values.get("EM_SECRETS_DIR", folder) != folder:
        raise Refused(f"This copy is already set up with {values['EM_SECRETS_DIR']}")
    missing: dict[str, str] = {}
    for name in ("EM_POSTGRES_PASSWORD", "EM_RABBITMQ_PASSWORD"):
        if name not in values:
            missing[name] = random.token_urlsafe(32)
        elif not PLAIN_PASSWORD.fullmatch(values[name]):
            raise Refused(f"{name} may hold only letters, digits, - and _ (16 or more)")
    if missing and volume_exists():
        raise Refused(
            "Docker still holds a database from an earlier installation, but its password is "
            "not in deploy/compose/.env. Put that file back, or remove the old volumes yourself"
        )
    if "EM_SECRETS_DIR" not in values:
        missing["EM_SECRETS_DIR"] = folder
    if "EM_RESTART_POLICY" not in values:
        missing["EM_RESTART_POLICY"] = "unless-stopped"
    if missing:
        lines = [
            f"{name}='{value}'" if name == "EM_SECRETS_DIR" else f"{name}={value}"
            for name, value in missing.items()
        ]
        if path.exists():
            current = path.read_text(encoding="utf-8")
            gap = "" if not current or current.endswith("\n") else "\n"
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(gap + "\n".join(lines) + "\n")
        else:
            write_private(path, "\n".join(lines) + "\n")
    return values | missing


def read_client(
    path: Path | None, ask: Callable[[str], str], ask_secret: Callable[[str], str]
) -> tuple[str, str]:
    """The OpenID client's id and secret: a downloaded JSON file, or typed in."""
    if path is None:
        return ask("Client ID: ").strip(), ask_secret("Client secret (not shown): ").strip()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        client = document.get("web", document)
        pair = client["client_id"], client["client_secret"]
    except (ValueError, KeyError, AttributeError, TypeError):
        raise Refused("The client file needs client_id and client_secret") from None
    if "redirect_uris" in client and CALLBACK not in client["redirect_uris"]:
        raise Refused(f"Add {CALLBACK} to the client's authorised redirect addresses first")
    return pair


def identity_hosts(issuer: str, extra: list[str]) -> list[str]:
    parsed = urlsplit(issuer)
    if parsed.scheme != "https" or not parsed.hostname:
        raise Refused("The issuer is an https:// address")
    known = GOOGLE_HOSTS if issuer == GOOGLE else (parsed.hostname,)
    return sorted({*known, *extra})


def check_approved(hosts: list[str]) -> None:
    """The proxy opens only listed names; without them the sign-in can never work."""
    name = os.environ.get("EM_ALLOWLIST_FILE", "allowlist.txt")
    listed = (ops.COMPOSE / "egress-proxy" / name).read_text(encoding="utf-8").split("\n")
    missing = [host for host in hosts if host not in listed]
    if missing:
        raise Refused(
            "These sign-in addresses are not approved for this installation: "
            + ", ".join(missing)
            + ". The owner approves them first (document 95, Production sign-in)"
        )


def give_to_containers(image: str, secrets: Path) -> list[str]:
    """Linux only: let the containers' user own the files, and this user's group read
    the folder and the database address that backups need."""
    script = (
        f"chown -R {CONTAINER_USER}:{CONTAINER_USER} /secrets && "
        f"chgrp {os.getgid()} /secrets /secrets/admin_database_url && "
        "chmod 0750 /secrets && chmod 0640 /secrets/admin_database_url"
    )
    return [
        *("docker", "run", "--rm", "--network", "none", "--read-only", "--user", "0:0"),
        *("--cap-drop", "ALL", "--cap-add", "CHOWN", "--cap-add", "FOWNER"),
        *("--cap-add", "DAC_READ_SEARCH", "--security-opt", "no-new-privileges:true"),
        *("--mount", f"type=bind,source={secrets},target=/secrets"),
        *("--entrypoint", "/bin/sh", image, "-c", script),
    ]


def certificate(image: str, secrets: Path, *arguments: str) -> list[str]:
    """Run ``local_ca.py`` in the image, which has the library it needs."""
    script = ops.REPOSITORY / "scripts" / "deploy" / "local_ca.py"
    inside = "/opt/setup/scripts/deploy/local_ca.py"
    return [
        *("docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL"),
        *("--security-opt", "no-new-privileges:true"),
        *("--mount", f"type=bind,source={secrets},target=/secrets"),
        *("--mount", f"type=bind,source={script},target={inside},readonly"),
        *("--entrypoint", "python", image, inside, "--out", "/secrets/tls", *arguments),
    ]


def one_off(service: str, *arguments: str, profile: str = "production-provision") -> list[str]:
    return ops.compose(
        *("run", "--rm", "-T", "--no-deps", service, *arguments), profiles=(profile,)
    )


def provision(command: str, *arguments: str) -> list[str]:
    return one_off(
        *("provision", command, "--admin-url-file", "/run/secrets/admin_database_url"),
        *("--secrets", "/secrets", *arguments),
    )


def clear_placeholders(secrets: Path) -> None:
    """Docker makes an empty folder where a secret file is missing; remove only those."""
    for name in ("api.json", "worker.json", "publisher.json"):
        if (secrets / name).is_dir():
            try:
                (secrets / name).rmdir()
            except OSError:
                raise Refused(f"{name} in the secrets folder is a folder; remove it") from None


def start(options: argparse.Namespace, docker: Docker) -> None:
    secrets = ops.outside_repository(options.secrets, "The secrets folder")
    settings = ops.COMPOSE / ".env"
    done = (secrets / "api.json").is_file()
    if not done and not (secrets / "identity.json").exists():
        hosts = identity_hosts(options.issuer, options.identity_host)
        check_approved(hosts)
        client_id, client_secret = read_client(options.client_file, input, getpass.getpass)
        if not client_id or not client_secret:
            raise Refused("A client ID and client secret are needed for sign-in")
        identity = {
            "issuer": options.issuer,
            "client_id": client_id,
            "client_secret": client_secret,
            "identity_hosts": hosts,
        }
    else:
        identity = None

    step("Passwords and secrets folder")
    project = os.environ.get("COMPOSE_PROJECT_NAME", ops.COMPOSE.name)

    def volume_exists() -> bool:
        listed = docker(["docker", "volume", "ls", "-q"], True).decode().split()
        return f"{project}_em-postgres-data" in listed

    values = add_settings(settings, secrets, volume_exists)
    secrets.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (secrets / "admin_database_url").exists():
        write_private(
            secrets / "admin_database_url",
            f"postgresql+pg8000://postgres:{values['EM_POSTGRES_PASSWORD']}"
            "@postgres:5432/postgres\n",
        )
    if not (secrets / "broker_url").exists():
        write_private(
            secrets / "broker_url",
            f"pyamqp://em_broker:{values['EM_RABBITMQ_PASSWORD']}@rabbitmq:5672//\n",
        )
    if identity is not None:
        write_private(secrets / "identity.json", json.dumps(identity))

    image = f"emailmonitor-app:{os.environ.get('EM_VERSION') or values.get('EM_VERSION', 'local')}"
    if not options.no_build:
        step("Build the application (the first time takes several minutes)")
        docker(ops.compose("build", "api"), False)
    if sys.platform == "linux":
        docker(give_to_containers(image, secrets), True)
    if not (secrets / "tls" / "ca.crt").exists():
        step("Certificate for https://localhost")
        docker(certificate(image, secrets), True)

    step("Database")
    docker(ops.compose("up", "-d", "--wait", "postgres", "rabbitmq", "egress-proxy"), False)
    docker(one_off("migrate", profile="production"), False)
    docker(provision("logins"), True)
    for name in ("api_runtime_database_url", "api_authentication_database_url"):
        if not (secrets / name).is_file():
            raise Refused(f"{name} is missing, but its login exists: restore the secrets folder")

    if done:
        finished = (secrets / "api.json.previous").exists()
        services = SERVICES if finished else ("api", "ingress")
        docker(ops.compose("up", "-d", "--wait", *services), False)
        print("\nThis installation already has its app configuration. Nothing was replaced.")
        return
    step("Setup page")
    clear_placeholders(secrets)
    docker(provision("registration", "--identity-file", "/secrets/identity.json"), True)
    docker(ops.compose("up", "-d", "--wait", "api", "ingress"), False)
    print(
        f"""
Ready for the first sign-in.
1. Trust this computer's own certificate: import {secrets / "tls" / "ca.crt"}
   into your browser as a certificate authority. It is valid for localhost only.
2. Open {ORIGIN}, sign in with the owner's account and copy the account ID.
3. Run:
   python scripts/selfhost/setup.py finish --secrets "{secrets}" --subject <account ID> \
--organization-name "<company>" --region <country code>"""
    )


def finish(options: argparse.Namespace, docker: Docker) -> None:
    secrets = ops.outside_repository(options.secrets, "The secrets folder")
    if not (secrets / "api.json").is_file():
        raise Refused("Run start first")
    if options.pmc_cloud_approval_reference and not options.live_approval_reference:
        raise Refused("PMC Cloud also needs --live-approval-reference")
    clear_placeholders(secrets)
    # ``provision api`` keeps the replaced file, so this one marks a finished setup. A
    # second run must not write api.json again: that would switch off what is on now.
    if (secrets / "api.json.previous").exists():
        docker(ops.compose("up", "-d", "--wait", *SERVICES), False)
        print("\nThis installation is already finished. Its services are running.")
        return
    live = (
        ("--live-source", "europe-pmc", "--live-approval-reference")
        + (options.live_approval_reference,)
        if options.live_approval_reference
        else ()
    )
    step("Owner and organization")
    answer = docker(
        one_off(
            *("bootstrap", "--owner-database-url-file", "/run/secrets/admin_database_url"),
            *("--issuer", options.issuer, "--subject", options.subject),
            *("--organization-name", options.organization_name, "--region", options.region),
        ),
        True,
    )
    organization = str(json.loads(answer.decode("utf-8").strip().splitlines()[-1])["organization"])
    step("Services for the organization")
    if not (secrets / "worker.json").exists():
        cloud = options.pmc_cloud_approval_reference
        docker(
            provision(
                *("tenant", "--broker-url-file", "/run/secrets/broker_url"),
                *("--organization", organization, *live),
                *(("--pmc-cloud-approval-reference", cloud) if cloud else ()),
            ),
            True,
        )
    docker(provision("api", "--scheduler", *live), True)
    if live:
        allow_live(options, docker)
    step("Start")
    # api.json was replaced, so the running setup page must make way for the app.
    docker(ops.compose("up", "-d", "--wait", "--force-recreate", "api"), False)
    docker(ops.compose("up", "-d", "--wait", *SERVICES), False)
    print(f"\nEmailMonitor is running. Open {ORIGIN} and sign in with the same account.")


def allow_live(options: argparse.Namespace, docker: Docker) -> None:
    cloud = options.pmc_cloud_approval_reference
    docker(
        provision(
            *("live-source", "--live-approval-reference", options.live_approval_reference),
            *(("--pmc-cloud-approval-reference", cloud) if cloud else ()),
        ),
        True,
    )


def live_source(options: argparse.Namespace, docker: Docker) -> None:
    secrets = ops.outside_repository(options.secrets, "The secrets folder")
    if not (secrets / "api.json.previous").exists():
        raise Refused("Finish the setup first")
    allow_live(options, docker)
    docker(ops.compose("up", "-d", "--wait", "--force-recreate", *RELOADED), False)
    docker(ops.compose("up", "-d", "--wait", *SERVICES), False)
    print(
        "\nThis company may now use the live source. Nothing is read yet: an owner or data\n"
        "steward must also approve its source policy in the app."
    )


def renew(options: argparse.Namespace, docker: Docker) -> None:
    secrets = ops.outside_repository(options.secrets, "The secrets folder")
    values = read_settings(ops.COMPOSE / ".env")
    image = f"emailmonitor-app:{os.environ.get('EM_VERSION') or values.get('EM_VERSION', 'local')}"
    docker(certificate(image, secrets, "--renew-server"), True)
    docker(ops.compose("up", "-d", "--wait", "--force-recreate", "api"), False)
    print("The server certificate is renewed for 90 days.")


def step(label: str) -> None:
    print(f"# {label}", flush=True)


def main(argv: list[str] | None = None, docker: Docker = run_docker) -> int:
    parser = argparse.ArgumentParser(prog="scripts/selfhost/setup.py")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("start", help="install and open the setup page")
    two = commands.add_parser("finish", help="make the signed-in account the owner")
    three = commands.add_parser("renew-certificate", help="replace the 90-day certificate")
    four = commands.add_parser("live-source", help="on the owner's approval: allow live reading")
    for command in (one, two, three, four):
        command.add_argument("--secrets", type=Path, required=True)
    for command in (one, two):
        command.add_argument("--issuer", default=GOOGLE)
    one.add_argument("--client-file", type=Path)
    one.add_argument("--identity-host", action="append", default=[])
    one.add_argument("--no-build", action="store_true", help="the image is already here")
    two.add_argument("--subject", required=True)
    two.add_argument("--organization-name", required=True)
    two.add_argument("--region", required=True)
    two.add_argument("--live-approval-reference")
    four.add_argument("--live-approval-reference", required=True)
    for command in (two, four):
        command.add_argument("--pmc-cloud-approval-reference")
    options = parser.parse_args(argv)
    try:
        docker(["docker", "compose", "version"], True)
        {
            "start": start,
            "finish": finish,
            "renew-certificate": renew,
            "live-source": live_source,
        }[options.command](options, docker)
    except (Refused, OSError) as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
