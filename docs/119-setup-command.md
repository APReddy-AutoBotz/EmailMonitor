# 119 — One setup command for a new installation

**Status:** built 2026-12-23. A complete installation was made with it from nothing on Linux, with real containers and a stand-in sign-in service. Not yet run on Windows or with a real Google sign-in.

## What you need

* Docker (Docker Desktop on Windows) and Python 3.12 or later.
* A copy of the project, and a folder outside it for secrets, on an encrypted disk.
* A sign-in client from Google (or another OpenID service) with the redirect address `https://localhost:8443/auth/complete`. The JSON file that Google offers for download works as it is.
* The sign-in service's addresses on the approved list (document 95, "Production sign-in"). **For Google, `accounts.google.com` and `www.googleapis.com` are not approved yet**, so the command stops at once and says so.

## The steps

```
python scripts/selfhost/setup.py start --secrets <secrets folder> --client-file <client.json>
```

This makes the passwords, the secrets folder and the certificate, builds the application, creates the database, and opens the setup page of [document 118](118-first-sign-in.md). Without `--client-file` it asks for the client ID and secret. Then:

1. Import `tls/ca.crt` from the secrets folder into your browser as a certificate authority. It is valid for `localhost` only.
2. Open `https://localhost:8443`, sign in, and copy the account ID.
3. Run:

```
python scripts/selfhost/setup.py finish --secrets <secrets folder> --subject <account ID> --organization-name "<company>" --region <country code>
```

The account is now the owner, and every service runs. The commands are the same in PowerShell and in a Linux shell. For another sign-in service, add `--issuer https://<name>` to both commands.

To collect from Europe PMC, also give `finish` the owner's approval: `--live-approval-reference "<reference>"`, and `--pmc-cloud-approval-reference "<reference>"` for the faster PMC Cloud reading. Without them the installation reads nothing from the internet. They cannot be added later with this command.

The certificate lasts 90 days: `python scripts/selfhost/setup.py renew-certificate --secrets <secrets folder>`.

## What it is careful about

* A step that is done is skipped, so a run that stopped can be repeated. Existing passwords, keys and logins are never changed. After `finish`, both commands only start the services.
* It writes the settings to `deploy/compose/.env`, which Git ignores. Later `docker compose` commands and `ops.py` read the secrets folder from there.
* If Docker still holds a database whose password is gone, it stops instead of making a new password that would not fit.
* No secret is printed or put on a command line.
* On Linux the secret files belong to the containers' user (65532). Your own group can read only the folder and the administrator's database address, which backups need. A group shared with other people should not be your main group.
* Email, mailbox reading and the external decision provider stay off (documents 95 and 106).

## How it is checked

* `scripts/selfhost/install_acceptance.py` installs from nothing in a throwaway Docker project: the setup page, the owner's sign-in, a refused second account, all eight services running, repeated runs, certificate renewal, and no secret in the output. Only the internet side is replaced. The `fresh-install` job runs it, with the image build, when the installation's files change.
* `tests/test_selfhost_setup.py` covers the order of the steps, repeated and stopped runs, and each refusal without Docker.

## Not covered

* One organization per installation. Add more with document 95, steps 4 to 6.
* The address is `https://localhost:8443` on the same computer. A server that other people open needs a real name and certificate.
* Backup, restore and upgrade on a complete installation ([document 99](99-self-host-install-guide.md)).
