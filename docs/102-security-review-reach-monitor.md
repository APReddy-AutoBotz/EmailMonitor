# 102 — Security review of the mailbox, campaign and inbox code

**Status:** Security review of the Reach and Monitor code as merged up to WP-7.3, plus the end-to-end flow test (PR 141). Written 2026-12-09 for the owner's morning review. It covers code paths, not a penetration test of a deployment. Nothing here reached a real mailbox, mail server or the Jev API.

**Scope.** `reach/` (mailboxes, secrets, setup checks, templates, campaigns), `monitor/` (inbox ingestion, rules, decisions, actions, attention queue, dashboard, digest), migrations 0041 to 0048, and the usage statement.

## Findings and what was done

| # | Area | Finding | Severity | Status |
|---|---|---|---|---|
| S1 | Mailbox setup check | The IMAP and SMTP host fields accepted IP literals such as `169.254.169.254` or `10.0.0.1`, and names that resolve to private addresses. The login check would then connect inside the deployment (server-side request forgery against the metadata service, databases or admin ports). | High | Fixed. The input refuses IP literals and numeric top-level labels. The login probe resolves both hosts first and refuses anything that is not globally routable (loopback, private, carrier-grade NAT, link-local, unique-local, multicast), before any socket opens. |
| S2 | Campaign recipients | Campaign creation took any *accepted* contact's address. An address read from a page is data and could hold a comma list, a display name or a header break, which could put an unchosen person on the `To` line. | Medium | Fixed. Creation now needs `syntax_status = valid` and exactly one plain address. The send step checks again that the built message has exactly that one recipient; a stored row that fails is marked `failed / invalid_recipient` and is never sent. |
| S3 | Privacy requests | A privacy request (contact or domain) made after a campaign was approved stopped the campaign: every send attempt for that person returned 404. Nothing in SQL stopped a send to a privacy-suppressed address. Found by the end-to-end test. | High | Fixed in PR 141. The recipient is skipped as `contact_unavailable`. Migration 0048 refuses `sent` for any address under an active privacy rule, and fails closed when the address cannot be put in canonical form. |
| S4 | Inbox ingestion | Raw messages had no size limit before parsing. One malformed message that raised an unexpected exception would fail the whole "check now" batch. | Medium | Fixed. Messages over 10 MiB are counted as unreadable without parsing. Any parse error counts that one message as unreadable and the batch continues. |
| S5 | Inbox dates | A sender sets `Date` freely. A far-future date would put a reply outside every dashboard period, so it would never be counted or seen. | Low | Fixed. A date more than a day ahead of the time read is replaced by the time read. |

## Checked and found sound

- **Mailbox secrets.** AES-256-GCM with a per-tenant HKDF key and organization plus mailbox as associated data. The secret route reads its own body and hides input in validation errors. Responses say only whether a secret exists, and row-level security hides secret rows from roles other than owner and admin.
- **Login check output.** Only short codes come back. Server text, which can repeat the user name, is never kept or returned.
- **Header injection.** Subjects and template values are collapsed to one line. Display names refuse quotes, angle brackets and control characters. Every message carries an opt-out line and `List-Unsubscribe`.
- **Seed allowlist.** Both the send path and the `campaign_recipient_guard` trigger require a seed address while go-live is off, and refuse suppressed addresses. The manager digest's SQL refuses non-seed recipients.
- **Tenant isolation.** Every route opens a tenant session with a capability. Tables have `_tenant` row-level security, and functions are revoked from PUBLIC and the authenticator. The end-to-end test runs every step in two tenants that hold the same researchers.
- **Email content is data.** Reply and bounce text is stored and shown, and never changes settings. Tests include replies that try to add seed addresses. The decision provider receives minimised text with addresses, history and signatures removed. Its answer can only choose a bucket, and a low-confidence answer goes to a person.

## Accepted risks, for the owner to note

1. **Spoofed bounces can suppress an address.** Anyone can send a delivery report naming an address this tenant sent to, and that address is then suppressed. This errs on the safe side (less mail goes out), and tightening it would let real bounces through. Kept as is.
2. **Spoofed reply threading.** A sender who knows a sent Message-ID can thread a message onto that campaign. The effect is limited to the dashboard and the attention queue.
3. **DNS rebinding on the setup check.** A host could resolve to a public address during the check and to a private one when the connection opens. TLS certificate checks still apply. Pinning the resolved address would break certificate name checks with the standard library clients; revisit when OAuth connectors replace passwords.
4. **Prompt injection into Jev.** Reply text can try to steer the bucket. The worst outcome is a wrong bucket: a suppression (safe direction) or a misplaced attention item. Auto-acknowledgement is not built and stays off until WP-5.3 measures precision.
5. **Research exports and unsubscribes.** Results exports do not assess outreach eligibility. A researcher who unsubscribed from a campaign still appears in a research export, while campaigns skip them. Whether exports should mark or drop those addresses is an owner decision.

## Validation

`services/backend/tests/test_reach_monitor_hardening.py` (34 tests) and the updated `test_mailboxes_tenant.py`. Campaigns, inbox, decisions, attention, dashboard, digest and end-to-end suites were re-run (see the PR).
