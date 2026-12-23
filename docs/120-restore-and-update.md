# 120 — Backup, restore and update on a complete installation

**Status:** built 2026-12-23. All three ran on a complete installation on Linux, with real containers and a stand-in sign-in service. Not yet run on Windows.

## What the first real run found

The commands of [document 99](99-self-host-install-guide.md) had only been tested against a database without the app. On a complete installation:

| Fault | Effect | Now |
|---|---|---|
| Each service login is tied to PostgreSQL's internal number for it. A new database gives other numbers. | After a restore the data was there, but the app and the worker never started | The restore reconnects each login by its name, which comes from the same backup. Then it checks that every active service has a login of the right kind without extra rights. If not, it starts nothing |
| The update used the `env` program | It could not run on Windows | The version is passed without it |
| After an update the settings file kept the old version | The next `docker compose` command went back to the old version | The update writes the new version to `deploy/compose/.env` when it has finished |
| The backup noted the version `local`, whatever was installed | The note was wrong | It notes the installed version |

## Campaigns are paused after a restore

The restored data doesn't know which emails were sent after the backup was made. If someone continued a campaign, the same people could get the email twice, and the 30-day rule ([document 116](116-recent-contact-rule.md)) could not stop it. So the restore pauses every approved campaign. An owner checks the mailbox's Sent folder for that time and then resumes the campaign on the Email page.

Unsubscribe requests and addresses added to the do-not-email list after the backup are lost as well. **Enter those again before resuming.** The mailbox still holds unsubscribe emails; clicks on the one-click link are not kept anywhere else. A daily backup keeps this gap below one day.

## Trying it without risk

`scripts/selfhost/install_acceptance.py` does the whole round in a throwaway project: install, back up, delete the database, restore, sign in, update, sign in. It refuses to run where an installation exists.

## How it is checked

* `install_acceptance.py` in the `fresh-install` job: the owner signs in after the restore and after the update, all parts run the new version, and no service was restarted by Docker.
* `dry_run.py` in the `selfhost-dry-run` job: two tenants' service logins in a second cluster where the numbers differ.
* `test_selfhost_restore_tenant.py`: overlapping numbers for two tenants, a login that no longer exists, a login of the wrong kind, and only approved campaigns paused.

## Not covered

* Encrypted backups; the disk does that.
* A backup of the secrets folder. Keep a separate copy: without it a restored database cannot be used.
