"""Owner-only view of how a request reaches the app (proxy headers, country).

Read-only, and it describes the request without ever returning an address or a
header value: only counts, categories, positions and two-letter country codes.
Nothing here is logged or stored, and nothing here changes which address the
site trusts (that stays in web/public.py client_ip()).
"""

from __future__ import annotations

import ipaddress
import re

from aiohttp import web

from bizlens.web import ingress
from bizlens.web.public import PROXIED_KEY, client_ip, GEO_KEY, visitor_country
from bizlens.web.security import HOPS_KEY, INGRESS_KEY

PATH = "/owner/network"
# A documentation address (RFC 5737): never a real visitor. The page's own test
# sends it as a forged value to see where such a value lands.
MARKER = "192.0.2.123"
# Sent by the page's test as CF-Worker (".invalid" can never be a real zone).
WORKER_MARKER = "forged-test.invalid"
# Sent by the page's test as X-Vercel-IP-Country.
FORGED_COUNTRY = "AQ"
OTHER_HEADERS = ("CF-Connecting-IP", "X-Real-IP")
MAX_LINES, MAX_ENTRIES = 5, 12           # keeps the page small for hostile input
# Well-known public resolvers, to check the country table itself. None: any
# country. They are anycast (served from many places), so no country is certain;
# for the IPv6 one and 1.1.1.1 only the presence of data is checked.
TABLE_CHECKS = (("8.8.8.8", "US"), ("8.8.4.4", "US"),
                ("2001:4860:4860::8888", None), ("1.1.1.1", None))
WITH_PORT = re.compile(r"^(?:\[(?P<v6>[^\]]*)\](?::\d{1,5})?|(?P<v4>[\d.]+):\d{1,5})$")


def parse(raw: str):
    """(address or None, whether a port was attached)."""
    text = raw.strip().strip('"')
    match = WITH_PORT.match(text)
    port = False
    if match:
        inner = match["v6"] if match["v6"] is not None else match["v4"]
        port = not text.endswith("]")
        text = inner
    try:
        address = ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return None, port
    return getattr(address, "ipv4_mapped", None) or address, port


def kind(address) -> str:
    if address is None:
        return "malformed"
    if str(address) == MARKER:
        return "test value"
    if ingress.in_cloudflare(address):
        return "Cloudflare"
    return "public" if address.is_global else "private or internal"


def worker_zone(values: list[str], host: str) -> str:
    """Which kind of zone CF-Worker names, without returning the value."""
    if not values:
        return ""
    if len(values) > 1:
        return "several values"
    zone = values[0].strip().lower().rstrip(".")
    labels = host.split(".")
    if zone == WORKER_MARKER:
        return "test value"
    if zone in {".".join(labels[i:]) for i in range(len(labels) - 1)}:
        return "this site's own parent domain"
    if zone == "snapdeploy.dev" or zone.endswith(".snapdeploy.dev"):
        return "snapdeploy.dev"
    return "another domain"


def _split(value: str) -> list[str]:
    return [e.strip() for e in value.split(",") if e.strip()]


def report(request: web.Request, forged: bool = False) -> dict:
    table = request.app.get(GEO_KEY)

    def country(address) -> str:
        return table.country(str(address)) if table is not None and address else ""

    hops = request.app.get(HOPS_KEY, 0)
    guarded = bool(request.app.get(INGRESS_KEY))
    verified, conditions = ingress.check(request)
    lines = [_split(v) for v in request.headers.getall("X-Forwarded-For", [])]
    first = lines[0] if lines else []
    proxied = request.get(PROXIED_KEY) is not None
    # The same choice client_ip() makes (it reads the first header line only).
    if proxied:
        chosen = None
        selected = "the signed front end's pseudonym for the visitor"
    elif hops and len(first) >= hops:
        chosen = (1, hops)
        selected = f"entry {hops} from the right of header line 1"
    elif guarded:
        chosen = None
        selected = ("CF-Connecting-IP, after the Cloudflare checks" if verified else
                    "no visitor address: a Cloudflare check failed")
    else:
        chosen = None
        selected = ("the connecting address, because no proxy is trusted" if not hops else
                    "the connecting address, because header line 1 has too few entries")

    entries, seen = [], []
    for number, line in enumerate(lines[:MAX_LINES], 1):
        for position, raw in enumerate(reversed(line), 1):      # rightmost first
            if position > MAX_ENTRIES:
                break
            address, port = parse(raw)
            seen.append((number, position, address))
            entries.append({"line": number, "position": position, "kind": kind(address),
                            "port": port, "country": country(address),
                            "selected": (number, position) == chosen})

    def places(address) -> list[str]:
        return [f"line {n}, entry {p}" for n, p, other in seen
                if address is not None and other == address]

    others = []
    for name in OTHER_HEADERS:
        values = request.headers.getall(name, [])
        address, port = parse(values[0]) if values else (None, False)
        others.append({"name": name, "count": len(values),
                       "kind": kind(address) if values else "", "port": port,
                       "country": country(address), "matches": places(address)})
    forwarded = ",".join(request.headers.getall("Forwarded", []))
    fors = [parse(v) for v in re.findall(r'(?i)\bfor=("[^"]*"|[^;,\s]+)', forwarded)]
    others.append({"name": "Forwarded", "count": len(request.headers.getall("Forwarded", [])),
                   "kind": ", ".join(kind(a) for a, _ in fors[:MAX_ENTRIES]),
                   "port": any(p for _, p in fors), "country": "",
                   "matches": [m for a, _ in fors[:MAX_ENTRIES] for m in places(a)]})

    workers = request.headers.getall("CF-Worker", [])
    peer, _ = parse(request.remote or "")
    chosen_address, _ = parse(client_ip(request))
    landed = [f"line {e['line']}, entry {e['position']}" for e in entries
              if e["kind"] == "test value"]
    carrying = [o["name"] for o in others[1:] if "test value" in o["kind"]]
    checks = []
    for address, expected in TABLE_CHECKS:
        found = table.country(address) if table is not None else ""
        checks.append({"address": address, "expected": expected or "any country",
                       "found": found, "ok": bool(found) and expected in (None, found)})
    return {
        "forged": forged, "hops": hops, "proxied": proxied,
        "line_count": len(lines), "entry_count": sum(map(len, lines)), "entries": entries,
        "truncated": len(lines) > MAX_LINES or any(len(l) > MAX_ENTRIES for l in lines),
        "selected": selected,
        "selected_kind": "a pseudonym, no address" if proxied else kind(chosen_address),
        "country": visitor_country(request), "peer_kind": kind(peer), "others": others,
        "landed": landed, "carrying": carrying,
        "unsafe": kind(chosen_address) == "test value",
        # The test also claims to be in Antarctica; the front end's host must
        # overwrite that, or a visitor could choose their own country.
        "country_forged": forged and proxied and visitor_country(request) == FORGED_COUNTRY,
        "table_loaded": table is not None, "range_count": len(table) if table else 0,
        "checks": checks,
        "worker": worker_zone(workers, request.host.split(":")[0].lower()),
        "cf_forged": "test value" in others[0]["kind"],
        "guarded": guarded, "conditions": conditions,
        "guarded_country": country(verified),
    }
