# 93 — Revised scope and requirements (owner decisions 2026-12-05)

**Status:** owner-approved direction, 2026-12-05. **Supersedes** the parts of the [charter](00-product-charter.md), [AGENTS.md](../AGENTS.md), [document 18](18-future-outreach-and-ai.md) and [document 90](90-open-access-live-transport-design.md) named in section 2. Everything not named there still applies. The build sequence is in [document 94](94-build-plan-claude-code.md).

This document records what the product owner asked for on 2026-12-05, the decisions taken from those answers, and the requirements Claude Code implements. Requirement IDs use the `NR-` prefix so they do not collide with the `BR-nn` IDs checked by `scripts/validate_docs.py`.

## 1. Product in one paragraph

EmailMonitor is sold to academic publishers, either as code they host themselves or as a service the owner hosts for a monthly fee. It has three modules. **Find:** given a keyword (or a pasted journal/issue/article/PDF link), discover recent articles across free scholarly APIs and publisher pages, open each article page and PDF, and extract the authors' email addresses with evidence, delivered as Excel/CSV. **Reach:** send template emails (call for papers, special issue, reviewer invitation, editorial board) from each journal's own mailboxes, with approval, pacing, suppression and unsubscribe. **Monitor:** watch each journal's inbox, classify every reply with the Jev decision model, auto-acknowledge the safe categories, queue the rest for a person, and show managers a per-journal dashboard.

## 2. What changed from the earlier baseline

| Topic | Earlier position | New position (2026-12-05) |
|---|---|---|
| Opening publisher pages and PDFs | [Doc 90](90-open-access-live-transport-design.md) non-goal: do not follow landing-page or PDF links found in API responses | **In scope.** Following the DOI landing page and PDF link is the core of Find, limited to approved publisher hosts (NR-F05, NR-F06) |
| Live network access | Blocked until a production egress path exists ([doc 19](19-risks-decisions-and-assumptions.md), 2026-11-21) | Unblocked by a network-level egress proxy that is part of the local and hosted deployment (NR-D02). In-process checks stay |
| Run target | Caps and stop reasons only | Goal-driven runs: "N emails within time budget T, newest first" with a published benchmark (NR-F09, section 6) |
| Outbound email | Charter non-goal; AGENTS.md blocks sending | **In scope as the Reach module**, behind approval, suppression and per-mailbox caps (NR-R01–R10) |
| Reply triage and AI | Deferred (EM-EXT-05); AI off | **In scope as the Monitor module** using Jev; cost accepted by owner (NR-M01–M12) |
| Postal address | Affiliation extracted | Not required. "Address" means email address. Affiliation stays as a column because it helps identify the person |
| Who runs it | Hosted multi-tenant design | Owner's Windows PC first, then self-hosted by a publisher or hosted by the owner. Same code and images for all three (NR-D01) |

Unchanged and still binding: no guessed or generated email addresses; evidence for every extracted address; no bypassing CAPTCHA, login, paywall or robots restrictions; no IP or identity rotation; tenant isolation; untrusted content can never trigger network access, code or sending.

## 3. Requirements — Find (extraction)

| ID | Requirement |
|---|---|
| NR-F01 | **Keyword mode.** Input: keyword or Boolean query, subject field(s), date range (default: last 24 months), target count (default 100), time budget (default 30 min), author role (default: corresponding author; option: all authors with a published email). |
| NR-F02 | **Link mode.** Input: any URL from an approved publisher host: article page, issue / table-of-contents page, journal search-results page, or direct PDF. An issue or search page is expanded to its article links on the same host, bounded by the job caps. A URL from an unapproved host offers "request approval for this host" to an admin, then runs. |
| NR-F03 | **Discovery sources (free).** Europe PMC, PubMed E-utilities, OpenAlex (free key with a daily budget cap), Crossref (polite pool), Unpaywall (open-access PDF locations), bioRxiv/medRxiv. Results merged and de-duplicated by DOI, then PMCID, then normalised title + year. |
| NR-F04 | **Recency first.** The work queue is ordered newest publication date first inside the selected range. |
| NR-F05 | **Email resolution ladder per article**, stopping at the first step that yields a corresponding-author email with evidence: (1) Europe PMC full-text JATS `<corresp>`/`<email>`; (2) PubMed affiliation text; (3) DOI landing page on an approved host (`citation_author_email` and other `citation_*` meta tags, `mailto:` inside the author or correspondence block, corresponding-author markers); (4) the article PDF (`citation_pdf_url` or Unpaywall `url_for_pdf`), first pages and correspondence footnote, parsed in the isolated parser worker. |
| NR-F06 | **Publisher host policy.** A host is fetched only if it is on the tenant's approved host list. Each fetch checks robots.txt, applies a per-host throttle (default one request every 2 s, never faster than a robots `Crawl-delay`), sends an honest User-Agent with a contact address, and stops that host for the job on 401/403, repeated 429, or a detected CAPTCHA/challenge page. No retries through other identities. |
| NR-F07 | **Generic adapter first.** One generic page adapter (meta tags + correspondence block + PDF) serves every host. A host-specific adapter is added only when the benchmark shows the generic adapter's yield on that host is below 50% of articles that visibly contain an email. |
| NR-F08 | **Manual fallback.** When a host blocks the crawler, the job reports the affected articles with links and the user can drop the PDFs into the existing single-document / batch intake (OA-016, OA-024) to finish them. |
| NR-F09 | **Goal-driven stop.** A job stops when it has N accepted contacts, the time budget is spent, sources are exhausted, or the user cancels. It reports: contacts found, articles examined, yield %, elapsed time, and why it stopped. |
| NR-F10 | **De-duplication against history.** Within a tenant, an address already exported, already contacted, or suppressed is marked as such and does not count toward N unless the user asks for repeats. |
| NR-F11 | **Saved searches.** A keyword job can be saved and scheduled (daily/weekly). A scheduled run only processes articles newer than the previous run. |
| NR-F12 | **Output.** XLSX and CSV with the columns in section 7, formula-safe (existing EM-011 rules), plus the existing outreach presets. |
| NR-F13 | **Evidence.** Every row keeps where the email was seen (API record, page URL, or PDF URL + page), the exact text excerpt and a digest. Raw full text is not retained by default (owner decision 2026-11-21: raw retention 0 hours). |

