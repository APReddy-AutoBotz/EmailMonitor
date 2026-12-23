"""Host names of the mail providers' sign-in and mail APIs (document 106).

Kept free of imports so the egress allowlist generator can read them.
"""

MICROSOFT_LOGIN_HOST = "login.microsoftonline.com"
MICROSOFT_GRAPH_HOST = "graph.microsoft.com"
MICROSOFT_HOSTS = frozenset({MICROSOFT_LOGIN_HOST, MICROSOFT_GRAPH_HOST})

# Gmail (decision D5, option A): each publisher's own Google app. The browser signs in
# at accounts.google.com; the server only calls the token, user-info and Gmail hosts.
GOOGLE_SIGN_IN_HOST = "accounts.google.com"
GOOGLE_TOKEN_HOST = "oauth2.googleapis.com"
GOOGLE_USERINFO_HOST = "openidconnect.googleapis.com"
GOOGLE_GMAIL_HOST = "gmail.googleapis.com"
GOOGLE_HOSTS = frozenset({GOOGLE_TOKEN_HOST, GOOGLE_USERINFO_HOST, GOOGLE_GMAIL_HOST})

# Signing in to EmailMonitor with Google (decision D8; hosts approved by the owner on
# 2026-12-23, document 119): discovery, token exchange and signing keys. This is the API's
# own sign-in; it gives no access to anyone's mail.
GOOGLE_KEYS_HOST = "www.googleapis.com"
GOOGLE_IDENTITY_HOSTS = frozenset({GOOGLE_SIGN_IN_HOST, GOOGLE_TOKEN_HOST, GOOGLE_KEYS_HOST})

# Owner-approved service hosts on the proxy allowlist that are not publisher hosts: no
# tenant may approve one for page fetching. The Jev host is checked against
# emailmonitor.monitor.jev_transport.JEV_HOST in the tests.
SERVICE_ONLY_HOSTS = (
    MICROSOFT_HOSTS
    | GOOGLE_HOSTS
    | GOOGLE_IDENTITY_HOSTS
    # Jev, and the PMC Cloud Service (document 113), which has its own gateway.
    | frozenset({"openrouter.ai", "pmc-oa-opendata.s3.amazonaws.com"})
)
