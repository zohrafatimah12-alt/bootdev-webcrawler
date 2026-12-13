"""Protections for a local, single-user web app that can start crawls.

There is no login, so the server only answers to local host names (which stops
DNS rebinding) and every state change needs this process's CSRF token and a
same-origin request (which stops other websites from submitting forms).
"""

import hmac
import secrets
from urllib.parse import urlsplit

from aiohttp import web

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
CSRF_KEY = web.AppKey("csrf_token", str)
# Public mode replaces the local names with its one public host name.
HOSTS_KEY = web.AppKey("allowed_hosts", frozenset)
HTTPS_KEY = web.AppKey("https_only", bool)
# Public mode behind the signed front end: a signed.Verifier.
PROXY_KEY = web.AppKey("proxy", object)
PROXIED = "bizlens_proxied"
# (per visitor, whole site) requests a minute, and the counter.
REQUEST_LIMIT_KEY = web.AppKey("request_limit", object)
# How many trusted proxies append to X-Forwarded-For in front of this server
# (public mode, no front-end proxy). 0 = trust none and use the socket address.
HOPS_KEY = web.AppKey("forwarded_hops", int)
INGRESS_KEY = web.AppKey("cloudflare_ingress", bool)
# Paths any Host may fetch: platform health checks (no data, nothing changes).
ANY_HOST_PATHS = ("/healthz", "/")

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'self'"
)


def new_token() -> str:
    return secrets.token_urlsafe(32)


@web.middleware
async def protect(request: web.Request, handler):
    health = request.path in ANY_HOST_PATHS and request.method in ("GET", "HEAD")
    public_host = request.host
    proxy = request.app.get(PROXY_KEY)
    if proxy is not None:
        # Behind the front-end proxy: only requests it signed, sent to this
        # server's own name. The signature covers the public host name.
        visitor = await proxy.verify(request)
        if visitor is None:
            if health:
                return await handler(request)
            raise web.HTTPForbidden(text="Use the public BizLens website.")
        if _hostname(request.host) not in proxy.backend_hosts:
            raise web.HTTPForbidden(text="BizLens does not answer on this host name.")
        request[PROXIED] = visitor
        per_visitor, overall, limiter = request.app[REQUEST_LIMIT_KEY]
        if not (limiter.allow(f"v:{visitor.key}", per_visitor, 60)
                and limiter.allow("all", overall, 60)):
            raise web.HTTPTooManyRequests(text="Too many requests. Wait a minute.",
                                          headers={"Retry-After": "60"})
        public_host = proxy.host
    host = _hostname(public_host)
    allowed = request.app.get(HOSTS_KEY, LOCAL_HOSTS)
    if host not in allowed and not health:
        raise web.HTTPForbidden(text="BizLens does not answer on this host name.")
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != public_host:
            raise web.HTTPForbidden(text="Cross-site request refused.")
        if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            raise web.HTTPForbidden(text="Cross-site request refused.")
        form = await request.post()
        sent = form.get("csrf", "")
        if not isinstance(sent, str) or not hmac.compare_digest(
                sent.encode(), request.app[CSRF_KEY].encode()):
            raise web.HTTPForbidden(text="This form expired. Reload the page and try again.")
    return await handler(request)


def _hostname(value: str):
    try:
        return urlsplit(f"//{value}").hostname
    except ValueError:
        return None


async def add_security_headers(request: web.Request, response: web.StreamResponse) -> None:
    response.headers["X-Content-Type-Options"] = "nosniff"
    # "no-referrer" would make browsers send "Origin: null" with our own forms.
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    # Always revalidate so changes show up on refresh.
    if request.app.get(HOSTS_KEY, LOCAL_HOSTS) is not LOCAL_HOSTS and \
            not request.path.startswith(("/static/", "/vendor/")):
        # Public pages are private to one visitor: no shared cache may keep them.
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
    response.headers.setdefault("Cache-Control", "no-cache")
    if request.app.get(HTTPS_KEY):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