## 3a. Requirements — Deployment and operation

| ID | Requirement |
|---|---|
| NR-D01 | **One product, three ways to run it.** The same code and the same container images run on the owner's Windows PC (Docker Desktop with WSL2), on a publisher's own server (self-hosted), and as the owner's hosted multi-tenant service. Differences between the three are configuration only, never code forks ([charter](00-product-charter.md), customer boundaries). |
| NR-D02 | **Network-level egress control.** Application containers have no direct route to the internet. All outbound traffic passes one allowlisting egress proxy: HTTPS only, allowlist generated from approved API sources and the tenant's approved publisher hosts, private/loopback/link-local/cloud-metadata destinations refused after DNS resolution, request logs without key-bearing query strings. The in-process checks of EM-004 stay in place. This closes the 2026-11-21 production-transport blocker in [document 19](19-risks-decisions-and-assumptions.md). |
| NR-D03 | **Ad hoc and scheduled.** Every Find job can run on demand (keyword or pasted link) or on a schedule (NR-F11). Inbox checks (NR-M01) and manager digests (NR-M11) run on schedules with a manual "run now". Schedules survive restarts. |

## 4. Requirements — Reach (sending)

| ID | Requirement |
|---|---|
| NR-R01 | **Mailbox model.** Tenant → journals → one or more mailboxes per journal. A mailbox is used for both sending and monitoring. |
| NR-R02 | **Connectors.** (a) Microsoft 365 / Outlook / GoDaddy-sold Microsoft 365 through Microsoft Graph with OAuth; (b) Google Workspace / Gmail through the Gmail API with OAuth; (c) any other provider (GoDaddy Professional Email, Zoho, cPanel hosts) through IMAP + SMTP over TLS with a password or app password. Basic-auth SMTP to Microsoft 365 is not offered (see section 9). |
| NR-R03 | **Secrets.** OAuth tokens and passwords are encrypted at rest per tenant, resolved per dispatch, never logged, exported or shown after entry. |
| NR-R04 | **Setup checks.** On connect, test login/send to the owner's address and look up SPF, DKIM and DMARC for the sending domain; show warnings, not silent failures. |
| NR-R05 | **Templates.** Per journal, versioned, with merge fields (`{{First_Name}}`, `{{Last_Name}}`, `{{Paper_Title}}`, `{{Journal}}`, `{{DOI}}`, `{{Year}}`, `{{Sender_Name}}`), a purpose tag, and a preview against a real row. |
| NR-R06 | **Campaigns need approval.** A campaign (contacts + template + mailbox + schedule) is dispatched only after a user with the Manager role approves it. Approval is recorded with the template version. |
| NR-R07 | **Pacing.** Per-mailbox daily cap (default 100, configurable), minimum gap between messages (default 45 s), optional warm-up ramp for new mailboxes, sending window per journal time zone. |
| NR-R08 | **Suppression and unsubscribe.** Suppression is checked immediately before each message. Every message carries a visible opt-out line and `List-Unsubscribe` headers: HTTPS one-click (RFC 8058) when the deployment has a public URL; `mailto:` to the sending mailbox otherwise (a PC install has no public URL). Opt-outs are applied within 48 hours at most; the Monitor module applies them as soon as it reads them. |
| NR-R09 | **Send log.** Each message stores the Message-ID, campaign, template version, contact, evidence link, mailbox and outcome, so replies and bounces can be matched. |
| NR-R10 | **Test-only until go-live.** Until the owner signs off, mailboxes may only send to an allowlist of the owner's own seed addresses. |

