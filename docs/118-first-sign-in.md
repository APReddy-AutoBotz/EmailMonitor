# 118 — First sign-in on a new installation

**Status:** built 2026-12-23, tested with a synthetic sign-in service and the real database sign-in functions. Since the same day it also runs on a complete installation with a stand-in sign-in service ([document 119](119-setup-command.md)). It closes the "First-run order" gap of [document 95](95-compose-deployment-runbook.md).

## The problem

The app needs an organisation before it starts. The organisation needs the owner's account id at the sign-in service. The app only showed that id after it had started, so a new installation could not get going.

## What happens now

1. `provision registration` writes an API configuration without an organisation. It refuses if any organisation or an `api.json` already exists.
2. Start only the API and its relay. Every address shows one small setup page.
3. The owner signs in there. The page shows that account's id and issuer. **Nobody gets access:** no session is created, and this app has no route to any data.
4. `bootstrap` with that id creates the organisation and its owner. Then `provision tenant` and `provision api` as before. `provision api` replaces the setup configuration and keeps the sign-in settings and address.
5. Restart the API. The owner signs in normally.

The setup command of [document 119](119-setup-command.md) does all of this. The single commands are in document 95, steps 3a to 6.

## Why this way

The other choice was a one-time code that makes the first person who types it the owner. That is one step less, but anyone who gets the code could take the installation over. The project coordinator picked the safer way on 2026-12-23; the owner has not confirmed it, and it can still be changed.

## Safety

* The setup app is separate from the normal API (`runtime/registration_api.py`). It uses only the sign-in database login, and only the two functions that keep and use up a login attempt.
* An id is shown only to the browser that started the sign-in, once, and is never logged or stored.
* The configuration refuses tenants, live sources, schedules and mail in this mode, and the normal API refuses to run with it.
