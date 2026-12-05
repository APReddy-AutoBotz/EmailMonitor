# 94 — Build plan for Claude Code (December 2026)

**Status:** ready to start, 2026-12-05. **Requirements:** [document 93](93-revised-scope-and-requirements.md). **Implementer:** Claude Code. **Reviewer:** Claude (chat), after each review gate, against the checklist in section 4.

## 1. Engineering decisions behind this plan

1. **Keep the existing codebase; do not start a v2.** The goal is to sell to many publishers, self-hosted or hosted, and the existing foundation (tenant isolation with PostgreSQL RLS, durable Celery/RabbitMQ jobs, protected fetch, isolated PDF/XML parsers, review, formula-safe export, operator UI) is what that needs. What is missing is not foundation but live data and the two new modules.
2. **Get onto one trunk first.** `main` holds only documentation, and about 370 commits sit on a linear chain of unmerged branches ending at `feat/oa-030-europe-pmc-source`. `main` is an ancestor of that branch, so it can be fast-forwarded without conflicts. From then on, short branches off `main`, one work package per pull request.
3. **Unblock live access with a network-level egress proxy.** [Document 19](19-risks-decisions-and-assumptions.md) (2026-11-21) blocked production transport because in-process checks alone do not meet the network-level egress control in [document 11](11-security-and-threat-model.md). A Docker Compose deployment where application containers sit on an internal network and only an allowlisting egress proxy reaches the internet satisfies that control on the owner's PC and in hosted or self-hosted installs alike.
4. **Ship in order of sellable value:** Find live (phases 1–3) → Reach (phase 4) → Monitor (phase 5) → dashboards (phase 6) → packaging (phase 7). Phase 3 ends with a sellable extraction product.
5. **Measure before tuning.** The generic page adapter goes first; host-specific adapters are added only where the benchmark shows they are needed (NR-F07).

## 2. Phases and work packages

Each work package (WP) is one pull request unless noted. Each phase ends at a **review gate**: stop, report, and wait for review before starting the next phase.

### Phase 0 — One trunk and an updated baseline

| WP | Work | Acceptance |
|---|---|---|
| WP-0.1 | Confirm the newest tip (`feat/oa-030-europe-pmc-source`, includes the 2026-12-04 CI fixes also on `fix/operator-ui-capture-settle`). Run the full local checks. Prepare the fast-forward of `main` to that tip; **owner approves the push (D1)**. Remove the stale `.claude/worktrees/operator-ui-capture-82ee12` worktree with `git worktree remove` after confirming it has no unpushed work. | `main` == newest tip on GitHub; CI result on `main` recorded with exact job names and outcomes. If a browser-isolation job is still flaky, list it and propose (not apply) making it non-blocking; owner decides. |
| WP-0.2 | Update the baseline docs to match [document 93](93-revised-scope-and-requirements.md): charter non-goals and release gates ([doc 00](00-product-charter.md)), AGENTS.md product invariants and code-review rules (sending and triage are now modules behind gates, not forbidden), [doc 18](18-future-outreach-and-ai.md) status, [doc 90](90-open-access-live-transport-design.md) non-goal on landing pages/PDFs, decisions in [doc 19](19-risks-decisions-and-assumptions.md), backlog rows in [doc 16](16-delivery-backlog.md) for every WP below, status ledger [doc 22](22-implementation-status.md), README status, CHANGELOG. | `python scripts/validate_docs.py` passes. No safety invariant from document 93 section 2 "unchanged and still binding" is weakened. |

**Review gate 0.**

### Phase 1 — Live fetching on the owner's PC, safely

