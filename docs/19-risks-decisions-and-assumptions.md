# 19 — Risks, decisions and assumptions register

**Baseline:** 2026-10-08. The core can be implemented offline without resolving every production decision.

## Established user requirements

EmailMonitor repository; keyword + selected publisher/source or URL input; automated result-by-result/article/PDF inspection; author/email/affiliation/evidence extraction; many customer organizations; GitHub documentation first, Codex implementation afterward. Downstream outreach/AI/manuscript workflows are later. The repository push is authorized; it is not authorization to crawl publishers, send emails, purchase services or change account/repository settings.

## Design decisions supplied by this pack

| ID | Decision | Rationale / change control |
|---|---|---|
| D-01 | Extraction-first modular monolith with separate workers | Limit initial complexity; ADR-0001 |
| D-02 | Tenant isolation from first persistent implementation | Multi-customer requirement; ADR-0002 |
| D-03 | Hosted and dedicated profiles share one codebase | Reuse and supportability; ADR-0002 |
| D-04 | Bounded approved traversal, explicit unknown/partial outcomes | Honest coverage and safe scope; ADR-0003 |
| D-05 | Evidence-backed observations, not guessed emails/probabilities | Identity reliability; ADR-0003 |
| D-06 | PostgreSQL outbox/leases with at-least-once transport | Recovery/idempotency; ADR-0004 |
| D-07 | No external AI dependency in core | Avoid early vendor/data-flow lock-in; ADR-0005 |
| D-08 | Dependency-license review and no automatic public license grant | Commercial distribution requires deliberate terms; ADR-0005 |
| D-09 | Public repository visibility remains unchanged | User selected this destination; no unrelated setting changes |

These are proposed architecture defaults for implementation. Changes require a reviewed ADR and aligned contracts/tests, not a hidden customer-specific fork.

## Risk register

| ID | Risk | Mitigation | Gate / owner role |
|---|---|---|---|
| R-01 | Source terms do not permit intended commercial extraction | Source/route/purpose approval; licensed API or narrower scope | Before live collection; data steward/legal |
| R-02 | Contact-tool/list rules apply even without sending | Product/jurisdiction review at onboarding, not only campaign time | Before sale/processing; owner/legal |
| R-03 | Wrong author-email associations | Explicit evidence, separate author roles, review, blinded audit | EM-009/016; engineering/QA |
| R-04 | Publisher layout/access changes | Versioned connectors, structural checks, canaries, kill switch | EM-015; connector owner |
| R-05 | Low permitted-source coverage | Pilot by source and use case; report unresolved; price realistic scope | EM-016; product owner |
| R-06 | Tenant leakage | RLS, composite FKs, API/worker/storage tests | Every release; security |
| R-07 | SSRF or hostile browser/PDF content | Enforced egress and parser isolation, limits | EM-004/008; security |
| R-08 | High browser/license/support costs | Metered units, adaptive route order, source qualification | Commercial pilot; operations |
| R-09 | Deletion undone by queued task or backup restore | Tombstones/generations, artifact revocation, replay | EM-014/017; engineering |
| R-10 | Unsupported/incompatible dependency licensing | Exact-version SBOM/license review; parser adapter | EM-001/018; engineering/legal |
| R-11 | Fake completion/benchmarks from AI coding | Evidence-based status, one task per PR, actual command outputs | Every task; reviewer |
| R-12 | Vendor lock-in / confidential data sent to AI | Core without AI, replaceable later adapter, processor gate | Future AI release; owner/security |
| R-13 | Public docs/code conflict with commercial confidentiality | No private info in repo; owner decides future visibility/license | Before proprietary implementation/distribution |
| R-14 | Source counts falsely imply completeness | Separate reported/discovered totals; stop reasons | EM-006/010; QA |
| R-15 | Solo-maintainer support load | Narrow initial sources, explicit support scope, reusable configs | Before paid production; owner |

## Assumptions to validate

A-01: named professional contacts can be processed for a customer-approved purpose on at least a useful subset of sources. Not established for every website.
A-02: initial sources have sufficiently stable/authorized HTML/API/PDF routes. Not yet benchmarked.
A-03: the selected stack can meet control-plane targets on a modest pilot environment. Exact resources and versions not yet measured.
A-04: customers will pay for source quality, evidence and workflow productivity beyond generic email tools. No price validation yet.
A-05: a hosted regional cell plus dedicated profile meets early customer needs; strict isolated-database-per-tenant can be added when contractually needed.
A-06: optional organization branding is useful; white-label/resale rights are not automatically granted.

## Open decisions and safe defaults

| Decision | Needed by | Default while unresolved |
|---|---|---|
| Legal entity, software license and repository confidentiality | EM-018 / before proprietary release | No license grant or visibility change |
| Initial real sources and commercial/API permissions | EM-015 | Synthetic fixtures only |
| Customer data-processing purpose/regions/rights | Real-data pilot | No live contact collection |
| Hosting provider and paid infrastructure | EM-017 | Local isolated development; no purchases |
| OIDC provider and customer domain | EM-002 staging | Test-only provider; production rejects it |
| Exact language/dependency/container versions | EM-001 | Verify supported stable matrix and licenses |
| PDF/OCR parser license choice | EM-008 / OCR extension | Reviewed text parser; OCR off |
| Quotas, retention and support contract | Pilot onboarding | Conservative proposals in document 21 |
| AI vendor / Jev credentials / pricing | EM-EXT-05 | AI off; no assumed vendor SLA |
| Sending countries, provider, templates and mailboxes | EM-EXT-04 | Sending off |

