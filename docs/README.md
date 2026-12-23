# Documentation map

**Design baseline v0.1 — 2026-10-08.** Core extraction capabilities below remain specified, not implemented; EM-001 scaffold evidence is in the status ledger. [Status ledger](22-implementation-status.md) is the authority for delivery progress.

| Document | Purpose |
|---|---|
| [90 Live OA transport design](90-open-access-live-transport-design.md) | Proposed path for approved live OA API access through the protected gateway |
| [91 OA persistence design](91-open-access-persistence-design.md) | Next slice: persist Open Access JATS results in the durable job, review and export model |
| [92 Europe PMC catalog source](92-europe-pmc-catalog-source-design.md) | Scoping: give Europe PMC its own tenant-approved source instead of the synthetic fixture source |
| [89 Open Access source register](89-open-access-source-register.md) | Published access terms/limits for Europe PMC, OpenAlex, Crossref, bioRxiv and the owner decisions before live use |
| [88 Open Access pipeline](88-open-access-pipeline.md) | Truthful OA discovery/extraction candidate, gates and fixtures |
| [87 Local sibling integration](87-sibling-integration.md) | Unpublished PR58/61/62 reconciliation and remaining validation |
| [00 Product charter](00-product-charter.md) | User-approved purpose, boundaries, product principles |
| [01 Business requirements](01-business-requirements.md) | Buyers, outcomes, business rules, commercial validation |
| [02 Product requirements](02-product-requirements.md) | Prioritized functional and non-functional requirements |
| [03 User experience](03-user-experience.md) | Screens, interactions, empty/error/partial states |
| [04 Architecture](04-architecture.md) | Components, trust boundaries, stack and repository layout |
| [05 Multi-tenancy and access](05-multitenancy-and-access.md) | Isolation, roles, organization lifecycle, support access |
| [06 Crawling and source connectors](06-crawling-and-source-connectors.md) | Search, pagination, URL classification, connector contract |
| [07 Extraction and identity](07-extraction-and-identity.md) | HTML/PDF/tooltip extraction and evidence-based associations |
| [08 Data model](08-data-model.md) | Entities, keys, relationships, constraints, deletion |
| [09 API and events](09-api-and-events.md) | Endpoint inventory, idempotency, event envelopes, errors |
| [10 Job orchestration](10-job-orchestration.md) | State machines, retries, progress, limits and recovery |
| [11 Security and threat model](11-security-and-threat-model.md) | Tenant escape, SSRF, hostile documents, secrets and tests |
| [12 Source governance and privacy](12-source-governance-and-privacy.md) | Collection permissions, processing, retention and export |
| [13 Deployment and operations](13-deployment-and-operations.md) | Hosted/private topology, CI/CD, monitoring, incidents, restore |
| [14 Test strategy and benchmark](14-test-strategy-and-benchmark.md) | Test layers, adversarial matrix, measured pilot protocol |
| [15 Commercialization and onboarding](15-commercialization-and-onboarding.md) | Multi-customer packaging, onboarding, pricing hypotheses |
| [16 Delivery backlog](16-delivery-backlog.md) | Dependency-ordered implementation tasks and deliverables |
| [17 Acceptance and traceability](17-acceptance-and-traceability.md) | Requirement-to-task-to-test mapping and UAT scenarios |
| [18 Future outreach and AI](18-future-outreach-and-ai.md) | Separate later-phase boundaries and provider abstraction |
| [19 Risks, decisions and assumptions](19-risks-decisions-and-assumptions.md) | Explicit choices, uncertainties, production gates |
| [20 References](20-references.md) | Primary sources checked for this baseline and limitations |
| [21 Configuration catalog](21-configuration-catalog.md) | Safe defaults, allowed settings and override precedence |
| [22 Implementation status](22-implementation-status.md) | Honest progress ledger and evidence requirements |
| [26 Tenant foundation runbook](26-tenant-foundation-runbook.md) | Offline OIDC/session/RBAC/RLS proof, migration and production gates |
| [25 Development runbook](25-development-runbook.md) | Tested EM-001 setup, version/license matrix and rollback |
| [23 Source onboarding playbook](23-source-onboarding-playbook.md) | Site certification procedure and candidate-source register |
| [25 Open Access strategic roadmap](25-open-access-strategic-roadmap.md) | Strategic feature blueprint & delivery plan for Open Access publishers |

Architecture decisions are in [ADR-0001](adr/0001-architecture-and-stack.md), [ADR-0002](adr/0002-isolation-and-deployment.md), [ADR-0003](adr/0003-evidence-and-network-policy.md), [ADR-0004](adr/0004-durable-execution.md), and [ADR-0005](adr/0005-ai-and-dependency-licensing.md).

Machine-readable proposal contracts are in `contracts/`; examples are in `contracts/examples/`. These are normative starting contracts but not a running API. Synthetic inputs and expected observations are in [fixtures](../fixtures/README.md). Repository instructions and the first implementation prompt are at the root.

## Document governance

The user-approved priority is contact extraction from keyword/source or URL input, for many organizations. The rest of this pack supplies implementation decisions and explicit hypotheses. Treat security/source restrictions as invariants; treat throughput, pricing and coverage as targets to test. Change incompatible contracts and requirements together in a reviewed PR, add an ADR for architectural changes, and never overwrite measured results with design targets.

