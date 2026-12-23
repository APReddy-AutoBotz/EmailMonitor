# 99 — Self-host install, backup, restore and upgrade (WP-7.1)

**Status:** WP-7.1 of [document 94](94-build-plan-claude-code.md), 2026-12-09, partial. This guide is for a publisher who runs EmailMonitor on their own server. It builds on the production profile in [document 95](95-compose-deployment-runbook.md) ("Production profile"), which has the step-by-step provisioning commands. **Not yet tested on an installed stack:** the backup, restore and upgrade commands below are covered by tests that record the Docker commands, but they have not run against a real server yet.

## What you get

* One application image, `emailmonitor-app:<version>`, built from `deploy/compose/app.Dockerfile`. The version is a release number such as `1.0.0` (`EM_VERSION`), recorded in the image label `org.opencontainers.image.version` and in the container environment. Without `EM_VERSION` the tag is `local`.
* The Compose files `deploy/compose/compose.yaml` and `compose.production.yaml`. They run PostgreSQL, RabbitMQ, the egress proxy (the only route to the internet), the API behind a local TLS relay, the worker, the network-less parser and the publisher.
* `scripts/selfhost/ops.py` for release builds, backups, restores, upgrades and status.
* A health check on the `api` container (`python -m emailmonitor.runtime.healthcheck api`). It opens TLS to the API inside the container, requires exactly the certificate mounted at `/run/secrets/api_certificate`, and expects `/healthz` to answer `{"status": "ok"}`. The `ingress` relay starts only once the API is healthy.

No image is pushed to a registry. A registry, its account and image signing are decisions for the owner (document 19), so a customer builds the image from the tagged source.

## Server requirements