Do not ask the product owner to reapprove already specified core input modes or multi-organization scope. Surface only actual implementation/production blockers; continue independent offline work.

## EM-002 offline privilege separation decision

The authentication verifier and tenant SQL runtime are separate database principals and pools. Only the verifier principal may execute login-flow/session-creation functions; tenant runtime has no role-membership or SET ROLE path to it or the owner. This corrects the initial unshipped shared-role grant identified in independent review. Defensive catalog checks and normal synthetic login regressions cover the correction. A verifier-process compromise and production credential/process isolation remain staging security-review requirements; the test-only single-process assembly is not a deployment certification. No external authentication grant or production role was created.

## Approved synthetic browser profile scope (2026-10-11)

The project owner approved a temporary per-container browser security profile for synthetic CI only. The current official Moby default is preserved with two extra argument-unfiltered allow blocks for clone/setns/unshare and separately approved chroot for one controlled attempt; it does not prove flags are confined to user-namespace creation or chroot attempts confined to a particular pathname/process. The chroot exception expands syscall surface; kernel namespace-capability/path/LSM checks remain. No added capabilities, privileged mode, host networking/security changes, secret/host socket mounts, root browser or no-sandbox fallback. Actual sandbox support is an acceptance dependency, not assumed from configuration. Full EM004 stays partial and live/production remain disabled. Browser/base-image SBOM/license/vulnerability gates and Playwright's bundled proxy-agent-negotiate missing MIT text remain release limitations.


## EM-014 bounded lifecycle interpretation

Synthetic contact/domain privacy matching is conservative ASCII case-folded matching, never identity dedup. Matching content fences a whole job and invalidates all tenant exports; withdrawal cannot restore old content. Existing-member support contexts provide audited metadata only, with current authority and max4h expiry; external support grants are unsupported. Raw retention is only an archive ceiling because no raw archive exists. Content-free root/accounting/tombstones remain for idempotence/restore; real backup expiry/restore/legal holds require EM-017 and separate decisions. These limits are documented rather than represented as full production compliance.


EM-014's scoped synthetic foundation is independently VERIFIED IN DRAFT at73a1043f/tree73dea867:1386/no-skip application, controlled14 and actual UI/browser/parser/docs. [Exact evidence](../reports/em014-validation.md) retains one alias-batch_id warning and historical/intermittent causes; source review and passing samples do not close EM-WARN-01 or establish production reliability/compliance. Current isolation/cap/deadline assertions were not widened to obtain acceptance. Real-source onboarding remains blocked on concrete publisher selection and genuine permission/access/usage/retention/certification inputs; no credential or production authorization is inferred.


EM-017a restore-profile limitation: the independent partial task permits a quiesced same-version synthetic restore with existing job/policy anchors and current privacy/same-version revocation replay. It must refuse unrepresented post-backup jobs, policy versions, changed authentication/support/control state or accounting instead of silently rolling authority or settlement backward. Private digests/keys/archives remain inside the disposable exercise. This does not provide arbitrary point-in-time recovery, production RPO/RTO, real-data erasure or staging infrastructure; those remain actual EM-017 acceptance work. EM-WARN-01 stays historical/open.

EM-017b packaging limitation: the fixture-free metadata image is an engineering prerequisite, not the assembled extraction runtime. Two deterministic source archives and image-content manifests do not establish bit-identical OCI exports, signed provenance, whole-image attribution/security certification, commercial licensing or deployment readiness. Existing base/locks are reused; no new dependency or customer data is introduced. Actual two-build/network-none CI evidence is required; pure helpers and a retry passing an intermittent UI timeout do not close broader runtime or reliability gaps.

Closed service restore candidate: existing principal/delegation revocation may be
replayed only under the narrow [service seal contract](67-closed-service-authority-restore.md).
Broader principal history, new authority or business transactions refuse. The target
never opens; SQL role-behavior probes are distinct from login authentication and
serving recovery. Quiescence is a fixture-owned prerequisite, not something a
repeatable-read snapshot alone proves.

### 2026-10-23 — Bounded retained article filter decision

Use exact retained `(job_id,item_id)` identity, not URL/DOI equivalence. Candidate
presence is a three-way retained-observation classification and filters only
article outcomes. Do not equate empty Contacts, rejected associations or execution
status with complete negative extraction. Resolve continuation source evidence
through the original batch and exact inherited chain. Preserve the legacy outcome
row shape and omitted default keys. Owner-private exact-export revalidation may
inspect captured source/child authority only behind existing export permission;
it must never broaden shared service visibility or invent membership. Fixed bounds
and current privacy/retention remain mandatory; see [document 69](69-retained-article-filters.md).

### Receipt concurrency proof limit

Controlled SQL reproduction established publisher receipt/worker authority self-contention. Candidate 0017 uses a shared job lock for receipts only. Existing extraction jobs leave `jobs.source_id` null, so the unchanged permission fence does not acquire source/policy locks via that field; both original and candidate reproduce this limitation. No source-authority repair is included. Full disabling/revocation/deletion linearization remains a proof gate before publication.

### Delegated date, reuse and unlink defaults

