# 104 — Reply decision accuracy: evaluation set, harness and thresholds (WP-5.3)

**Status:** Harness built and tested on 2026-12-09. The **rules-only** results below are real. The **Jev results are not measured yet**: that needs one paid run against OpenRouter, which waits for the owner's approval of the external data flow (D3, document 93; switch-on steps in document 103). Until then every threshold stays at the WP-5.2 default of 0.90 and no bucket is eligible for automatic acknowledgement.

## The evaluation set

`fixtures/replies/eval-v1.json` holds 204 synthetic replies, written for this purpose. No real person, message or address is in it, and the loader refuses any item that contains `@`.

| Expected bucket | Items | Inbox kind |
|---|---:|---|
| submission, interested, reviewer_accepts, reviewer_declines, question, unsubscribe, complaint, spam, needs_person | 20 each | reply |
| out_of_office | 12 | auto_reply |
| bounce | 12 | bounce |

Languages: English 138, Spanish 18, French 18, German 18, Portuguese 12. Each non-English language covers several buckets, so the report can show whether quality drops outside English. The set is small on purpose: it is enough to spot a bucket that is clearly unsafe, not to prove one is safe. A larger set, labelled from the owner's own consented inbox, should replace it before automatic acknowledgement is switched on anywhere (see "Before going further").

## The harness

`scripts/evaluation/reply_evaluation.py` (a development tool, kept outside the deployed service package) runs the production `decide` function on each item, exactly as the inbox does: rules first, then the provider with the minimised input, then the threshold and the `needs_human` flag.

* **Precision** is measured only over messages that were decided without a person. A message sent to "needs a person" is never counted as wrong, only as not covered.
* **Recall** is the share of a bucket's items that were decided correctly. **Coverage** is the share of all items decided without a person.
* **Threshold sweep.** For each bucket that a provider decides, the harness finds the lowest threshold between 0.50 and 0.99 (steps of 0.01) at which precision reaches 0.90 (safe to decide) and 0.97 (eligible for automatic acknowledgement). At least five decided messages are required at that threshold, so one or two lucky answers never qualify a bucket. Bounce and out-of-office are decided by rules and are left out of the sweep.
* **Per-language** coverage and precision, the confusion matrix, provider error codes and the total reported cost are also given.
* **Offline replay.** `--recording FILE` takes a provider's answers keyed by item id and replays them through `decide`. The paid run is made once and its answers kept, and then the report can be rerun offline as often as needed, with any thresholds.

Run it:

```
PYTHONPATH=services/backend/src python scripts/evaluation/reply_evaluation.py \
  fixtures/replies/eval-v1.json --json report.json --markdown report.md      # rules only
PYTHONPATH=services/backend/src python scripts/evaluation/reply_evaluation.py \
  fixtures/replies/eval-v1.json --recording jev-answers.json --markdown report-jev.md  # replay
```

## Results today: rules only (real output)

`docs/evaluation/eval-v1-rules-only.json` holds the full report. In summary:

* 204 items, 24 decided without a person (coverage 0.12), all 24 correct (precision 1.00).
* Every bounce and out-of-office item was decided by rules (recall 1.00 for both).
* All 180 human replies went to "needs a person". That is the WP-5.2 behaviour with no provider: nothing is guessed.
* No bucket is eligible for automatic acknowledgement.

## Recommendation

1. **Keep 0.90 as the default** threshold for every bucket until a Jev run exists.
2. **After the approved Jev run**, set each bucket's threshold to the "lowest for precision 0.90" figure from the report, rounded up to the next 0.05. Where the report says `n/a`, leave that bucket at 0.99 so it always goes to a person.
3. **Automatic acknowledgement** (next work package) may be offered only for buckets with a figure in the "lowest for 0.97" column, and only at that threshold or higher. Unsubscribe, complaint, spam and needs_person are never acknowledged, whatever the numbers say. Those messages lead to suppression or to a person, never to a reply.
4. Rerun the evaluation whenever the Jev model version changes (`EM_JEV_MODEL`) and before raising any threshold. The report records the provider version.

## Recording the Jev run (after approval)

The owner approves D3, follows document 103 to switch Jev on in a staging deployment, and then runs the set once through `JevProvider`. Each answer, or error code, is saved by item id in the recording format (`{"bucket", "probabilities", "flags", "provider_version", "cost"}` or `{"error": code}`). The run's cost goes in the report. At the default daily cap of 1.00, one run of 180 replies should fit under the cap, but the first run will measure the real figure. The recording is synthetic data and may be kept in Git under `docs/evaluation/`.

## Before going further

* Label 300 to 500 replies from the owner's own consented test inbox, strip them of addresses and names, and keep them **out of Git** (real data, CLAUDE.md rule 3). Run the harness on that set locally, and copy only the numbers into this document.
* Check the confusion between `interested` and `question`, and between `reviewer_declines` and `unsubscribe`. These are the pairs most likely to be confused, and the second one has consequences: a decline must not suppress a researcher.

## Note on the service package cap

The harness first lived in `monitor/`, which made the deployed service package 384 files. That is the cap the owner accepted on 2026-11-19 (document 19), so the package was refused. Being a tool, the harness moved to `scripts/evaluation/`. Only one file is left under the cap now, and the next work packages add modules. The owner should decide whether to raise the cap or to keep preview-only modules out of the package. This is listed in the morning report.

## Tests

`services/backend/tests/test_reply_evaluation.py` (14 tests; the CI backend jobs run it): the set loads and is balanced. Rules-only scoring gives the figures above. Precision counts only decided messages, and recall counts all support. The `needs_human` flag keeps a message with a person. The sweep picks the lowest qualifying threshold and needs at least five decided messages. JSON and Markdown reports render correctly. Recorded answers replay offline through the CLI. Malformed sets, duplicates and sets containing addresses are refused.
