"""Private research workspaces for anonymous visitors (public mode).

Each browser gets a random workspace id in a signed, HttpOnly cookie. Its
research lives in its own SQLite file, so one visitor's pages can never read or
change another's: the code opens only the file named by the signed cookie.

- No file is created until the visitor changes something; until then pages read
  an empty template database.
- After a restart (Render wipes the disk), a workspace is restored from Turso
  the first time its visitor returns.
- Losing the cookie (clearing cookies, another browser) means losing access.
  There is no login, so there is no other way to prove a workspace is yours.
"""

from __future__ import annotations

import asyncio
import hmac
import re
import secrets
from pathlib import Path

from bizlens import db
from bizlens.turso import SnapshotStore

COOKIE = "bizlens_workspace"
COOKIE_SECONDS = 180 * 24 * 3600
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{22}$")


class Workspaces:
    def __init__(self, root: str | Path, secret: bytes, store: SnapshotStore | None = None):
        self.root, self.secret, self.store = Path(root), secret, store
        self.root.mkdir(parents=True, exist_ok=True)
        self.template = self.root / "empty-template.db"
        if not self.template.exists():
            connection = db.connect(self.template)
            connection.close()
        self._locks: dict[str, asyncio.Lock] = {}

    # ---- identity ------------------------------------------------------------

    @staticmethod
    def new_id() -> str:
        return secrets.token_urlsafe(16)          # 22 characters, 128 bits

    def _signature(self, workspace: str) -> str:
        return hmac.new(self.secret, f"workspace:{workspace}".encode(), "sha256").hexdigest()

    def sign(self, workspace: str) -> str:
        return f"{workspace}.{self._signature(workspace)}"

    def verify(self, value: str | None) -> str | None:
        if not value or "." not in value:
            return None
        workspace, signature = value.split(".", 1)
        if not ID_PATTERN.match(workspace):
            return None
        return workspace if hmac.compare_digest(signature, self._signature(workspace)) else None

    def visitor_hash(self, address: str) -> str:
        """Addresses are kept only as keyed hashes (for limits)."""
        return hmac.new(self.secret, f"visitor:{address}".encode(), "sha256").hexdigest()[:24]

    # ---- files -----------------------------------------------------------------

    @staticmethod
    def name(workspace: str) -> str:
        return f"w-{workspace}"

    def path(self, workspace: str) -> Path:
        if not ID_PATTERN.match(workspace):
            raise ValueError("bad workspace id")
        return self.root / f"{self.name(workspace)}.db"

    async def _restore(self, workspace: str) -> None:
        path = self.path(workspace)
        lock = self._locks.setdefault(workspace, asyncio.Lock())
        async with lock:
            # Already restored or known to have no copy in Turso: nothing to fetch.
            if path.exists() or self.store is None or self.name(workspace) in self.store.base_ids:
                return
            await asyncio.to_thread(self.store.restore, path, self.name(workspace))

    async def read_path(self, workspace: str) -> Path:
        """The visitor's file, restored if needed, or the empty template."""
        path = self.path(workspace)
        if not path.exists():
            await self._restore(workspace)
        return path if path.exists() else self.template

    async def write_path(self, workspace: str) -> Path:
        """The visitor's file, created (empty) when it does not exist yet."""
        path = self.path(workspace)
        if not path.exists():
            await self._restore(workspace)
        if not path.exists():
            connection = db.connect(path)
            connection.close()
            if self.store is not None:
                self.store.base_ids.setdefault(self.name(workspace), 0)
        return path

    def size_mb(self, workspace: str) -> float:
        path = self.path(workspace)
        return path.stat().st_size / 2**20 if path.exists() else 0.0
