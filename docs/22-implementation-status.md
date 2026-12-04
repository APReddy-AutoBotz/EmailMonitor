# 22 — Implementation status and evidence ledger

**Baseline date:** 2026-10-08. **Updated:** 2026-11-14.  
**Product state:** Staging integration candidate on branch `codex/checkpoint-recovered-focus-20261111` (PR #70) encompasses 299 commits across 70 pull requests with synthetic/offline verification through EM-013, candidate work on EM-014/EM-017, and isolated XML prototypes for EM-015. `main` currently hosts the normative design, schema contracts, and documentation baseline. See [Open Access strategic roadmap](25-open-access-strategic-roadmap.md) for target-market production plan.

## Documentation deliverables

Product charter, BRD, PRD, UX specification, architecture, tenant/RBAC design, connector/extraction specification, data model, proposed contracts, job lifecycle, security/privacy, deployment/operations, test benchmark, commercial/onboarding plan, backlog, traceability, ADRs, synthetic fixtures, open access strategic roadmap and Codex handoff are included in this baseline.

The repository documentation validator checks local Markdown targets, JSON syntax, schema/example consistency and requirement traceability as implemented by the script. It does not certify business viability, legal compliance, extraction precision or application security. Final publication verification belongs in the handoff report/commit history.

## Task ledger

| Task | Status | Evidence / next dependency |
|---|---|---|
| EM-001 | VERIFIED IN DRAFT PR | Staged in PR #1 / branch `feat/em-001-scaffold`; clean install/build/smoke and offline fixture harness verified. |
| EM-002 | VERIFIED IN DRAFT PR | Staged in PR #2 / branch `feat/em-002-tenant-foundation`; OIDC boundary, PostgreSQL runtime RLS and multi-tenant authorization verified. |
| EM-003 | VERIFIED IN DRAFT PR | Staged in PR #3 / branch `feat/em-003-source-policy`; source registry, fail-closed policy evaluation and synthetic governance verified. |
| EM-004 | VERIFIED IN DRAFT PR | Staged in PRs #4–#10 / branch `feat/em-004f-protected-transport`; SSRF prevention, synthetic DNS pinning, redirect restrictions and transport isolation verified. |
| EM-005 | VERIFIED IN DRAFT PR | Staged in PR #11 / branch `feat/em-005-durable-offline-jobs`; Celery/RabbitMQ transactional outbox, idempotent lease fencing, pause/cancel verified. |
| EM-006 | VERIFIED IN DRAFT PR | Staged in PR #12 / branch `feat/em-006-offline-discovery`; keyword/URL preflight, article URL deduplication and pagination caps verified. |
| EM-007 | VERIFIED IN DRAFT PR | Staged in PR #13 / branch `feat/em-007-offline-html-extraction`; HTML metadata, author role markers, ordinary tooltip and click-to-reveal verified. |
| EM-008 | VERIFIED IN DRAFT PR | Staged in PR #14 / branch `feat/em-008-offline-pdf-observations`; isolated synthetic PDF parser, standard fonts and layout regions verified without GPL/MuPDF. |
| EM-009 | VERIFIED IN DRAFT PR | Staged in PR #15, #64 / branch `feat/em-009-offline-associations`; deterministic candidate mapping, author-email evidence linking and audited unlink verified. |
| EM-010 | VERIFIED IN DRAFT PR | Staged in PR #16 / branch `feat/em-010-offline-progress`; durable counters, authorized SSE streams, resumable checkpoints and partial completeness verified. |
| EM-011 | VERIFIED IN DRAFT PR | Staged in PR #17, #53 / branch `feat/em-011-offline-results`; cursor pagination, cryptographic evidence digests and formula-safe CSV/XLSX exports verified. |
| EM-012 | VERIFIED IN DRAFT PR | Staged in PR #18 / branch `feat/em-012-offline-operator-ui`; full React/Vite operator SPA, keyboard navigation, evidence drawer and review screens verified. |
| EM-013 | VERIFIED IN DRAFT PR | Staged in PR #19 / branch `feat/em-013-offline-admission`; multi-tenant fair admission, shared throttles and quota enforcement verified. |
| EM-014 | CANDIDATE IN DRAFT PR | Staged in PRs #20, #60, #61; staged deletion, generation fences, contact suppression and audit logging implemented; automated vacuum review pending. |
| EM-015 | PARTIAL PROTOTYPE | Staged in PRs #21–#47; ScienceDirect XML parser and isolated Elsevier sample adapter prototyped; live Open Access connectors (Crossref/OpenAlex/Europe PMC) pending. |
| EM-016 | NOT STARTED | Test benchmark protocol defined in document 14; held-out publisher UAT pending live source connector integration. |
| EM-017 | CANDIDATE IN DRAFT PR | Staged in PRs #48, #51; packaging runbooks, synthetic backup restore exercises and disposable DB tests passing; production container deployment pending. |
| EM-018 | NOT STARTED | Commercial readiness, final license decision, and production release packaging pending PR #70 merge and UAT signoff. |
| OA-001 | VERIFIED IN DRAFT PR | Europe PMC JATS XML full-text gateway, cryptographic response digest and error boundaries verified in PR #71. |
| OA-002 | VERIFIED IN DRAFT PR | Deterministic JATS XML author, correspondence, and institutional affiliation parser verified in PR #71. |
| OA-003 | VERIFIED IN DRAFT PR | OpenAlex REST query planner, work parser, and JATS routing bridge verified in PR #71. |
| OA-004 | VERIFIED IN DRAFT PR | Instantly & Smartlead cold outreach presets, author recency scoring, and GDPR provenance verified in PR #71. |
| OA-005 | VERIFIED IN DRAFT PR | UI outreach export presets, configuration helpers, and filter alignment verified in PR #71. |
| OA-006 | VERIFIED IN DRAFT PR | Crossref REST connector, DOI query planner, and full-text resolver verified in PR #71. |
| OA-007 | VERIFIED IN DRAFT PR | Multi-source scholarly discovery orchestrator & enterprise UI/UX elevation (Navy/Amber, 2-column layout, compact disclosures) verified in PR #71. |
| OA-008 | VERIFIED IN DRAFT PR | bioRxiv & medRxiv pre-print REST connector, query planner, and early-stage manuscript discovery verified in PR #71. |
| OA-009 | VERIFIED IN DRAFT PR | ORCID ISO 7064 MOD 11-2 researcher checksum verification and institutional profile disambiguation verified in PR #71. |
| OA-010 | VERIFIED IN DRAFT PR | Medical Subject Headings (MeSH) descriptor mapping, Boolean query generation, and journal exclusion filters verified in PR #71. |
| OA-011 | VERIFIED IN DRAFT PR | Interactive Open Access discovery and cold outreach export API endpoints (`/open-access/discover`, `/open-access/export`) verified in PR #71. |
| OA-012 | LOCAL CANDIDATE | Integrity correction of the OA pipeline: own-article full text only, no defaulted DOI/year/ORCID/role, JATS v2 parser (ordered text, association basis, entity refusal), deterministic IDs, per-work outcomes, suppression. Branch `feat/oa-truthful-pipeline`; see [document 88](88-open-access-pipeline.md). Offline only. |
| OA-013 | LOCAL CANDIDATE | Europe PMC `/search` planner/parser and fixture gateway (keyword and exact-DOI lookup to PMCID). No live transport; see [document 88](88-open-access-pipeline.md). |
| OA-014 | LOCAL CANDIDATE | Publisher landing-page parser for supplied HTML (Highwire/DC/PRISM meta, correspondence-block mailto, chrome/hidden/script exclusion, obfuscated addresses counted not decoded). See [document 88](88-open-access-pipeline.md). |
| OA-015 | LOCAL CANDIDATE | Text-layer PDF correspondence parser (pypdf, page/char ceilings, encrypted/image-only outcomes, grouped/wrapped addresses counted not expanded). In-process in preview only; production needs the EM-008 isolated worker. |
| OA-016 | LOCAL CANDIDATE | Single-document intake (sniff PDF/JATS/HTML) with the shared contact builder, suppression and exports; preview `POST .../open-access/documents` raw-body endpoint. |
| OA-017 | LOCAL CANDIDATE | Researcher-level rollup: address grouping, valid-ORCID linking only, conflict flags, observed-year activity, affiliation change; researchers CSV and preview endpoint. |
| OA-018 | LOCAL CANDIDATE | Role/functional mailbox detection (`info@`, `noreply@`, `*-lab@`) as a `needs_review` reason. |
| OA-019 | LOCAL CANDIDATE | Export presets (Instantly, Smartlead, Lemlist, HubSpot, evidence audit) with per-row withholding of formula-unsafe rows and row-count headers. |
| OA-020 | LOCAL CANDIDATE | Operator "Open Access" screen: fixture search with per-work outcomes and evidence drawer, document upload, researcher list, preset CSV downloads with withheld-row counts; capability-gated. Verified in the browser against the preview server (no console errors). |
| OA-021 | LOCAL CANDIDATE | `source="all"`: Europe PMC + OpenAlex + Crossref merged, deduplicated by PMCID then DOI (each article read once, `found_in` recorded); per-source failures reported in `source_errors`; declared license URL classified (`cc-by`, `cc-by-nc-nd`, …, `unknown`). |
| OA-022 | LOCAL CANDIDATE | Generated JSON Schemas + synthetic examples for OA discovery, document extraction and researcher responses (`contracts/oa-*.schema.json`), registered in the docs validator; `test_oa_contracts.py` fails on model/fixture drift. |
| OA-023 | LOCAL CANDIDATE | `association_strength` (structural / labelled / none) on every contact and a minimum-strength filter for outreach exports (API + UI). |
| OA-024 | LOCAL CANDIDATE | Offline batch CLI (`python -m emailmonitor.discovery.batch_intake`) over a folder of PDFs/JATS/pages to one preset CSV, with per-file failure isolation and no-overwrite. |
| OA-025 | LOCAL CANDIDATE | Seeded fuzz invariants (literal addresses, grounded attribution) and a 13-document synthetic association benchmark with zero-tolerance test for wrong-person/invented addresses; not a real-world precision measurement. |
| OA-026 | LOCAL CANDIDATE | Owner decision 2026-11-19 "allow but flag": every contact carries its article's `license_category` (JATS and API sources; supplied HTML/PDF stay `unknown`), `license_unknown` / `license_not_creative_commons` are informational reasons that never change eligibility, and every outreach/evidence preset has a licence column. Contracts regenerated. Owner decisions on live sources, polite-pool identity and the service package cap recorded in documents 19, 89 and 90; no live transport implemented. | `test_researchers_and_exports.py` (licence flag and preset columns); OA suites pass locally |
| OA-027 | PARTIAL | Europe PMC live connector, offline-tested only: `classify_url` accepts the typed search planner's exact query grammar on `www.ebi.ac.uk` only (closed names/order/values, canonical encoding); `sources/europepmc_live.py` requests only planner URLs through an injected `ProtectedTransport` port (no HTTP client in the connector), needs a bounded `LiveSourceApproval`, applies a 5 s/concurrency-1 per-source throttle, backs off on 429/503 (Retry-After clamped to [policy interval, 1 h]) and stops on 401/403 without retry; `discovery/openaccess_live.py` enables Europe PMC only, so other sources answer `source_not_enabled` instead of fixtures. **Not done:** production protected transport (EM-004), durable cross-worker throttle (EM-013), tenant-scoped persisted policy record and per-tenant flag, live calls. Nothing in the repository can reach Europe PMC. | `test_europepmc_live.py` (50 passed locally: grammar, replay equivalence with the fixture path, body links never requested, throttle, back-off, stop, approval bounds, source isolation) |
| OA-028 | LOCAL CANDIDATE | Owner-delegated decisions 2026-11-21: Europe PMC `LiveApiLimits` (concurrency 1, ≥1 s, separate from the unchanged 5 s fixture `Limits`), throttle floor that can be raised but not lowered, `raw_retention_hours` fixed at 0 in the approval record; merge target, database approach and production-transport blocker recorded in document 19. No live transport. | `test_europepmc_live.py` (52 passed locally) |
| OA-029 | LOCAL CANDIDATE | Open Access JATS fixtures persist through the existing durable path (execution item, observation, association batch, human review, results/export) under migration `0027_open_access_fixture` (forward-only). Each article is parsed in the network-none sandbox through a separate JATS command and admitted by a `jats_xml` guard branch tied to a registered digest and Europe PMC provenance. There is no automatic acceptance, no stored cross-tenant contact id and no retained reuse. Reviewed contacts and exports carry the article licence class for these rows. **Not done:** keyword-search persistence, separate Europe PMC catalog source. | `test_oa_persistence_tenant.py` against disposable PostgreSQL 17.11 (26 passed, 1 skipped locally: the real-container test runs in CI); 12 related tenant suites 202 passed locally; CI backend, outcome_sql and capacity_sql pass on `0d07425` |
| OA-030 | LOCAL CANDIDATE | Europe PMC is its own fixture-only `europe-pmc` catalog source under migration `0028_europe_pmc_source` (forward-only; fixture host only, no live host or grant). The Open Access registry moved to it; 0027-era synthetic rows stay valid. Job- and article-scoped fences take the source from the row; results and exports are scoped to one source per request (default `synthetic-publisher`, unchanged output); a `europe-pmc` source suppression fences only Europe PMC jobs. Planning chooses the source server-side and refuses a contradicting client `source_id`. **Not done:** live Europe PMC wiring (document 90), the empty-source filter label (product decision), per-source narrowing of a `synthetic-publisher` suppression. | `test_europe_pmc_source_tenant.py` and `test_oa_persistence_tenant.py` against disposable PostgreSQL 17.11 (all passed locally, 1 container test skipped); local tenant/regression run 377 passed (failures were a Windows-only packaging probe and pins fixed in later commits); CI on `ff750b7`: all tests pass, backend/scaffold refused only by the stack-wide partition gate (5 skips, same on PR #75) |
| EM-EXT-01–05 | DEFERRED | Post-core extensions (OCR adapter, institutional enrichment, recurring searches, direct outreach). |

## What has been done vs what remains

- **Done in Draft Staging:** Complete modular FastAPI backend and React/Vite frontend implemented across 299 commits and 70 PRs. Core isolation, durability, extraction, and operator workflows pass synthetic/offline CI.
- **Pending Merge:** Resolving isolated Chromium headless CI runner flakiness before merging PR #70 into `main`.
- **Pending for Open Access Production:** Real-world Open Access API connectors (OpenAlex, Europe PMC JATS XML, Crossref), author recency scoring, deliverability checks, and cold outreach export presets.

## How implementers update this ledger

For each task add: state (Ready/In progress/Blocked/Partial/Done), PR and commit, implementation boundary, exact commands and observed results, relevant requirement/test IDs, migrations, remaining gaps and next ready task. Link to sanitized reports; keep real data and signed source/customer agreements outside this public repository.

Do not compute an arbitrary project completion percentage from number of documents or files. Report accepted task/milestone completion and pending critical gates instead.
