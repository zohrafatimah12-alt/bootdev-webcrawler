"""Copies the database to Turso shortly after each change (see bizlens.turso)."""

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
    def __init__(self, store: SnapshotStore | None, db_path: str | Path,
                 delay: float = DELAY_SECONDS, retry: float = RETRY_SECONDS):
        self.store, self.db_path = store, Path(db_path)
        self.delay, self.retry = delay, retry
        self.failures = 0
        self.last_message = ""
        self._task: asyncio.Task | None = None
        self._dirty = False

    @property
    def enabled(self) -> bool:
        return self.store is not None

    @property
    def paused(self) -> str:
        """Why changes are refused (empty when saving works or is not used)."""
        return self.store.paused if self.store else ""

    def schedule(self) -> None:
        if not self.store or self.paused:
            return
        self._dirty = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(self.delay))

    async def _run(self, wait: float) -> None:
        await asyncio.sleep(wait)
        while self._dirty and not self.paused:
            self._dirty = False
            if not await self._save():
                if self.paused:
                    return
                self._dirty = True
                await asyncio.sleep(self.retry)

    async def _save(self) -> bool:
        try:
            self.last_message = await asyncio.to_thread(self.store.save, self.db_path)
            self.failures = 0
            log.info("%s", self.last_message)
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
        """Save now (used at shutdown; Render stops idle free services)."""
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self.store and not self.paused and (self._dirty or self._task):
            self._dirty = False
            await self._save()
