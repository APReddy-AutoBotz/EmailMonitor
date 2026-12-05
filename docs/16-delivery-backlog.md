# 16 — Dependency-ordered delivery backlog

**Baseline:** 2026-10-08. **Current implementation checkpoint:** scoped synthetic/offline foundations EM-001–014 are independently reviewed and exact-head CI-verified in unmerged Drafts. Earlier partial EM-004 records remain historical in the reports; its scoped protected-fetch/sandbox acceptance and dependency gates subsequently closed. EM-015/016 require real-source permissions and authorized samples. A bounded partial EM-017 disposable synthetic restore exercise can proceed independently on EM-013/014; full staging/deployment acceptance remains unmet. Complexity labels are relative planning estimates, not calendar commitments. One reviewable PR per task or smaller accepted slice.

## Work packages from the December 2026 build plan

Owner decisions of 2026-12-05 ([document 93](93-revised-scope-and-requirements.md)) and the build plan ([document 94](94-build-plan-claude-code.md)) define the work after the EM tasks above. One work package per pull request, branched from `main`; each phase ends at a review gate where work stops until the owner says to continue. Acceptance criteria for each package are in document 94. Status is kept in [document 22](22-implementation-status.md).

| WP | Phase | Work | Requirements | Owner decision needed |
|---|---|---|---|---|
| WP-0.1 | 0 | Fast-forward `main` to the newest tip; record CI on `main`; remove stale worktree | — | D1 |
| WP-0.2 | 0 | Baseline docs aligned with document 93 | — | — |
| WP-1.1 | 1 | Compose deployment (`local`, `server`) with internal network and allowlisting egress proxy; `scripts/local-up.ps1` | NR-F06 | — |
| WP-1.2 | 1 | Production protected gateway through the proxy, in-process checks kept; closes the doc 19 production-transport blocker | NR-F05 | — |
| WP-1.3 | 1 | Europe PMC live for one tenant flag, keyword to XLSX | NR-F01, F03, F12, F13 | D4 (none needed for Europe PMC) |
| WP-2.1 | 2 | Live PubMed, OpenAlex, Crossref, Unpaywall connectors with budgets and back-off | NR-F03 | D4 |
| WP-2.2 | 2 | Discovery orchestrator: merge, de-duplicate, newest first | NR-F03, F04 | — |
| WP-2.3 | 2 | Email resolution ladder (JATS, PubMed, landing page, PDF in isolated parser) | NR-F05, F13 | — |
| WP-2.4 | 2 | Publisher host policy: approval flow, robots, per-host throttle, stop rules; starter host list proposal | NR-F06 | D2 |
| WP-2.5 | 2 | Link mode live: URL classification and same-host expansion | NR-F02 | D2 |
| WP-2.6 | 2 | Manual fallback through document/batch intake | NR-F08 | — |
| WP-3.1 | 3 | Goal-driven job: target N, time budget, stop reasons, progress | NR-F01, F09 | D3 |
| WP-3.2 | 3 | History, repeats, saved and scheduled searches, export columns | NR-F10, F11, F12 | — |
| WP-3.3 | 3 | Benchmark harness and one recorded run | NR-F07, section 6 | — |
| WP-4.1 | 4 | Mailbox model and connectors (Graph, Gmail API, IMAP/SMTP), encrypted secrets, setup checks | NR-R01–R04 | D5 |
| WP-4.2 | 4 | Versioned templates with merge fields and preview | NR-R05 | — |
| WP-4.3 | 4 | Campaigns: approval, pacing, suppression re-check, unsubscribe, send log, seed allowlist | NR-R06–R10 | D6 |
| WP-5.1 | 5 | Inbox ingestion, thread matching, deterministic pre-checks | NR-M01–M03 | — |
| WP-5.2 | 5 | Decision-provider interface with Jev adapter, abstention and rules-only fallback | NR-M04–M06, M09 | D4 |
| WP-5.3 | 5 | Evaluation set (≥200 synthetic/redacted replies) and per-bucket report | NR-M12 | — |
| WP-5.4 | 5 | Automatic actions and attention queue | NR-M07, M08 | — |
| WP-6.1 | 6 | Manager dashboard per journal and mailbox | NR-M10 | — |
| WP-6.2 | 6 | Scheduled manager digest | NR-M11 | — |
| WP-7.1 | 7 | Self-host package: images, install guide, backup/restore, upgrades | EM-017 | D7 |
| WP-7.2 | 7 | Hosted mode: onboarding, usage metering, support access | EM-013, EM-017 | D5 |
| WP-7.3 | 7 | Owner decisions D5–D7 as configuration and documentation | EM-018 | D5–D7 |

## Core tasks

### EM-001 — Reproducible scaffold and offline fixture harness (M)