The selected conservative product semantics and current implementation limits are recorded in `docs/82-evidence-date-reuse-decisions.md`. In particular, the existing generic HTML `time` parser label does not itself prove an explicit source publication-date declaration, and the current search fixture cannot apply date filtering. Do not infer complete filter support from an accepted request shape.

ScienceDirect's general quota page lists 200 results per page, while its V2 migration guide specifies 10, 25, 50 or 100. The inactive request description uses the narrower V2 set and refuses a page crossing 6,000 results. Publication-year range endpoint inclusivity and journal/book title matching remain unspecified. Provider-native search terms cannot satisfy the product's day-inclusive or exact-journal filters. Applicable retention/contact rights remain unestablished; see [source filter contract](85-source-filter-contract.md).

### 2026-11-14 — Open Access preview pipeline integrity correction

The OA-006…OA-011 preview orchestrator attached one fixture article's authors and addresses to unrelated Crossref/bioRxiv works, used a fixed PMCID for any keyword, and stamped a fixed ORCID, DOI and year on contacts. Under the evidence-mandatory invariant this is fabricated contact evidence. The safer bounded interpretation was implemented (OA-012): a work yields contacts only from its own full text; unknown metadata stays unknown; ORCID requires an in-article declaration on that author with a valid check digit; a contrib email does not assert correspondence. Tests that encoded the old behavior were replaced. Fixture addresses on real institutional domains were moved to reserved `.example` domains. See [document 88](88-open-access-pipeline.md).

Open decision (owner): which OA APIs may be called live, with what contact identity, rate limits and retention. Safe default: none; fixtures only. Decided 2026-11-19/21 (see below): Europe PMC approved, OpenAlex deferred, Europe PMC limit 1 request/s with concurrency 1, raw full-text retention 0 hours.

### 2026-11-14 — Service package entry cap

The authored-source service package shared the metadata package's 256-entry cap while already holding about 254 entries (every tracked backend module, contracts, migrations, notices, web assets and the fixed fixture corpus). The first Open Access module pushed it over, and since `a0f49c7` the `backend` and `installed-operator` CI gates failed in preparation with `package_cap_refused` before running any test. The service package now has its own explicit cap (`SERVICE_MAX_FILES = 384`, `scripts/packaging/service_artifacts.py`), passed explicitly to `archive`/`materialize` for that package only. The 16 MB byte cap, path grammar, digest and inventory-equality checks, and the metadata/XML package caps are unchanged. Owner review requested; a smaller cap would require excluding preview-only modules from the service package. **Accepted by the owner on 2026-11-19.** On 2026-12-09 the package reached 383 of 384 entries after the Reach and Monitor work. A raise to 512 was proposed, with the byte cap and all other checks unchanged. **Accepted by the owner on 2026-12-10** (decision card in the project thread).

### 2026-11-19 — Owner decisions on Open Access sources

The owner accepted the following on 2026-11-19 (recommendations presented from documents 89 and 90):

1. **Europe PMC** is the first and only source approved for live access, for the stated purpose. Approval is a decision, not an implementation: no live transport exists yet, and the source still needs a source-policy record, the production egress path and the per-tenant flag described in [document 90](90-open-access-live-transport-design.md). Until those land, fixtures remain the only data path.
2. **OpenAlex is deferred.** It now needs an API key and a usage budget; no key or budget is approved, so it stays fixture-only.
3. **Crossref polite pool** will use an owner-chosen role mailbox (not a personal address), injected through configuration and never committed. No address has been supplied, so Crossref stays fixture-only until it is.
4. **Licence stance: allow but flag.** Contacts from articles whose licence is not Creative Commons/public domain (`other`) or cannot be determined (`unknown`) are kept, carry an informational eligibility reason (`license_not_creative_commons` / `license_unknown`) and show the licence class in every export. The flag never changes eligibility. Operator-supplied HTML and PDF documents carry no machine-readable licence and are reported `unknown` (OA-026).
5. **Service package cap of 384 entries** is accepted as recorded above. The raise to 512 entries was accepted on 2026-12-10.

bioRxiv/medRxiv received no approval and stays fixture-only. Throttles in document 89 remained proposals until the 2026-11-21 decision below; the 5-second fixture-policy floor still applies to every source other than Europe PMC.

### 2026-11-19 — Europe PMC connector boundary (OA-027)

`classify_url` gained a second typed query grammar (after Elsevier `view=FULL`): the Europe PMC search URL produced by `EuropePmcSearchRequest.plan_url()`, on host `www.ebi.ac.uk` and path `/europepmc/webservices/rest/search` only, with the five parameters in fixed order, fixed `format=json`/`resultType=lite`, `pageSize` 1–100, a bounded cursor alphabet, and canonical re-encoding. Queries on any other host or path are still refused (`url_scope_denied`). The grammar is request syntax, not permission; the host must still be in the caller's allowed set.

The connector has no network code; it requires an injected protected transport, and none exists for production. Known limits, recorded rather than worked around: the throttle is process-local (one live worker per source until EM-013); the approval record is in memory (the durable tenant-scoped policy record and per-tenant flag belong to the persistence slice); long keyword queries whose encoded URL exceeds 2 048 bytes are refused rather than truncated; in the Europe-PMC-only composition, a bare DOI routed by `auto` to Crossref is refused (`source_not_enabled`) rather than re-routed.

