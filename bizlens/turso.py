"""Durable copies of the SQLite database in Turso Free, for hosts without a disk.

The app keeps using an ordinary local SQLite file. This module saves verified,
compressed snapshots of that file to a Turso database over its HTTP API
(`/v2/pipeline`) and restores the newest one when the host starts with an empty
disk (Render Free wipes it on every restart and spin-down).

Cost safety (Turso Free must never turn into a bill):
- Nothing is sent unless TURSO_FREE_PLAN_CONFIRMED=yes, which you set only after
  checking that your Turso organisation is on the Free plan with overages off.
  Code cannot see billing settings, just as it cannot for Gemini.
- BizLens keeps its own budget far below the free quotas and stops saving when it
  is used up. A Turso refusal (for example the BLOCKED error at a quota) also
  stops saving. The app then refuses changes instead of losing them silently.

Data safety:
- A restore never overwrites an existing local file.
- If the restore fails, saving stays off, so an empty database can never become
  the newest snapshot.
- Saving refuses if someone else saved a newer snapshot since this copy was
  restored.
- Snapshots are never deleted unless BIZLENS_SNAPSHOT_KEEP is set.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import sqlite3
import tempfile
import threading
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

log = logging.getLogger("bizlens.turso")

CHUNK_BYTES = 256 * 1024                 # per stored row, before base64
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024    # uncompressed database size
# BizLens's own budgets: about 1% of Turso Free's 10 million monthly row writes
# and 10% of its 5 GB storage. Reaching one stops saving, never charges.
MONTHLY_WRITE_BUDGET = 100_000
STORAGE_BUDGET_BYTES = 500 * 1024 * 1024
TIMEOUT = (10, 60)

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS bizlens_snapshots ("
    " id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, sha256 TEXT NOT NULL,"
    " size INTEGER NOT NULL, stored INTEGER NOT NULL, chunks INTEGER NOT NULL,"
    " schema_version INTEGER NOT NULL, complete INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS bizlens_chunks ("
    " snapshot_id INTEGER NOT NULL, n INTEGER NOT NULL, data BLOB NOT NULL,"
    " PRIMARY KEY (snapshot_id, n))",
    "CREATE TABLE IF NOT EXISTS bizlens_usage ("
    " month TEXT PRIMARY KEY, rows_written INTEGER NOT NULL)",
)


class TursoError(RuntimeError):
    """Turso could not be used. The message never contains the token."""


class TursoLimit(TursoError):
    """A free-plan limit or BizLens's own budget was reached."""


@dataclass(frozen=True)
class TursoSettings:
    url: str
    token: str
    free_plan_confirmed: bool
    keep: int = 0              # 0 = never delete snapshots

    @classmethod
    def from_environment(cls, environment=os.environ) -> "TursoSettings | None":
        url = environment.get("TURSO_DATABASE_URL", "").strip()
        if not url:
            return None
        try:
            keep = max(0, int(environment.get("BIZLENS_SNAPSHOT_KEEP", "0")))
        except ValueError:
            keep = 0
        return cls(url, environment.get("TURSO_AUTH_TOKEN", "").strip(),
                   environment.get("TURSO_FREE_PLAN_CONFIRMED", "").strip().lower() == "yes",
                   keep)

    def problems(self) -> list[str]:
        found = []
        if not self.token:
            found.append("TURSO_AUTH_TOKEN is not set.")
        if not self.free_plan_confirmed:
            found.append("TURSO_FREE_PLAN_CONFIRMED is not yes (check Free plan, overages off).")
        return found


def http_url(url: str, allow_any_host: bool = False) -> str:
    """libsql://db-org.turso.io -> https://db-org.turso.io/v2/pipeline.

    The token is only ever sent to a *.turso.io host over HTTPS (tests may use a
    local fake server).
    """
    parts = urlsplit(url.replace("libsql://", "https://", 1))
    host = parts.hostname or ""
    if not allow_any_host and (parts.scheme != "https" or not host.endswith(".turso.io")
                               or parts.username or parts.password or parts.port):
        raise TursoError("TURSO_DATABASE_URL must be libsql://NAME-ORG.turso.io")
    return f"{parts.scheme}://{parts.netloc}/v2/pipeline"


def _arg(value) -> dict:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bytes):
        return {"type": "blob", "base64": base64.b64encode(value).decode()}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    return {"type": "text", "value": str(value)}