Dependencies: documentation baseline. Read architecture, AGENTS, contracts, fixture README and test strategy. Deliver backend/frontend workspaces, compatible stable version matrix, lockfiles, license inventory, basic tests and actual setup/CI commands; preserve documents. Provide a visibly nonfunctional extraction scaffold rather than fake live data. Create isolated fixture transport/server and contract validation. No external crawling, mail, AI or deployment. Acceptance: clean install/build/smoke, docs/schema/examples pass, fixture link/expected-data checks pass, test-only modes rejected by production configuration. Update status with exact checks.

### EM-002 — Organization identity, RBAC and RLS foundation (L)

Depends EM-001. Implement OIDC boundary/session, identities/memberships, active-tenant authorization, minimal tenant tables/migrations, role/capability checks and organization lifecycle. Introduce non-owner runtime database role and transaction-local RLS. Acceptance: two-tenant API/SQL/pool tests; owner-transfer guard; stale/revoked session and unauthorized tenant selection blocked. No crawler bypass as a demo shortcut.

### EM-003 — Source registry, policy and configuration (M)

Depends EM-002. Implement source catalog, per-tenant policy versions, approval/expiry/revocation, permission references, source credentials references, safe config validation and source support matrix. Only synthetic source is available for tests; no blanket live approval. Acceptance: unknown/expired/revoked route fails closed, owner/steward capability enforcement, no secret disclosure, policy overrides cannot weaken platform rules.

### EM-004 — Protected fetch gateway and sandbox boundary (L)

Depends EM-003. Implement URL classification safety, DNS/IP and connection-time restrictions, redirect handling, size/time limits, approved-domain egress and test-only fixture isolation. Cover HTTP and browser network paths; parser receives no network access. Acceptance: SSRF/redirect/rebinding/IPv6/subresource/credential-forwarding tests pass; 403/challenges do not trigger evasive retries. This task gates live network access, regardless of later UI readiness.

### EM-005 — Durable jobs, outbox, leases and quotas (L)

Depends EM-002/003. Implement job/item ledger, state machine, RabbitMQ/Celery transport, transactional outbox, idempotent effects, lease fencing, reservations and recovery. Network execution waits for EM-004. Acceptance: worker/broker failure and duplicate delivery recover without lost committed results or duplicate usage effects; pause/cancel and deletion-generation primitives work on fixtures.

### EM-006 — Keyword/URL planning and search discovery (L)

Depends EM-004/005. Implement input modes, explicit spelling suggestions, page type detection, preflight, pagination/checkpoints, article URL dedup, scope/caps and completeness reporting. Acceptance: two fixture search pages discover each article once; homepage refines instead of whole-domain crawl; loops/caps/changed selectors produce truthful partial state. API fallback is explicitly labeled.

### EM-007 — HTML and browser-contact extraction (L)

Depends EM-006. Implement structured metadata, ordered authors, role markers, mailto/public attributes, ordinary tooltip/click-to-reveal, scoped follow-up links and hostile-content controls. Acceptance: article-a and article-b role/address evidence correct; tooltip fixture works; support/footer/reference email excluded; no email or contact-form submission occurs; browser network tests remain green.

### EM-008 — Bounded PDF text/layout extraction (L)

Depends EM-004/005/007. Finalize reviewed parser dependencies, build isolated byte-to-observation parser, generate synthetic PDF fixtures, handle layouts/footnotes/line breaks and explicit unsupported outcomes. Acceptance: page/region evidence and correct correspondence mapping; corrupt/encrypted/large/scanned inputs fail safely; no OCR dependency silently introduced; license inventory updated.

### EM-009 — Author/email associations, provenance and review (L)

Depends EM-007/008. Implement candidate/address/author/affiliation/evidence relations, deterministic mapping, conservative normalization, technical-check status, tenant-local dedup, review/revision and correction. Acceptance: first versus corresponding remains separate, multiple correspondents retained, ambiguous names never auto-merge, accepted records require evidence, heuristic scores never displayed as probabilities.

### EM-010 — Progress, exception handling and resumability (M)

Depends EM-006/009. Finish durable counters, authorized SSE, review/no-contact/blocked/failed outcomes, pause/resume/cancel/retry UX API and reconciliation. Acceptance: unknown total shows truthful progress; interrupted job resumes at checkpoint; all-no-contact can complete; source cap is partial; revoked tenant cannot read a stale stream.

### EM-011 — Results API and safe CSV/XLSX exports (L)

Depends EM-009/010. Implement server-side filters/cursors, result/detail/evidence endpoints, asynchronous export snapshots, role/purpose/source checks, formula-safe serialization, expiry and authenticated downloads. Acceptance: contacts and article outcomes remain distinct; accepted associations only in default contact export; formula payloads safe; cross-tenant/stale/revoked artifact downloads blocked.

### EM-012 — Complete operator and organization UI (L)

Depends EM-002/003/006/009/010/011. Implement document-03 screens, both input modes, job view, evidence drawer, review, exports, sources, usage and organization settings. Acceptance: keyboard-accessible end-to-end flow, all error/empty/partial states, organization-switch cache isolation, no fake data claims, no client-only permissions.

