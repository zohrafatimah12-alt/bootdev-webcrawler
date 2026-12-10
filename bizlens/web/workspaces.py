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
- Retention: a workspace unused for `retention_days` (30 by default, never less
  than 7) is deleted, locally and in Turso. Only files named like a workspace
  inside this folder can be deleted; the owner's database and the shared
  "control" file never match.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bizlens import db
from bizlens.turso import SnapshotStore, TursoError

log = logging.getLogger("bizlens.workspaces")
COOKIE = "bizlens_workspace"
MIN_RETENTION_DAYS = 7
FILE_PATTERN = re.compile(r"^w-([A-Za-z0-9_-]{22})\.db$")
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
        self.used_on: dict[str, str] = {}      # workspace -> last day seen (memory)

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
            try:
                await asyncio.to_thread(self.store.restore, path, self.name(workspace))
            except TursoError as error:
                # Never treat an unreachable copy as "no copy": refuse changes.
                self.store.paused = (f"Storage is unavailable ({error}). Research "
                                     "cannot be changed until it is back.")
                log.error("workspace restore failed; changes are refused")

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
        if self.store is not None and self.store.paused:
            raise TursoError(self.store.paused)    # never write over a lost copy
        if not path.exists():
            connection = db.connect(path)
            connection.close()
            if self.store is not None:
                self.store.base_ids.setdefault(self.name(workspace), 0)
        return path

    def has_data(self, workspace: str) -> bool:
        return self.path(workspace).exists()

    def mark_used(self, workspace: str, now: datetime | None = None) -> bool:
        """Remember today's use. True the first time per workspace per day."""
        today = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
        if self.used_on.get(workspace) == today:
            return False
        self.used_on[workspace] = today
        return True

    # ---- retention -------------------------------------------------------------

    def _local_days(self) -> dict[str, str]:
        found = {}
        for path in self.root.iterdir():
            match = FILE_PATTERN.match(path.name)
            if match and path.is_file():
                found[match.group(1)] = datetime.fromtimestamp(
                    path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d")
        return found

    async def cleanup(self, quota, days: int, *, now: datetime | None = None,
                      keep: frozenset[str] = frozenset()) -> list[str]:
        """Delete workspaces unused for `days` days. Returns the deleted ids.

        A workspace counts as used on the latest of: its recorded activity, this
        process's memory of requests, its local file's change time and its newest
        Turso copy. Workspaces in `keep` (running jobs, unsaved changes) and any
        used inside the window are never touched.
        """
        days = max(MIN_RETENTION_DAYS, days)
        now = now or datetime.now(timezone.utc)
        cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        latest: dict[str, str] = {}

        def note(workspace: str, day: str) -> None:
            if ID_PATTERN.match(workspace):
                latest[workspace] = max(latest.get(workspace, ""), day[:10])
        for workspace, day in quota.last_seen().items():
            note(workspace, day)
        for workspace, day in self._local_days().items():
            note(workspace, day)
        if self.store is not None:
            files = await asyncio.to_thread(self.store.files, "w-")
            for name, created in files.items():
                note(name[2:], created)
        deleted = []
        for workspace, day in sorted(latest.items()):
            if day >= cutoff or workspace in keep:
                continue
            async with self._locks.setdefault(workspace, asyncio.Lock()):
                # Check again under the lock: a visit may have arrived meanwhile.
                seen = max(self.used_on.get(workspace, ""),
                           quota.last_seen().get(workspace, ""))
                if seen >= cutoff:
                    continue
                path = self.path(workspace)
                if path.parent.resolve() != self.root.resolve():
                    continue
                if self.store is not None:
                    await asyncio.to_thread(self.store.delete_file, self.name(workspace))
                path.unlink(missing_ok=True)
                quota.forget(workspace)
                self.used_on.pop(workspace, None)
                deleted.append(workspace)
        if deleted:
            log.info("retention: deleted %s workspace(s) unused for %s days",
                     len(deleted), days)
        return deleted

    def size_mb(self, workspace: str) -> float:
        path = self.path(workspace)
        return path.stat().st_size / 2**20 if path.exists() else 0.0
