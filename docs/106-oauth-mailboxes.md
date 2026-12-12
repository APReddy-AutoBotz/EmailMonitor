# 106 — OAuth sign-in for Microsoft 365 mailboxes (WP-4.1 part 2)

**Status:** Built and tested against in-process mock providers on 2026-12-09. The real transport through the egress proxy, the production switch and the browser return followed on 2026-12-12, after the owner approved the hosts. **No deployment has reached Microsoft yet:** that needs the owner's Entra app and a sign-in with the owner's own test mailbox. **Gmail sign-in was added on 2026-12-12** after owner decision D5, option A (see "Gmail" below); no deployment has reached Google yet either. `Foundation.oauth_http` and `oauth_redirect_uri` are unset everywhere, so the routes answer 503. Connecting needs the owner's approval of the provider hosts, an OAuth app registered by the owner, and a manual check against the owner's own test mailboxes (document 94, WP-4.1 exit criteria).

## What was added

| Piece | Where | What it does |
|---|---|---|
| Provider specs | `reach/oauth.py` `SPECS` | Fixed endpoints and scopes. Microsoft Graph only: `offline_access`, `Mail.Send` and `Mail.Read`, with the tenant's directory or `organizations`. |
| OAuth app per tenant | `GET/POST /organizations/{id}/oauth-clients` | Owner or admin only. The client ID is kept as text. The client secret is sealed with the tenant's key and never returned, and a validation error cannot echo it. Each change is a new revision, checked against the expected one. |
| Sign-in start | `POST /organizations/{id}/mailboxes/{mailbox}/oauth/start` | Returns the provider's authorize URL with a one-time `state` (`<organization>.<random>`), stored only as a SHA-256 hash, and a PKCE S256 challenge. The verifier is stored sealed. The state is valid for 10 minutes. |
| Callback | `GET /api/v1/oauth/callback` | Uses the state once, before any provider call. The state must belong to the member who started the sign-in, in the same tenant and unexpired. The code is exchanged with the verifier, and the scopes and refresh token are required. The account's own address is read from the provider (Graph `/me`) and must be the mailbox address, or nothing is stored. The refresh token is sealed into `mailbox_secrets`. |
| Setup check | `POST /mailboxes/{id}/check` | For OAuth mailboxes it refreshes the token and confirms the account again. `ok` makes the mailbox ready; otherwise it records a short code such as `invalid_grant` or `account_mismatch`. |
| Sending | `oauth.send_message` | Graph `POST /me/sendMail` with the MIME message base64-encoded as `text/plain` (expects 202). Statuses become short codes such as `rate_limited` and `auth_failed`. |
| Migration 0050 | `oauth_clients`, `oauth_states` | Row-level security limited to owner and admin. Rows can't be deleted. A state can only change from unused to used, by its creator, before it expires. |

## Safety properties (tested)

* Only the fixed provider hosts, over HTTPS on the default port, can be called. Any other URL is refused before the transport sees it (`host_not_allowed`).
* Provider replies are data. Only typed fields are read, replies are capped at 64 KiB, and error text such as `error_description` is never relayed: a refusal is a short code.
* Client secrets, codes, access and refresh tokens never appear in an API response, and the stored ciphertexts don't contain them in plain text.
* Replay, forged state, another member's state, another tenant's member, refused consent, the wrong account and an expired state all store nothing.
* A password cannot be stored for an OAuth mailbox, and an OAuth mailbox cannot be checked with a password.

## Not built yet (partial)