Versioning: documents use Git history; public API uses `/api/v1`; event/schema revisions use a `schema_version`; connectors and source policies have independent versions. Every result stores the extraction, association and policy versions used. Dates are ISO 8601; persisted times are UTC; UI renders the user's selected timezone.

- [27 — Offline source-policy runbook](27-source-policy-runbook.md)

- [28 — Partial offline fetch runbook](28-offline-fetch-runbook.md)

- [Durable offline jobs runbook](29-durable-offline-jobs-runbook.md)

[30 Isolated fixture diagnostics](30-isolated-fixture-runbook.md) documents partial real-TLS/parser work and the unmet browser gate.

[31 Synthetic browser diagnostics](31-synthetic-browser-boundary.md) records the approved temporary profile, actual acceptance requirements and remaining release gates.

[38 — Offline association and review](38-offline-association-runbook.md).

[49 — Disabled provider request and parser binding](49-disabled-provider-binding.md) describes the unregistered ScienceDirect acquisition prerequisites and versioned network-none XML protocol.

- [39 Offline execution and progress](39-offline-progress-runbook.md) — durable synthetic lifecycle, counters, authorized SSE and replay

[65 — Retained article quality during review](65-observation-quality-review.md)

[66 — Bounded durable service reference runtime](66-durable-service-reference-runtime.md)

- [Installed controlled XML architecture](adr/0007-installed-controlled-xml.md)
  and [candidate validation](../reports/em017-installed-controlled-xml-validation.md).

- [67 — Closed synthetic service-authority restore seal](67-closed-service-authority-restore.md)

- [68 — Retained job outcome investigation](68-retained-job-outcome-investigation.md)

- [69 — Exact retained article selection and candidate presence](69-retained-article-filters.md)

- [78 — Retained article metadata in review](78-retained-article-metadata.md)
- [84 — Retained article details from contact results](84-contact-article-details.md)
- [85 — Source search filter contract](85-source-filter-contract.md)
- [86 — Transient review context](86-transient-review-context.md)

- [81 — Retained job timing](81-retained-job-timing.md)
- [80 — Contextual contact suppression](80-contextual-contact-suppression.md)

- [93 — Revised scope and requirements (owner decisions 2026-12-05)](93-revised-scope-and-requirements.md)
- [94 — Build plan for Claude Code (December 2026)](94-build-plan-claude-code.md)
- [95 — Compose deployment and egress proxy](95-compose-deployment-runbook.md)
- [96 — Production service profile: design for review](96-production-service-profile-design.md)
- [97 — Starter list of open-access publisher hosts (D2)](97-publisher-host-starter-list.md)
- [98 — Landing-page step in live jobs: design](98-landing-page-step-in-live-jobs.md)
- [99 — Self-host install, backup, restore and upgrade](99-self-host-install-guide.md)
- [100 — Hosted mode: onboarding, usage statement and support access](100-hosted-mode-runbook.md)
- [101 — Owner decisions D5 to D7: options and safe defaults](101-owner-decisions-d5-d7.md)
- [102 — Security review of the mailbox, campaign and inbox code](102-security-review-reach-monitor.md)
- [103 — Jev over the egress proxy: transport, limits and how to switch it on](103-jev-transport-and-switch-on.md)
- [104 — Reply decision accuracy: evaluation set, harness and thresholds](104-reply-decision-evaluation.md)
- [105 — Automatic acknowledgements of replies](105-automatic-acknowledgements.md)
- [106 — OAuth sign-in for Microsoft 365 mailboxes](106-oauth-mailboxes.md)
- [107 — Scheduler and its service identity](107-scheduler-service-identity.md)
- [108 — Reading real mailboxes: what is built and what needs approval](108-reading-real-mailboxes.md)
- [109 — The Manager role: design and decisions](109-manager-role.md)
- [110 — Per-country send rules: options for the owner](110-per-country-send-rules.md)
- [111 — Large contact downloads](111-large-contact-downloads.md)
- [112 — Searches, contacts and files per journal](112-searches-per-journal.md)
- [113 — PMC Cloud Service trial: reading articles faster](113-pmc-cloud-service-trial.md)
- [114 — Clearer app: menu, Home and wording](114-app-redesign.md)
- [115 — Run EmailMonitor on your own computer](115-run-on-your-own-computer.md)
- [116 — One author, many journals: skip people we emailed recently](116-recent-contact-rule.md)
- [117 — Staff names, and who emailed an author](117-staff-names.md)
- [118 — First sign-in on a new installation](118-first-sign-in.md)
- [119 — One setup command for a new installation](119-setup-command.md)
- [120 — Backup, restore and update on a complete installation](120-restore-and-update.md)
- [121 — Figures per person](121-figures-per-person.md)
- [122 — Contacts nobody has emailed yet](122-not-emailed-yet.md)
- [123 — Fast figures for a large company](123-fast-company-figures.md)
- [124 — Windows check and one-command demo](124-windows-check.md)
- [125 — Approve the live source on a page](125-approve-live-source.md)
- [126 — Allow live article reading on an installation](126-allow-live-reading.md)
