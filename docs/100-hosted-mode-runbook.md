# 100 — Hosted mode: onboarding, usage statement and support access (WP-7.2)

**Status:** WP-7.2 of [document 94](94-build-plan-claude-code.md), 2026-12-09. This is partial: the usage statement is built and tested, while onboarding and support access reuse existing controls and are described here. This runbook is for the owner running EmailMonitor as a service for several publishers, each billed monthly ([document 15](15-commercialization-and-onboarding.md)).

## Tenancy model

Each customer is one organisation, or tenant. Every table carries `organization_id`, and PostgreSQL row-level security admits only the tenant of the current session ([document 05](05-multitenancy-and-access.md)). Every new feature is tested with two tenants. Today each tenant gets its own worker and publisher logins (`provision tenant`). One API process binds the tenants listed in `api.json` `bindings` ([document 95](95-compose-deployment-runbook.md), "Production profile").

## Onboarding a customer

1. **Agree terms.** Agree the plan, the included usage and the support terms in writing. Prices, invoices and payment are outside the product: `billing_implemented` stays false.
2. **Create the organisation and its owner.** The customer's first owner signs in once. Then run `bootstrap` with their identity provider `subject` and the organisation name and region (document 95, step 4).
3. **Create the tenant services.** Run `provision tenant --organization <id>` (document 95, step 5). Then run `provision api` (document 95, step 6) and restart `api`. It binds every active tenant, so nothing in `bindings` is edited by hand.
4. **Set entitlements.** As owner, `PATCH /organizations/{id}/configuration` sets `entitlements` and `branding`. The entitlements are `monthly_resolution_units`, `max_running_jobs`, `max_articles_per_job`, `exports_enabled` and the parallel limits.
5. **Hand over the customer's own approvals.** Live sources, publisher hosts, mailboxes, sending (go-live), the external decision provider and the digest are each switched on by the customer's owner or admin in their own organisation. The service operator never switches them on for a customer. Each needs the approvals in document 93.
6. **Invite members.** The customer's owner adds members with the least role that fits: owner, admin, data steward, operator, reviewer or viewer.

## Monthly usage statement

`GET /organizations/{id}/usage-statement?month=YYYY-MM` returns the counting basis for the month in UTC. `GET /organizations/{id}/usage-statement.csv` returns the same as a two-column CSV. Only the tenant's owner and admins can read it (capability `billing.read`), and the database function `usage_statement` checks the role again.

| Measure | Counted from |
|---|---|
| `find_jobs_created` | Jobs created in the month |
| `resolution_units_settled` | Settled article resolution units of the month (the existing monthly entitlement unit) |
| `emails_sent` | Campaign messages recorded as sent in the month |
| `digests_sent` | Manager digests sent in the month |
| `inbound_messages` | Messages stored from the tenant's mailboxes in the month |
| `external_decisions`, `decision_input_tokens`, `decision_provider_cost` | Decisions by the external provider (Jev), its input tokens, and the provider's credits |
| `active_mailboxes`, `active_members` | The count at the time of reading, not at the end of the month |

The statement holds counts only: no addresses, no message text and no article data. The usual workflow is for the owner (or a customer admin) to download each tenant's statement after the month closes and invoice from it. Reading a statement for another tenant is refused.

## Support access

* Service staff get **no** standing access to customer data. There is no platform administrator role in the application, and no database login that bypasses row-level security is given to a person.
* When a customer asks for help, an active member of that organisation opens a support context: `POST /organizations/{id}/privacy/support-contexts`. It expires and is audited ([document 43](43-offline-lifecycle-runbook.md)). It lets that member inspect what the support case needs. It never creates a membership, a role or an identity provider grant, and it can be revoked at any time (`.../support-contexts/{id}/revoke`).
* If the customer wants the service operator to look at their data, the customer's owner invites a named person with the least role that fits, for a limited time, and removes them afterwards. Membership changes are in the audit log.
* Infrastructure work (backups, upgrades, logs) uses the self-host procedures in [document 99](99-self-host-install-guide.md). Logs hold counts and reason codes only.

## Offboarding

1. Give the customer their exports and the final usage statement.
2. Their owner deletes content through the lifecycle routes (`/privacy/deletions`, then purge), or the organisation is closed under the existing lifecycle rules (document 43).
3. Revoke the tenant's worker and publisher logins and mark its service principals inactive (or close the organisation). Run `provision api` and restart `api`: a tenant without active principals is left out.
4. Old backups keep the data until they expire. State the backup retention period in the contract.

## Not done (WP-7.2)

* Invoices, prices, taxes and payment (out of scope, document 15).
* Self-service sign-up. Onboarding is run by the owner.
* Alerts outside the app (email or chat) when a tenant nears its included usage. The Dashboard and Usage screens show it in the app.
* A screen for the statement (the API and CSV are ready).