| WP | Work | Acceptance |
|---|---|---|
| WP-1.1 | `deploy/compose/` with profiles `local` (owner's Windows PC through Docker Desktop/WSL2) and `server`: postgres 17.11, rabbitmq, api, worker(s), parser worker (no network), web, **egress proxy**. Application containers attach only to an internal network; only the proxy has an external network. Proxy rules: HTTPS (443) only, domain allowlist generated from approved source policies and approved publisher hosts, deny private/loopback/link-local/metadata destinations after resolution, request logging without query strings that carry keys. One-command start script for Windows (`scripts/local-up.ps1`) and a README section. | From inside the worker container: a request to an allowlisted host succeeds through the proxy; a direct request without the proxy fails; a non-allowlisted host and a private IP are refused **by the proxy** even if application code is modified to try them (test). |
| WP-1.2 | Production composition of the protected gateway that sends through the proxy while keeping the in-process checks (URL classification, size/time ceilings, redirect limits, media type). Close the "production transport" blocker in doc 19 with this design. | Existing transport tests pass; new tests for proxy-routed fetch, redirect off-allowlist refused, oversized body refused. |
| WP-1.3 | Turn on Europe PMC live (OA-027/028 code) for one tenant flag, end to end: keyword → search → full-text JATS → observations → review → XLSX. | Live run on the PC for "myocardial infarction", last 24 months, returns contacts with evidence links; proxy log shows only `www.ebi.ac.uk`; two-tenant isolation suites still pass; no real records committed to Git. |

**Review gate 1.**

### Phase 2 — More sources and the publisher page / PDF path

| WP | Work | Acceptance |
|---|---|---|
| WP-2.1 | Live connectors behind the same proxy and throttles: PubMed E-utilities (key optional; 3 or 10 req/s ceiling, configured lower), OpenAlex (free key, daily budget stop using the `/rate-limit` endpoint or credit headers), Crossref polite pool, Unpaywall (email parameter, daily cap below 100,000). Keys and contact identity from configuration (D4), never in Git or logs. | Each connector: recorded-response replay test through the live code path; back-off on 429/503 honours `Retry-After`; 401/403 stops the source; budget stop tested. |
| WP-2.2 | Discovery orchestrator: merge and de-duplicate by DOI → PMCID → normalised title + year; newest first inside the date range (NR-F03, F04). | Synthetic multi-source fixture with overlaps yields each article once, ordered by date. |
| WP-2.3 | Email resolution ladder per article (NR-F05), stopping at the first step that yields a corresponding-author email with evidence. Reuse OA-014 (landing page parser) and OA-015 (PDF correspondence parser) but run PDF parsing only in the isolated parser worker (EM-008). Add `citation_author_email` handling and corresponding-author marker detection. | Synthetic fixtures for each ladder step; requests counted per article (the ladder must not fetch the PDF when the page already gave the email); zero invented addresses in the fuzz and association benchmarks (OA-025). |
| WP-2.4 | Publisher host policy (NR-F06): approved host list per tenant with admin approval flow, robots.txt fetch and cache, per-host throttle (default 1 request per 2 s, not below `Crawl-delay`), honest User-Agent with contact address, stop on 401/403, repeated 429, or challenge-page detection. **Propose a starter host list (D2)** covering open-access publishers active in medicine, engineering, agriculture and chemistry, with each host's robots/terms notes, for owner approval; do not enable a host the owner has not approved. | Tests: robots disallow honoured; throttle measured; challenge page stops the host without retry; unapproved host never fetched (proxy and policy both refuse). |
| WP-2.5 | Link mode live (NR-F02): classify a pasted URL (article / issue-TOC / search page / PDF); expand issue and search pages to same-host article links within caps; unknown host → "request approval" flow. | Fixture tests for each URL type; live check on one approved host's issue page produces an XLSX. |
| WP-2.6 | Manual fallback (NR-F08): blocked articles listed with links; dropping their PDFs into the existing document/batch intake completes them in the same job's export. | End-to-end synthetic test. |

**Review gate 2.**

### Phase 3 — Goal-driven runs, history, schedules, benchmark (sellable v1)

| WP | Work | Acceptance |
|---|---|---|
| WP-3.1 | Goal-driven job (NR-F01, F09): target N, time budget T, role filter; recency-first work queue; global concurrency with per-host throttles; stop reasons; progress shows contacts found, articles examined, yield, elapsed, ETA. UI fields in the keyword and link wizards. | Synthetic tests for each stop reason; pause/cancel/resume keep counts exact; worker restart creates no duplicate contacts. |
| WP-3.2 | History and repeats (NR-F10) and saved, scheduled searches with Celery beat (NR-F11); export columns from document 93 section 7 (NR-F12). | Second run of the same search exports only new rows; suppressed addresses never exported as eligible. |
| WP-3.3 | Benchmark harness (document 93 section 6): fixed keyword set, reference-PC spec recorded, time-to-N, yield, per-host yield, and a 50-row manual audit sheet. Run it once and record results in [doc 22](22-implementation-status.md). Propose per-host adapters only where NR-F07 says so. | Results table with real measurements, not estimates; targets met or the gap and its cause stated. |

**Review gate 3 — owner decides whether to start selling the Find module.**

### Phase 4 — Reach: mailboxes, templates, campaigns

| WP | Work | Acceptance |
|---|---|---|
| WP-4.1 | Mailbox model and connectors (NR-R01–R04): Microsoft Graph OAuth, Gmail API OAuth (`gmail.send` + read scopes needed by phase 5), IMAP/SMTP over TLS. Encrypted secret storage, connection test, SPF/DKIM/DMARC lookup with warnings. Per-tenant OAuth app configuration so a self-hosting publisher can use its own registered app (D5). | Tests with mocked providers; secrets absent from logs, exports, errors and API responses (test); a manual connection check against the owner's own test mailboxes for each connector type. |
| WP-4.2 | Templates (NR-R05) with versioning, merge fields and preview. | Unknown merge field blocks saving; preview uses a real reviewed row. |
| WP-4.3 | Campaigns (NR-R06–R09): selection from results, Manager approval, per-mailbox cap, gap, warm-up and sending window, suppression re-check just before each send, opt-out line and `List-Unsubscribe` headers (HTTPS one-click when a public URL exists, otherwise `mailto:`), send log with Message-ID. **Seed-address allowlist enforced until owner go-live (NR-R10).** | Tests: no dispatch without approval; cap and gap enforced across worker restarts; suppressed contact skipped even if suppressed one second before send; non-seed recipient refused while go-live is off. |

**Review gate 4.**

### Phase 5 — Monitor: inbox ingestion and Jev triage

| WP | Work | Acceptance |
|---|---|---|
| WP-5.1 | Ingestion (NR-M01–M03): Graph delta/notifications, Gmail history, IMAP IDLE/poll; idempotent by Message-ID; thread matching; deterministic bounce, auto-reply and attachment detection. Default schedule every 10 min + "check now". | Replayed synthetic mailboxes: each message stored once; bounces and auto-replies identified by rules. |
| WP-5.2 | Decision-provider interface (document 18) with a Jev adapter (OpenRouter Decisions API by default, TypeSafe direct as an option), input minimisation, typed questions and bucket choice, stored probabilities, per-tenant cost meter, timeouts and durable retry, rules-only fallback (NR-M04–M06). Per-tenant flag and a visible notice that reply text is sent to an external provider. | Contract tests against recorded responses; provider outage → "Needs a person", never a guessed bucket; prompt-injection fixtures do not change actions (NR-M09). |
| WP-5.3 | Evaluation set and report (NR-M12): ≥ 200 synthetic/redacted replies across buckets and several languages; per-bucket precision/recall; threshold recommendation per bucket. | Report committed (synthetic data only); auto-acknowledgement stays disabled for any bucket under 0.97 precision. |
| WP-5.4 | Actions and queue (NR-M07, M08): unsubscribe → suppression; per-bucket auto-acknowledgement (off by default), one per thread, never to bounces/auto-replies; attention queue with assignee and status. | Loop-prevention tests; audit log entry for every automatic action. |

**Review gate 5.**

### Phase 6 — Manager dashboard and digests

| WP | Work | Acceptance |
|---|---|---|
| WP-6.1 | Dashboard per journal and mailbox (NR-M10) in the operator UI, Manager role read access, period filter, drill-down, XLSX export. | Numbers reconcile with the send log and message store in a synthetic scenario (test computes both ways). |
| WP-6.2 | Scheduled digest email to managers (NR-M11), daily default, hourly option. | Digest content matches dashboard for the same period. |

**Review gate 6.**

### Phase 7 — Packaging for sale

| WP | Work |
|---|---|
| WP-7.1 | Self-host package: versioned container images, compose and install guide, backup/restore (reuse EM-017 work), upgrade path, health checks. |
| WP-7.2 | Hosted mode: per-tenant onboarding, usage metering (EM-013) for monthly pricing, support access controls (existing lifecycle rules). |
| WP-7.3 | Owner decisions D5–D7 implemented as configuration and documentation (Google verification path, legal notices, licence). |

**Review gate 7 — release candidate.**

## 3. Working rules for every WP

* Read [AGENTS.md](../AGENTS.md) (as updated in WP-0.2), this document and the requirement rows the WP cites. State the boundary, files, tests and migration impact before coding.
* Branch from `main`, one WP per pull request, small commits. Do not push to `main` directly.
* Tests: success and failure/authorisation paths, two tenants wherever data is stored. Run them and paste the real output into the PR. Never claim a check passed without running it.
* No real researcher data, mailbox content, keys or tokens in Git, logs or fixtures. Use synthetic or redacted fixtures and the `10.5555` DOI prefix.
* Live calls only through the egress proxy and only to approved hosts. Never bypass a 403, CAPTCHA, login, robots rule or provider limit.
* Update the status ledger, backlog, traceability, CHANGELOG and any runbook the WP touches.
* PR description uses the completion report in AGENTS.md and ends with "Next WP".

## 4. Reviewer checklist (used at every gate)

1. Requirements: each cited `NR-` row is met, or the gap is stated.
2. Safety: no guessed emails; evidence on every contact; tenant isolation tested; no unapproved host reachable; robots/403/CAPTCHA stop paths tested; secrets never logged.
3. Sending (phase 4+): approval, suppression re-check, caps, seed-only until go-live, unsubscribe headers.
4. AI (phase 5+): minimised input, abstain on low confidence or outage, no free-form auto replies, injection tests.
5. Evidence: real command output in the PR; ledger updated; migrations forward-only and documented.
6. Product: does the WP move the owner closer to "type a keyword, get a usable Excel of real contacts" (phases 1–3) or the send-and-monitor loop (4–6)? Flag work that does not.

## 5. Prompt to start Claude Code

```text
Read CLAUDE.md, then docs/93-revised-scope-and-requirements.md and
docs/94-build-plan-claude-code.md. Implement Phase 0 only (WP-0.1 and WP-0.2).
Prepare the fast-forward of main to the newest branch but do not push to main
until I approve. Run the checks, then stop at review gate 0 and give me the
completion report.
```

For later phases: `Implement Phase N of docs/94-build-plan-claude-code.md, one PR per work package, and stop at review gate N with the completion report.`
