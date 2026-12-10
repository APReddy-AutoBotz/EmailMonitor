# 107 — Scheduler and its service identity

**Status:** S1 to S3 approved by the owner on 2026-12-10. The identity, the `schedules` table and the inbox-check runner are built (migration 0051, `jobs/schedules.py`). **Nothing runs by itself yet:** no Celery beat process calls `run_due`, every schedule is off until an owner or admin enables it, and reading mail still needs the owner's approval of the outbound connection (`mail_source` is unset in every deployment).

## The problem

Several features must run without a person pressing a button:

| Kind | Requirement | Cadence |
|---|---|---|
| Inbox check | NR-M01, NR-D03 | every 10 minutes (default) or hourly |
| Reply decisions (`decide-pending`) | NR-M04 | after each inbox check |
| Acknowledgements (`acknowledge-pending`, document 105) | NR-M07 | after decisions, only where switched on |
| Manager digest | NR-M11 | daily (default) or hourly |
| Saved searches | NR-F11 | daily or weekly |

Today every write to tenant data goes through `Database.tenant(token, …)`. That resolves a **human session** to a membership and role, and the database triggers check `publisher_host_actor()` against the row's actor columns (`created_by`, `decided_by` and so on). A scheduler has no human session. Something has to act, and the database must still be able to say who it is and what it may do.

## Options considered

| Option | How it works | Verdict |
|---|---|---|
| A. Run as the human who set up the schedule | Keep a long-lived session or a stored token for that person | **Rejected.** It is impersonation: the audit log would say a person did what a machine did. It breaks when that person leaves or changes role, and it needs a durable human credential. |
| B. A superuser or owner-role connection that bypasses row-level security | The scheduler connects as `emailmonitor_owner` | **Rejected.** It throws away tenant isolation (rule 3) for exactly the code that runs unattended. |
| C. A per-tenant service principal with its own narrow role (**recommended**) | Each tenant has one registered scheduler principal, a membership with role `scheduler`, created only by deployment provisioning (as worker and publisher principals are today, `runtime/delegation.py`). Its sessions are short-lived and minted by the authentication pool only for that principal. | **Recommended.** Every row and audit entry names the scheduler, not a person. Row-level security and the triggers keep working unchanged in shape. The role can be limited to the five kinds above. |

## Recommended design (option C)

1. **Principal.** Deployment provisioning registers one service identity per tenant, `scheduler:<organization>`, and a membership with a new role `scheduler`. No browser login can reach it: there is no OIDC subject, and the session minting function refuses it unless it is called through the authentication pool with the deployment's service credential (like the existing `ServiceBindings`). A request body can never choose it.
2. **Capabilities.** The `scheduler` role gets only `CHECK_INBOX` (inbox check, decisions, acknowledgements), a new `SEND_DIGEST`, and `RUN_SAVED_SEARCH`, which creates a draft job exactly as "Run now" does. It never gets campaign approval or sending, member, mailbox, settings or export capabilities. The database repeats this: each guarded trigger lists the roles it accepts, and `scheduler` is added only to the tables those five kinds write.
3. **Schedules are human decisions.** Each schedule row (`schedules`: organization, kind, target, cadence, time zone, `next_due_at`, `created_by`, `enabled`) is created and changed only by an owner or admin, through routes like the existing saved-search schedule. The scheduler only reads due rows. It cannot create, widen or re-enable a schedule.
4. **Sessions.** Per item, the runner asks the authentication pool for a scheduler session bound to one organization, with a lifetime of at most 5 minutes, and opens `Database.tenant` with it exactly as a request does. The session hash, organization and `service_kind='scheduler'` are set in the transaction, so triggers can tell a scheduler write from a human one.
5. **Process.** One Celery beat process enqueues a tick every minute. A worker claims due rows with `FOR UPDATE SKIP LOCKED`, takes a fair batch (`plan`: oldest first, at most 5 per tenant and 50 per tick), runs each item in its own transaction, and sets `next_due_at` with `next_due`. A missed run is due once, never backfilled. Daily and weekly times are local wall time in the schedule's time zone, across daylight-saving changes. One item's failure never stops the tick.
6. **What it must never do.** Send anything outside the existing gates (seed allowlist, suppression, approvals and the Go-Live switches are unchanged), call a provider that is not switched on, or run for a suspended or deleted tenant. Membership resolution already refuses inactive organizations.
7. **Audit.** Every scheduled run writes the same audit events as the manual route, with the scheduler identity as the actor, plus `schedule.ran` carrying the outcome counts. The manager dashboard can then show "last automatic check".

