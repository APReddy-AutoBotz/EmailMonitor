# 105 — Automatic acknowledgements of replies (WP-5.4b)

**Status:** Built and tested with fake providers and a recording sender on 2026-12-09. **Off everywhere.** No deployment switches it on. While it is on, it can only reach seed addresses, because the seed allowlist still applies to every message the product sends (CLAUDE.md rule 4; NR-R10).

## What it does

After a reply has been decided (WP-5.2), an explicit step, `POST /organizations/{id}/inbox/acknowledge-pending`, sends a short, fixed "thank you, we received your message" reply for the decided messages that qualify. It never runs by itself. Like `decide-pending`, it is called by an operator, an owner or an admin, or later by the scheduler (document 94, WP-6).

## Three switches, all off by default

1. **Deployment.** `Foundation.auto_acknowledgements` is `False`, and a message sender (WP-4.3) must exist. While either is missing, the routes answer 409 and no rule can be enabled.
2. **Rule per bucket.** An owner or admin enables a rule under `acknowledgement-rules` for one bucket. The rule names a template version, a minimum confidence and the **measured precision** for that bucket from the WP-5.3 report (document 104). Both must be at least 0.97. The database refuses anything lower (migration 0049).
3. **Answerable buckets only.** Rules exist only for submission, interested, reviewer_accepts, reviewer_declines and question. Unsubscribe, complaint, spam, bounce, out-of-office and needs_person can never be acknowledged. They lead to suppression or to a person.

## When a decided reply is acknowledged

All of these must hold, checked in this order. The first one that fails is recorded as the reason for skipping.

| Check | Skip reason |
|---|---|
| The latest decision is `decided` by the external provider (never by rules alone) for a bucket with an enabled rule. The message is a reply or a new message, never a bounce or an automatic reply, and arrived within the last 7 days. | not a candidate (nothing recorded) |
| The sender is exactly one valid address | `invalid_sender` |
| No unsubscribe, complaint or needs-a-person flag of 0.5 or more | `flagged` |
| Confidence at or above the rule's minimum | `below_threshold` |
| The sender is not suppressed | `suppressed` |
| The sender is on the seed allowlist | `not_seed` |
| Nothing was sent in this conversation yet: same campaign recipient, or else same mailbox, sender and subject without Re:/Fwd: | `thread_acknowledged` |
| Nothing was sent to this address in the last 24 hours | `recently_acknowledged` |
| The template has no merge fields | `template_invalid` |

The run stops without recording anything when the tenant has sent 50 acknowledgements today (UTC, database clock). It also stops when the receiving mailbox is not ready. Those messages are tried again on a later run, as long as they are within the 7-day window.

## The message

- Sent from the mailbox that received the reply, to the sender only, with the template's fixed text. Merge fields are refused because the sender's details are not checked contact data.
- Subject `Re: <original subject>`, with `In-Reply-To` and `References` set to the original Message-ID, so it threads in the researcher's mail program.
- `Auto-Submitted: auto-replied` and `X-Auto-Response-Suppress: All`, so other automatic responders don't answer it (RFC 3834). It also carries the same opt-out line and `List-Unsubscribe` header as campaign mail.

## Records and audit

Each attempt is one row in `acknowledgements`, one per inbound message: sent, skipped with a reason, or failed with the provider's short code. Rows can never be changed or deleted. A partial unique index allows only one sent acknowledgement per conversation, and an advisory lock on the conversation stops two runs from both sending. The database trigger also refuses a `sent` row unless the rule is enabled, the sender is a seed address and is not suppressed, and the message is not a bounce or an automatic reply. Audit events: `acknowledgement_rule.changed`, `reply.acknowledged`, `reply.acknowledgement_skipped` and `reply.acknowledgement_failed`. Everything is per tenant (row-level security), and the test runs two tenants.

## Switching it on (owner steps, later)

1. Approve the Jev data flow and run the WP-5.3 evaluation with real Jev answers (documents 103 and 104).
2. Approve sending (Go-Live) for the deployment. Until the seed allowlist is lifted by an owner decision, acknowledgements still reach only seed addresses.
3. Set `auto_acknowledgements=True` in the API composition. This code step is deliberately left undone.
4. In each tenant, create a template without merge fields and enable a rule for one bucket at a time, entering the measured precision from the report.

## Tests

`services/backend/tests/test_acknowledgements_tenant.py` covers:

- subject normalisation and conversation keys;
- skip reasons and their order;
- the threaded, automatic-reply message, including that a malformed Message-ID cannot inject a header;
- a two-tenant end-to-end run. It checks that rules are refused for the wrong role, below 0.97, for excluded buckets, with merge fields, when the deployment is off and when stale. Out of eight messages, one acknowledgement is sent and five are skipped with the expected reasons. It then checks that nothing is sent twice, that the other tenant sees nothing, that the daily cap stops the run, that a provider refusal is recorded, that a disabled rule stops new acknowledgements, and that the database refuses changes and deletions.