1. **Real transport: built (2026-12-12).** `reach/oauth_transport.py` `EgressOAuthHTTP` sends each call through the egress proxy with `EgressProxyTransport.provider_request`: GET or POST only, a fresh tunnel per call, no redirect followed, only Content-Type and Authorization from the caller, a body only as form, JSON or text/plain, and failures as the short code `provider_unreachable`. It is limited to `login.microsoftonline.com` and `graph.microsoft.com` (`reach/provider_hosts.py`), which are on the proxy allowlist as the owner-approved service `mail-provider-microsoft` (2026-12-12). A tenant can't approve either host, or the Jev host, as a publisher host. The API uses it when `api.json` has `"microsoft_mail": true` (`provision api --microsoft-mail`, which needs the mailbox key). The redirect URI is then `<public origin>/api/v1/oauth/callback`.
2. **Sender wiring (built, 2026-12-12).** Campaigns, digests and acknowledgements call one helper, `campaigns.deliver`. With `sending` on in `api.json` (`provision api --microsoft-mail --sending`), the deployment sender is `reach/dispatcher.MailboxSender`. It reads the mailbox through `emailmonitor.mailbox_sender_secret` (migration `0060_mailbox_sender`, SECURITY DEFINER), which returns sealed material only, for a ready Microsoft 365 mailbox of the session's own organisation, and only to the owner, admin, operator, manager and scheduler roles. The dispatcher checks that the message's From is the mailbox address, opens the sealed refresh token and client secret in memory, refreshes, and calls Graph `sendMail` through the egress proxy. Every refusal is a short code (`mailbox_cannot_send`, `sender_mismatch`, `secret_unavailable`, or the provider code), never provider text. Rotated refresh tokens are kept (migration `0062_rotated_refresh_tokens`, 2026-12-12): when a refresh during sending or the setup check returns a new refresh token, it is sealed with the tenant's key and stored through `emailmonitor.store_rotated_refresh_token` on top of the secret row version that was used. The runtime cannot read the `mailbox_token_rotations` table; `mailbox_sender_secret` and `mailbox_oauth_secret` return the newest rotation made on the current secret row, still sealed. Signing the mailbox in again changes the secret row's version, so older rotations stop counting, and a rotation on a stale version stores nothing. Rows are insert-only. If a send fails after the refresh, the caller's transaction decides whether the rotation is kept; the previous token stays valid at Microsoft until its own expiry. SMTP sending for `imap_smtp` mailboxes is not built: it needs the owner to approve outbound SMTP hosts. Test: `test_mailbox_sender_tenant.py` (two tenants).
3. **Reading mail: built for Microsoft 365 (2026-12-12).** The Graph reader walks the Inbox delta and downloads each message's MIME, read-only, when the deployment has both `--microsoft-mail` and `--mail-reading` (document 108, "Microsoft 365"; migration `0063_graph_read_cursor`). Gmail is never read (decision D5).
4. **Browser return: built (2026-12-12).** A browser that comes back from Microsoft gets a small page instead of JSON: "Mailbox connected" or "Mailbox not connected" with a plain reason (signed out, wrong account, cancelled, expired link, permissions not granted), never provider text. The session cookie is SameSite=Lax, so it is sent on Microsoft's top-level redirect. The Settings screen has the Microsoft 365 app form (client ID, directory, secret typed once) and a "Sign in with Microsoft" button for each Microsoft 365 mailbox, which goes only to `https://login.microsoftonline.com/`.
5. **Gmail.** Waits for D5 (document 101). Reading Gmail needs a restricted scope, so a Google app published for other organisations needs Google's verification; each publisher's own app avoids it. Once D5 is decided, Gmail is a second entry in `SPECS` (Google's authorize, token, profile and send endpoints), the provider value in migration 0050's checks, and the D5 test changes in the same pull request.

## Gmail (decision D5, option A, 2026-12-12)

* **Each tenant's own Google app.** An owner or admin enters the tenant's Google OAuth client ID (ending `.apps.googleusercontent.com`) and secret on the Settings screen (provider `gmail`). The secret is sealed like the Microsoft one. Migration `0061_gmail_mailboxes` lets `oauth_clients` hold a `gmail` app, lets a Gmail mailbox start a sign-in, and lets the dispatcher send from a ready Gmail mailbox.
* **Sending only.** The sign-in asks for `openid email https://www.googleapis.com/auth/gmail.send`, with `access_type=offline` and `prompt=consent` so Google returns a refresh token. `gmail.send` is a sensitive scope, not a restricted one, and no restricted or broader Gmail scope appears in source (`tests/test_owner_decision_defaults.py`). Gmail mailboxes are therefore never read; reading Gmail would need a restricted scope, with Google's verification and a yearly security assessment for a shared app.
* **Account check.** The address comes from Google's OpenID user-info reply and must be verified (`email_verified`) and equal the mailbox's address.
* **Hosts.** The browser signs in at `accounts.google.com`. The server calls only `oauth2.googleapis.com` (tokens), `openidconnect.googleapis.com` (user info) and `gmail.googleapis.com` (`users/me/messages/send`, JSON `{"raw": <base64url MIME>}`), through the egress proxy as the approved service `mail-provider-google`. The API uses them when `api.json` has `"google_mail": true` (`provision api --google-mail`, which needs the mailbox key).
* **Owner steps.** In the publisher's own Google Cloud project: enable the Gmail API, configure the consent screen (Internal for a Google Workspace domain; otherwise add the sending account as a test user or publish the app), create an OAuth client of type *Web application* with the redirect URI `<public origin>/api/v1/oauth/callback`, and enter its client ID and secret on the Settings screen. Claude never handles the secret. Then sign the Gmail mailbox in and run its check.
* **Test.** `test_mailbox_sender_tenant.py::test_gmail_signs_in_with_own_google_app_and_sends` (mock Google, two tenants); `googleSignIn.test.tsx`.

## Owner steps (later)

1. ~~Approve the provider hosts~~: approved 2026-12-12 (`approved-services.json`).
2. Register an OAuth app in Microsoft Entra with the redirect URI `<public origin>/api/v1/oauth/callback`. Enter its client ID and secret under the tenant's OAuth apps. Claude never handles the secret.
3. Sign in with the owner's own test mailbox for each connector and run the setup check (the manual exit check of WP-4.1).

## Tests

`services/backend/tests/test_oauth_mailboxes_tenant.py` has 6 tests:

- the authorize URL, PKCE and the state format;
- token exchange refusals, including no provider text, missing scope, wrong client, an oversized reply and no refresh token;
- host pinning;
- the Graph send shape and its error codes;
- a full two-tenant sign-in for two Graph mailboxes, with a Gmail app and a Gmail sign-in refused, every refusal path, the setup check, refresh failure, the password route refused, no secrets in responses, and the database guards;
- an expired state refused before any provider call.