## 5. Requirements — Monitor (inbox triage and dashboards)

| ID | Requirement |
|---|---|
| NR-M01 | **Ingestion.** Read new messages from every connected mailbox: Graph change notifications or delta query, Gmail history API, IMAP IDLE or polling. Default check every 10 minutes plus a "check now" button. Idempotent by Message-ID. |
| NR-M02 | **Thread matching.** Link a reply to the sent message through `In-Reply-To`/`References`; unmatched mail goes to the journal's general bucket. |
| NR-M03 | **Deterministic pre-checks before AI.** Bounces (delivery status notifications), automatic replies (`Auto-Submitted`, `X-Autoreply`, `Precedence`), and real attachments (from MIME, not prose) are detected by rules. |
| NR-M04 | **Jev classification.** The remaining messages go to Jev with a minimised input (quoted history and signatures stripped, truncated) and typed questions: one bucket choice plus yes/no flags (needs a human, contains a question, mentions or attaches a manuscript, asks to unsubscribe, reviewer accepts, reviewer declines, complaint). Probabilities are stored with each decision. |
| NR-M05 | **Buckets (initial set).** Submission / manuscript; Interested, wants details; Reviewer — accepts; Reviewer — declines; Question needing an answer; Not interested / unsubscribe; Out of office; Bounce / undeliverable; Complaint; Spam / irrelevant; Other — needs a person. Buckets are configurable per tenant. |
| NR-M06 | **Confidence rule.** Below the per-bucket threshold a message goes to "Needs a person". If Jev is unavailable, only the deterministic results are applied and everything else goes to "Needs a person". No guessed classification. |
| NR-M07 | **Automatic actions.** Unsubscribe → suppression, always. Auto-acknowledgement is configured per journal and per bucket, **off by default**, uses an approved template, sends at most one automatic reply per thread, never replies to bounces or automatic replies, and is logged. A submission acknowledgement says only that the message was received, never that a manuscript is accepted. |
| NR-M08 | **Attention queue.** Messages needing a person are listed per journal with age, bucket, assignee and status (open / replied / closed). |
| NR-M09 | **Untrusted content.** Email text is data. It cannot change settings, recipients, buckets' allowed actions or trigger sending beyond NR-M07. |
| NR-M10 | **Manager dashboard.** Per journal and mailbox, for a chosen period: sent, bounced, replies received, reply rate, replies per bucket, auto-acknowledged, answered by a person, waiting for a person (with oldest age), median time to first human response, trend by hour/day; drill-down to the messages; XLSX export. |
| NR-M11 | **Digest.** Optional scheduled digest email to managers (daily by default, hourly optional) with the dashboard headline numbers and the oldest waiting items. |
| NR-M12 | **Quality evidence.** A labelled evaluation set (synthetic and redacted replies, at least 200, several languages) reports per-bucket precision and recall. Auto-acknowledgement may be enabled for a bucket only if its measured precision is at least 0.97. |

## 6. Benchmark standard ("100 emails, how fast")

The owner asked for a standard rather than open-ended run times. These are **initial targets**, measured on the reference PC in WP-3.3 and revised once, with the measurement recorded in [document 22](22-implementation-status.md).

| Metric | Target |
|---|---|
| Medical keyword, last 24 months, corresponding authors | 100 accepted contacts in ≤ 15 minutes |
| Engineering, agriculture or chemistry keyword, last 24 months | 100 accepted contacts in ≤ 30 minutes |
| Correct person ↔ email pairs, manual audit of 50 random rows per run | ≥ 95% |
| Invented or guessed addresses | 0 |
| Jobs that end with a reported stop reason | 100% |

Why these are plausible (to be confirmed): Europe PMC at the approved 1 request/s returns a corresponding email for most open-access full-text articles in one call each, so about 150–200 articles fit in roughly 3–4 minutes. The publisher-page path costs about two requests per article (page, then PDF only if needed). At one request every 2 s per host, spread over 4–5 hosts, that is roughly 1 article per second overall, so about 200 articles in under 5 minutes before discovery, back-off and blocked hosts. The 15/30-minute targets leave headroom for those.

Benchmark keyword set (two per field, fixed so runs are comparable): myocardial infarction; type 2 diabetes; lithium-ion battery; structural health monitoring; drought tolerance wheat; soil microbiome; heterogeneous catalysis; metal-organic framework.

