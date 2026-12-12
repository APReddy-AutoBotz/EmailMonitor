# 101 — Owner decisions D5 to D7: options, safe defaults and what each changes (WP-7.3)

**Status:** WP-7.3 of [document 94](94-build-plan-claude-code.md), 2026-12-09. **Decided by the owner on 2026-12-12** (a yes to all open approvals, given in the project conversation):

| Decision | Answer | Built in |
|---|---|---|
| D5 | Option A: each publisher registers its own Google app (decided 2026-12-12; built, sending only) | Gmail connector work (WP-4.1) |
| D6 | Go, with the counsel checks below remaining the owner's and each customer's responsibility | Legal footer, one-click unsubscribe, article 14 notice and per-tenant go-live |
| D7 | Option A: proprietary commercial licence | `LICENSE`, `NOTICE.md`, notices shipped in the image (this change) |

The rest of this document is the analysis the owner decided on. This document sets out each decision, the default the code enforces until the owner decides, and the work each answer would start. It is not legal advice. D6 and D7 need a lawyer.

## D5 — Gmail for the hosted offer

**Facts (document 93 section 9, re-check before deciding).** Reading Gmail (`gmail.readonly`, `gmail.modify`) uses Google's *restricted* scopes. An app that handles that data on its own servers needs Google's app verification and a yearly third-party security assessment (CASA). `gmail.send` is a *sensitive* scope, not a restricted one.

| Option | What it means | Work it starts |
|---|---|---|
| A. Own app per publisher (default) | Each publisher registers its own Google Cloud app and OAuth client and enters it in its own deployment or tenant. Google treats each as that publisher's internal or own app. | A Gmail connector that reads the client from the tenant's secret store (WP-4.1 part 2). Install guide steps for the publisher's Google Cloud project. |
| B. One verified app for the hosted service | The owner's company registers one app, passes verification and CASA every year, and publishes a privacy policy and limited-use statement. | The same connector, plus the yearly assessment, a security programme and incident process, and a budget for the assessor. |
| C. No Gmail in hosted mode | Hosted customers use Microsoft 365 (Graph) or IMAP/SMTP with an app password. | None beyond the Graph connector. |

**Decided 2026-12-12: option A.** Each publisher registers its own Google app.

**Built after the decision (migration `0061_gmail_mailboxes`, document 106 "Gmail"):** a tenant enters its own Google OAuth client on the Settings screen, signs each Gmail mailbox in with Google, and the dispatcher sends through the Gmail API. Only `gmail.send` (sensitive) plus `openid email` is asked for; no restricted Gmail scope appears in source, so Gmail mailboxes are never read (`tests/test_owner_decision_defaults.py`). EmailMonitor's own staff sign-in still asks only for `openid`. The server reaches Google only through the egress proxy, as the approved service `mail-provider-google`, and only with `provision api --google-mail`. Still the owner's: each publisher's Google Cloud project and consent screen, and a sign-in with a test Gmail mailbox.

## D6 — Legal review of cold outreach and the customer contract

**What counsel should confirm, per target country.** This is a starting list, not advice:

* **United States (CAN-SPAM, FTC).** Headers and subject lines are not misleading. The sender's valid physical postal address appears in every message. Every message has a clear opt-out, honoured within 10 business days. The customer stays responsible for mail sent on its behalf.
* **European Union and United Kingdom (GDPR; ePrivacy, and PECR in the UK).** There is a lawful basis for using a published author's address. Legitimate interest needs a documented balancing test. Authors are told within one month where their address came from (GDPR article 14, see the "Email found at" evidence). Electronic-marketing consent rules may apply to individuals. Objection and opt-out must be easy. Retention limits apply.
* **India (Digital Personal Data Protection Act 2023, Rules notified November 2025 with a staged start over about 18 months).** Whether publicly available personal data used this way is exempt. Notice and consent requirements. The role of consent managers. Grievance contact.
* **Customer contract.** The publisher is the controller for its outreach and EmailMonitor the processor, under a data processing agreement. The contract covers the permitted uses (scholarly invitations only), the customer's warranties about lawful use, sub-processors (hosting; the decision provider if switched on), breach notification, retention and deletion, and liability.

**Enforced now (NR-R10):** sending goes only to the owner's seed addresses. SQL refuses any other address for campaigns and for the digest. Every message carries a visible opt-out line and a `List-Unsubscribe` header. Unsubscribe replies and complaints are suppressed automatically (WP-5.4), and suppression is checked again just before each send.

**Work a "go" answer starts:**
* A per-tenant legal footer: the sender's postal address and the organisation name, required before a campaign can be approved.
* HTTPS one-click unsubscribe, required above 5,000 messages a day to Gmail.
* The article 14 notice text.
* Per-country send rules.
* Lifting the seed-only rule for that tenant, with the owner's explicit go-live.

