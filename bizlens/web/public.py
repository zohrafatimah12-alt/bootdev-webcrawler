"""Public mode: what changes when BizLens runs on a public host.

Off unless BIZLENS_PUBLIC_HOST is set. Then:
- only that host name is answered (plus /healthz for the platform's checks);
- every visitor gets a private workspace (web/workspaces.py) and can collect,
  analyze with AI, compare, review and export within shared limits (web/quota.py);
- only the owner, signed in with BIZLENS_OWNER_CODE, can open Settings and see
  usage. The owner cannot open visitors' workspaces through the site.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass

from aiohttp import web

from bizlens.web.quota import Limits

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
        return cls(host, code, secret.encode(), Limits.from_environment(environment))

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


def client_ip(request: web.Request) -> str:
    """The address the hosting proxy saw (the last X-Forwarded-For entry).

    Earlier entries can be written by the visitor, so they are ignored.
    """
    forwarded = request.headers.get("X-Forwarded-For", "")
    last = forwarded.split(",")[-1].strip() if forwarded else ""
    return last[:64] or (request.remote or "unknown")


def gemini_requests_last_day(connection) -> int:
    """Analyses saved in one database in the last 24 hours, whatever the outcome."""
    return connection.execute(
        "SELECT count(*) FROM analyses WHERE engine != 'python-recheck' "
        "AND created_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-1 day')").fetchone()[0]
