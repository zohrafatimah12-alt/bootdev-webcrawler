"""Public mode: what changes when BizLens runs on a public host.

Off unless BIZLENS_PUBLIC_HOST is set. Then:
- only that host name is answered (plus /healthz for the platform's checks);
- visitors can collect websites within small limits, browse, compare and export;
- only the owner, signed in with BIZLENS_OWNER_CODE, can send anything to Gemini,
  record review decisions, change competitors or see settings;
- Gemini requests have a daily cap counted from the database, so restarts do not
  reset it.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from dataclasses import dataclass, field

from aiohttp import web

OWNER_COOKIE = "bizlens_owner"
SESSION_SECONDS = 12 * 3600
MIN_CODE_LENGTH = 24
HOST_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


def _int(environment, name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(environment.get(name, default))))
    except ValueError:
        return default


@dataclass
class PublicConfig:
    host: str
    owner_code: str
    max_pages: int = 10
    max_extra_urls: int = 2
    visitor_collections_per_hour: int = 3
    site_collections_per_hour: int = 10
    gemini_per_day: int = 5
    secret: bytes = field(default_factory=lambda: secrets.token_bytes(32))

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
        return cls(
            host, code,
            max_pages=_int(environment, "BIZLENS_PUBLIC_MAX_PAGES", 10, 1, 20),
            visitor_collections_per_hour=_int(
                environment, "BIZLENS_VISITOR_COLLECTIONS_PER_HOUR", 3, 1, 10),
            site_collections_per_hour=_int(
                environment, "BIZLENS_SITE_COLLECTIONS_PER_HOUR", 10, 1, 30),
            gemini_per_day=_int(environment, "BIZLENS_GEMINI_DAILY_LIMIT", 5, 0, 20))

    # ---- owner session -------------------------------------------------------

    def code_matches(self, sent: str) -> bool:
        return hmac.compare_digest(hashlib.sha256(sent.encode()).digest(),
                                   hashlib.sha256(self.owner_code.encode()).digest())

    def session_value(self, now: float | None = None) -> str:
        expires = int((now or time.time()) + SESSION_SECONDS)
        signature = hmac.new(self.secret, f"owner:{expires}".encode(), "sha256").hexdigest()
        return f"{expires}.{signature}"

    def session_valid(self, value: str | None, now: float | None = None) -> bool:
        if not value or "." not in value:
            return False
        expires, signature = value.split(".", 1)
        if not expires.isdigit() or int(expires) < (now or time.time()):
            return False
        expected = hmac.new(self.secret, f"owner:{expires}".encode(), "sha256").hexdigest()
        return hmac.compare_digest(signature, expected)


class RateLimiter:
    """Counts events per key in a sliding window (memory only)."""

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
    """Analyses sent in the last 24 hours, whatever their outcome."""
    return connection.execute(
        "SELECT count(*) FROM analyses WHERE engine != 'python-recheck' "
        "AND created_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-1 day')").fetchone()[0]
