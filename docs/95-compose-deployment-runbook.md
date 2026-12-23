# 95 — Compose deployment and egress proxy (WP-1.1)

**Status:** WP-1.1 of [document 94](94-build-plan-claude-code.md), 2026-12-05. Requirements: NR-D01 and NR-D02 in [document 93](93-revised-scope-and-requirements.md) section 3a. This closes the network half of the 2026-11-21 production-transport blocker in [document 19](19-risks-decisions-and-assumptions.md). The application half (a production transport that sends through the proxy) is WP-1.2.

## What runs

`deploy/compose/compose.yaml`, profiles `local` (owner's Windows PC with Docker Desktop and WSL2) and `server` (self-hosted or hosted). Both profiles start the same services. They differ only in `local.env` / `server.env` (today: the restart policy).

| Service | Image | Networks | Notes |
|---|---|---|---|
| `egress-proxy` | Squid 7.7 (as reported by `squid-gnutls -v`), image `ubuntu/squid:7.2-26.04_stable` pinned by digest; the tag names the image series, not the Squid version | `em-internal` (fixed address 172.30.53.250) and `em-egress` | The only container with a route to the internet. Runs as the image's unprivileged `proxy` user (uid 13), no Linux capabilities, read-only root filesystem |
| `postgres` | `postgres:17.11-bookworm`, same digest as CI | `em-internal` | Data in volume `em-postgres-data` |
| `rabbitmq` | `rabbitmq:4.3.6`, same digest as CI | `em-internal` | Data in volume `em-rabbitmq-data` |
| `worker` | `emailmonitor-app:local` (`deploy/compose/app.Dockerfile`) | `em-internal` | Network-using application container. Read-only root, no capabilities, uid 65532. Proxy address in `EM_EGRESS_PROXY` |
| `parser` | `emailmonitor-app:local` | none (`network_mode: none`) | Parses untrusted bytes with no network at all (EM-008) |

`em-internal` is a Docker `internal` network: it has no default route, so a container that only has this network cannot reach anything outside the Docker host, whatever its code does. No service publishes a port.

**Not in this package yet.** The `api` and `web` processes and a running durable `worker` process are not composed. The existing service runtime (document 66) accepts only the closed `test` profile with PostgreSQL and RabbitMQ on `127.0.0.1`, and production configuration fails closed by design. Composing them needs a production runtime configuration. That is a separate change; WP-1.1 does not weaken the loopback guard to make it fit. Until then the `worker` container is idle and commands run in it with `docker compose exec`. WP-1.3 uses this for the live Europe PMC run.

## Start and stop on the PC

```powershell
scripts\local-up.ps1            # first run creates deploy\compose\.env with random passwords
scripts\local-up.ps1 -Verify    # also runs the egress acceptance check (one Europe PMC request)
scripts\local-up.ps1 -Down      # stop; volumes are kept
```

`deploy/compose/.env` holds the local database and broker passwords. It is in `.gitignore` and must never be committed.

## Egress proxy rules (`deploy/compose/egress-proxy/squid.conf`)

Rules are checked top to bottom and the first match wins. Every rule except R6 is a refusal.

| # | Rule | Why |
|---|---|---|
| R1 | `deny !app_net`: only clients from 172.30.53.0/24 (`em-internal`) may use the proxy | A container on the egress network, or any other machine, cannot use the proxy as an open relay |
| R2 | `deny !CONNECT`, `deny !https_port`: only `CONNECT host:443` | HTTPS only. No plain-HTTP forwarding, so the proxy never sees a URL path or query string. Port 80, 8443, 22 and the rest are refused |
| R3 | `deny ip_literal_v4`, `deny ip_literal_v6` | A request must name a host. Numeric destinations (public or private, IPv4 or IPv6) are refused before any lookup, so the allowlist cannot be sidestepped with an address |
| R4 | `deny !allowed_hosts`: exact names from `allowlist.txt` | Only hosts of owner-approved sources. Exact match: `evil.www.ebi.ac.uk` and `www.ebi.ac.uk.attacker.example` are refused. `-n` disables reverse-DNS matching |
| R5 | `deny blocked_dst`: the name's resolved addresses | If an allowed name resolves to any loopback, private (RFC 1918), carrier-grade NAT, link-local (including 169.254.169.254 cloud metadata), documentation, benchmarking, multicast, reserved, IPv6 unspecified (`::`), loopback, Teredo (2001::/32), 6to4 (2002::/16), unique-local, link-local or NAT64 address, the tunnel is refused. Teredo and 6to4 embed IPv4 addresses, so they are refused as a whole. Squid resolves the name itself and opens the tunnel to addresses from the same resolution |
| R6 | `allow CONNECT allowed_hosts` | Everything that survived R1–R5 |
| R7 | `deny all` | Default deny |

Other settings: no caching; client address not forwarded; connect/read/request time limits; 8 KB request header limit. Each access log line records time, client address, result, method, destination host and port, server address and bytes. There is no URL path or query in the log format, so an API key in a URL cannot be logged.

The allowlist is generated, never edited by hand:

```powershell
services\backend\.venv\Scripts\python.exe scripts\deploy\generate_egress_allowlist.py          # regenerate
services\backend\.venv\Scripts\python.exe scripts\deploy\generate_egress_allowlist.py --check  # verify
```

Inputs: `approved-sources.json` (owner-approved live API sources; their host names come from the connector code, so this file cannot add an arbitrary host) `approved-services.json` (owner-approved outbound services; their host names also come from code: `decision-provider-jev` adds `openrouter.ai`, owner approval 2026-12-12, document 103) and `approved-publisher-hosts.txt` (owner-approved publisher hosts; decision D2 of 2026-12-06 approved `bg.copernicus.org`, `journals.plos.org`, `www.beilstein-journals.org` and `www.scielo.br`). Today the allowlist is those four hosts plus `www.ebi.ac.uk` (Europe PMC) and `api.crossref.org` (Crossref, owner decision 2026-12-09, used to find each article's publisher page). The conditional hosts `www.mdpi.com` and `peerj.com` are added only after their robots.txt and one test article load cleanly through the proxy. A tenant still reaches a publisher host only when its own per-tenant approval allows it (`fetching/publisher_policy.py`).

## Proof of enforcement

`scripts/deploy/egress_acceptance.py` starts `egress-proxy` and `worker` in a separate project (`em-egress-test`) with the test override `compose.egress-test.yaml`. It runs `scripts/deploy/egress_probe.py` **inside the running worker container**, using raw sockets and hand-written CONNECT requests rather than application code. So the refusals come from the network and the proxy, even if application code were changed. It also probes from a container on the egress network and from the host, inspects port bindings and proxy logs, writes a JSON report and removes the test project.

The test override allowlists synthetic `.test` names that the proxy resolves (through its `/etc/hosts`) to 10.20.30.40, 127.0.0.1, 169.254.10.10, 169.254.169.254, 100.64.1.1, fd00::1, `::`, 2001::1 (Teredo) and 2002:c000:204::1 (6to4). A control name `public-control.test` resolves to Europe PMC's real public address and must be tunnelled. That shows the other names are refused by R5 after resolution, not by some other rule. The override and its allowlist are test-only and are not referenced by `compose.yaml`.

| Check | Expected | Result 2026-12-05 |
|---|---|---|
| Direct TCP from worker to 1.1.1.1:443 and :80 | refused | `OSError 101` (network unreachable) |
| Direct DNS / TCP from worker to www.ebi.ac.uk | refused | name does not resolve; no route |
| CONNECT www.ebi.ac.uk:443, TLS verified to origin, one Europe PMC search | 200 | `https_status:200` |
| Non-allowlisted name, allowlisted-suffix trick, subdomain of allowed name | 403 | 403 |
| IP literals: 1.1.1.1, 10.0.0.1, 127.0.0.1, 169.254.169.254, [2606:4700:4700::1111], [::1] | 403 | 403 |
| Allowlisted names resolving to private, loopback, link-local, metadata, CGNAT, IPv6 ULA | 403 | 403 |
| Allowlisted names resolving to `::`, Teredo 2001::1, 6to4 2002:c000:204::1 (WP-1.4) | 403 | 403 |
| IPv6 control: allowlisted name resolving to public 2606:4700:4700::1111 (WP-1.4) | passes R5; tunnel then fails without an IPv6 route (5xx, not 403) | 503 |
| Control: allowlisted name resolving to a public address | 200 | 200 |
| Ports 80, 8443, 22 on the allowed host; plain-HTTP GET with a key in the query | 403 | 403; log line shows `host=www.ebi.ac.uk port=80`, no query |
| CONNECT from a container on the egress network | refused | 403 (R1) |
| Host 127.0.0.1:3128; proxy port bindings | refused; none | `ConnectionRefusedError`; `{}` |
| Worker networks; `em-internal` internal flag | only `em-internal`; true | as expected |

The committed reports are [reports/wp-1.1-egress-acceptance-2026-12-05.json](../reports/wp-1.1-egress-acceptance-2026-12-05.json) (Squid 6.14) and [reports/wp-1.4-egress-acceptance-2026-12-05.json](../reports/wp-1.4-egress-acceptance-2026-12-05.json) (Squid 7.7, stable image, new IPv6 ranges); the report records the output of `squid-gnutls -v`. The acceptance project uses the same fixed subnet as the main stack, so bring the main stack down first (otherwise Docker refuses with "Pool overlaps"). `tests/test_egress_deployment.py` keeps the committed configuration in line with what was proved: rule order, blocked ranges, generated allowlist, no published ports, network membership and pinned images. The compose checks use `docker compose config` and skip when Docker is absent.

## Limits and notes

* **DNS rebinding.** R5 is checked against Squid's own resolution of the name, and the tunnel is opened to addresses from that same IP cache entry; Squid does not resolve again between check and dial. A name whose record changes between two separate requests is checked again on the next request. `host_verify_strict on` is a different control: it refuses a request whose Host header disagrees with its target.
* **IPv6.** The Docker networks are IPv4-only. IPv6 rules are in place for hosts that later enable IPv6.
* **Licence.** Squid is GPL-2.0. It runs as an unmodified upstream container image that is pulled, not built or shipped by this repository. Distributing it inside a self-host package (WP-7.1) needs the licence check of AGENTS.md rule 9 and decision D7.
* **First start.** On one interrupted first start RabbitMQ logged `eacces` reading `.erlang.cookie`; a clean start (`down -v`, `up`) was healthy. Recorded, not reproduced.

## Live Europe PMC keyword run (WP-1.3, paging and timings WP-1.4)

`emailmonitor.discovery.live_run` runs one keyword search against live Europe PMC for one tenant and writes a formula-safe XLSX. It runs in a one-off `worker` container, so the only way out is the egress proxy.

```powershell
$c = 'E:\EmailMonitor\deploy\compose'
$tenant = '<tenant uuid>'
docker compose --project-directory $c --env-file "$c\.env" --env-file "$c\local.env" --profile local run --rm --no-deps `
  -v "$env:USERPROFILE\EmailMonitor-exports:/exports" `
  -e "EM_LIVE_EUROPE_PMC_TENANTS=$tenant" -e "EM_LIVE_EUROPE_PMC_APPROVAL=owner-decision-2026-11-19" `
  worker python -m emailmonitor.discovery.live_run --tenant $tenant --query "myocardial infarction" --months 24 --target-contacts 100 --max-articles 500 --out /exports/run.xlsx
```

* **Tenant flag.** `EM_LIVE_EUROPE_PMC_TENANTS` (comma-separated tenant ids) is empty by default; any tenant not listed is refused with `live_source_not_enabled_for_tenant` before a transport is built. `EM_LIVE_EUROPE_PMC_APPROVAL` names the owner decision and is required.
* **Window.** `--months` (1–120) adds `FIRST_PDATE:[start TO today]` to the query; the search request adds `OPEN_ACCESS:y AND IN_EPMC:y`. Keywords containing `( ) [ ] :` are refused so the window clause cannot be bypassed.
* **Paging.** Search pages (100 results, newest first) are followed with Europe PMC's `cursorMark` until `--target-contacts` contacts (1–1000) are found, `--max-articles` articles (1–500) have been examined, or the window has no more results. The Run sheet gives `stop_reason` (`target_contacts_reached`, `max_articles_reached`, `window_exhausted`) and `seconds_to_contacts` milestones.
* **Limits.** One full-text JATS request per open-access hit, at most one request start per second, raw full text kept 0 hours. **Concurrency** `--concurrency` 1–3, default 1 (gate 1c decision, document 19; 3 gave a 4 % gain and 25 deadline timeouts): at most that many requests open at once, at most that many tunnels to `www.ebi.ac.uk`. The run falls back to 1 for the rest of the run on any 429/503, or when the median time to first byte of the latest 20 successful requests is more than 50 % above that of the first 20. Results are applied in article order, so the output is the same as at concurrency 1; at most `concurrency - 1` articles are fetched beyond the stopping point and discarded. The Run sheet and stdout report `concurrency` (configured, final, fall-back reason and request number, the two medians).
* **Back-off.** A 429/503 starts a back-off of `Retry-After` (at least the 1 s interval, at most 1 h). A back-off of up to 120 s is waited out with nothing requested meanwhile; a longer one, a refused search page, or a 401/403 stop ends the run with the results so far (`stop_reason` `source_backoff`, `search_failed` or `source_stopped`). A rate-limited search page is asked once more after its back-off; a rate-limited article is recorded as failed and not retried. Report fields `backoff.waits` and `backoff.waited_seconds`. One TLS tunnel to `www.ebi.ac.uk` is kept open and reused while the origin allows it (HTTP/1.1, no `Connection: close`, idle under 30 s, below the proxy's 60 s `read_timeout`); a kept tunnel that turns out closed is replaced once.
* **Timings.** The Timings sheet has one row per request (CONNECT, TLS handshake, time to first byte, body, total, reuse); the Run sheet and stdout carry the median, p90 and total per phase. No URLs or addresses are in these rows.
* **Output.** The workbook (sheets Contacts, Articles, Run, Timings) is written only to `--out`, which must not already exist. Mount a folder outside the repository. Standard output carries counts only. Rows with formula or control characters are withheld and counted, not rewritten.
* **Review.** Each contact carries the review status from the existing eligibility rules (`needs_review`, `eligible` or `suppressed`) with reasons. The run does not write to the database; the persisted review and history path is later work (WP-3.x).

### Reading articles from the PMC Cloud Service (trial, document 113)

Add `--full-text pmc-cloud` to `live_run` or `benchmark`, and name the owner decision with `-e "EM_LIVE_PMC_CLOUD_APPROVAL=owner-decision-2026-12-22"`. The tenant flag and the Europe PMC approval are still needed, because search stays there. Without the approval the run is refused with `live_source_approval_missing` before any request. The report gains `full_text_source` and `contacts_by_licence`; `backoff` and `concurrency` describe the source the articles were read from. Restart the egress proxy after pulling this change so that it loads the new allowlist.

### PMC Cloud Service in app searches (document 113)

For a tenant that already runs live Europe PMC jobs:

1. Update the installation and run `migrate` (migration `0066_pmc_cloud_and_monthly_limit`). Monthly limits of exactly 5,000 become 50,000.
2. Restart `egress-proxy` so that it loads the allowlist with `pmc-oa-opendata.s3.amazonaws.com`.
3. Add `"pmc_cloud_approval_reference": "owner-decision-2026-12-22"` to the tenant's `worker.json` and restart `worker-service`. For a new tenant, `provision tenant ... --live-source europe-pmc --live-approval-reference <reference> --pmc-cloud-approval-reference owner-decision-2026-12-22` writes it.
4. An owner or admin approves a live policy whose `allowed_hosts` are `["www.ebi.ac.uk", "pmc-oa-opendata.s3.amazonaws.com"]`, in that order. `live-acceptance` does this by itself when step 3 is done, for one day and for its own small article limit. For regular use, propose and approve the policy through the API (`/organizations/{id}/sources/europe-pmc-live/policies`); there is no screen for it yet.

Migration `0067_faster_article_saves` makes saving faster. Stop `worker-service` before `migrate` and start the new version afterwards; no setting changes.

Do step 3 before step 4: with the policy but without the setting, articles fail with `pmc_cloud_not_configured`. To go back, approve a policy that names only `www.ebi.ac.uk`.

### Affiliation-text experiment (WP-1.5a, report only)

Rejected as a ladder step at gate 1c (20 of 180 articles covered; 3 of 12 shared addresses named a different person). Kept as a report tool.

`emailmonitor.discovery.affiliation_experiment` requests `resultType=core` search records for the articles of an earlier live-run workbook, takes addresses that appear literally in the authors' affiliation text, and compares them with the JATS-derived contacts of the same articles. It changes nothing in the extraction ladder.

```powershell
docker compose --project-directory $c --env-file "$c\.env" --env-file "$c\local.env" --profile local run --rm --no-deps `
  -v "$env:USERPROFILE\EmailMonitor-exports:/exports" `
  -e "EM_LIVE_EUROPE_PMC_TENANTS=$tenant" -e "EM_LIVE_EUROPE_PMC_APPROVAL=owner-decision-2026-11-19" `
  worker python -m emailmonitor.discovery.affiliation_experiment --tenant $tenant --baseline /exports/<live-run>.xlsx --batch-size 10 --out /exports/experiment.xlsx
```

* `--batch-size` 1–25 PMCIDs per `core` request (the URL grammar allows `resultType=core` only with `pageSize` at most 25). Batches of 25 hit the 60 s request deadline on 2026-12-05; 10 worked better.
* Same tenant flag, approval, throttle, concurrency rule and egress path as the live run. Standard output carries counts only; the workbook (per-article comparison) is written only to `--out`.

## Production sign-in (WP-1.5c, decision D8)

Not enabled yet: the identity hosts below are **not** on the egress proxy allowlist. Adding them needs the owner's approval.

1. **OAuth client (owner).** In the owner's Google Cloud project, create an OAuth client of type *Web application* with the authorised redirect URI `https://localhost:8443/auth/complete` (the API's `public_origin` + `/auth/complete`). Only the `openid` scope is requested.
2. **API secret file (owner).** Write the client ID and secret into the `identity` block of the API configuration (`ProductionAPI`), stored as a Docker secret with file mode 0600. Claude never handles the secret. Fields: `issuer` `https://accounts.google.com`, `client_id`, `client_secret`, `identity_hosts` `["accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"]` (discovery, token and key endpoints).
3. **Proxy allowlist (owner approval).** The API reaches the issuer only through the egress proxy, so those three names must be added to `deploy/compose/egress-proxy/allowlist.txt`. Today the allowlist holds `www.ebi.ac.uk` and the four publisher hosts approved in D2 (2026-12-06); a tenant still needs its own approval before any publisher page is fetched.
4. **Register the owner (once).** Sign in. An unregistered account gets `403` with its own `issuer` and `subject` (visible in the browser's network panel), and no session. Then, with the owner database login in a secret file:

   ```
   python -m emailmonitor.runtime.identity_bootstrap --owner-database-url-file /run/secrets/owner_database_url --issuer https://accounts.google.com --subject <subject> --organization-name "<name>" --region <region>
   ```

   It prints identifiers only and writes an `identity_bootstrap` audit event. A second run for the same owner and name changes nothing; an existing organisation name is refused.

## Production profile (WP-1.5e, document 96 section 3.5)

**For a new installation use the setup command of [document 119](119-setup-command.md).** It runs steps 1 to 7 below. The single steps remain for more organizations, other switches and repairs.

`deploy/compose/compose.production.yaml` adds `migrate`, `api`, `ingress`, `worker-service` and `publisher` (profile `production`), plus the one-off `provision` and `bootstrap` (profile `production-provision`). The proxy, PostgreSQL and RabbitMQ from `compose.yaml` join the `production` profile and are otherwise unchanged. All service files are Docker secrets from `EM_SECRETS_DIR`, a folder **outside the repository**. No secret goes into an environment variable.

**Network.** The application containers attach only to `em-internal`. Docker does not publish a port from a container that is only on an internal network, and on Docker Desktop a bridge with masquerading disabled still reaches the internet (both checked on 2026-12-05). So `ingress` (`emailmonitor.runtime.tcp_relay`) is the one container with a published port, `127.0.0.1:8443`. It forwards bytes to the fixed target `api:8443`: TLS passes through unopened, and the relay holds no secret, reads no configuration, and caps connections (64) and idle time (300 s). The relay itself can reach the internet the way any bridge container can. It runs no fetch code.

```powershell
$secrets = "$env:USERPROFILE\EmailMonitor-secrets"   # outside the repository
$env:EM_SECRETS_DIR = $secrets
$c = 'E:\EmailMonitor\deploy\compose'
$dc = @('compose','-f',"$c\compose.yaml",'-f',"$c\compose.production.yaml",'--project-directory',$c,'--env-file',"$c\.env",'--env-file',"$c\local.env")
```

1. **Administrator and broker URLs (owner).** Write `admin_database_url` (`postgresql+pg8000://postgres:<EM_POSTGRES_PASSWORD>@postgres:5432/postgres`) and `broker_url` (`pyamqp://em_broker:<EM_RABBITMQ_PASSWORD>@rabbitmq:5672//`) into `$secrets`, with the passwords from `deploy/compose/.env`.
2. **TLS (decision P1).** `python scripts/deploy/local_ca.py --out "$secrets\tls"` creates a local CA limited to `localhost` (name constraints) and a 90-day `localhost` server certificate. It refuses an output folder inside the repository and never overwrites a CA; renew with `--renew-server`. The owner imports `tls\ca.crt` into the browser or Windows trust store themselves. Nothing here touches a trust store.
3. **Schema and logins.**
   ```powershell
   docker @dc --profile production up -d --wait postgres rabbitmq egress-proxy
   docker @dc --profile production run --rm migrate
   docker @dc --profile production-provision run --rm --no-deps provision logins --admin-url-file /run/secrets/admin_database_url --secrets /secrets
   ```
   `logins` creates `em_api` (runtime) and `em_auth` (authenticator), both NOSUPERUSER and NOBYPASSRLS. It writes their URLs into the secrets folder with mode 0600 and prints login names only. An existing login is never altered or rotated.
3a. **First sign-in, only on a new installation ([document 118](118-first-sign-in.md)).** Write `identity.json` (the `identity` block from "Production sign-in") into the secrets folder, then:
   ```powershell
   docker @dc --profile production-provision run --rm --no-deps provision registration --admin-url-file /run/secrets/admin_database_url --secrets /secrets --identity-file /secrets/identity.json
   docker @dc --profile production up -d --no-deps api ingress
   ```
   Open `https://localhost:8443`, sign in, and copy the shown account ID (`<subject>`) and issuer. This gives nobody access. Afterwards continue with step 4. Leave `--identity-file` out in step 5, because `api.json` exists; step 6 then writes the normal configuration and keeps the identity. Restart `api` after step 6.
4. **Owner and organisation.** `docker @dc --profile production-provision run --rm --no-deps bootstrap --owner-database-url-file /run/secrets/admin_database_url --issuer https://accounts.google.com --subject <subject> --organization-name "<name>" --region <region>` (see "Production sign-in").
5. **Tenant services.** `docker @dc --profile production-provision run --rm --no-deps provision tenant --admin-url-file /run/secrets/admin_database_url --broker-url-file /run/secrets/broker_url --secrets /secrets --organization <organization> [--identity-file /secrets/identity.json] [--live-source europe-pmc --live-approval-reference <reference>] [--scheduler]`. This creates the tenant's scheduler identity (document 107; idempotent, printed as `scheduler_identity`), the tenant's worker and publisher logins (`em_worker_<8 hex>`, `em_publisher_<8 hex>`), registers them as that organisation's active service principals, and writes `worker.json` and `publisher.json`. With the owner-written `identity.json` (the `identity` block from "Production sign-in"), it also writes `api.json`; `--scheduler` sets `"scheduler": true` there, so the API runs due schedules once a minute (each schedule stays off until an owner or admin enables it, and inbox reading itself still needs the owner-approved Microsoft 365 hosts). A second run for the same tenant is refused (`login_exists_worker`).
6. **API configuration for all tenants.** `docker @dc --profile production-provision run --rm --no-deps provision api --admin-url-file /run/secrets/admin_database_url --secrets /secrets [--identity-file /secrets/identity.json] [--public-origin <origin>] [--scheduler] [--mail-reading] [--microsoft-mail] [--google-mail] [--sending] [--unsubscribe-origin https://<public name>] [--live-source europe-pmc --live-approval-reference <reference>]`. This writes `api.json` again with one binding for each active organisation that has an active worker and publisher principal, and creates no login. It keeps the current `identity` block and public origin unless `--identity-file` or `--public-origin` is given. The switches come from this run only: a switch left out is off. `mailbox_master_key` and `metrics_token` are named when their files exist. The replaced file is kept as `api.json.previous` (mode 0600). Restart `api` afterwards. `--unsubscribe-origin` (decision D6) turns on the one-click unsubscribe link in campaign messages; give it only a public HTTPS name that forwards to this API, because mail providers and readers open it from the internet. `--microsoft-mail` (document 106) lets owners sign in Microsoft 365 mailboxes through the proxy; it needs the mailbox key, and each organisation enters its own Microsoft Entra app on the Settings screen. With `--mail-reading` as well, the API also reads the Inbox of each ready Microsoft 365 mailbox through Graph on "Check now" and the schedule (document 108, "Microsoft 365"); no extra host is needed. `--google-mail` (decision D5) does the same for Gmail mailboxes with each organisation's own Google app, for sending only. `--sending` (with `--microsoft-mail` or `--google-mail`) sends approved campaigns, digests and acknowledgements from those mailboxes; without it nothing is sent and each recipient shows `sending_off`. Turn it on only after `provision go-live` for the tenants concerned and a test send to the seed allowlist. Use it after each new tenant, to switch the scheduler, mail reading or metrics, and after offboarding. It refuses when no tenant is active (`no_active_tenants`) or an organisation has two active principals of one kind (`principals_ambiguous`).
7. **Start.** `docker @dc --profile production up -d api ingress parse-spool worker-service publisher`. Check a service login with `docker @dc --profile production run --rm --no-deps worker-service check --config /run/secrets/worker_config` (prints `service_identity_ready`).
8. **Go-live for one tenant (decision D6), only on the owner's go-ahead for that tenant.** Until then a tenant's campaign mail, digests and acknowledgements go only to its seed addresses. Its owner or admin first enters the sender details (Settings screen). Then `docker @dc --profile production-provision run --rm --no-deps provision go-live --admin-url-file /run/secrets/admin_database_url --secrets /secrets --organization <organization> --reference "<the owner's go-ahead, e.g. date and message>"`. It prints `live_at`. It refuses a missing reference (`go_live_reference_required`), an inactive tenant (`organization_not_active`), a tenant without sender details (`sending_profile_required`) and a second run (`already_live`). It cannot be undone with this command; a tenant stops being live only when it is closed. No restart is needed.
9. **Live reading for one tenant ([document 126](126-allow-live-reading.md)), only on the owner's approval.** `docker @dc --profile production-provision run --rm --no-deps provision live-source --admin-url-file /run/secrets/admin_database_url --secrets /secrets --live-approval-reference <reference> [--pmc-cloud-approval-reference <reference>]`, then `docker @dc --profile production up -d --force-recreate api worker-service publisher`. It records the permission and sets the live fields of the three configuration files. It runs no search and approves no source policy.

**Notes.**
* Start services only after step 5. Docker creates an empty *directory* for a secret file that does not exist yet. Delete such a directory before provisioning, which otherwise refuses with `exists_worker.json`.
* The files are written by uid 65532 with mode 0600. On a Linux host the secrets folder must be writable by uid 65532; on Windows they are readable only inside a container.
* **First-run order.** `ProductionAPI` needs at least one tenant binding, and the bootstrap needs the owner's `subject`. Step 3a solves this with a setup page that shows the subject and never creates a session ([document 118](118-first-sign-in.md)).
* **Live Europe PMC worker (WP-1.5d-3).** With `--live-source europe-pmc`, `worker.json` also holds `egress_proxy` (`http://egress-proxy:3128`) and `parser_spool` (`/run/em-parse-spool`); the publisher's file holds neither. Start `parse-spool` with the worker (`docker @dc --profile production up -d parse-spool worker-service`; `worker-service` waits for it). `parse-spool` has no network and no secret and sees only the `em-parse-spool` volume. If it exits at once with `JATS_PARSER_REFUSED`, its container is not isolated as required (network, capabilities, root or an `EM_` variable other than the image's own `EM_VERSION`). Live work still needs the tenant's `tenant_live_sources` row and its approved live policy with excerpt retention.
* **Landing-page step (document 98 WP3).** Off unless `worker.json` also holds `operator_contact`, the operator's plain contact address (decision L1; it goes to Crossref as `mailto` and into the `AuthorRelay/0.1` User-Agent; keep it in the secrets folder, never in Git), and `publisher_hosts`, the publisher hosts on the proxy allow list (`approved-publisher-hosts.txt`). Then, for an article whose JATS has no corresponding-author address but has a DOI, the worker asks Crossref for the publisher page and fetches it only if that host is approved for the tenant (Sources screen, "Publisher hosts", then "Show publisher hosts": request the host, then an owner or admin approves it with a reference; routes `/organizations/{id}/publisher-hosts`). Live attempts hold a 180 s lease (migration `0034_live_page_lease`). The worker writes one `landing_link` or `landing_page` line per article with the outcome code only.
* **Benchmark (WP-3.3, document 93 section 6).** With the same live Europe PMC settings as the live run above: `docker @dc run --rm worker python -m emailmonitor.discovery.benchmark --tenant $tenant --out-dir /exports/benchmark-<date>` (optionally `--only "myocardial infarction"`, repeatable). It runs the eight fixed keywords one after another (each up to 100 contacts or the end of the 24-month window), writes `run-N.xlsx` per keyword, `benchmark.json` (counts and timings only) and `audit.xlsx`. Fill in the audit sheet's "Correct pair (Y/N)" column, then record the percentage and the times in document 22. The folder holds real researcher data: keep it outside the repository.
* **Live acceptance job (WP-1.5d-4, owner decision 2026-12-07).** Until Google sign-in is set up, the owner runs one live Europe PMC job with the administrator login: `docker @dc --profile production-provision run --rm --no-deps live-acceptance --admin-url-file /run/secrets/admin_database_url --secrets /secrets --query "<keyword>" --max-articles 5`. It needs a tenant provisioned with `--live-source europe-pmc`, `parse-spool`, `worker-service` and `publisher` running, and the `logins` files (`api_runtime_database_url`, `api_authentication_database_url`) in the secrets folder. It enables the tenant for `europe-pmc-live` (a revoked tenant row is never re-enabled), opens an owner session through `establish_session` (the call the sign-in callback makes), approves a live policy that keeps evidence excerpts for 30 days, plans and starts one job of at most `--max-articles` articles (1 to 25) and one search page, waits up to `--timeout-seconds` (default 1800), and revokes the session on exit. Standard output is counts only (job state, pages, articles, item counts, contacts awaiting review). Exit 0: the job ended; 3: it was still running at the timeout; 2: refused before any change. Contacts stay `needs_review`. With `--publisher-host bg.copernicus.org --host-approval-reference <reference>` (document 98 landing pages, while the Sources screen is not reachable) the owner session also requests that host for the organisation and approves it with the reference, through the same calls as the Sources screen; an approved host is reused and a revoked one is refused. The host must also be in `worker.json` `publisher_hosts` and on the proxy allow list, otherwise the command refuses. The result then adds `landing_pages_recorded`, `landing_outcomes` (outcome code counts) and `landing_hosts` (page host counts). These count only page records, that is links on an approved host. A Crossref link to any other host is not fetched and not recorded; the worker log has one `landing_link` line for it with `outcome` `host_not_fetchable` and the link's `host` name (never the path), so `docker @dc logs worker-service | grep landing_link` shows where the articles really live. The first live run (2026-12-09) found no Biogeosciences article whose Crossref link was on `bg.copernicus.org`: Europe PMC keyword hits are open-access articles with full text in Europe PMC, which Copernicus journals mostly are not.
* **Live worker diagnostics (WP-1.5d-6).** A live worker writes JSON lines to standard error: `live_request` for each Europe PMC request (operation, host, connection reuse, connect/TLS/first-byte/body/total milliseconds, status, bytes, outcome) and `live_attempt_failed` for each failed attempt (exception class and a reason code such as `egress_deadline_exceeded`). They never hold a URL, query, body or address. Read them with `docker @dc logs worker-service`. A live attempt has 120 s: at most 70 s for the request, 20 s for the isolated parse, and a 10 s pause after a 429 or 503 (WP-1.5d-7).
* One API binds every active tenant after `provision api` (step 6). Each tenant still has its own worker and publisher containers.
* The worker prints Celery's `SecurityWarning` about superuser privileges because uid 65532 has no passwd entry. The process runs as uid/euid 65532, not root.
* `publisher` runs `publish-loop`: one `publish-once` pass every 2 s. A claim refused with SQLSTATE 55P03, 40P01 or 40001 is retried on the next pass (at most 25 in a row). Any other failure stops it with a non-zero status. SIGTERM stops it cleanly and it prints counts only.

**Installed acceptance, 2026-12-05 (throwaway project `emailmonitor-accept15e`, own volumes, synthetic issuer `https://issuer.example.test`), partial.** These steps passed:
* `migrate`, `provision logins`, and `bootstrap` for two organisations;
* `provision tenant` for both, with a second run for tenant A refused (`login_exists_worker`);
* `check` printed `service_identity_ready` for tenant A's worker and publisher and for tenant B's worker, each configuration naming its own organisation;
* `worker-service` and `publisher` kept running;
* a direct connection from the worker container to `1.1.1.1:443` was refused (`OSError` 101);
* `docker compose stop publisher` gave `publisher_loop_stopped passes=11 published=0 transient=0` and exit 0.

**Not run:** `api` and `ingress`. They need the owner's OIDC client and the identity hosts on the allowlist (owner approval pending), so the HTTPS sign-in through the relay was unproven on an installed stack. Since 2026-12-23 `scripts/selfhost/install_acceptance.py` proves it with a stand-in sign-in service ([document 119](119-setup-command.md)); a real issuer is still open.