**Built after the "go" (2026-12-12, migration `0058_go_live`):**
* **Sender details.** Each tenant's owner or admin enters the organisation's legal name and postal address (Settings screen; `GET/POST /organizations/{id}/sending-profile`). SQL refuses to approve a campaign before they exist (`SENDING_PROFILE_REQUIRED`), and every campaign message carries them above the opt-out line.
* **Go-live per tenant.** A tenant stays seed-only until the deployment operator runs `provision go-live --organization <id> --reference <owner's go-ahead>` (document 95). Only the administrator login can write `tenant_go_live`; it is insert-only, needs an active tenant with sender details, and cannot be changed or removed. Campaigns, the digest and acknowledgements all check `emailmonitor.may_receive(org, address)`: a seed address, or any address once that tenant is live. Suppression and every other check still apply.
* **Where the address was found (article 14).** Every campaign message says where the address was found: the article title and the web address of the contact's evidence (`source_line`), below the sender details.
* **HTTPS one-click unsubscribe (RFC 8058, migration `0059_one_click_unsubscribe`).** With a public unsubscribe origin in the API configuration (`provision api --unsubscribe-origin https://<public name>`), each campaign message gets its own link, first in `List-Unsubscribe`, with `List-Unsubscribe-Post: List-Unsubscribe=One-Click`, and in the body. Only the SHA-256 of the link's token is stored, and the runtime cannot read it back. Opening the link signed out shows the sender's name and changes nothing. Confirming it, or a provider's one-click POST, adds a `one_click` suppression for that tenant and address. SQL accepts that suppression only with a matching link in the same transaction. Without the origin, messages keep the mailto opt-out only. **The PC install is not reachable from the internet, so the link stays off until the owner chooses a public name that forwards to the API.** Gmail requires one-click above 5,000 messages a day.
* **Still to do:** per-country send rules; options and a recommendation are in [document 110](110-per-country-send-rules.md), waiting for the owner. Counsel's per-country review stays the owner's: go live for a tenant only once it is done for the countries that tenant writes to.

## D7 — Software licence for code sold to publishers

**Facts.** No project licence is chosen ([NOTICE.md](../NOTICE.md)). The repository's own code is the owner's. Third-party parts keep their licences:

* **Python and web libraries.** These are mostly permissive (MIT, BSD, Apache-2.0). List them with `python scripts/selfhost/notices.py --web apps/web/node_modules`, run inside the application image for the set that actually ships. It flags anything without a declared licence. With pnpm, `node_modules` lists direct dependencies only. The full web tree is in `pnpm-lock.yaml`.
* **Service images, used unmodified from upstream.** PostgreSQL (PostgreSQL License), RabbitMQ (MPL-2.0) and Squid (GPL-2.0-or-later). The self-host package pulls these images by digest rather than redistributing modified copies. Whether the package "conveys" them, and so what source-offer duties follow, is a question for counsel.

| Option | What it means |
|---|---|
| A. Proprietary commercial licence (default direction) | The customer gets a non-exclusive licence to run the software for its own journals, with no redistribution, under an EULA or order form. Source access is optional (for audits). |
| B. Source-available | Customers can read and change the code for their own use but cannot offer it as a service to others. |
| C. Open source | Choose a licence such as AGPL-3.0 (copyleft for network use) or Apache-2.0. Revenue then comes from hosting and support. |

**Done (2026-12-12):** `LICENSE` states the proprietary terms: rights only under a separate written agreement, use for the customer's own journals, no redistribution or service to others. The application image ships `/opt/emailmonitor/LICENSE` and `/opt/emailmonitor/THIRD-PARTY-NOTICES.md`, generated at build time by `scripts/selfhost/notices.py` from the shipped Python environment and web packages, and carries the label `org.opencontainers.image.licenses=LicenseRef-EmailMonitor-Proprietary`. Still the owner's: the legal entity named as copyright holder, and the EULA or order-form text with counsel. Images are still built from source by the customer (document 99), and no registry is published.

**Work an answer starts:**
* A `LICENSE` or EULA file and headers.
* The notices inventory shipped in the image as `/opt/emailmonitor/THIRD-PARTY-NOTICES.md`.
* For C, a contributor agreement policy.
* A release checklist entry.

## Where these defaults are checked

* `tests/test_owner_decision_defaults.py`: no Gmail scope anywhere in the backend or web source; sign-in asks only for `openid`; the API reports outbound email and external AI as off; no `LICENSE` file is present.
* `tests/test_selfhost_ops.py` and `tests/test_selfhost_notices.py`: the notices inventory and the package commands.
* The seed-only and suppression rules are tested in `test_campaigns_tenant.py`, `test_attention_tenant.py` and `test_manager_digest_tenant.py`.