### 2026-11-21 — Owner-delegated decisions: limits, retention, merge target, database

On 2026-11-21 the owner confirmed raw full-text retention and the Crossref role-mailbox approach, and delegated the merge target and rate limits to engineering judgement (explicitly allowing faster Europe PMC limits). Decisions taken:

1. **Europe PMC rate limit (ADR).** Concurrency 1 and at most **one request per second** (`EUROPE_PMC_MIN_INTERVAL_SECONDS = 1.0`, `sources/europepmc_live.LiveApiLimits`). Europe PMC publishes no per-second figure; the ~10 requests/s cited by third parties is unverified, so 1/s is a tenth of it and below the 2/s proposed in document 89. A 100-article keyword run is about 101 requests, roughly 1.7 minutes. 429/503 back-off and 401/403 stop rules are unchanged. The fixture-policy `Limits` (5 s floor) is deliberately not loosened; it still governs every other source. Raising the Europe PMC rate later needs a new entry here and evidence of the provider's limit.
2. **Raw full-text retention: 0 hours** (confirmed by the owner). Enforced in the approval record type (`raw_retention_hours: Literal[0]`); only evidence excerpts and SHA-256 digests survive parsing.
3. **Crossref polite pool:** role mailbox approach confirmed; the address is supplied through configuration when Crossref is enabled. Crossref stays fixture-only until then.
4. **Merge target.** PR #72 keeps `feat/open-access-connectors` (PR #71) as its base. The branches form a stack (`main` ← #69 staging integration ← #70 ← #71 ← #72); `feat/open-access-connectors` is 310 commits ahead of `main`, so retargeting #72 to `main` or #70 would pull unrelated unreviewed work into its review. Merge order: #72 into #71 after review, then the existing stack. PR #69 currently conflicts with `main`; resolving it is the stack owner's integration task, not part of the Open Access work.
5. **Database for the persistence slice.** Tests require a dedicated disposable PostgreSQL 17.11 with synthetic data (document 26); CI already uses the pinned `postgres:17.11-bookworm` image. A local disposable container of that image is the preferred development database. A customer or shared database must not be used for tests (the suites create roles, own and drop tables). An owner-provided database is relevant for deployment, with its own runtime non-owner role.

### 2026-11-21 — Production transport is blocked on deployment egress

The Europe PMC connector (OA-027) needs a production protected transport. Document 50 records that a reviewed live DNS/egress composition does not exist (the test resolver refuses recursion/CNAME), and document 11 requires network-level egress enforcement (firewall or egress proxy) in addition to in-process checks. An in-process socket path alone would not meet that control, so none was added. Needed before it can be built: the deployment target (where the worker runs) and its egress mechanism; then a transport that resolves through the approved resolver, pins a public address, verifies TLS, refuses off-host redirects, supports chunked framing, and is tested against a local TLS fixture plus a deployment egress test.

### 2026-11-21 — Open Access persistence (OA-029)

* **Provenance labelling (option A).** Persisted Open Access rows carry `source_id='synthetic-publisher'`, because every source CHECK and fence in the schema is pinned to that fixture source. The bytes are committed synthetic fixtures served from the synthetic host, so the label is accurate for this offline slice. The Europe PMC origin is recorded in each observation (`full_text_provider`, `canonical_url`). Before any live Europe PMC use, a separate catalog source (option B) is required, with its own migration of those CHECKs and fences.
* **Rollback.** Migration `0027_open_access_fixture` is forward-only: downgrade raises. Rows written under the widened URL CHECKs block any later narrowing, so repair means a later migration or a controlled restore.
* **Reviewed parser modules left untouched.** `xml_channel.py`, `xml_protocol.py` and `xml_worker.py` are pinned by hash in the private affiliation diagnostic workflow. The JATS sandbox therefore uses its own protocol, worker and channel inside the same image and profile, instead of changing those files.
* **Licence flag in reviewed exports.** The owner decision of 2026-11-19 ("allow but flag") now also holds for persisted results: reviewed Open Access contacts carry `license_category`, and exports containing them gain an "Article licence" column. Exports without Open Access rows keep their exact earlier layout. The flag never changes review or eligibility.
* **No cross-tenant contact identifier.** The in-memory `oa-<sha>` id is a tenant-independent hash of an address and is never stored; persisted records use the existing tenant-scoped identifiers.

### 2026-11-28 — Europe PMC as its own fixture-only source (OA-030)

Implements document 92 (owner-approved option B). Decisions taken during implementation, all the safer bounded reading:

