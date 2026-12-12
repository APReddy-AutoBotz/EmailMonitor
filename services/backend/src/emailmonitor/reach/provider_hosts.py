"""Host names of the mail providers' sign-in and mail APIs (document 106).

Kept free of imports so the egress allowlist generator can read them.
"""

MICROSOFT_LOGIN_HOST = "login.microsoftonline.com"
MICROSOFT_GRAPH_HOST = "graph.microsoft.com"
MICROSOFT_HOSTS = frozenset({MICROSOFT_LOGIN_HOST, MICROSOFT_GRAPH_HOST})

# Owner-approved service hosts on the proxy allowlist that are not publisher hosts: no
# tenant may approve one for page fetching. The Jev host is checked against
# emailmonitor.monitor.jev_transport.JEV_HOST in the tests.
SERVICE_ONLY_HOSTS = MICROSOFT_HOSTS | frozenset({"openrouter.ai"})