### EM-013 — Usage, fairness and administration hardening (M)

Depends EM-005/010/012. Implement tenant/source shared throttles, fair admission, usage reconciliation, entitlements, branding and operational support metadata. Acceptance: one tenant/source cannot starve all others; retries do not double charge; plan changes cannot relax source/security controls; no payment processor needed.

### EM-014 — Retention, suppression, deletion and audit (L)

Depends EM-009/011/013. Implement staged deletion, generation fences, artifact invalidation, source/privacy suppressions, retention schedules and audited exceptional support grants. Acceptance: deletion during fetch/parse/export never resurrects data; denied downloads remain denied; no PII in routine logs; backup-tombstone replay specified and tested in later restore task.

### EM-015 — Real-source onboarding and connector pilot (L)

Depends EM-004/008/011/014 and documented source permissions. Certify a small set of structurally different sources through document 23. Use real credentials only through secret storage. Acceptance: supported keyword/URL routes, declared query semantics, page caps, field coverage, rate compliance, egress host list, canary and permission references. A missing source license blocks that connector only; continue fixture/other authorized work.

### EM-016 — Held-out benchmark and customer UAT (M)

Depends EM-012/015. Execute document-14 protocol with authorized samples, blinded author-email audit and truthful statistics. Acceptance: measured precision/evidence/source-stratified coverage, operator-time/cost report, security and core UAT gates, explicit limitations. Failed source families remain uncertified; no inflated portfolio-wide score.

### EM-017 — Hosted and dedicated deployment / restore (L)

Depends EM-013/014 and sufficient tested build. Implement reproducible images/config, regional storage/secrets, OIDC, constrained worker networks, upgrade/migration and backup/restore runbooks for both modes. Acceptance: staging deployments, actual restore RPO/RTO, runtime RLS, deletion-tombstone replay, smoke and two-tenant checks; no unapproved production/cloud purchases.

### EM-018 — Release, licensing and commercial readiness (M)

Depends EM-016/017 plus owner/customer decisions. Finalize SBOM/license/security review, support ownership, contractual/source permissions, privacy materials, onboarding/offboarding, release artifacts and signed acceptance. Acceptance: no unresolved release-blocking security defects; no unlicensed dependency/source use; documented supported features/limits; final commercial/visibility/license decisions. Do not auto-publish a public release without owner instruction.

## Post-core extension tasks

EM-EXT-01: bounded OCR adapter and evaluation, after EM-008/016 and dependency review.
EM-EXT-02: approved wider-web/institutional identity enrichment, after EM-015/016 and source-purpose review.
EM-EXT-03 (historical): recurring saved searches and freshness workflow, after EM-013/014.
EM-EXT-03, EM-EXT-04 and EM-EXT-05 are superseded (2026-12-05) by NR-F11 (WP-3.2), Reach (WP-4.x) and Monitor (WP-5.x, WP-6.x) above. Manuscript storage and editorial integration remain deferred.
EM-EXT-04 (historical): governed outreach, provider authentication and suppression, after a separate product/legal gate.
EM-EXT-05 (historical): replaceable AI reply triage and manuscript intake, after EM-EXT-04 and processor/security review.

No extension is part of the first Codex prompt. Exact task dates are intentionally not promised; use measured velocity and source-approval lead times after EM-001.

## Task completion discipline

Update docs/22-implementation-status.md with status, commit/PR, commands/results and gaps. Map delivered requirements to test evidence in document 17. A task is Done only when its acceptance boundary is met; skipped tests, missing external approval and mock-only demonstrations remain explicit. Architectural deviations require an ADR, not silent stack expansion.

### EM-011/012 accepted-results handoff candidate

[Local handoff implementation](72-accepted-selection-handoff.md) connects Review, accepted Contacts and explicit export preview/create. No schema or authority changes; hosted keyboard acceptance and final review remain pending.

### EM-003/006/011/012 retained source-selection local candidate

FR-003/004/023/024/025: [existing registered source workflow](73-retained-source-selection.md).
Catalog-backed keyword choice and current retained-source selection connect planning,
Review, accepted Contacts and immutable exports. Single synthetic source only;
actual hosted acceptance and publication remain pending, with no new acquisition authority.

### EM-005/010/012 connected operator lifecycle acceptance candidate

[Fixture-only lifecycle journey](74-connected-operator-lifecycle.md) connects
existing controls to retained review/export and continuation recovery. No new
runtime policy or migration; hosted acceptance remains pending until executed.

Retained metadata review slice (FR-010/017, EM-007/008/009/012): expose existing
article metadata and citations through the current-authorized read path and
connected review panel. Scope and acceptance are in `docs/78-retained-article-metadata.md`;
no search-filter or reuse semantics, migration or acquisition authority are added.