## Owner decisions needed

| # | Question | Recommendation |
|---|---|---|
| S1 | Approve option C, a per-tenant scheduler principal with role `scheduler` | Yes |
| S2 | Should scheduled runs ever send campaign mail? | No. Campaign sending stays a person's action (approval plus send-next), even after Go-Live. Only digests and acknowledgements, under their own switches, are sent by the scheduler. |
| S3 | Default inbox cadence | Every 10 minutes (NR-M01), per mailbox, off until a person enables it |

## What the skeleton does today

`services/backend/src/emailmonitor/jobs/scheduler.py`:

- `Cadence`, `following` and `next_due`: fixed slots for 10 minutes and hourly, local wall time for daily and weekly. A wall time skipped by daylight saving moves just after the gap, and there is no backfill.
- `plan`: a bounded, fair, de-duplicated batch of due items, oldest first.
- `run_tick` counts outcomes and never stops on one failure. `UnwiredRunner` refuses every item (`not_wired`) until the identity exists.

`services/backend/tests/test_scheduler_plan.py` (7 tests) covers interval alignment, local times in Kolkata and London, the March change in London, the New York spring-forward gap, no backfill, validation, fairness and de-duplication, and the unwired runner.

## Build order after approval

1. Migration: role `scheduler` and its trigger changes, the `schedules` table, and the provisioning function for the principal (authentication pool only).
2. The session minting path and `SchedulerRunner`, which calls the same functions as the manual routes.
3. Celery beat wiring and a two-tenant test: each tenant's schedules run only in that tenant, and a suspended tenant runs nothing.
4. UI to enable and disable each schedule.

## What was built (2026-12-10, migration 0051)

| Piece | Where | What it does |
|---|---|---|
| Role `scheduler` | `organizations/roles.py`, membership check in 0051 | Holds only `inbox.check`. `HUMAN_ROLES` excludes it, so the membership routes refuse it (422), never list it and cannot change it. |
| Principal | `emailmonitor.provision_scheduler(org)` | Deployment provisioning only (no runtime or authentication grant). One identity per tenant, issuer `urn:emailmonitor:scheduler`, subject the organization id. Idempotent. A trigger refuses any runtime insert or change of a scheduler membership. |
| Sessions | `emailmonitor.establish_scheduler_session(org, token, csrf)` | Authentication pool only. A 5-minute session for an active tenant's active scheduler. The runner revokes it when the item ends. `Database.tenant` sets `service_kind='scheduler'` for it. |
| Schedules | `emailmonitor.schedules`, `GET/POST /organizations/{id}/schedules` | One inbox-check schedule per mailbox, `10_minutes` (default) or `hourly`, off until enabled. Owner or admin only, with revisions. The scheduler may only record a run of an enabled schedule (next due, last run, outcome). Nobody deletes a schedule. |
| Due list | `emailmonitor.due_schedules(limit)` | Authentication pool only. Identifiers and due times across active tenants; suspended and deleted tenants are never due. |
| Runner | `jobs/schedules.py` `SchedulerRunner`, `run_due` | Claims the item (sets the next slot first, so a crash never repeats a run and an outage is caught up once), then runs the same functions as the manual routes: check now, decide pending, and acknowledge pending where the deployment switches it on. Records the outcome and audits `schedule.ran` as the scheduler. |
| Database writes | guards in 0051 | `scheduler` is added only to the inbox writes: stored messages, reply decisions, opening attention items, acknowledgements, and adding a suppression (failed bounce or opt-out). It cannot approve or send campaigns (S2), add seed addresses, change settings or schedules, or manage members. Like every member it can read its own tenant's rows. |

The manual routes now call shared functions (`mailbox_checker`, `decision_runner`, `acknowledgement_runner`), so the scheduler and a person run the same code.

## The tick and provisioning

Instead of a separate Celery beat process, the API process runs the tick: with `"scheduler": true` in `api.json` (written by `provision tenant --scheduler`, off by default), `SchedulerLoop` calls `run_due` once a minute on a background thread, with the same pools, providers and switches the manual routes use. A failed tick counts an error and the next minute tries again; shutdown waits for the current tick. `provision tenant` now calls `provision_scheduler` for the tenant (idempotent) and prints the `scheduler_identity`. This needs no new container, broker queue or login, and until the owner approves the Microsoft 365 hosts an enabled schedule only records `reading_off`.

