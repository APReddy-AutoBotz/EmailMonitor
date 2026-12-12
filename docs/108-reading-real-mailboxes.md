# 108 — Reading real mailboxes: what is built and what needs approval

**Status:** Decisions M1 to M4 were approved by the owner on 2026-12-11, as recommended. The reader (migration 0056, `monitor/imap_reader.py`) and the switch-on are built. **Off by default.** Every installation reads no mail until its operator follows "Switching it on" below. While `approved-mail-hosts.txt` is empty, the proxy's mail allowlist holds only a `.invalid` placeholder, so no mail server can be reached even then.

## What is built

| Part | Where | What it does |
|---|---|---|
| IMAP reader | `monitor/imap_reader.py`, `IMAPReader` | Logs in to the mailbox's IMAP host on port 993 over TLS, with certificate and host name checks. Opens INBOX **read-only** and fetches with `BODY.PEEK[]`, so nothing is marked as read, moved or deleted. Reads at most 500 messages per check, oldest first. Skips any message over 10 MB without downloading it. On a mailbox's first read, or after the server changes UIDVALIDITY, it reads only the last 7 days. Failures are short codes such as `imap_login_refused` and never include account details or message text. |
| Read cursor | migration `0056_mailbox_read_cursor` | One row per mailbox holds UIDVALIDITY and the last UID read. It is saved in the same transaction as the messages, so a check that fails reads them again, and the message store keeps each Message-ID once. Row-level security applies, the guard refuses deletes, and within one UIDVALIDITY the cursor never goes backwards. |
| Sealed login for the reader | `mailbox_reader_secret(org, mailbox)` (0056) | Operators and the scheduler may check a mailbox but cannot see the secret rows (0041). This function gives them the AES-GCM ciphertext of a ready IMAP mailbox only, and the application opens it with the deployment's key. Nobody receives the plain text. |
| Through the egress proxy | `proxied_imap(proxy)` | Opens one `CONNECT host:993` tunnel through the deployment's egress proxy, then TLS inside it. The proxy's allowlist and its refusal of private and metadata addresses (R3 to R5 in `squid.conf`) apply. Without a proxy (tests only), the reader refuses any host that resolves to a non-public address. |
| Wiring | `Foundation.mail_reader`, `runtime/production_api.py` (`mail_parts`) | The "Check now" route and the 10-minute scheduler (document 107) use the reader when one is set. The production API sets it only when `api.json` has both `mailbox_master_key` and `mail_reading: true`. The same switch replaces the IMAP-and-SMTP setup check with `imap_login`, which checks IMAP only. |
| Proxy | `squid.conf`, `mail-allowlist.txt`, `approved-mail-hosts.txt` | Port 993 is allowed only to names on the mail allowlist, and port 443 only to names on the web allowlist. A web host cannot be reached on 993, and a mail host cannot be reached on 443. The egress probe checks both refusals. |
| Tests | `tests/test_imap_reader_tenant.py` | A fake IMAP server and two tenants cover: read-only selection, PEEK fetches, the 7-day first read, reading only newer UIDs, a UIDVALIDITY reset, oversized messages, a refused login, a private address never connected to, tenant B neither reading nor seeing A's mailbox, cursor rows per tenant, and the exact CONNECT line sent to the proxy. |

Microsoft 365 (Graph) and Gmail mailboxes use OAuth (document 106) and are not read yet. Only IMAP with a password or app password is read.

## Decisions for the owner

| # | Question | Recommendation |
|---|---|---|
| M1 | How should the application reach mail servers? | **Through the existing egress proxy.** Allow `CONNECT` to port 993, but only for host names on the allowlist. The app containers stay on the internal network, and every outbound connection still passes one checked point. The alternative, attaching the API and scheduler to the internet-facing network, would bypass the proxy's private-address and allowlist checks. |
| M2 | Which IMAP hosts go on the allowlist? | **Only the hosts of the mailboxes you set up**, for example `imap.example-provider.com`, generated from the mailbox settings by `scripts/deploy/generate_egress_allowlist.py`. Add them one mailbox at a time, starting with your own test mailbox. |
| M3 | The setup check also logs in to SMTP (port 465 or 587). Open those ports now as well? | **IMAP only for now.** Change the setup check to test IMAP alone until sending goes live, so no SMTP connection opens before your go-live decision on sending. |
| M4 | How far back should a mailbox's first read go? | **7 days** (as built). Older mail stays in the mailbox and is never read. |

## Switching it on

The owner approved M1 to M4 on 2026-12-11. These steps are built; the operator runs them for one installation.

1. **Mail host:** add the test mailbox's IMAP host name to `deploy/compose/egress-proxy/approved-mail-hosts.txt`, then run `scripts/deploy/generate_egress_allowlist.py`. This rewrites `mail-allowlist.txt`. In `squid.conf`, port 993 is open only to names on that list (`imaps_port` with `mail_hosts`), and web hosts stay on port 443 only.
2. **Key:** run `python -m emailmonitor.runtime.provision mail-key --secrets <folder>` once. It writes 32 random bytes as hex to `mailbox_master_key` and never overwrites the file, because stored logins can only be opened with the key that sealed them.
3. **Configuration:** run `provision api --mail-reading` (document 95, step 6) to write `api.json` again. It records `mailbox_master_key` when the key file exists. With the key but without `--mail-reading`, owners can store mailbox logins, but nothing is checked or read.
4. **Compose:** add `-f compose.mail-reading.yaml`, which mounts the key into the API container. Without it, the API has no key.
5. **First check:** set up the test mailbox. Its setup check logs in to IMAP only, through the proxy, and opens no SMTP connection (M3). Press "Check now" once and look at the Inbox screen. Only then enable its 10-minute schedule.

## Switching it off

- Run `provision api` without `--mail-reading`, or start without `compose.mail-reading.yaml`, and restart. "Check now" and the schedule then answer "Reading mail is not switched on".
- Or remove a host from `approved-mail-hosts.txt` and regenerate: that mailbox's checks fail with `egress_proxy_refused` and nothing else changes.
- Turning off a mailbox's schedule stops its automatic checks only.

Stored messages and cursors stay as they are. Message text is always data: nothing in a message is followed, run or acted on (NR-M09).
