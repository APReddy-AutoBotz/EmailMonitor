# 113 — PMC Cloud Service trial: reading articles faster

**Status:** Built and measured (2026-12-22). A person has not yet checked a sample for correct author and address pairs. **Trial only:** command-line runs. It is not used by jobs started in the app, and no tenant gets it without the operator naming the approval on the command line.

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
* The monthly limit of 5,000 articles per organization is for app jobs and is unchanged.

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
* **Per day (calculated, not measured):** 1,987 contacts in 25.9 minutes is about 110,000 in 24 hours. Real totals are bounded by how many new articles a subject has and by the monthly article limit: 5,000 articles is about 6,600 contacts.
* **More articles give a contact than on Europe PMC.** The same 40 articles read from both: 17 contacts from Europe PMC, all of them also found through the Cloud Service, plus 34 more. Of those, 13 are in 9 articles that failed at Europe PMC and 21 are in articles it did deliver. In 15 articles the reader saw no address in the Europe PMC copy; whether it is missing there or written differently has not been checked.
* **Licences:** 354 of 1,987 contacts (18 %) come from articles under a non-commercial licence.
* **Accuracy is open.** Every address is present in its own evidence. In 17 to 25 % of rows the author's name and the address share no part, which is a rough signal and not an error rate. Check a sample by hand against the 95 % target (document 93 section 6) before relying on the names.
