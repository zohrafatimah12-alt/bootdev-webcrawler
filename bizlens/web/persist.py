"""Copies changed database files to Turso shortly after each change.

Each file has a name in Turso: "main" (single database), "control" (shared
limits) or "w-..." (a visitor's workspace). See bizlens.turso.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from bizlens.turso import SnapshotStore, TursoError, TursoLimit

log = logging.getLogger("bizlens.persist")
DELAY_SECONDS = 2.0        # gathers several quick changes into one snapshot
RETRY_SECONDS = 60.0
MAX_FAILURES = 3


class Persister:
    def __init__(self, store: SnapshotStore | None, db_path: str | Path | None = None,
                 delay: float = DELAY_SECONDS, retry: float = RETRY_SECONDS):
        self.store = store
        self.default = Path(db_path) if db_path else None   # single-database mode
        self.delay, self.retry = delay, retry
        self.failures = 0
        self.last_message = ""
        self._task: asyncio.Task | None = None
        self._dirty: dict[str, Path] = {}
        self._saving: asyncio.Future | None = None   # the save in progress

    @property
    def enabled(self) -> bool:
        return self.store is not None

    @property
    def paused(self) -> str:
        """Why changes are refused (empty when saving works or is not used)."""
        return self.store.paused if self.store else ""

    def pending(self) -> set[str]:
        """Names with changes not yet saved."""
        return set(self._dirty)

    def schedule(self, name: str = "main", path: str | Path | None = None) -> None:
        if not self.store or self.paused:
            return
        path = Path(path) if path else self.default
        if path is None:
            return
        self._dirty[name] = path
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(self.delay))

    async def _run(self, wait: float) -> None:
        await asyncio.sleep(wait)
        while self._dirty and not self.paused:
            name, path = next(iter(self._dirty.items()))
            del self._dirty[name]
            # Shielded: flush() cancels this loop but must wait for this save.
            self._saving = asyncio.ensure_future(self._save(name, path))
            if not await asyncio.shield(self._saving):
                if self.paused:
                    return
                self._dirty.setdefault(name, path)
                await asyncio.sleep(self.retry)

    async def _save(self, name: str, path: Path) -> bool:
        try:
            self.last_message = await asyncio.to_thread(self.store.save, path, name)
            self.failures = 0
            log.info("%s: %s", "workspace" if name.startswith("w-") else name,
                     self.last_message)
            return True
        except TursoLimit as error:
            self.store.paused = str(error)
        except TursoError as error:
            self.failures += 1
            if self.failures >= MAX_FAILURES or "newer snapshot" in str(error) \
                    or "Saving is off" in str(error):
                self.store.paused = (f"{error} Changes are refused so nothing is lost "
                                     "when the server restarts.")
        except Exception as error:   # never break a request over a backup
            self.failures += 1
            log.error("snapshot failed: %s", type(error).__name__)
            if self.failures >= MAX_FAILURES:
                self.store.paused = "Copies to Turso keep failing. Changes are refused."
        if self.paused:
            log.error("saving to Turso stopped: %s", self.paused)
        return False

    async def flush(self) -> None:
        """Save everything now (used at shutdown; Render stops idle free services)."""
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._saving is not None and not self._saving.done():
            await self._saving                 # finish the save already under way
        while self.store and not self.paused and self._dirty:
            name, path = next(iter(self._dirty.items()))
            del self._dirty[name]
            await self._save(name, path)