def _value(cell: dict):
    kind = cell.get("type")
    if kind == "null":
        return None
    if kind == "integer":
        return int(cell["value"])
    if kind == "float":
        return float(cell["value"])
    if kind == "blob":
        return base64.b64decode(cell.get("base64", ""))
    return cell.get("value")


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TursoClient:
    def __init__(self, settings: TursoSettings, *, allow_any_host: bool = False,
                 session: requests.Session | None = None):
        self.settings = settings
        self.endpoint = http_url(settings.url, allow_any_host)
        self.session = session or requests.Session()
        self.session.trust_env = False    # no proxies or .netrc

    def run(self, statements: list[tuple[str, tuple]]) -> list[list[tuple]]:
        """Run statements in one pipeline; returns the rows of each."""
        body = {"requests": [
            {"type": "execute", "stmt": {"sql": sql, "args": [_arg(a) for a in args]}}
            for sql, args in statements] + [{"type": "close"}]}
        try:
            reply = self.session.post(
                self.endpoint, json=body, timeout=TIMEOUT,
                headers={"Authorization": f"Bearer {self.settings.token}"})
        except requests.RequestException as error:
            raise TursoError(f"Turso could not be reached ({type(error).__name__}).") from None
        text = reply.text[:300]
        if reply.status_code != 200:
            self._raise(f"HTTP {reply.status_code}", text)
        try:
            results = reply.json()["results"]
        except (ValueError, KeyError, TypeError):
            raise TursoError("Turso sent an unreadable reply.") from None
        rows = []
        for result in results[:len(statements)]:
            if result.get("type") != "ok":
                error = result.get("error") or {}
                self._raise(str(error.get("code", "error")), str(error.get("message", "")))
            data = result["response"].get("result") or {}
            rows.append([tuple(_value(c) for c in row) for row in data.get("rows", [])])
        return rows

    @staticmethod
    def _raise(code: str, message: str) -> None:
        detail = f"{code} {message}".upper()
        if "BLOCKED" in detail or "QUOTA" in detail or "LIMIT" in detail or "HTTP 402" in detail:
            raise TursoLimit("Turso refused the request because a plan limit was reached. "
                             "Nothing was charged; saving has stopped.")
        if "HTTP 401" in detail or "HTTP 403" in detail:
            raise TursoError("Turso refused the token (check TURSO_AUTH_TOKEN).")
        raise TursoError(f"Turso refused the request ({code}).")


def serialize(path: Path) -> tuple[bytes, int]:
    """A consistent copy of the database file and its schema version."""
    source = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        version = source.execute("PRAGMA user_version").fetchone()[0]
        copy = sqlite3.connect(":memory:")
        try:
            source.backup(copy)
            return copy.serialize(), version
        finally:
            copy.close()
    finally:
        source.close()


def check_bytes(data: bytes) -> None:
    """Raise unless `data` is an intact SQLite database."""
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(data)
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise TursoError("The snapshot failed SQLite's integrity check.")
    except sqlite3.DatabaseError:
        raise TursoError("The snapshot is not a readable SQLite database.") from None
    finally:
        connection.close()


