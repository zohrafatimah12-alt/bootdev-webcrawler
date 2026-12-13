"""Public mode: what changes when BizLens runs on a public host.

Off unless BIZLENS_PUBLIC_HOST is set. Then:
- only that host name is answered (plus /healthz for the platform's checks);
- every visitor gets a private workspace (web/workspaces.py) and can collect,
  analyze with AI, compare, review and export within shared limits (web/quota.py);
- only the owner, signed in with BIZLENS_OWNER_CODE, can open Settings and see
  usage. The owner cannot open visitors' workspaces through the site.

Behind a proxy (BIZLENS_PROXY_SECRET set; the Vercel front end):
- every request except GET /healthz must carry the secret in X-BizLens-Proxy,
  which the proxy sets (overwriting anything a visitor sends), so nobody can go
  around the proxy's address and country headers by calling the backend;
- the public host comes from X-Forwarded-Host, the visitor's address from the
  first X-Forwarded-For entry (the proxy overwrites that header) and the
  country from X-Vercel-IP-Country. These headers are ignored without the secret.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass, field

from aiohttp import web

from bizlens.web import ingress
from bizlens.web.quota import Limits
from bizlens.web.security import HOPS_KEY, INGRESS_KEY

OWNER_COOKIE = "bizlens_owner"
SESSION_SECONDS = 12 * 3600
MIN_CODE_LENGTH = 24
MIN_SECRET_LENGTH = 32
HOST_PATTERN = re.compile(
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


@dataclass
class PublicConfig:
    host: str
    owner_code: str
    secret: bytes
    limits: Limits
    proxy_secret: str = ""                       # shared with the front-end proxy
    backend_hosts: frozenset = field(default_factory=frozenset)
    forwarded_hops: int = 0                      # trusted proxies (BIZLENS_PROXY_HOPS)
    geoip_path: str = ""                         # country table (BIZLENS_GEOIP)
    cloudflare_ingress: bool = False             # web/ingress.py

    @classmethod
    def from_environment(cls, environment=os.environ) -> "PublicConfig | None":
        host = environment.get("BIZLENS_PUBLIC_HOST", "").strip().lower()
        if not host:
            return None
        if not HOST_PATTERN.match(host):
            raise ValueError("BIZLENS_PUBLIC_HOST must be a plain host name, "
                             "such as bizlens-ai.onrender.com")
        code = environment.get("BIZLENS_OWNER_CODE", "")
        if len(code) < MIN_CODE_LENGTH:
            raise ValueError(f"Public mode needs BIZLENS_OWNER_CODE of at least "
                             f"{MIN_CODE_LENGTH} characters.")
        secret = environment.get("BIZLENS_SECRET_KEY", "")
        if len(secret) < MIN_SECRET_LENGTH or secret == code:
            raise ValueError(f"Public mode needs BIZLENS_SECRET_KEY of at least "
                             f"{MIN_SECRET_LENGTH} characters, different from the owner code. "
                             "It keeps visitors' workspace cookies valid across restarts.")
        proxy = environment.get("BIZLENS_PROXY_SECRET", "")
        if proxy and (len(proxy) < MIN_SECRET_LENGTH or proxy in (code, secret)):
            raise ValueError(f"BIZLENS_PROXY_SECRET needs at least {MIN_SECRET_LENGTH} "
                             "characters and must differ from the other secrets.")
        backend = {h.strip().lower() for h in (
            environment.get("RENDER_EXTERNAL_HOSTNAME", ""),
            environment.get("BIZLENS_BACKEND_HOST", "")) if h.strip()}
        if proxy and not backend:
            raise ValueError("Behind a proxy, set BIZLENS_BACKEND_HOST to this server's own "
                             "host name (Render sets RENDER_EXTERNAL_HOSTNAME itself).")
        if bad := [h for h in backend if not HOST_PATTERN.match(h)]:
            raise ValueError(f"Not a host name: {bad[0]}")
        hops = environment.get("BIZLENS_PROXY_HOPS", "0").strip()
        if not hops.isdigit() or int(hops) > 3:
            raise ValueError("BIZLENS_PROXY_HOPS must be 0, 1, 2 or 3.")
        cloudflare = environment.get("BIZLENS_CLOUDFLARE_INGRESS", "0").strip()
        if cloudflare not in ("0", "1"):
            raise ValueError("BIZLENS_CLOUDFLARE_INGRESS must be 0 or 1.")
        if cloudflare == "1" and (proxy or int(hops)):
            raise ValueError("BIZLENS_CLOUDFLARE_INGRESS=1 cannot be combined with "
                             "BIZLENS_PROXY_HOPS or BIZLENS_PROXY_SECRET.")
        return cls(host, code, secret.encode(), Limits.from_environment(environment),
                   proxy, frozenset(backend), int(hops),
                   environment.get("BIZLENS_GEOIP", "").strip(), cloudflare == "1")

    def csrf_token(self) -> str:
        """Stable across restarts (free hosts sleep), so open forms keep working."""
        return hmac.new(self.secret, b"csrf", "sha256").hexdigest()

    # ---- proxy -------------------------------------------------------------------

    def proxied(self, request: web.Request) -> bool:
        sent = request.headers.get("X-BizLens-Proxy", "")
        return bool(self.proxy_secret) and hmac.compare_digest(
            sent.encode(), self.proxy_secret.encode())

    # ---- owner session -------------------------------------------------------

    def code_matches(self, sent: str) -> bool:
        return hmac.compare_digest(hashlib.sha256(sent.encode()).digest(),
                                   hashlib.sha256(self.owner_code.encode()).digest())

    def _owner_signature(self, expires: str) -> str:
        # The owner code is part of the key, so changing it signs everyone out.
        key = self.secret + hashlib.sha256(self.owner_code.encode()).digest()
        return hmac.new(key, f"owner:{expires}".encode(), "sha256").hexdigest()

    def session_value(self, now: float | None = None) -> str:
        expires = str(int((now or time.time()) + SESSION_SECONDS))
        return f"{expires}.{self._owner_signature(expires)}"

    def session_valid(self, value: str | None, now: float | None = None) -> bool:
        if not value or "." not in value:
            return False
        expires, signature = value.split(".", 1)
        if not expires.isdigit() or int(expires) < (now or time.time()):
            return False
        return hmac.compare_digest(signature, self._owner_signature(expires))


class RateLimiter:
    """Counts events per key in a sliding window (memory only; sign-in attempts)."""

    def __init__(self):
        self.events: dict[str, list[float]] = {}

    def allow(self, key: str, limit: int, window: float, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        recent = [t for t in self.events.get(key, []) if now - t < window]
        if len(recent) >= limit:
            self.events[key] = recent
            return False
        self.events[key] = [*recent, now]
        if len(self.events) > 5000:          # bound memory
            for stale in [k for k, v in self.events.items() if not v or now - v[-1] > window]:
                del self.events[stale]
        return True


PROXIED_KEY = "bizlens_proxied"          # set on the request by the security check


def client_ip(request: web.Request) -> str:
    """The visitor's address.

    - Through the verified front-end proxy: the first X-Forwarded-For entry,
      which that proxy writes itself.
    - Otherwise, with N trusted proxies (BIZLENS_PROXY_HOPS): the Nth entry from
      the right, the one the outermost trusted proxy added. Entries further left
      can be written by the visitor and are never used.
    - With BIZLENS_CLOUDFLARE_INGRESS: CF-Connecting-IP, only when the checks in
      web/ingress.py all hold; otherwise the socket address.
    - With no trusted proxy (the default): the socket address.
    """
    entries = [e.strip() for e in request.headers.get("X-Forwarded-For", "").split(",")]
    entries = [e for e in entries if e]
    if request.get(PROXIED_KEY) and entries:
        return entries[0][:64]
    if request.app.get(INGRESS_KEY):
        return ingress.check(request)[0] or request.remote or "unknown"
    hops = request.app.get(HOPS_KEY, 0)
    if hops and len(entries) >= hops:
        return entries[-hops][:64]
    return request.remote or "unknown"


GEO_KEY = web.AppKey("country_table", object)   # bizlens.geoip.CountryTable or None


def visitor_country(request: web.Request) -> str:
    """Two-letter country estimate, or "" when unknown.

    From the verified front-end proxy's header, otherwise from the offline DB-IP
    table and the visitor address chosen by client_ip()."""
    if request.get(PROXIED_KEY):
        country = request.headers.get("X-Vercel-IP-Country", "").strip().upper()
        return country if re.fullmatch(r"[A-Z]{2}", country) else ""
    table = request.app.get(GEO_KEY)
    if table is None:
        return ""
    if request.app.get(INGRESS_KEY):
        address = ingress.check(request)[0]          # never the fallback address
    else:
        address = client_ip(request)
        if ingress.in_cloudflare(ingress.address_of(address)):
            return ""                  # an edge server is not where the visitor is
    return table.country(address) if address else ""


def gemini_requests_last_day(connection) -> int:
    """Analyses saved in one database in the last 24 hours, whatever the outcome."""
    return connection.execute(
        "SELECT count(*) FROM analyses WHERE engine != 'python-recheck' "
        "AND created_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-1 day')").fetchone()[0]