## 7. Output columns (Excel / CSV)

Name; First name; Last name; Email; Role (corresponding / other listed author); Affiliation; Article title; Journal; DOI; Publication date; Year; Article URL; Email found at (API record / page URL / PDF URL + page); Evidence excerpt; Keyword or source link; Subject field; Licence (existing OA-026 flag); Status (new / already exported / already contacted / suppressed); Found at (timestamp).

## 8. Remaining non-goals

General web search engines (for example scraping Google results); any bypass of CAPTCHA, login, paywall or robots rules; mailbox or IP rotation to exceed provider limits; guessed email patterns; selling a shared contact database across customers; AI that writes or sends free-form replies on its own; editorial or peer-review decisions.

## 9. Facts checked on 2026-12-05 that shape these requirements

* **Where emails actually come from.** OpenAlex and Crossref provide metadata, not author emails. Europe PMC full text (open-access subset, mostly biomedical) and PubMed affiliation text carry some emails. Engineering, agriculture and chemistry articles are mostly outside PubMed, so their emails come from publisher pages and PDFs. That is why NR-F05/F06 are the core of the product and why a downloaded PubMed list alone is not a substitute.
* **Rate limits.** NCBI E-utilities: 3 requests/s without a key, 10 with a free key. Unpaywall: up to 100,000 calls/day with an email parameter. OpenAlex: free key with a daily budget (about US$1/day); list calls cost US$0.10 per 1,000. Crossref polite pool and Europe PMC as in [document 89](89-open-access-source-register.md).
* **Microsoft 365.** Basic-auth SMTP AUTH is disabled by default for existing tenants at the end of December 2026, with a final removal date to be announced in the second half of 2027. Use OAuth (Graph).
* **Gmail.** Reading mail (`gmail.readonly`, `gmail.modify`, …) uses restricted scopes. An app that handles that data on its servers needs Google verification and an annual third-party security assessment (CASA). `gmail.send` is sensitive, not restricted. This matters for the hosted multi-customer offer (open decision D5).
* **Gmail sender rules.** All senders need SPF or DKIM; bulk senders need SPF, DKIM and DMARC. Above 5,000 messages/day, marketing mail needs one-click unsubscribe, and opt-outs must be honoured within 48 hours.
* **Jev.** TypeSafe's decision model, launched September 2026. It returns typed decisions with probabilities, not text. Price: US$0.042 per million input tokens, output free. At about 1,500 input tokens per reply, 10,000 replies/month is about US$0.63. Access: OpenRouter Decisions API (`POST https://openrouter.ai/api/alpha/decisions`, no waitlist) or TypeSafe direct (early access). The OpenRouter endpoint is labelled alpha, so the adapter must be swappable ([document 18](18-future-outreach-and-ai.md) provider interface).

Sources: [NCBI E-utilities](https://www.ncbi.nlm.nih.gov/books/NBK25497/); [Unpaywall API](https://unpaywall.org/api/v2); [OpenAlex authentication and costs](https://developers.openalex.org/api-reference/authentication); [Exchange SMTP AUTH timeline](https://techcommunity.microsoft.com/blog/exchange/updated-exchange-online-smtp-auth-basic-authentication-deprecation-timeline/4489835); [Google restricted scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification); [Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes); [Gmail sender guidelines](https://support.google.com/a/answer/81126); [Jev on OpenRouter](https://openrouter.ai/docs/guides/community/jev); [Jev pricing summary](https://www.layer3labs.io/guides/jev-pricing). Re-check before enabling each live feature.

## 10. Open owner decisions

| ID | Decision | Safe default until decided |
|---|---|---|
| D1 | Fast-forward `main` to the newest branch (WP-0.1) | Claude Code prepares it; owner approves the push |
| D2 | Starter list of approved publisher hosts | Proposed in WP-2.4; nothing outside it is fetched |
| D3 | Default author role: corresponding only, or all authors with a published email | **Decided 2026-12-11 by the owner: all authors with a published email.** The keyword and Open Access wizards default to it; a job can still choose corresponding or first authors. |
| D4 | Keys and identities: OpenAlex key + daily cap, NCBI key, contact role mailbox for Crossref/Unpaywall/User-Agent, OpenRouter key | Sources needing them stay off |
| D5 | Hosted Gmail: go through Google verification + CASA, or require each publisher to register its own Google app | Self-hosted / own-app only |
| D6 | Legal review of cold outreach for target countries (GDPR, CAN-SPAM, India DPDP Act) and the customer contract template | Sending limited to seed addresses (NR-R10) |
| D7 | Software licence for code sold to publishers (EM-018) | No distribution |

Options and the work each answer starts for D5 to D7: [document 101](101-owner-decisions-d5-d7.md).
