"""Small, deployment-friendly guard for API operations with side effects."""

from __future__ import annotations

import hmac
import ipaddress
from collections.abc import Mapping


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _get_header(headers: Mapping[str, str], name: str) -> str:
    value = headers.get(name)
    if value is not None:
        return value.strip()
    target = name.lower()
    for key, raw in headers.items():
        if key.lower() == target:
            return raw.strip()
    return ""


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    cleaned = host.strip().strip("[]")
    if cleaned.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _is_proxied_remote(headers: Mapping[str, str]) -> bool:
    """Return True when proxy/tunnel headers indicate a non-loopback caller."""
    if _get_header(headers, "cf-ray"):
        return True

    for header_name in ("cf-connecting-ip", "true-client-ip", "x-real-ip"):
        forwarded = _get_header(headers, header_name)
        if forwarded and not _is_loopback(forwarded):
            return True

    xff = _get_header(headers, "x-forwarded-for")
    if xff:
        hops = [part.strip() for part in xff.split(",") if part.strip()]
        if any(not _is_loopback(hop) for hop in hops):
            return True

    return False


def _presented_token(headers: Mapping[str, str]) -> str:
    api_key = _get_header(headers, "x-api-key")
    if api_key:
        return api_key
    authorization = _get_header(headers, "authorization")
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
    """Allow reads; require direct loopback or a valid token for API writes."""
    if method.upper() in SAFE_METHODS or not path.startswith("/api/"):
        return True
    # Direct loopback stays trusted for local schedulers and scripts, while
    # proxied or tunnelled traffic (e.g. Cloudflare Tunnel -> Vite -> uvicorn)
    # carries forwarding headers and must present ADMIN_API_TOKEN.
    if _is_loopback(client_host) and not _is_proxied_remote(headers):
        return True
    token = configured_token.strip()
    if not token:
        return False
    presented = _presented_token(headers)
    return bool(presented) and hmac.compare_digest(presented, token)
