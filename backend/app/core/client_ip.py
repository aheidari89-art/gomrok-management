"""Find the real client address of a request, also behind a reverse proxy.

In the Docker deployment nginx forwards every API call to the API container.
Without help, all users would share the proxy address: one rate-limit bucket,
one IP in the session and audit log. A proxy listed in TRUSTED_PROXIES may
name the client in X-Forwarded-For or X-Real-IP. The forwarded list is read
from the right, so a client cannot prepend a forged address.
"""
from __future__ import annotations

import ipaddress

from starlette.requests import Request

from app.core.config import settings


def _parse_trusted(value: str) -> tuple[list, set[str]]:
    networks: list = []
    literals: set[str] = set()
    for item in (value or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            literals.add(item)
    return networks, literals


def _is_trusted(host: str, networks: list, literals: set[str]) -> bool:
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host in literals
    return any(address in network for network in networks)


def client_ip(request: Request, trusted_proxies: str | None = None) -> str:
    """Return the client address, trusting proxy headers only from a trusted peer."""
    peer = request.client.host if request.client else ""
    if not peer:
        return "unknown"
    trusted = settings.trusted_proxies if trusted_proxies is None else trusted_proxies
    networks, literals = _parse_trusted(trusted)
    if not _is_trusted(peer, networks, literals):
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        for item in reversed([part.strip() for part in forwarded.split(",")]):
            try:
                ipaddress.ip_address(item)
            except ValueError:
                continue
            if not _is_trusted(item, networks, literals):
                return item
    real = (request.headers.get("x-real-ip") or "").strip()
    if real:
        try:
            ipaddress.ip_address(real)
            return real
        except ValueError:
            pass
    return peer
