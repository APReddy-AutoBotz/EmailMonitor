# 96 — Production service profile: design for review (WP-1.4 item 3)

**Status:** approved by the owner at gate 1b (2026-12-05), with decisions D8 and P1–P3 below. Implementation is WP-1.5b–e, one pull request each; section 3.1 is implemented in WP-1.5b (`runtime/production_config.py`), section 3.2 in WP-1.5c (`identity/issuer.py`, `runtime/production_api.py`, `runtime/identity_bootstrap.py`), sections 3.3 (P1 local CA) and 3.5 in WP-1.5e (`deploy/compose/compose.production.yaml`, `runtime/provision.py`, `runtime/publisher_loop.py`, `runtime/tcp_relay.py`, `scripts/deploy/local_ca.py`; one change from 3.5: an `ingress` relay publishes the API port, because Docker cannot publish from an internal-only network; see document 95). Section 3.4 (WP-1.5d) is not implemented. Requirements: NR-D01–D03 ([document 93](93-revised-scope-and-requirements.md) section 3a). Builds on [document 66](66-durable-service-reference-runtime.md) (durable service runtime) and [document 95](95-compose-deployment-runbook.md) (Compose and egress proxy).

## 1. Goal

Run `api` (which also serves the web client), a durable `worker`, a `publisher` loop and one-off `migrate` in the Compose deployment. The owner can then sign in to the operator UI, start a live Europe PMC search for a flagged tenant and download the XLSX. The existing fail-closed test runtime must stay unchanged. Production is an explicit, separately validated profile, not a relaxation of the test one.

## 2. What blocks it today (verified in code)

| Guard | Where | Effect |
|---|---|---|
| Runtime config accepts only `environment: "test"` and two reference profiles; queue must be `em-fixture-<org>` | `runtime/service_config.py:14-28` | worker/publisher cannot start outside test |
| Database must be `postgresql+pg8000` on `127.0.0.1`; settings must be `test, fixture_mode, identity_stub` | `runtime/assembly.py` (`_database_target`, `TestRuntimeConfig`) | no Compose service name, no production settings |
| Broker must be `pyamqp://127.0.0.1` | `runtime/publisher.py` (`TestPublisherConfig`) | same |
| API listener, identity endpoints and callback only on `127.0.0.1`; `identity_stub=True` hard-coded | `runtime/api_entrypoint.py` | only the CI loopback issuer can sign in |
| `/api/v1` router refuses unless test environment, identity stub and a `test_only` provider | `identity/foundation.py:78-85` | the operator API does not exist in production |
| `fixture_mode`/`identity_stub` require `environment == "test"`; `live_sources_enabled` refused outright | `config.py:20-34` | no live source flag in `Settings` |
| Fixture-only execution gates (`require_fixture`) | `fetching/fixture.py`, `progress/api.py`, `jobs/api.py`, `jobs/ledger.py`, `administration/api.py`, `lifecycle/api.py`, `extraction/pdf.py` (about 10 call sites) | jobs can only run fixture sources |
| `source_catalog.execution_mode CHECK (execution_mode='fixture')`; Europe PMC is a fixture source on the synthetic host | migrations `0002`, `0028` | the database refuses a live source |
| Sources: planning accepts only the synthetic publisher and registered Europe PMC fixture URLs | `discovery/planning.py`, `sources/policy.py` | no live plan |

The checks in `runtime/database.py` (no superuser or BYPASSRLS, one process role, no runtime/owner membership, schema exactly at head) do not depend on loopback. They stay as they are and also apply to production.

## 3. Design

### 3.1 New closed models, test models untouched

* `ProductionServiceConfig` (worker, publisher, reconciler) and `ProductionAPI` are new Pydantic models with `extra="forbid", frozen=True, strict=True`, `environment: Literal["production"]` and `profile: Literal["production-service"]`. The existing test models and validators are not edited. The entrypoint selects a model by the file's `environment` value; an unknown value is refused.
* Database and broker hosts must come from a closed allowlist of Compose service names (`postgres`, `rabbitmq`), never an address from a request or the environment. Driver is fixed (`postgresql+pg8000`, `pyamqp`). On `em-internal` the connections stay unencrypted; that is an explicit field (`internal_network_plaintext: true`) that is only valid with those service names.
* Queue namespace `em-<org hex>` (distinct from `em-fixture-`), still one tenant per queue.
* `Settings` gains `environment="production"` with a separate `live_sources: frozenset[Literal["europe-pmc"]]` and `live_approval_reference`. `fixture_mode` and `identity_stub` stay test-only. `live_sources_enabled` stays refused; the new field is closed to approved connectors.
* Configuration files are Docker secrets (file mode 0600, at most 16/64 KiB as today), never environment variables. Credentials are not logged; `repr=False` as today.

