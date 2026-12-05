# 00 — Product charter

**Status:** design baseline, 2026-10-08; scope revised 2026-12-05 by [document 93](93-revised-scope-and-requirements.md) (owner decisions), which takes precedence where the two differ. **Product:** EmailMonitor. **Owner:** repository/product owner; legal operating entity remains to be selected.

## Problem and user-approved goal

Academic publishing and related teams manually search publisher websites, open many article pages, inspect author sections and PDFs, and copy contact information. The product must automate that repetitive research workflow while making missing or uncertain information visible.

The user supplies either (a) a keyword plus a publisher/source, or (b) a URL. The system discovers matching articles, follows eligible search-result pagination, visits each scoped article and permitted supporting resource, and extracts the required details. Examples include publication title, journal, DOI, date, first author, corresponding author(s), email(s), affiliation(s), article URL, email evidence URL, and evidence locator.

**Primary outcome:** an auditable contact-research dataset. The product must be reusable across many customer organizations. It must not be a single customer's hardcoded script.

**Modules (2026-12-05, [document 93](93-revised-scope-and-requirements.md)).** *Find* (this extraction workflow) remains the core and is built first. *Reach* (template sending from each journal's own mailboxes) and *Monitor* (inbox ingestion, reply triage with a decision model, manager dashboards) are in scope as separate modules, each behind its own release gate below. An extracted contact is never automatically approved for sending.

## Input semantics

- Keyword mode: original query plus an onboarded source and optional date/article filters. Preserve the entered query. A suggestion such as `Myocardial Infraction` → `Myocardial Infarction` is a user-confirmed suggestion, never a silent rewrite.
- URL mode: search-results URL, article URL, direct PDF URL, or DOI URL. Classification uses validated URL, response metadata and supported connector evidence. A source homepage without a query is not a request to crawl its whole domain; return `INPUT_NEEDS_REFINEMENT` with useful choices.
- Unsupported/unknown source: accept the request for planning, but require source onboarding before network extraction. A public URL is not blanket permission to crawl.
- Wider-web enrichment: a later optional, bounded route. Do not silently leave the selected publisher to search the whole web. Show and audit any approved expansion.

## Meaning of 'all results'

Process every eligible, uniquely identified article discovered within the selected source, filters and explicit caps. Do not follow login, advertising, reference-list, social, tracker, unrelated-domain or arbitrary navigation links. Persist stop reasons including source cap, page cap, article cap, repeated cursor, no new results, quota, access block, timeout and user cancellation. A publisher's displayed result count is an estimate, not a verified denominator.

## Core release scope

A web application with organizations and roles; approved source registry; keyword/URL job planning; paginated discovery; queue-backed extraction; HTML and accessible document parsing; authorized dynamic browser interactions; author/email association; source evidence and timestamps; review; tenant-local deduplication; searchable results; CSV/XLSX exports; API; usage budgets; cancellation/recovery; audit; retention/deletion; deployment and support controls.

## Explicit non-goals

No universal-web success guarantee, general web search engine scraping, arbitrary-site self-configuration by an LLM, login/paywall/CAPTCHA/robots bypass, IP/account/mailbox rotation to evade limits, mailbox existence promises, fabricated email guesses, sale of an unexplained global harvested-email database, shared contact pool between tenants, AI that writes or sends free-form replies on its own, or sending without Manager approval, suppression re-check and per-mailbox caps. Until 2026-12-05 all sending was a non-goal; governed sending is now the Reach module. The remaining non-goals are listed in [document 93](93-revised-scope-and-requirements.md) section 8. Peer-review decisions and clinical/medical judgments are outside the product. A medical search term is a topic filter, not health advice or a basis to infer an author's health.

## Customer and product boundaries

Initial buyers are legitimate publishers, journal-portfolio operators and publishing-services teams with recurring contact-research work. Each organization owns its workflow configuration and customer data within the agreed contract. The platform owner manages software and operational infrastructure, not unrestricted browsing of customer records.

Use one codebase and migrations for hosted and dedicated installations. Allow organization-specific logo, display name, roles, quotas, retention and source credentials through configuration. Avoid custom forks. Multiple deployments do not imply automatic sharing or synchronization.

## Success definition

Demonstrate reduced staff minutes per evidence-backed author contact, high identity precision, useful coverage, bounded processing cost, traceable gaps, and no tenant leakage. Benchmark definitions are in document 14. No earlier conversation's estimated market sizes, replacement-headcount claims, model pricing or latency claims become product promises without revalidation.

## Release gates

Offline end-to-end proof precedes live source certification. Live network access runs only through the deployment's network-level egress proxy, to approved API sources and approved publisher hosts (document 93 section 2 and NR-F06; design in [document 94](94-build-plan-claude-code.md) section 1). Source and privacy review precede collecting real contacts. Security, restore and tenant-boundary tests precede customer production. Commercial terms and support ownership precede paid rollout.

Reach (sending) is a separate gate: Manager approval per campaign, suppression re-check before each message, per-mailbox caps, unsubscribe headers, and sending only to the owner's seed addresses until the owner signs off go-live (NR-R10) after the legal review in decision D6. Monitor (AI triage) is a separate gate: minimised input, abstain to a person on low confidence or provider outage, and automatic acknowledgement for a bucket only after measured precision of at least 0.97 (NR-M06, NR-M12). Neither gate blocks extraction work.