## The screen

Journals and mailboxes has an "Automatic checks" column: off, every 10 minutes or every hour, the last run with its outcome in plain words, and the next due time. An owner or admin (`schedule.manage`) chooses how often and turns checks on or off for each mailbox that is not disabled. The change carries the schedule revision, so a stale screen gets a conflict instead of overwriting someone else's change. Other members only see the state.

## Scheduled digests (migration 0052)

Saving the manager digest settings (owner or admin) keeps one `digest` schedule in step: enabled with the settings, from the digest mailbox, `hourly` or `daily` at the chosen UTC hour, and due when the current period ends. Switching the digest off, or choosing another mailbox, switches the old schedule off. The scheduler then sends each completed period through `digest_sender`, the same code as "send now", as the tenant's scheduler principal with the new `digest.send` capability (the scheduler's only one besides the inbox). Outcomes are `sent`, `already_sent` (each period goes once per recipient), `skipped_not_seed`, `digest_not_ready` (digest off or mailbox not checked) and `sending_off` (no sender in this deployment, which is the case until go-live).

The database enforces the rest. A scheduler may insert a digest send only for a seed address that the enabled settings name (`DIGEST_SCHEDULE_REQUIRED`), and it can never change the settings (`DIGEST_ROLE_REQUIRED`). The schedules API still lists inbox schedules only. The digest's schedule follows its settings screen.

## Scheduled saved searches (migration 0053)

A saved search keeps its own schedule (daily or weekly, set by the person who saved it), so it has no `schedules` row. Instead, `due_schedules` also lists active, scheduled saved searches whose `next_run_at` has passed, as kind `saved_search`. For each one, the scheduler calls `saved_search_runner`, the same code as "run now", with the new `saved_search.run` capability. The run creates one draft job (idempotent per saved search revision), records the run and moves `next_run_at` on. If the saved search changed or is no longer due at the claimed time, the run reports `taken`. Planning, approval and start stay a person's steps.

The database enforces the rest:
- `guard_saved_search` lets the scheduler only record a run on an active, scheduled saved search that is due (`SAVED_SEARCH_SCHEDULE_REQUIRED`), and never create one.
- `job_creator_allowed` accepts the scheduler.
- `job_write_allowed` lets it write only the draft jobs it created itself.

Jobs made by the scheduler show the scheduler as creator. Owners, admins and data stewards see them as before. An operator who saved the search does not, because operators see only their own jobs.

## Not built yet (partial)

1. **One API process.** The loop runs inside the API. A deployment with several API replicas would run one loop each; claims are row-locked and compare `next_due_at`, so an item still runs once, but the extra loops only add load. The self-host stack runs one API.

## Tests

`services/backend/tests/test_scheduled_saved_search_tenant.py` (1 test, two tenants). A due saved search gets exactly one draft job, created by that tenant's scheduler and audited. An unscheduled saved search is never run. The scheduler cannot reschedule, re-run before due, create a saved search or open the other tenant. `services/backend/tests/test_scheduled_digest_tenant.py` (2 tests, two tenants): the next due time is the end of the current period. Saving settings creates the schedule. A due digest goes once to the seed recipient and is recorded as sent by that tenant's scheduler, and the next run of the same period is `already_sent`. Switching off stops it. The scheduler cannot change settings, send to an address the settings omit, or open another tenant. `services/backend/tests/test_scheduler_loop.py` (4 tests: a failed tick is counted and the loop goes on, the thread ticks until stopped, the interval is bounded, the API keeps the scheduler off by default). `services/backend/tests/test_production_compose.py` checks that provisioning two tenants gives each its own scheduler identity, a member of that tenant only. `services/backend/tests/test_scheduler_tenant.py` (2 tests, two tenants): schedules are owner or admin only and off by default, revisions are checked, each tenant's due schedule runs only that tenant's mailbox as that tenant's scheduler, rows and audit events name the scheduler, sessions last at most 5 minutes and are revoked, a scheduler session reaches no browser route and no other tenant, cannot change schedules, seed addresses or campaigns, the scheduler membership is hidden and cannot be assigned or changed, a suspended tenant is never due and gets no session, and the runtime cannot provision or mint.