### 3.2 Identity

The API has no local accounts; sign-in is OIDC authorization code with PKCE and `__Host-` cookies, which require HTTPS on the public origin. Production needs:

* a reviewed exchange adapter for a real issuer: HTTPS to the issuer's token endpoint only, CA verification, issuer and audience pinned, keys from the issuer's JWKS with a pinned host, no redirects;
* a `test_only=False` provider path in `Foundation`, enabled only by `ProductionAPI`;
* an identity bootstrap: an admin SQL procedure (run once, logged) that creates the owner's `identities(issuer, subject)` row and organisation membership. No self-sign-up.

**Owner decision D8 (2026-12-05):** the owner's own Google OAuth client, used through a generic OIDC adapter (issuer, endpoints and keys from the issuer's discovery document, pinned to the configured issuer). The owner creates the client and puts its ID and secret in the API secret file; Claude never handles the secret. (Named D8 because D5 in document 93 is hosted Gmail.)

### 3.3 TLS and origin

`api` listens on HTTPS inside `em-internal` and is published only on `127.0.0.1:8443` of the host on the `local` profile (owner's PC). The certificate is a locally generated one trusted by the owner's browser, or a real one on the `server` profile (NR-D02). The public origin equals the `redirect_uri` origin, as the CSRF check requires. The web client is served by `api` (`/opt/emailmonitor/static-web`), so there is no separate web container.

### 3.4 Live Europe PMC in the durable job path

> WP-1.5d found this section understates the change; see section 7 before implementing.

Least new surface:

1. **Migration** (forward-only): allow `execution_mode IN ('fixture','live')`; add a `europe-pmc-live` catalog row with `allowed_hosts = {www.ebi.ac.uk}`, `execution_mode='live'`, disabled by default. Per-tenant enablement is a row in a new `tenant_live_sources(organization_id, source_id, approval_reference, enabled_at)` table under RLS. This replaces the `EM_LIVE_EUROPE_PMC_TENANTS` environment flag of WP-1.3.
2. **Planning:** a live plan for `europe-pmc-live` takes keyword, window and target contacts. It is accepted only when the tenant row exists and `Settings.live_sources` contains the source.
3. **Execution:** a trusted `executor_factory` (the existing injection point in `progress/execution.py` and `runtime/worker.py`) runs `discover_europe_pmc_until` (WP-1.4) with `europe_pmc_transport(EM_EGRESS_PROXY)`. It persists article outcomes and observations through the existing `Progress` fences, so review, history and exports use the existing tables.
4. **Gates:** a new `require_live_or_fixture(settings, source)` replaces `require_fixture` only on the code paths a live job uses; every other route keeps `require_fixture`.
5. **Export:** the existing `POST /exports` (CSV/XLSX) and `GET /exports/{id}/download`, with the WP-1.3 evidence columns added to the export view.

### 3.5 Compose services (profile `production`, in addition to `local`/`server`)

```yaml
migrate:   app image, one-off; alembic upgrade head with the owner role (secret); exits
api:       service image; `api --config /run/secrets/api.json`; em-internal; 127.0.0.1:8443 on local
worker:    service image; `worker --config /run/secrets/worker.json`; em-internal; EM_EGRESS_PROXY
publisher: service image; loop wrapper around `publish-once` (2 s interval, stops on non-transient failure)
postgres, rabbitmq, egress-proxy: unchanged
```

`publisher` is a small supervised loop because the runtime only has `publish-once`. A transient claim refusal (55P03, 40P01, 40001) is retried on the next pass, as the WP-1.4 harness fix does (document 66 contract). `publish-once` can deliver a message twice; claim and effect idempotency stay in SQL.

### 3.6 Tests that must exist before enabling

* Test models and validators byte-for-byte unchanged; existing test-runtime tests unchanged and passing.
* Production models refuse loopback-only test values, unknown hosts, `identity_stub`, fixture flags and environment-supplied credentials.
* Two-tenant isolation for live jobs: tenant B cannot plan, start, read or export tenant A's live job; tenant without the live row is refused before any network call.
* Egress: the worker reaches only `www.ebi.ac.uk` via the proxy (document 95 acceptance); `api` and `publisher` have no egress at all.
* Installed acceptance in CI with a synthetic issuer that exercises the *production* adapter code path (not the test stub).

## 4. Riskiest points

1. The non-loopback OIDC adapter and identity bootstrap (new authentication surface).
2. Opening live execution through gates that today all say "fixture": each call site must be reviewed so no fixture-only route opens in production.
3. The SQL `CHECK` change on `source_catalog` and the new RLS table.
4. HTTPS and `__Host-` cookies on the owner's PC (local certificate trust).

## 5. Decisions needed from the owner

| # | Decision | Default until decided |
|---|---|---|
| D8 | Identity issuer | **Decided:** owner's own Google OAuth client through a generic OIDC adapter; owner supplies the secret file |
| P1 | Local certificate approach on the PC (self-generated CA trusted by the browser) | **Approved:** local CA |
| P2 | Approve the migration that allows `execution_mode='live'` and the per-tenant live table | **Approved:** migration and `tenant_live_sources` |
| P3 | Scope: CSV/XLSX export through the durable path only, or keep the WP-1.3 CLI as a fallback | **Approved:** CLI kept |

## 6. Size

Roughly four reviewable pull requests: (a) production config models and entrypoint selection; (b) OIDC adapter and identity bootstrap; (c) live source migration, planning and executor; (d) Compose services and installed acceptance. Each keeps the test runtime unchanged.

## 7. WP-1.5d: what section 3.4 really changes (found while implementing, 2026-12-05)

**Status: not implemented. Owner decision needed before any code.** Section 3.4 calls itself the "least new surface". Reading the code shows the durable path is fixture-only in far more places than the `execution_mode` CHECK that P2 approved. These are deliberate, closed fences: each pins the synthetic fixture host, a registered fixture URL or a registered document digest. Relaxing them unattended would weaken controls the owner has not reviewed.

**Fences a live Europe PMC job would cross** (migration numbers are `services/backend/migrations/versions/`):

| Layer | Fence |
|---|---|
| Catalog | `source_catalog CHECK (execution_mode='fixture')`; `guard_source_policy` trigger and the `PolicyProposal` Literals pin the fixture host, region and robots values |
| Admission | literal fixture URL CHECKs (0027); `fixture_admission_claim` hard-codes the fixture URLs; planning accepts only the 4 registered URLs and keyword input only for `synthetic-publisher` |
| Observation | `registered_open_access_document` digest requirement; `guard_article_observation` trigger (0028); `commit_jats` support checks and the `JatsExpectation` digest |
| Fences in SQL | `results_fence`, `discovery_source_fence`, `policy_decision` and the 0010/0011/0014 functions require fixture mode and the synthetic host |
| Python | `require_fixture` in the Progress, Discovery, Results, Associations/mapping/review constructors and in `parse_isolated` |

**Option A: widen the existing fences (section 3.4 as written, made explicit).** Each fence above becomes "fixture, or live with a `tenant_live_sources` row for this organisation, host `www.ebi.ac.uk` and `Settings.live_sources` containing the source". The digest checks become "registered digest (fixture), or a digest recorded at fetch time by the live executor (live)".
* For: one review, history and export path.
* Against: it changes about 15 SQL functions and triggers and 6 Python constructors that today prove the path is closed.
* Size: 2 PRs: (1) migration, gates and two-tenant fence tests; (2) planning, executor and export columns.

**Option B: a separate live path.** New `live_runs`, `live_article_outcomes` and `live_contacts` tables (RLS, `tenant_live_sources`), and a durable worker task that runs `discover_europe_pmc_until` (the same code as the WP-1.3/1.4 CLI). The live path also gets its own read, review and export endpoints, while the fixture fences stay untouched.
* For: no existing control changes.
* Against: review, history and export are duplicated for live results, and the operator UI needs a second results view.
* Size: 3 PRs.

**Recommendation: A.** One evidence and review path matters more for NR requirements than avoiding fence edits. Each widened fence gets a negative test (a live row without the tenant row is refused; tenant A's approval does not admit tenant B; a non-allowlisted host is refused). Until the owner decides, live runs stay on the WP-1.3 CLI (P3), and the production `/api/v1/runtime-profile` reports `live_sources_available: false`.
