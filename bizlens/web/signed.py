"""Requests signed by the front-end proxy (frontend/middleware.js).

The proxy runs on Vercel. It reads the visitor's country and address from
headers Vercel sets itself, and signs them together with the request using a
secret only the two servers hold. The browser never sees the secret, and this
server believes nothing about a visitor that is not inside a valid signature.

Signature: hex HMAC-SHA256 over these lines, joined with "\n":
    v1, method, path and query, public host, timestamp, nonce,
    country, visitor, hex SHA-256 of the body
`visitor` is a keyed hash of the address made by the proxy, so this server never
receives the address. Forwarded, X-Forwarded-For and CF-Connecting-IP are not
read.

A request is refused if a header is missing or repeated, the signature does not
match, the timestamp is more than MAX_SKEW seconds off, the nonce was seen
before, or it changes data and was signed before this server started (the nonce
memory does not survive a restart).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from dataclasses import dataclass

from aiohttp import web

PREFIX = "X-BizLens-"
FIELDS = ("Timestamp", "Nonce", "Country", "Visitor", "Signature")
MAX_SKEW = 60                       # seconds of clock difference allowed
MAX_NONCES = 50_000                 # beyond this, refuse rather than forget
NONCE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
COUNTRY = re.compile(r"^([A-Z]{2})?$")
VISITOR = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class Visitor:
    country: str                    # "" when the proxy does not know it
    key: str                        # pseudonym for limits


def signature(secret: str, method: str, path: str, host: str, timestamp: str,
              nonce: str, country: str, visitor: str, body: bytes) -> str:
    message = "\n".join(("v1", method, path, host, timestamp, nonce, country, visitor,
                         hashlib.sha256(body).hexdigest()))
    return hmac.new(secret.encode(), message.encode(), "sha256").hexdigest()


class Verifier:
    def __init__(self, secret: str, host: str, backend_hosts: frozenset,
                 clock=time.time):
        self.secret, self.host, self.backend_hosts = secret, host, backend_hosts
        self.clock = clock
        self.started = clock()
        self.seen: dict[str, float] = {}          # nonce -> when it can be forgotten

    async def verify(self, request: web.Request) -> Visitor | None:
        sent = {}
        for name in FIELDS:
            values = request.headers.getall(PREFIX + name, [])
            if len(values) != 1:
                return None
            sent[name] = values[0]
        timestamp, nonce = sent["Timestamp"], sent["Nonce"]
        country, visitor = sent["Country"], sent["Visitor"]
        if not (timestamp.isascii() and timestamp.isdigit() and len(timestamp) <= 12
                and NONCE.match(nonce) and COUNTRY.match(country) and VISITOR.match(visitor)):
            return None
        now, signed_at = self.clock(), int(timestamp)
        if abs(now - signed_at) > MAX_SKEW:
            return None
        if request.method not in ("GET", "HEAD") and signed_at < self.started - 5:
            return None
        expected = signature(self.secret, request.method, request.raw_path, self.host,
                             timestamp, nonce, country, visitor, await request.read())
        if not hmac.compare_digest(expected.encode(), sent["Signature"].encode()):
            return None
        # Only genuine requests are remembered, so strangers cannot fill the memory.
        if len(self.seen) >= MAX_NONCES:
            self.seen = {n: until for n, until in self.seen.items() if until > now}
        if nonce in self.seen or len(self.seen) >= MAX_NONCES:
            return None
        self.seen[nonce] = signed_at + MAX_SKEW + 1
        return Visitor(country, visitor)