* Linux x86-64 with Docker Engine and the Compose plugin. Docker Desktop on Windows with WSL2 also works (that is the owner's PC).
* 2 CPU cores, 4 GB memory and 20 GB disk for a start. The database grows with stored articles, evidence and messages.
* Outbound HTTPS to the approved source and publisher hosts only. The proxy allow list is generated from the approved sources (document 95, "Egress proxy rules").
* A folder **outside the repository** for secrets (`EM_SECRETS_DIR`), and another one for backups. Both hold personal data or credentials: keep them on an encrypted disk, readable only by the service account.

## Install

1. Get the source at a release tag: `git clone` and then `git checkout v1.0.0`. No release tag exists yet; until then use `main`. Known gaps for a new computer, and a demo without Docker: [document 115](115-run-on-your-own-computer.md).
2. Build the image: `python scripts/selfhost/ops.py release --version 1.0.0`. This runs `EM_VERSION=1.0.0 docker compose ... build api`. Use `--dry-run` first to see the command.
3. Create `deploy/compose/.env` with random `EM_POSTGRES_PASSWORD` and `EM_RABBITMQ_PASSWORD` (on Windows, `scripts/local-up.ps1` does this). Keep `EM_VERSION=1.0.0` in the same file so every later command uses the same image.
4. Follow document 95, "Production profile", steps 1 to 6: administrator and broker URLs, TLS certificate, migrations and logins, owner and organisation, tenant services, start.
5. Check: `python scripts/selfhost/ops.py status --secrets <secrets folder>` lists the services and runs the API health check.

Sign-in uses the customer's own OpenID Connect provider, or Google (document 95, "Production sign-in"). Sending email, reading mailboxes and the external decision provider stay off until the customer's owner approves each one (document 93; `outbound_email_enabled` and `external_ai_enabled` stay false).

## Backup

```
python scripts/selfhost/ops.py backup --secrets <secrets folder> --out <backup folder>
```

This creates `em-backup-<UTC time>/` (mode 0700) with:

* `roles.sql`: the database roles (`pg_dumpall --roles-only`). Row-level security depends on them, so a restore needs them. They include password hashes.
* `database.dump`: the whole database (`pg_dump -Fc`).
* `manifest.json`: the SHA-256 of both files, the schema revision (Alembic) and the image version.

The files have mode 0600. The command refuses a folder inside the repository and never overwrites an earlier backup. It does not copy the RabbitMQ volume: work in flight is rebuilt from the database ledger (document 29), as in the restore exercise (document 44). It also does not copy the secrets folder. Back that up separately and keep it apart from the database backups.

Schedule it with the host's own scheduler (cron or a systemd timer), for example daily, and copy the result to off-site storage. Test a restore at least every quarter (see below). The recovery point is the age of the last backup.

## Restore

Restore only into a **fresh** PostgreSQL volume, for example on a new server or after `docker volume rm` of the old one (take a backup first).

```
python scripts/selfhost/ops.py restore --secrets <secrets folder> --archive <backup folder>/em-backup-... --confirm
```

It refuses before changing anything if:

* a file does not match its SHA-256;
* the backup's schema revision is unknown to this image (a backup from a newer release: restore it with that release);
* the backup is of a different database name;
* the target database already has a schema.

Then it stops the application services, creates the database if needed, loads the roles (skipping the built-in `postgres` superuser), restores the data with `pg_restore --exit-on-error`, runs the image's forward migrations, and starts the stack. The service logins keep their passwords from the backup, so the secrets folder of the backed-up installation works unchanged.

## Upgrade

```
python scripts/selfhost/ops.py upgrade --secrets <secrets folder> --version 1.1.0 --backup-out <backup folder>
```

The steps, in order:

1. Take a backup.
2. Build `emailmonitor-app:1.1.0`.
3. Stop the API, relay, worker, parser and publisher.
4. Run the forward migrations (`migrate`).
5. Start the new version.
6. Wait up to two minutes for the API health check.

Afterwards, set `EM_VERSION=1.1.0` in `deploy/compose/.env`.

Migrations only go forward (every `downgrade()` raises). The application refuses to run against a schema it was not built for (`service_schema_ready`). **To go back**, restore the backup from step 1 with the old version into a fresh volume. Read `CHANGELOG.md` and document 22 for the release before upgrading. A release that needs a new approval, such as a new outbound host, says so there.

## Health and monitoring

* `docker compose ... ps` shows `healthy` for `postgres`, `rabbitmq` and `api`.
* The worker and publisher write JSON lines to standard error with counts and reason codes only (document 95). Collect them with the host's log driver.
* **Metrics (optional, off by default).** The API can serve Prometheus-format counts at `https://<public origin>/metrics`:
  1. `python -m emailmonitor.runtime.provision metrics-token --secrets <folder>` creates `metrics_token` (64 random characters, mode 0600). It never overwrites an existing token.
  2. Run `provision api` (document 95, step 6) with the switches you use, such as `--scheduler`. It writes `api.json` again and names the token, because the token file now exists.
  3. Start with `-f compose.metrics.yaml` as well. It can be combined with `compose.mail-reading.yaml`.
  4. Point the scraper at `/metrics` with the header `Authorization: Bearer <contents of metrics_token>`.

  It reports `emailmonitor_build_info` (version), `emailmonitor_ready` (the same check as `/readyz`), `emailmonitor_uptime_seconds` and `emailmonitor_http_requests_total` by method and status class (`2xx`, `4xx`...). It records no paths, organizations, people or message content. Without the token the address answers 404 like any unknown path, and every answer is marked `no-store`. To rotate the token, delete the file, run step 1 again, restart the API and update the scraper. To switch metrics off, delete the token file, run `provision api` again and start without `compose.metrics.yaml`.

## Lifecycle dry run in CI

`scripts/selfhost/dry_run.py` runs the real `backup` and `restore` code of `ops.py` against two throwaway PostgreSQL clusters. The CI workflow `selfhost-dry-run` uses the pinned `postgres:17.11` image; locally it can use `--mode local --bin <postgres bin>`.

1. Install the previous release: migrate a fresh cluster to `--from-revision` (default `0045_attention_queue`) and add synthetic rows for two tenants.
2. Take a backup with `ops.backup`.
3. Restore into a second, empty cluster with `ops.restore --confirm`. This restores the roles and the data, then migrates forward to this release's head, which is the upgrade.
4. Check that:
   - the schema is at head;
   - the seeded rows are unchanged (MD5 per table);
   - row-level security is still forced;
   - the runtime role sees no tenant rows without a session;
   - a second restore into the now non-empty database is refused;
   - a damaged archive and an archive from a newer release are refused.

`compose stop` and `compose up` are recorded but not run, and the API image is not built. That part is still the owner's PC run below. First local result (PostgreSQL 16, 2026-12-09): every check passed, from `0045_attention_queue` to `0047_usage_statement`.

## Release checklist: licence and notices (decision D7)

* The image contains `/opt/emailmonitor/LICENSE` and `/opt/emailmonitor/THIRD-PARTY-NOTICES.md`. Check with `docker run --rm emailmonitor-app:<version> cat /opt/emailmonitor/THIRD-PARTY-NOTICES.md`.
* The "Needs review" section of the notices lists nothing, or each entry it lists has been reviewed.
* The customer has signed the licence agreement (EULA or order form) before receiving the image or source.

## Not done (WP-7.1)

* Running the backup, restore and upgrade commands on a full installed stack, including the image build, `stop`/`up` and the API health check. The owner's PC run is pending. The database part is now covered by the CI dry run above.
* Signed images and a registry.
* Encrypting backups inside the tool (today the disk does it).
* Metrics for the worker and publisher (they have no listener). Their JSON log lines remain the source for job counts.
* Health checks for the worker and publisher (they have no listener; a stopped one shows as `exited`).
