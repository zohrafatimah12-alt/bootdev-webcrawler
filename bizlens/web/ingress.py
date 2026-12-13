"""When CF-Connecting-IP may be believed (SnapDeploy, behind Cloudflare).

Off unless BIZLENS_CLOUDFLARE_INGRESS=1. Observed on the live site (2026-12-13):
the app is reached from a private address; the platform writes X-Forwarded-For
itself, as one entry holding the address that connected to it (a forged value is
removed); and Cloudflare refuses a visitor's own CF-Connecting-IP (error 1000).

So a request's CF-Connecting-IP is used only if all of these hold:
- the app's peer is a private address (the platform's own proxy);
- X-Forwarded-For is one line with one entry, inside Cloudflare's published
  ranges: the platform was called by Cloudflare, not by the visitor directly;
- there is exactly one CF-Connecting-IP, a public address outside those ranges;
- there is no CF-Worker header (a Cloudflare Worker made the request).
Otherwise the address is unknown and no AI request is allowed.

Limit: Cloudflare's ranges are shared by all its customers, so this shows the
request came from Cloudflare's network, not that it came through SnapDeploy's
own zone. See docs/OPERATIONS.md.
"""

from __future__ import annotations

import ipaddress

from aiohttp import web

# https://www.cloudflare.com/ips-v4 and ips-v6, read 2026-12-13.
CLOUDFLARE = tuple(ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
    "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22", "2400:cb00::/32",
    "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32",
    "2a06:98c0::/29", "2c0f:f248::/32"))


def address_of(raw: str):
    """A bare IP address (IPv4-mapped unwrapped), or None."""
    try:
        address = ipaddress.ip_address((raw or "").strip().split("%")[0])
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def in_cloudflare(address) -> bool:
    return address is not None and any(address in network for network in CLOUDFLARE)


def check(request: web.Request) -> tuple[str, list[tuple[str, bool]]]:
    """(the visitor's address or "", every condition with whether it holds)."""
    peer = address_of(request.remote or "")
    lines = request.headers.getall("X-Forwarded-For", [])
    edge = address_of(lines[0]) if len(lines) == 1 else None    # "a, b" is not an address
    sent = request.headers.getall("CF-Connecting-IP", [])
    visitor = address_of(sent[0]) if len(sent) == 1 else None
    conditions = [
        ("The app is reached from a private address",
         peer is not None and not peer.is_global),
        ("X-Forwarded-For is a single Cloudflare address", in_cloudflare(edge)),
        ("One CF-Connecting-IP, public and not Cloudflare's own",
         visitor is not None and visitor.is_global and not visitor.is_multicast
         and not in_cloudflare(visitor)),
        ("Not sent by a Cloudflare Worker", "CF-Worker" not in request.headers),
    ]
    return (str(visitor) if all(ok for _, ok in conditions) else ""), conditions
