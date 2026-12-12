# 110 — Per-country send rules: options for the owner (decision D6, last open item)

**Status:** Proposal, 2026-12-12. **Waiting for the owner's decision** (C1 to C3 below). Nothing is built. Until the owner decides, the current rule stands: a tenant writes only to its seed addresses until the operator runs `provision go-live` for it, and the owner goes live for a tenant only once counsel's review covers every country that tenant writes to ([document 101](101-owner-decisions-d5-d7.md), D6).

## Why this needs a decision first

A per-country rule needs each recipient's country, and EmailMonitor does not record one today. A contact has an address, evidence and the article it came from. The article sometimes names the author's affiliation (JATS `<aff>`, `citation_author_institution`), but the country is not parsed or stored. Guessing a country, for example from the address's domain, would break the rule that every fact about a contact comes with evidence (AGENTS.md, document 93 section 2). So the first question is where a country may come from.

## Decisions for the owner

| # | Question | Options | Recommendation |
|---|---|---|---|
| C1 | Where may a recipient's country come from? | **A.** Only from evidence in the article: the corresponding author's affiliation country in JATS (`<aff><country>`) or the source's own metadata (for example OpenAlex institution `country_code`), stored with the evidence it came from. **B.** Also from the address's country-code domain (`.de`, `.in`), marked as inferred. **C.** No recipient country; keep the tenant-wide go-live only. | **A.** It keeps the evidence rule. B is wrong for `gmail.com`, `.com` universities and authors working abroad, and it would let a guess decide whether mail is lawful. |
| C2 | What happens to a recipient whose country is unknown? | **Hold:** not sent; listed for a person. **Allow:** sent under the tenant's general rule. | **Hold**, with a per-tenant switch an owner or admin can turn on once counsel says the general rule covers unknown countries. |
| C3 | What does a rule say? | Per tenant and country (ISO 3166-1 alpha-2): **allowed** (with the counsel reference the owner or admin records), or **blocked**. Optional later: a lower daily cap per country. | **Allowed or blocked only**, recorded with who set it, when and the counsel reference, insert-only like `tenant_go_live`. Every country is blocked until allowed. |

## What would be built after a yes (one pull request)

1. Parse the affiliation country from JATS and the metadata sources into the observation, with its evidence locator; no country without evidence (C1 option A).
2. A migration with `tenant_country_rules` (row-level security, owner and admin only, insert-only history, latest row wins) and a SQL check `emailmonitor.country_allows(org, contact)` called next to `may_receive` before every campaign send. Seed addresses stay exempt, as today, so test sends still work.
3. A "Countries" section on the Settings screen, a `blocked_country` / `held_unknown_country` outcome per recipient, and the country column in exports and the campaign recipient list.
4. Two-tenant tests: an allowed country sends, a blocked one and an unknown one do not, tenant B's rules do not affect tenant A, and a rule cannot be changed after it is written.

## Not legal advice

Which countries to allow, and on what basis, is counsel's call for each customer (document 101, D6). This document only proposes how the software would enforce the answer.
