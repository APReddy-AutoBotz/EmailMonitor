# 113 — PMC Cloud Service trial: reading articles faster

**Status:** Built and measured (2026-12-22). A person has not yet checked a sample for correct author and address pairs. Since the owner's second decision the same day, searches started in the app can use it too (see "In app searches"). That part is built and tested with authored data only; it has not been run live, so its speed in the app is not measured. No tenant gets it without the operator's setting and an approved source policy that names the host.

## Why

A live run reads one article at a time from Europe PMC, and most of its time is spent waiting for `www.ebi.ac.uk` to answer (WP-1.4: about 12 seconds per article; 100 contacts in 37 minutes). The owner wants thousands of contacts a day. On 2026-12-22 the owner chose "Faster collection": test the free PubMed Central (PMC) download service and measure how many contacts a day it gives ([document 19](19-risks-decisions-and-assumptions.md)).

## What the service is

* The [PMC Cloud Service](https://pmc.ncbi.nlm.nih.gov/tools/cloud/) of the US National Library of Medicine (NLM): the PMC article datasets in a public bucket, `pmc-oa-opendata.s3.amazonaws.com`. Free, no login or key. NLM names it as an approved route for bulk retrieval, which the PMC website itself is not.
* Each article version is one folder: `PMC<number>.<version>/PMC<number>.<version>.xml`, in the same JATS format our reader already handles.
* **Terms that bind us:** credit NLM as the source where the data is shown, do not use the PMC or NLM logo, do not imply that NLM endorses the product. Each article keeps its own licence, and some do not allow commercial use. The run now counts contacts per licence, and the existing review rules on licences still apply.

## How it works

1. Search stays on Europe PMC, unchanged. It gives the PMC numbers.
2. With `--full-text pmc-cloud`, each article is read from the one URL above instead of from Europe PMC. Nothing else is asked for and the bucket is never listed.
3. The same reader, evidence, review and duplicate rules apply. The evidence link of a contact is the address the article was really read from.

`sources/pmc_cloud.py` reuses the rules of the Europe PMC gateway: a time-limited approval record, request starts at least 1 second apart, at most 3 open at once, back-off on 429 and 503, a full stop on 401 or 403, the 4 MB size limit and a digest of every reply. It has its own approval, pace and stop switch, so trouble at one source does not hide behind the other. The bucket labels every file `binary/octet-stream`; that label is accepted for this host only, and the content must start as XML.

## Limits of the trial

* Only version 1 of an article is read. A corrected later version is not looked for.
* Articles new in Europe PMC may reach the bucket later. They count as "full text not available"; there is no fall-back to Europe PMC, so the measurement stays clean.
* The monthly article limit applies to app jobs only, not to these command-line runs.

## Running and measuring

The commands are in [document 95](95-compose-deployment-runbook.md). Measure on the owner's PC through the egress proxy, in three subjects, and record here. The figures wanted are articles read, contacts, seconds per article, not-available count, contacts by licence and contacts by review status. Contacts per day is then a calculation from those numbers and is marked as one.

## Results, 2026-12-22

Through the egress proxy on the owner's PC, up to 500 articles per run. Counts are in [the report](../reports/pmc-cloud-trial-2026-12-22.json).

| Subject | Articles read | Contacts | Different addresses | Time | Not available | Failed |
|---|---|---|---|---|---|---|
| myocardial infarction | 500 | 615 | 606 | 8.6 min | 2 | 3 |
| lithium-ion battery | 500 | 676 | 651 | 8.7 min | 0 | 1 |
| soil microbiome | 500 | 696 | 690 | 8.5 min | 0 | 1 |

* **Speed:** about 1 second per article against about 12. Requests take 0.3 seconds, so our own limit of one start per second now sets the pace. Three requests at once saved 2 %. No back-off or stop.
* **Per day (calculated, not measured):** 1,987 contacts in 25.9 minutes is about 110,000 in 24 hours. Real totals are bounded by how many new articles a subject has and by the monthly article limit: 5,000 articles (the limit on the day of the trial) is about 6,600 contacts.
* **More articles give a contact than on Europe PMC.** The same 40 articles read from both: 17 contacts from Europe PMC, all of them also found through the Cloud Service, plus 34 more. Of those, 13 are in 9 articles that failed at Europe PMC and 21 are in articles it did deliver. In 15 articles the reader saw no address in the Europe PMC copy; whether it is missing there or written differently has not been checked.
* **Licences:** 354 of 1,987 contacts (18 %) come from articles under a non-commercial licence.
* **Accuracy is open.** Every address is present in its own evidence. In 17 to 25 % of rows the author's name and the address share no part, which is a rough signal and not an error rate. Check a sample by hand against the 95 % target (document 93 section 6) before relying on the names.

## In app searches (owner decision, 2026-12-22, second)

The owner approved using the service for searches started in the app, and a monthly limit of 50,000 articles per company.

* **Same source, one more host.** The source is still `europe-pmc-live` and search stays on Europe PMC. Only the place the article is read from changes: version 1 of the article in the bucket.
* **Three switches, all needed:** the operator's `pmc_cloud_approval_reference` in the tenant's `worker.json`, the host on the egress allowlist, and an approved source policy whose hosts are exactly `www.ebi.ac.uk` and `pmc-oa-opendata.s3.amazonaws.com`. A policy that names only `www.ebi.ac.uk` keeps working as before and reads from Europe PMC.
* **No silent switch.** If a job has a bucket address and the worker is not set up for it, the attempt fails with `pmc_cloud_not_configured`; it does not go elsewhere. An article that is not in the bucket counts as not available. There is no fall-back to Europe PMC.
* **The database checks it too.** Migration `0066_pmc_cloud_and_monthly_limit` accepts only the exact version 1 address for the article, and only while the tenant's current policy names the host. A policy change stops work that is still queued.
* **Pace:** one request at a time, starts at least 1 second apart, with its own back-off and stop switch.
* **People still decide.** Contacts stay "needs review" until a person accepts them.
* **Monthly limit:** the highest value and the default are now 50,000. Organizations at exactly 5,000 move to 50,000 when the migration runs; a lower limit that someone chose stays. One search still reads at most 500 articles. At the trial's yield, 50,000 articles is about 66,000 contacts before accuracy is checked (calculated).

## Speed in the app, 2026-12-22

One search on the owner's PC (myocardial infarction, 25 articles, approved by the owner): all 25 read, 40 contacts, all waiting for review, no back-off. It took 208 seconds, about 8.3 seconds per article against 1 second in the trial. Of the measured time, downloading was 13 % and saving the author and address matches was the largest single part, about 60 seconds.

Two causes were found, and migration `0067_faster_article_saves` changes both:

* **Every row repeated the same authority check.** An article with many authors gives a few hundred rows, and each one checked the session, job, policy and source again. Now `fill_association_batch` runs that check before the first row and again when the batch is sealed, in one transaction that locks the parent rows. Each row is still compared with the stored snapshot. The single check applies only to rows inserted by the database owner's own function; the app and the worker cannot act as that role, and rows they insert directly are still checked one by one. Reviews keep every check.
* **Waiting articles were sent to the queue again every five seconds.** 26 articles were sent 158 times. An expired article is still sent again at once, and so is everything waiting when none of the company's articles is being worked on. While work goes on, a job repeats at most 20 messages in 30 seconds, whatever its size. If a message is lost while other articles are being read, it can now take longer than five seconds to come back.

The check of a live search address also used a slow pattern, about 1.5 seconds for 301 addresses and now about 3 milliseconds. It accepts the same addresses.

**Measured on a synthetic article with 14 authors, in the development database:** 1.4 seconds before, 0.6 seconds after. **Not measured yet:** a real search after this change, so the new time per article is not known.

## Known gaps

The app has no screen for approving a live source policy; it is done through the API, or by the live acceptance command, whose policy lasts one day. The operator steps are in [document 95](95-compose-deployment-runbook.md).