* **Scope wider than the document 92 inventory.** That inventory listed the 16 functions containing the `'synthetic-publisher'` literal. Twenty-one more carried the source implicitly (`results_fence(p_org)`, `export_entitlement_fence(p_org)`, `privacy_source_allowed(p_org)`, the `execution_runs.source_id` default, and `lifecycle_suppress`, which tombstoned every job for any source suppression). Leaving them would have let a synthetic policy gate Europe PMC exports and made Europe PMC rows unreadable for a Europe-PMC-only tenant, contradicting decision 2. They were changed with the same count-checked method; the list is in document 92.
* **Null results/export source means the default source.** `result_contacts` and `result_outcomes_filtered` used to treat a null `source_id` as "no filter". They now treat it as `synthetic-publisher`, so no request mixes sources. With only synthetic rows (every database before 0028) the output is identical.
* **Suppression.** A `europe-pmc` source suppression fences and hides Europe PMC jobs, results and exports only (it still invalidates every existing export, as every suppression kind does). A `synthetic-publisher` suppression stays tenant-wide, as before 0028: the one-argument checks in `guard_job`, `privacy_payload_allowed`, `network_entitlement_allowed` and `service_read_source` were not changed. That is over-restrictive, never permissive; narrowing it is a follow-up.
* **UI label.** The results/export source filter keeps the label "All currently authorized sources" for an empty selection, which now means the default synthetic source. Changing the text would move the operator-UI pixel baselines; it needs a product decision.
* **Rollback.** `0028_europe_pmc_source` is forward-only (downgrade raises). Rows written with `source_id='europe-pmc'` under the widened CHECKs block narrowing them again, and the moved registry means a code rollback to 0027-era Python would plan Open Access under a source whose registry is empty (refused, not mislabelled). Repair is a later forward migration or a controlled restore.

### 2026-11-28 — Transport cleanup tolerates address-lifetime countdown (owner decision)

The transport and installed-operator harnesses compared host network snapshots exactly. Hosted runners now carry addresses with finite lifetimes, which count down between the start and end of a test, so cleanup failed on every run (`baseline_cleanup`, "Preexisting host interfaces changed"). Evidence: `reports/ci-runner-failures-2026-11-22.md`.

On 2026-11-28 the owner approved one narrow rule. Two snapshots count as unchanged when every interface, address, flag, field, route, rule and their order are identical, and the only differences are `valid_life_time` / `preferred_life_time` values that decreased while staying above zero. Increases, reaching zero, switching to or from infinite, type changes and every other difference still fail. An error while comparing also fails. Implementation: `scripts/isolation/transport_host.py` (`lifetime_countdown_only`, `host_unchanged`); the diagnostic receipt is still printed for every difference. Tests: `test_transport_cleanup_contract.py`.


### 2026-12-05 — Revised scope: Find, Reach and Monitor (owner decisions)

The owner's answers of 2026-12-05 are recorded in [document 93](93-revised-scope-and-requirements.md); the build sequence is [document 94](94-build-plan-claude-code.md). Decisions:

1. **Scope.** The product has three modules: Find (extraction, built first), Reach (governed sending) and Monitor (inbox triage and dashboards). Reach and Monitor replace the deferred EM-EXT-04/05; EM-EXT-03 (saved searches) becomes NR-F11. This supersedes the "autonomous email sending" non-goal in [document 00](00-product-charter.md), the sending block in AGENTS.md and the deferral in [document 18](18-future-outreach-and-ai.md).
2. **Publisher pages and PDFs.** Following the DOI landing page and article PDF is in scope on approved publisher hosts only (NR-F05, NR-F06). This removes that non-goal from [document 90](90-open-access-live-transport-design.md).
3. **Production transport.** The 2026-11-21 blocker ("Production transport is blocked on deployment egress") will be closed by a Docker Compose deployment in which application containers have only an internal network and a single allowlisting egress proxy reaches the internet (document 94 WP-1.1/WP-1.2). The in-process checks of EM-004 stay. Until WP-1.2 is reviewed the blocker remains open and nothing live is reachable.
4. **Trunk.** `main` is fast-forwarded to the newest stacked branch (`feat/oa-030-europe-pmc-source`) once the owner approves the push (decision D1); afterwards each work package is a short branch off `main`. This replaces the stacked-PR merge order in decision 4 of 2026-11-21.
5. **Unchanged and still binding:** no guessed or generated email addresses; evidence for every extracted address; no bypass of CAPTCHA, login, paywall or robots restrictions; no IP, identity or mailbox rotation; tenant isolation tested with two tenants; untrusted content can never trigger network access, code or sending.
6. **Safe defaults for open decisions D1–D7** (document 93 section 10): no push to `main` before approval; no publisher host fetched outside an owner-approved list; corresponding author only; sources needing keys or a contact identity stay off; self-hosted / own Google app only; sending limited to seed addresses; no distribution licence.

NR-D01–D03 (deployment and operation) are now defined in [document 93](93-revised-scope-and-requirements.md) section 3a.

### 2026-12-05 — Compose deployment and egress proxy (WP-1.1)

* **Proxy.** Squid 6.14 (`ubuntu/squid` image, pinned by digest; since WP-1.4 Squid 7.7 from the stable image `ubuntu/squid:7.2-26.04_stable`) as an HTTPS-only CONNECT proxy with an exact-name allowlist and a post-resolution address denylist; rules and evidence in [document 95](95-compose-deployment-runbook.md). Squid is GPL-2.0; it runs as an unmodified upstream image and is not built or shipped by this repository. Shipping it in a self-host package is a WP-7.1 licence item (D7).
* **Least privilege.** The proxy runs as the image's `proxy` user (uid 13) with no capabilities and a read-only root filesystem; application containers run as uid 65532, read-only, no capabilities, no new privileges.
* **Allowlist provenance.** Hosts come from connector code for owner-approved sources plus an owner-maintained publisher host file (empty until D2). A source id without connector hosts is refused by the generator.
* **API and web not composed.** The service runtime accepts only the test loopback profile; production configuration fails closed (document 66). WP-1.1 keeps that guard and leaves the production runtime configuration as a separate change, so the Compose stack today provides the network boundary, data services and application containers for command runs.

