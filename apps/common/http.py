"""One pool of connections for every outside service, so repeated calls skip the TLS handshake."""

import httpx
from django.conf import settings

# Per phase of a request: a service that accepts the connection and then goes silent is dropped after 8 seconds.
TIMEOUT = httpx.Timeout(8.0, connect=3.0, pool=2.0)

client = httpx.Client(
    timeout=TIMEOUT,
    headers={"User-Agent": settings.OUTGOING_USER_AGENT},
    limits=httpx.Limits(max_connections=32, max_keepalive_connections=8, keepalive_expiry=60),
    follow_redirects=False,
)
