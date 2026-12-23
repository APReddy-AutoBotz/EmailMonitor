# 125 — Approve the live source on a page

**Status:** built 2026-12-23, tested with authored data only. Not yet used with a server that reads real websites. No server, permission or database change.

Reading real articles from Europe PMC needs an approved source policy with an end date. Until now only the one-day `live-acceptance` command or a request to the API could make one. Regular use needs a page.

## What it does

Settings, "Where we can search", "Europe PMC, real articles":

1. **Ask.** Choose where articles are read (Europe PMC, or the PubMed Central download service of [document 113](113-pmc-cloud-service-trial.md)), the most articles in one search (1 to 500), how long the approval lasts (30, 90 or 180 days) and a note. Everything else is fixed: one request at a time, at least a second apart, full articles not kept, quoted text kept 30 days, contacts 90 days.
2. **Approve.** A second step repeats the rules the server holds and asks for confirmation. The same person may do both, as before.
3. **Withdraw** at any time. Asking for new rules while an approval is in force ends that approval at once, so the page asks first.

## What it does not do

* **It turns nothing on.** The page offers the form only when the operator has enabled `europe-pmc-live` for the organization (`tenant_live_sources`, [document 126](126-allow-live-reading.md)); otherwise it says so. The worker setting and the network allowlist are also still needed.
* It cannot tell whether the download service is set up on the server, and says so next to the choice.
* It starts no search.

## Who may use it

Owners and data stewards: the database function `source_policy_manager` and the capability `source.policy.manage` allow exactly these two. Admins cannot, although some texts said so; the texts are corrected. Letting admins approve would need a migration and the owner's decision.

## Also corrected

* Find authors looked at the approval of the sample source even when Europe PMC was chosen. A live search was refused on the page without a sample approval, and called approved when it was not. The server always checked the right one.
* "Turn on again" for a paused sample source is gone: the database never allowed it.

## Checks

`liveSource.test.tsx`: the exact rules sent, limits, asking without approving, confirmations, roles, and a source that is not turned on. The request the page sends was also accepted by the server's own validation (`PolicyProposal`, `validate_approval`), run by hand.