class SnapshotStore:
    """Saves and restores whole-database snapshots. One instance per process."""

    def __init__(self, client: TursoClient):
        self.client = client
        self.base_id: int | None = None   # snapshot this copy came from
        self.last_sha: str | None = None
        self.paused = ""                  # reason saving stopped, if it did
        self._lock = threading.Lock()
        self._ready = False

    def _setup(self) -> None:
        if not self._ready:
            self.client.run([(sql, ()) for sql in SCHEMA])
            self._ready = True

    def latest(self) -> dict | None:
        self._setup()
        rows = self.client.run([(
            "SELECT id, created_at, sha256, size, stored, chunks, schema_version "
            "FROM bizlens_snapshots WHERE complete = 1 ORDER BY id DESC LIMIT 1", ())])[0]
        if not rows:
            return None
        keys = ("id", "created_at", "sha256", "size", "stored", "chunks", "schema_version")
        return dict(zip(keys, rows[0]))

    def status(self) -> dict:
        self._setup()
        count, stored = self.client.run([(
            # Unfinished uploads still use storage, so they count too.
            "SELECT sum(complete), coalesce(sum(stored), 0) FROM bizlens_snapshots",
            ())])[0][0]
        written = self.client.run([(
            "SELECT rows_written FROM bizlens_usage WHERE month = ?", (_month(),))])[0]
        return {"snapshots": count or 0, "stored_bytes": stored,
                "rows_written_this_month": written[0][0] if written else 0,
                "latest": self.latest(), "paused": self.paused}

    def download(self, snapshot: dict) -> bytes:
        parts = []
        for n in range(snapshot["chunks"]):
            rows = self.client.run([(
                "SELECT data FROM bizlens_chunks WHERE snapshot_id = ? AND n = ?",
                (snapshot["id"], n))])[0]
            if not rows:
                raise TursoError("A snapshot chunk is missing.")
            parts.append(rows[0][0])
        try:
            data = zlib.decompress(b"".join(parts))
        except zlib.error:
            raise TursoError("The snapshot could not be decompressed.") from None
        if hashlib.sha256(data).hexdigest() != snapshot["sha256"]:
            raise TursoError("The snapshot does not match its checksum.")
        check_bytes(data)
        return data

    def restore(self, path: Path) -> str:
        """Fill an absent local file from the newest snapshot."""
        path = Path(path)
        with self._lock:
            if path.exists():
                self.paused = ("A local database already existed, so nothing was restored "
                               "and saving to Turso is off to avoid replacing newer data.")
                return self.paused
            snapshot = self.latest()
            if snapshot is None:
                self.base_id = 0
                return "Turso has no snapshot yet; starting with an empty database."
            data = self.download(snapshot)
            path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".restoring")
            try:
                with os.fdopen(handle, "wb") as file:
                    file.write(data)
                if path.exists():                     # never overwrite
                    raise TursoError("A local database appeared during the restore.")
                os.link(temporary, path)
            finally:
                os.unlink(temporary)
            self.base_id, self.last_sha = snapshot["id"], snapshot["sha256"]
            return f"Restored snapshot {snapshot['id']} from {snapshot['created_at']}."

    def _budget(self, rows_needed: int, stored_needed: int) -> None:
        status = self.status()
        if status["rows_written_this_month"] + rows_needed > MONTHLY_WRITE_BUDGET:
            raise TursoLimit("BizLens's monthly Turso write budget is used up. "
                             "Saving resumes next month; nothing was charged.")
        if status["stored_bytes"] + stored_needed > STORAGE_BUDGET_BYTES:
            raise TursoLimit("BizLens's Turso storage budget is used up. Nothing was "
                             "charged. Set BIZLENS_SNAPSHOT_KEEP to let old snapshots go.")

    def save(self, path: Path, *, force_new_base: bool = False) -> str:
        """Upload the local database if it changed. Raises TursoError."""
        with self._lock:
            if self.paused:
                raise TursoError(self.paused)
            if self.base_id is None and not force_new_base:
                raise TursoError("Saving is off because no restore was completed.")
            data, version = serialize(Path(path))
            if len(data) > MAX_SNAPSHOT_BYTES:
                raise TursoLimit("The database is larger than BizLens will copy to Turso.")
            sha = hashlib.sha256(data).hexdigest()
            if sha == self.last_sha:
                return "No change since the last snapshot."
            latest = self.latest()
            if not force_new_base and (latest["id"] if latest else 0) != self.base_id:
                raise TursoError("Turso has a newer snapshot than this copy. "
                                 "Saving stopped so neither copy is lost.")
            packed = zlib.compress(data, 9)
            chunks = [packed[i:i + CHUNK_BYTES] for i in range(0, len(packed), CHUNK_BYTES)]
            rows_needed = len(chunks) + 4
            self._budget(rows_needed, len(packed))
            new_id = self.client.run([(
                "INSERT INTO bizlens_snapshots (created_at, sha256, size, stored, chunks, "
                "schema_version) VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                (_now(), sha, len(data), len(packed), len(chunks), version))])[0][0][0]
            for n, chunk in enumerate(chunks):
                self.client.run([(
                    "INSERT INTO bizlens_chunks (snapshot_id, n, data) VALUES (?, ?, ?)",
                    (new_id, n, chunk))])
            self.client.run([
                ("UPDATE bizlens_snapshots SET complete = 1 WHERE id = ?", (new_id,)),
                ("INSERT INTO bizlens_usage (month, rows_written) VALUES (?, ?) "
                 "ON CONFLICT(month) DO UPDATE SET rows_written = rows_written + ?",
                 (_month(), rows_needed, rows_needed))])
            self.base_id, self.last_sha = new_id, sha
            if self.client.settings.keep:
                self._prune(self.client.settings.keep)
            return f"Saved snapshot {new_id} ({len(packed):,} bytes compressed)."

    def _prune(self, keep: int) -> None:
        """Only when the owner set BIZLENS_SNAPSHOT_KEEP: drop the oldest copies."""
        old = self.client.run([(
            "SELECT id FROM bizlens_snapshots WHERE complete = 1 ORDER BY id DESC "
            "LIMIT -1 OFFSET ?", (keep,))])[0]
        for (snapshot_id,) in old:
            self.client.run([
                ("DELETE FROM bizlens_chunks WHERE snapshot_id = ?", (snapshot_id,)),
                ("DELETE FROM bizlens_snapshots WHERE id = ?", (snapshot_id,))])


def store_from_environment(environment=os.environ) -> SnapshotStore | None:
    """None when Turso is not configured. Raises TursoError when misconfigured."""
    settings = TursoSettings.from_environment(environment)
    if settings is None:
        return None
    if problems := settings.problems():
        raise TursoError(" ".join(problems))
    return SnapshotStore(TursoClient(settings))
