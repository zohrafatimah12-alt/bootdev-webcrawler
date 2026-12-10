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
    try:
        host = urlsplit(f"//{request.host}").hostname
    except ValueError:
        host = None
    allowed = request.app.get(HOSTS_KEY, LOCAL_HOSTS)
    if host not in allowed and not (request.path == "/healthz" and request.method == "GET"):
        raise web.HTTPForbidden(text="BizLens does not answer on this host name.")
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            raise web.HTTPForbidden(text="Cross-site request refused.")
        if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            raise web.HTTPForbidden(text="Cross-site request refused.")
        form = await request.post()
        sent = form.get("csrf", "")
        if not isinstance(sent, str) or not hmac.compare_digest(
                sent.encode(), request.app[CSRF_KEY].encode()):
            raise web.HTTPForbidden(text="This form expired. Reload the page and try again.")
    return await handler(request)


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
    response.headers.setdefault("Cache-Control", "no-cache")
    if request.app.get(HTTPS_KEY):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
