# 115 — Run EmailMonitor on your own computer

**Status:** 2026-12-23. Development happens on GitHub (owner decision, 2026-12-23). This page is for downloading the project onto a computer later. Option A was tried from a fresh clone on Linux on this date; the same commands on Windows have not been tried yet. Option B is not yet proven from start to finish.

| | A. Demo with sample data | B. The full app |
|---|---|---|
| Use it for | Looking at the screens and trying the steps | Real searches, real contacts, your own team |
| Docker | Not needed | Needed |
| Real data | None. Nothing is read from the internet or sent, and nothing is kept after you stop it | Yes, in its own database |
| Disk space | Under 1 GB | 20 GB or more for a start |

## A. Demo with sample data

Install [Git](https://git-scm.com), [uv](https://docs.astral.sh/uv/) and Node.js 24, then turn on `pnpm` with `corepack enable`. `uv` downloads the right Python itself.

```sh
git clone https://github.com/APReddy-AutoBotz/EmailMonitor.git
cd EmailMonitor
uv sync --project services/backend --locked
pnpm --dir apps/web install --frozen-lockfile
```

Then use two terminals, both in the `EmailMonitor` folder:

```sh
# Terminal 1: the demo server
uv run --project services/backend uvicorn emailmonitor.dev_server:app --app-dir services/backend/src --host 127.0.0.1 --port 8000

# Terminal 2: the screens
pnpm --dir apps/web dev
```

Open `http://127.0.0.1:5173` and choose **Sign in with configured identity**. No password is asked. Stop both with Ctrl+C.

Some actions do nothing in the demo. It cannot start a search from the search form, and it has no templates, campaigns, mailboxes or inbox routes of its own.

If the page says "The request could not be completed", terminal 1 is not running, or it runs `emailmonitor.api:app`, which has no sign-in without a database.

## B. The full app

Follow [document 99](99-self-host-install-guide.md). It needs Docker, because PostgreSQL, RabbitMQ, the controlled internet access and the locked-down article reader all run in containers.

* **Keep Docker's data on a drive that stays connected.** On an external drive, a cable that drops for a second can stop the database. In Docker Desktop the place is under Settings, Resources, "Disk image location".
* Make a backup before every update and keep it on another drive.

## What is still missing for a full install on a new computer

| Gap | Who |
|---|---|
| No release tag exists yet, so step 1 of document 99 (`git checkout v1.0.0`) cannot work. Use `main` until the first release. | Build, at the first release |
| **First sign-in:** the app needs an organisation before it starts, and the organisation needs the owner's sign-in id, which the app only shows after it has started (document 95, "First-run order"). | Build, after the owner chooses a way |
| Sign-in needs a Google or other OpenID client that the owner creates. | Owner |
| The commands in document 95 use the path `E:\EmailMonitor` and PowerShell. Replace the path; on Linux the variables are written differently. | Build |
| Many manual steps. One setup command that creates the secrets, certificate, database and organisation would replace most of them. | Build |
| Approving a live source for regular use has no screen; it is done through the API. | Build |
| Backup, restore and upgrade have not run on a complete installed stack. CI covers the database part. | Build, then the owner's test |
