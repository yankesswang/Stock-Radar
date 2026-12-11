"""Small, deployment-friendly guard for API operations with side effects."""

from __future__ import annotations

import hmac
import ipaddress
from collections.abc import Mapping


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Writes that only pull from the owner's configured source (no caller-supplied
# data) and keep a backup — harmless if a stranger triggers them, so they work
# through the tunnel without the admin token.
TOKENLESS_WRITES = frozenset({
    ("POST", "/api/portfolio/csv/sync"),   # Google Sheet → portfolio.csv (backed up)
})


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _presented_token(headers: Mapping[str, str]) -> str:
    api_key = headers.get("x-api-key", "").strip()
    if api_key:
        return api_key
    authorization = headers.get("authorization", "").strip()
    scheme, separator, value = authorization.partition(" ")
    if separator and scheme.lower() == "bearer":
        return value.strip()
    return ""


def mutation_is_authorized(
    *,
    method: str,
    path: str,
    client_host: str | None,
    headers: Mapping[str, str],
    configured_token: str,
) -> bool:
    """Allow reads; require loopback or the configured token for API writes."""
    if method.upper() in SAFE_METHODS or not path.startswith("/api/"):
        return True
    if (method.upper(), path.rstrip("/")) in TOKENLESS_WRITES:
        return True
    # Loopback stays trusted even with a token configured: local schedulers and
    # scripts call the API directly. Tunnelled traffic is not loopback because
    # uvicorn resolves the client from X-Forwarded-For (Cloudflare always sets it).
    if _is_loopback(client_host):
        return True
    token = configured_token.strip()
    if not token:
        return False
    presented = _presented_token(headers)
    return bool(presented) and hmac.compare_digest(presented, token)