### 2026-12-05 — Production transport through the egress proxy (WP-1.2); blocker of 2026-11-21 closed

The 2026-11-21 entry "Production transport is blocked on deployment egress" is closed by this design:

* **Network control** is the Compose egress proxy (WP-1.1, [document 95](95-compose-deployment-runbook.md)): application containers have no route out; the proxy allows only HTTPS CONNECT to exact allowlisted names and refuses names that resolve to private, loopback, link-local or metadata addresses. This is the network-level egress control required by document 11.
* **In-process control** is `fetching/egress.EgressProxyTransport`, the production implementation of the `ProtectedTransport` port: the URL must be a classified `SafeURL` whose host is in the transport's approved host set (refused before any socket otherwise); one CONNECT tunnel per request with the origin certificate verified end to end (the proxy cannot read or alter the exchange); no redirects followed; header size, declared and actual body size (identity and chunked), and a 60 s per-request deadline bounded; compressed bodies refused; media type checked per operation; proxy address from deployment configuration only (environment `HTTPS_PROXY` ignored); no cookies or credentials sent.
* **DNS pinning moves to the proxy.** The test-only `SnapshotResolver`/`ProtectedGateway` path (document 50) resolves and pins addresses in process. With a CONNECT proxy, name resolution happens in the proxy, which checks the resolved addresses (R5) and dials the address it checked. The in-process resolver remains for the test-only provider paths; it is not used by the live transport.
* **Live finding (WP-1.3 run, 2026-12-05).** 4 of 101 Europe PMC requests failed: the origin sent no reply within 60 s, so the proxy's `read_timeout` (60 s) closed the tunnel or the transport's 60 s deadline fired first (proxy log: those tunnels carried only the 7,603-byte TLS handshake and request). The transport failed closed and the articles were reported as failed, but it labelled the cases `egress_response_framing_denied` and `egress_connection_denied`. Fixed: a timeout is `egress_deadline_exceeded`, a close before any reply is `egress_no_response`, a body cut short is `egress_response_truncated`; framing errors keep their own reason. The real responses for those articles, captured again, parse correctly. Both time limits stay at 60 s; raising them is a tuning choice left open.
* **Scope.** Composition exists for Europe PMC only (`europe_pmc_transport`). Other sources need their own owner approval and allowlist entry.

### 2026-12-05 — Live Europe PMC run for one tenant (WP-1.3)

* **Owner approval.** Live Europe PMC only, one tenant flag, keyword "myocardial infarction", last 24 months; the XLSX stays on the owner's PC (owner instruction for Phase 1). Connector approval reference: owner decision 2026-11-19.
* **Flag lives in deployment configuration.** `EM_LIVE_EUROPE_PMC_TENANTS` lists tenant ids; there is no database flag yet. `Settings.live_sources_enabled` stays fail-closed and untouched; the live run is a separate command, not the service runtime.
* **Window by first publication date.** `FIRST_PDATE:[today − N months TO today]` in the Europe PMC query. Keywords with `( ) [ ] :` are refused so the clause cannot be escaped.
* **Single page.** One search page (≤100 results) per run. Paging through the whole window is later work (WP-2.2 merges and orders results across sources).
* **No persistence.** Results go to the workbook only. Wiring live runs into the durable job, review and history path is later work (WP-3.x).

### 2026-12-05 — Production service profile: design first (WP-1.4 item 3)

* **Owner choice.** Gate 1 asked for `api`, web and a running worker in Compose with a production runtime configuration, without weakening the fail-closed test guard. The owner chose a reviewed design first ([document 96](96-production-service-profile-design.md)); implementation is a separate work package after review.
* **Approach.** New closed production models next to the unchanged test models, Compose service names instead of loopback, a per-tenant live source table instead of an environment flag, and a supervised publisher loop. Decided at gate 1b (below): D8 (identity issuer), P1 (local certificate), P2 (migration allowing `execution_mode='live'`), P3 (keep the WP-1.3 CLI as fallback).

### 2026-12-05 — Live latency: where the time goes and a concurrency proposal (WP-1.4 item 2)

