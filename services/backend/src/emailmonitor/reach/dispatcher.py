"""The sending dispatcher (document 106, "Sender wiring").

Campaigns, the digest and acknowledgements prepare one message and check the seed
list or go-live, suppression and pacing themselves; then they hand the message to the
deployment's sender with ``deliver``. This dispatcher sends it from the chosen mailbox:
it reads the mailbox's sealed refresh token and the tenant's sealed provider app
secret through ``emailmonitor.mailbox_sender_secret`` (in the caller's own tenant
session), opens them with the deployment's key, gets a fresh access token and sends
through Graph or the Gmail API. Every failure is a short ``SendRefused`` code; no token,
secret or provider text leaves this module.

When the provider rotates the refresh token, the new one is sealed and stored through
``emailmonitor.store_rotated_refresh_token`` on top of the secret row that was used
(migration ``0062_rotated_refresh_tokens``), so the mailbox stays signed in.

Microsoft 365 and Gmail (decision D5) mailboxes can send. IMAP/SMTP sending needs SMTP through
the egress proxy, which has no approved host yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import getaddresses
from uuid import UUID

from sqlalchemy import Connection, text

from emailmonitor.reach.campaigns import SendRefused
from emailmonitor.reach.oauth import (
    Client,
    OAuthHTTP,
    OAuthRefused,
    client_slot,
    refresh,
    refresh_token_of,
    send_message,
    store_rotation,
)
from emailmonitor.reach.secrets import Sealed, SecretBox, SecretUnavailable


@dataclass(frozen=True)
class MailboxSender:
    secrets: SecretBox
    http: OAuthHTTP

    def __call__(self, mailbox_id: UUID, message: EmailMessage) -> None:
        # Sending needs the caller's tenant session; see ``deliver``.
        raise SendRefused("tenant_session_required")

    def deliver(
        self, c: Connection, organization_id: UUID, mailbox_id: UUID, message: EmailMessage
    ) -> None:
        row = (
            c.execute(
                text("SELECT * FROM emailmonitor.mailbox_sender_secret(:org,:id)"),
                {"org": organization_id, "id": mailbox_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise SendRefused("mailbox_cannot_send")
        senders = [address.lower() for _, address in getaddresses(message.get_all("From", []))]
        if senders != [str(row["address"]).lower()]:
            raise SendRefused("sender_mismatch")
        try:
            secret = self.secrets.open(
                organization_id,
                mailbox_id,
                Sealed(int(row["key_version"]), bytes(row["nonce"]), bytes(row["ciphertext"])),
            )
            app_secret = self.secrets.open(
                organization_id,
                client_slot(str(row["connector"])),
                Sealed(
                    int(row["client_key_version"]),
                    bytes(row["client_nonce"]),
                    bytes(row["client_ciphertext"]),
                ),
            )
        except SecretUnavailable:
            raise SendRefused("secret_unavailable") from None
        token = refresh_token_of(secret)
        del secret
        if token is None:
            raise SendRefused("secret_unavailable")
        client = Client(
            str(row["connector"]), str(row["client_id"]), str(row["directory"]), app_secret
        )
        try:
            tokens = refresh(self.http, client, token)
        except OAuthRefused as refused:
            raise SendRefused(refused.code) from None
        store_rotation(
            c,
            self.secrets,
            organization_id,
            mailbox_id,
            int(row["secret_row_version"]),
            token,
            tokens.refresh_token,
        )
        try:
            send_message(self.http, client.provider, tokens.access_token, message)
        except OAuthRefused as refused:
            raise SendRefused(refused.code) from None
