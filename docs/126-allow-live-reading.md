# 126 — Allow live article reading on an installation

**Status:** built 2026-12-23. No migration. Nothing was switched on anywhere.

A new installation had no plain way to let its company read real articles. The setup command accepted the owner's approval and prepared the services, but only the live acceptance command wrote the company's permission to the database, and that command also runs a real search. An approval could not be added after the setup either.

## Use

Only on the owner's approval. The reference records it: letters, digits, `-` and `_`, for example a date.

```
python scripts/selfhost/setup.py live-source --secrets <secrets folder> --live-approval-reference <reference>
```

Add `--pmc-cloud-approval-reference <reference>` for the faster PMC Cloud reading ([document 113](113-pmc-cloud-service-trial.md)); it can also be added later with a second run. `finish` with an approval reference now does the same step by itself. If `finish` stops at this step, run `live-source`.

**Nothing is read yet after this.** An owner or data steward must also approve the source in the app: Settings, "Where we can search" ([document 125](125-approve-live-source.md)). Without one, every live request is refused.

## What it does

1. `provision live-source` checks everything first: the reference, that the three configuration files belong to one company, and that the company is active.
2. It records the permission in `tenant_live_sources`.
3. It changes only the live fields in `worker.json`, `publisher.json` and `api.json`. Sign-in, mail and scheduler settings stay. Each replaced file is kept as `.previous`.
4. The setup command restarts the three services that read those files.

A repeated run changes nothing, and the first approval stays on record. A permission that was revoked stays revoked, as the database already demands. To stop reading, choose "Withdraw" on that page.

It adds no internet address: the proxy's approved list stays as it is.

## Checks

* `test_live_source_switch_tenant.py`: two companies, bad references, the wrong company, a closed company, a revoked permission, a repeated run, untouched settings, and no source policy approved.
* `tests/test_selfhost_setup.py`: the order of the steps, and a refusal before the setup is finished.
* `scripts/selfhost/install_acceptance.py`: in a complete installation in containers, all services keep running after the step, the owner still signs in, and a repeat changes no file. Backup, restore and update pass afterwards. No article is read in that test.
