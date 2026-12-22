# 111 — PMC Cloud Service trial: reading articles faster

**Status:** Built, not yet measured (2026-12-22). **Trial only:** command-line runs. It is not used by jobs started in the app, and no tenant gets it without the operator naming the approval on the command line.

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

The commands are in [document 95](95-compose-deployment-runbook.md). Measure on the owner's PC through the egress proxy, in three subjects, and record here: articles read, contacts, seconds per article, not-available count, contacts by licence and contacts by review status. Contacts per day is then a calculation from those numbers and is marked as one.

| Subject | Articles read | Contacts | Time | Not available | Result |
|---|---|---|---|---|---|
| Not run yet | | | | | |
