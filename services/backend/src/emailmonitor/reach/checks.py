"""Mailbox setup checks (WP-4.1, NR-R04): login test and SPF, DKIM and DMARC lookup.

Both checks return short codes only. A server's own error text can repeat the user
name or other account details, so it is never kept, logged or returned. A missing or
weak DNS record is a warning shown to the owner, never a silent pass.

The DNS lookup and the login test are passed in: tests use fakes, and a deployment
wires real ones only after the owner approves the outbound connections (mail
servers are not reached through the HTTP egress proxy).
"""

from __future__ import annotations

import imaplib
import smtplib
import ssl
from collections.abc import Callable, Sequence
from dataclasses import dataclass

# TXT records of a DNS name; raises LookupError when the lookup itself fails.
TxtLookup = Callable[[str], Sequence[str]]


@dataclass(frozen=True)
class LoginTarget:
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    username: str


# Returns "ok" or a failure code; never raises with account details.
LoginProbe = Callable[[LoginTarget, str], str]


def domain_warnings(domain: str, lookup: TxtLookup | None, dkim_selector: str | None) -> list[str]:
    """Warning codes for the sending domain; an empty list means all three look present."""
    if lookup is None:
        return ["dns_check_unavailable"]
    warnings: list[str] = []
    try:
        spf = [r for r in lookup(domain) if r.lower().startswith("v=spf1")]
        dmarc = [r for r in lookup("_dmarc." + domain) if r.lower().startswith("v=dmarc1")]
        dkim = (
            None
            if dkim_selector is None
            else [r for r in lookup(f"{dkim_selector}._domainkey.{domain}") if "p=" in r]
        )
    except LookupError:
        return ["dns_lookup_failed"]
    if not spf:
        warnings.append("spf_missing")
    elif len(spf) > 1:
        warnings.append("spf_multiple_records")
    elif spf[0].split()[-1].lower() in ("+all", "all"):
        warnings.append("spf_allows_any_sender")
    if not dmarc:
        warnings.append("dmarc_missing")
    else:
        tags = {
            k.strip().lower(): v.strip().lower()
            for k, _, v in (part.partition("=") for part in dmarc[0].split(";"))
        }
        if tags.get("p", "none") == "none":
            warnings.append("dmarc_policy_none")
    if dkim is None:
        warnings.append("dkim_selector_not_given")
    elif not dkim:
        warnings.append("dkim_missing")
    return warnings


def imap_smtp_login(target: LoginTarget, secret: str, timeout: float = 20.0) -> str:
    """Log in to IMAP over TLS and SMTP over TLS; send nothing, read nothing."""
    context = ssl.create_default_context()
    try:
        with imaplib.IMAP4_SSL(
            target.imap_host, target.imap_port, ssl_context=context, timeout=timeout
        ) as imap:
            imap.login(target.username, secret)
            imap.logout()
    except imaplib.IMAP4.error:
        return "imap_login_refused"
    except (TimeoutError, OSError, ssl.SSLError):
        return "imap_unreachable"
    try:
        if target.smtp_port == 465:
            smtp: smtplib.SMTP = smtplib.SMTP_SSL(
                target.smtp_host, target.smtp_port, timeout=timeout, context=context
            )
        else:
            smtp = smtplib.SMTP(target.smtp_host, target.smtp_port, timeout=timeout)
            smtp.starttls(context=context)
        with smtp:
            smtp.login(target.username, secret)
    except smtplib.SMTPAuthenticationError:
        return "smtp_login_refused"
    except smtplib.SMTPNotSupportedError:
        return "smtp_tls_unavailable"
    except (TimeoutError, smtplib.SMTPException, OSError, ssl.SSLError):
        return "smtp_unreachable"
    return "ok"
