# 107 — Scheduler and its service identity: design for owner review

**Status:** Design proposal and a logic-only skeleton, 2026-12-09. **Nothing runs on a schedule.** Building the identity changes the tenant security model, so it waits for the owner's review of the choices below. The skeleton (`jobs/scheduler.py`) computes due times and fair batches and refuses to run anything.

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