* **Measured.** Live run "myocardial infarction", 24 months, target 100 contacts ([report](../reports/wp-1.4-europe-pmc-latency-2026-12-05.json)): 100 contacts after 2,242 s (37.4 min), 180 articles, 182 requests, 2 search pages. Time to first byte is 98.5 % of request time (median 12.7 s, p90 20.9 s, max 52.4 s); CONNECT and TLS were paid once (0.9 s) because one tunnel was reused for the other 181 requests; bodies took 32.6 s in total. The 1 request/s throttle never waited. **The 15-minute target is not met at concurrency 1**, and no client-side change at concurrency 1 can meet it: the wait is on Europe PMC's side.
* **Reuse is kept** (safe: same verified host, HTTP/1.1 keep-alive only, idle limit 30 s below the proxy's 60 s `read_timeout`, one replacement on a stale tunnel, a fresh request is never retried). It saves about 0.6–0.9 s per request, a few minutes on this run.
* **Proposal, not applied: concurrency 3 for Europe PMC.** At most 3 requests open at once, request starts still at most 1 per second, at most 3 tunnels to `www.ebi.ac.uk`. Estimate from this run (12.3 s per request, 0.556 contacts per article): concurrency 2 about 18.7 min, concurrency 3 about 12.5 min for 100 contacts. The estimate assumes the server's time to first byte does not grow with 3 open requests; that must be measured on the first run after approval. It needs `LiveApiLimits.max_concurrent_requests` raised from its pinned `le=1` (and the matching policy check in `sources/policy.py`), so it waits for an owner decision. Back-off on 429/503 and stop on 401/403 stay as they are.

### 2026-12-05 — Egress proxy: stable image, more IPv6 ranges (WP-1.4 item 6)

* **Image.** The `_edge` image is replaced by Ubuntu's stable channel, `ubuntu/squid:7.2-26.04_stable`, pinned by digest. It reports Squid 7.7 (`squid-gnutls -v`); the tag's "7.2-26.04" is the image series. The binary is `/usr/sbin/squid-gnutls`; the unchanged `squid.conf` parses without errors and the full acceptance passes ([report](../reports/wp-1.4-egress-acceptance-2026-12-05.json)).
* **R5 additions.** `::/128`, `2001::/32` (Teredo) and `2002::/16` (6to4) are refused after resolution, with acceptance probes; a public IPv6 control shows the refusal comes from R5. Teredo and 6to4 embed IPv4 addresses; refusing the whole prefixes is simpler and safer than decoding them.
* **Comment fix.** `host_verify_strict` checks that the Host header matches the request target; it is not the DNS control. The DNS rebinding behaviour (check and dial from the same resolution) is described in document 95.

### 2026-12-05 — Production profile approved; D8 identity issuer (gate 1b, owner)

* **Document 96 approved.** Implemented as WP-1.5b (configuration models), WP-1.5c (OIDC adapter and identity bootstrap), WP-1.5d (live source in the durable path), WP-1.5e (Compose services and installed acceptance).
* **D8 (identity issuer).** The owner's own Google OAuth client through a generic OIDC adapter. The owner creates the client and writes its ID and secret to the API secret file; Claude never handles the secret. Named D8 because D5 (document 93) is hosted Gmail.
* **P1** local CA on the owner's PC: approved. **P2** migration allowing `execution_mode='live'` and the `tenant_live_sources` table: approved. **P3** keep the WP-1.3 CLI as a fallback: approved.

### 2026-12-05 — Europe PMC concurrency 3 approved, with automatic fall-back (gate 1b, owner)

* **Decision.** Europe PMC live requests may run at concurrency 3. Request starts stay at most 1 per second. The run falls back to concurrency 1 automatically on any 429 or 503, or if the median time to first byte rises by more than 50 % over that of the run's first 20 requests.
* **Implementation (WP-1.5a).** `LiveApiLimits.max_concurrent_requests` 1–3 (approval record); `SourceThrottle` (open-request limit plus a separate 1 s start lock; `fall_back` lowers the limit to 1 for the rest of the run and never raises it); `TtfbWatch`: baseline is the median of the first 20 successful replies, compared with the median of the latest 20 once 40 are seen. `EgressProxyTransport` keeps at most 3 tunnels per host. The orchestrator prefetches up to 3 articles and applies results in article order, so output equals the concurrency-1 output.
* **Back-off (defect found and fixed in WP-1.5a).** On the first concurrency-3 run, a 429/503 back-off made the next search page refuse and the uncaught refusal discarded the whole run. The run now waits out a back-off of up to 120 s (Retry-After honoured, nothing requested meanwhile) and otherwise ends with the results so far. The same path existed at concurrency 1.
* **Not changed.** The extraction ladder. The `resultType=core` affiliation experiment is a report for the owner; its numbers decide whether the ladder changes.

### 2026-12-05 — Gate 1c decisions (owner)

* **Europe PMC concurrency: default back to 1.** WP-1.5a measured a 4 % gain at concurrency 3 (35.9 against 37.4 min to 100 contacts) and 25 articles lost to the 60 s deadline. The code stays; concurrency 2–3 only when explicitly configured (`--concurrency`, approval record `max_concurrent_requests`), still capped at 3 with the automatic fall-back above.
* **`resultType=core` affiliation shortcut: rejected as a ladder step.** It covered 20 of 180 articles, and 3 of the 12 addresses shared with JATS were tied to a different person. The experiment module stays as a report tool only.
* **WP-1.5d: Option A approved** (document 96 section 7): widen the fixture fences to "fixture, or live with a `tenant_live_sources` row for the organisation, host `www.ebi.ac.uk` and `Settings.live_sources`", with one negative test per widened fence. Built on branches; merged only after owner review.
* **NCBI E-utilities live (experiment only):** approved subject to a contact email, which was not supplied; the experiment is not run until it is.

### 2026-12-05 — Identity hosts on the egress proxy (WP-1.5c; approved 2026-12-23, see below)

The production API (D8) must reach `accounts.google.com`, `oauth2.googleapis.com` and `www.googleapis.com` through the egress proxy for discovery, token exchange and signing keys. Document 96 section 3.6 says the `api` service has no egress; with D8 it needs egress to these three names only. **Not enabled:** the allowlist still holds only `www.ebi.ac.uk`. Asked at gate 1c.

### 2026-12-06 — D2 publisher hosts (owner)

* **Approved:** `bg.copernicus.org`, `www.beilstein-journals.org`, `www.scielo.br`, `journals.plos.org` (its `Crawl-delay: 30` is honoured).
* **Conditional:** `www.mdpi.com` and `peerj.com` are enabled only if robots.txt fetches cleanly through the egress proxy with the EmailMonitor User-Agent and one test article page loads; otherwise they stay off and the result is logged.
* **Official API instead of pages:** Springer Nature OA API (the owner supplies the key) and the eLife API.
* **Not approved:** Cureus, Frontiers, IEEE, RSC, ACS. **BMJ** waits for legal review.
* **Hosts that block only named AI agents:** the `*` rules apply with the honest User-Agent; an official API is preferred where one exists.
* **Stop rule:** a redirect to `idp.nature.com` or any identity or login page stops the host with no retry (`publisher_policy.is_identity_redirect`, reason `identity_redirect`).
* **Live verification** on approved hosts: at most 30 requests per host, counts-only report. `deploy/compose/egress-proxy/approved-publisher-hosts.txt` is updated on the WP-2.4 branch only, after the earlier merges.

### 2026-12-09 — Crossref finds each article's publisher page (owner)

* **Approved:** `api.crossref.org` on the egress proxy (source `crossref` in `approved-sources.json`; host from `fetching/api_grammar.CROSSREF_HOST`). Europe PMC gives the DOI but not the publisher page; the landing-page step reads the page link from the Crossref work record (typed `/works/<doi>` request with `mailto`, WP-2.1 client). Chosen over reading `doi.org` redirects.
* **Contact address:** the Crossref polite pool needs the operator's contact (D4). The client refuses to run without one; none is invented.
* **Not enabled by this:** PubMed, OpenAlex and Unpaywall stay off the proxy.

### 2026-12-12 — Open approvals answered (owner)

The owner answered every open approval with a yes in the project conversation, and asked for the work to continue without the IMAP test mailbox. Each item below is recorded where it is built:

* **Jev data flow (document 103).** `openrouter.ai` is on the egress proxy as service `decision-provider-jev` in `approved-services.json`, with its host taken from `monitor/jev_transport.JEV_HOST`. The provider still needs the owner's OpenRouter key, the operator's `provision api --decision-provider`, and each tenant's own switch and acknowledgement.
* **Microsoft 365 hosts and sign-in app (document 106).** Approved: `login.microsoftonline.com` and `graph.microsoft.com`. Registering the app in Microsoft Entra is the owner's step.
* **D5 to D7 (document 101).** D5 is option A (each publisher's own Google app), D6 is go, and D7 is option A (proprietary licence).
* **Go-live for sending.** Approved. Real sends still need the sender mailbox, its credentials and the legal footer details, which only the owner has.
* **Backup, restore and upgrade on the owner's PC (document 99).** Approved. It runs on the owner's PC.
* **Still waiting:** the IMAP host of the owner's test mailbox (document 108).

### 2026-12-22 — Trial of the PMC Cloud Service (owner)

Asked what to build first for company-wide outreach, the owner chose "Faster collection": "I first test the free PubMed Central download service, a new live source, and measure how many contacts a day it gives."

* **Approved:** full text from `pmc-oa-opendata.s3.amazonaws.com` for a measured trial, on the egress proxy as source `pmc-cloud` in `approved-sources.json` ([document 113](113-pmc-cloud-service-trial.md)).
* **Not approved by this:** use in app jobs, PubMed E-utilities, OpenAlex, Unpaywall, a higher monthly article limit, automatic acceptance of contacts, or automatic sending. The next entry changes the first and the fifth.

### 2026-12-22 — PMC Cloud Service in app searches, 50,000 articles a month (owner)

After the trial results, asked "Use the faster download service for searches started in the app?", the owner chose "Yes, and raise it to 50,000".

* **Approved:** full text from the PMC Cloud Service in app jobs, and a monthly limit of 50,000 articles per company ([document 113](113-pmc-cloud-service-trial.md), migration `0066_pmc_cloud_and_monthly_limit`).
* **Not approved by this:** PubMed E-utilities, OpenAlex, Unpaywall, automatic acceptance of contacts, or automatic sending. The hand check of author and address pairs is still open.

### 2026-12-23 — 30 days before another journal emails the same author (owner)

Asked "How long before another journal may email the same author?", the owner chose "30 days, across the company", over 90 days and over a separate count for each journal.

* **Decided:** after any journal of a company has emailed an author, all its journals skip that author for 30 days ([document 116](116-recent-contact-rule.md), migration `0068_recent_contact_rule`). Each company's owner or admin can still set another number.

### 2026-12-23 — Google's two sign-in addresses (owner)

Asked "May the app contact Google's two sign-in addresses, `accounts.google.com` and `www.googleapis.com`?", the owner answered "Yes". This closes the open item of 2026-12-05.

* **Approved:** both addresses on the egress proxy's list, used only for signing in to the app. The third address Google sign-in needs, `oauth2.googleapis.com`, was already approved.
* **Not approved by this:** any access to Gmail or other Google data beyond decision D5, or another sign-in service.

### 2026-12-23 — More tasks for the sign-in test's browser (owner)

* The owner chose "Raise it from 128 to 192". It applies to one test container: the browser of the installed sign-in test (`run_installed_operator.py`). The browser uses about 102 tasks before sign-in starts, and every recorded sign-in deadline failure with a task count had reached 128.
* Everything else in that container's profile stays: no network, no capabilities, read-only, 512 MB memory, one CPU. The other browser test containers keep 128. The app and its installation are not affected.
