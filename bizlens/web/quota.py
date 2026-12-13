"""Shared limits for the public demo, kept in a small "control" database.

Counts survive restarts because the control database is copied to Turso like
the workspaces. Visitor addresses are stored only as keyed hashes.

Gemini's free limits are per Google Cloud project and shown only in AI Studio,
so the defaults here are deliberately small and set from the environment; set
them below the limits AI Studio shows for your project.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Usage events are kept only as long as a limit can need them (a calendar month).
EVENT_DAYS = 40

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY,
    kind      TEXT NOT NULL,          -- collect | gemini
    at        TEXT NOT NULL,
    workspace TEXT NOT NULL,
    visitor   TEXT NOT NULL,          -- keyed hash of the address, never the address
    domain    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_kind_at ON events (kind, at);
-- Last day each workspace was used, for the retention policy.
CREATE TABLE IF NOT EXISTS activity (
    workspace TEXT PRIMARY KEY,
    last_seen TEXT NOT NULL           -- a UTC date, YYYY-MM-DD
);
CREATE TABLE IF NOT EXISTS pauses (
    kind   TEXT PRIMARY KEY,
    until  TEXT NOT NULL,
    reason TEXT NOT NULL
);
"""


@dataclass
class Limits:
    gemini_per_day: int = 20          # whole site
    gemini_per_month: int = 300       # whole site
    gemini_per_visitor_day: int = 3   # per address and per workspace
    ai_pause_minutes: int = 60        # after Google answers "quota exceeded"
    collect_per_visitor_hour: int = 3
    collect_per_visitor_day: int = 10
    collect_per_hour: int = 10        # whole site
    collect_per_day: int = 60         # whole site
    collect_per_domain_day: int = 3   # one target website, whole site
    max_pages: int = 10
    max_extra_urls: int = 2
    workspace_mb: int = 8             # a visitor's database file
    retention_days: int = 30          # unused workspaces are deleted after this (7 at least)
    requests_per_visitor_minute: int = 120   # signed front-end requests
    requests_per_minute: int = 600           # signed front-end requests, whole site

    @classmethod
    def from_environment(cls, environment=os.environ) -> "Limits":
        values = {}
        for item in fields(cls):
            raw = environment.get(f"BIZLENS_LIMIT_{item.name.upper()}")
            if raw is None:
                continue
            try:
                values[item.name] = max(0, min(int(raw), 10 * item.default))
                if item.name == "retention_days":
                    values[item.name] = max(7, values[item.name])
            except ValueError:
                pass
        return cls(**values)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class Quota:
    def __init__(self, path: str | Path, limits: Limits):
        self.path, self.limits = Path(path), limits
        connection = self._connect()
        connection.close()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=10)
        connection.executescript(SCHEMA)
        return connection

    def _count(self, connection, kind: str, since: datetime, **where) -> int:
        sql = "SELECT count(*) FROM events WHERE kind = ? AND at >= ?"
        args = [kind, _iso(since)]
        for column, value in where.items():
            sql += f" AND {column} = ?"
            args.append(value)
        return connection.execute(sql, args).fetchone()[0]

    def record(self, kind: str, workspace: str, visitor: str, domain: str = "",
               now: datetime | None = None) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "INSERT INTO events (kind, at, workspace, visitor, domain) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (kind, _iso(now or datetime.now(timezone.utc)), workspace, visitor,
                     domain))
        finally:
            connection.close()

    def collect_refusal(self, workspace: str, visitor: str, domain: str,
                        owner: bool = False, now: datetime | None = None) -> str:
        """Why a collection may not start now ("" when it may)."""
        now, limits = now or datetime.now(timezone.utc), self.limits
        hour, day = now - timedelta(hours=1), now - timedelta(days=1)
        connection = self._connect()
        try:
            checks = [
                (self._count(connection, "collect", hour), limits.collect_per_hour,
                 "The site-wide hourly collection limit is reached."),
                (self._count(connection, "collect", day), limits.collect_per_day,
                 "The site-wide daily collection limit is reached."),
                (self._count(connection, "collect", day, domain=domain),
                 limits.collect_per_domain_day,
                 f"{domain} has been collected {limits.collect_per_domain_day} times today. "
                 "To protect that website, try again tomorrow."),
            ]
            if not owner:
                checks += [
                    (self._count(connection, "collect", hour, visitor=visitor),
                     limits.collect_per_visitor_hour,
                     f"You can collect {limits.collect_per_visitor_hour} websites an hour."),
                    (self._count(connection, "collect", day, visitor=visitor),
                     limits.collect_per_visitor_day,
                     f"You can collect {limits.collect_per_visitor_day} websites a day."),
                ]
        finally:
            connection.close()
        return next((message for used, allowed, message in checks if used >= allowed), "")

    def ai_refusal(self, workspace: str, visitor: str, owner: bool = False,
                   now: datetime | None = None) -> str:
        """Why a Gemini request may not be sent now ("" when it may)."""
        now, limits = now or datetime.now(timezone.utc), self.limits
        day = now - timedelta(days=1)
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        connection = self._connect()
        try:
            pause = connection.execute(
                "SELECT until, reason FROM pauses WHERE kind = 'gemini'").fetchone()
            if pause and pause[0] > _iso(now):
                return (f"AI analysis is paused until {pause[0][:16].replace('T', ' ')} UTC "
                        f"because {pause[1]}")
            checks = [
                (self._count(connection, "gemini", month), limits.gemini_per_month,
                 "This month's shared AI analysis allowance is used up."),
                (self._count(connection, "gemini", day), limits.gemini_per_day,
                 "Today's shared AI analysis allowance is used up. Try again tomorrow."),
            ]
            if not owner:
                checks += [
                    (self._count(connection, "gemini", day, visitor=visitor),
                     limits.gemini_per_visitor_day,
                     f"You can send {limits.gemini_per_visitor_day} AI requests a day."),
                    (self._count(connection, "gemini", day, workspace=workspace),
                     limits.gemini_per_visitor_day,
                     f"You can send {limits.gemini_per_visitor_day} AI requests a day."),
                ]
        finally:
            connection.close()
        return next((message for used, allowed, message in checks if used >= allowed), "")

    def pause_ai(self, reason: str, now: datetime | None = None) -> None:
        until = (now or datetime.now(timezone.utc)) + timedelta(
            minutes=self.limits.ai_pause_minutes)
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "INSERT INTO pauses (kind, until, reason) VALUES ('gemini', ?, ?) "
                    "ON CONFLICT(kind) DO UPDATE SET until = excluded.until, "
                    "reason = excluded.reason", (_iso(until), reason))
        finally:
            connection.close()

    def touch(self, workspace: str, now: datetime | None = None) -> bool:
        """Record that a workspace was used today. True when the stored day changed
        (at most one write per workspace per day)."""
        today = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
        connection = self._connect()
        try:
            with connection:
                changed = connection.execute(
                    "INSERT INTO activity (workspace, last_seen) VALUES (?, ?) "
                    "ON CONFLICT(workspace) DO UPDATE SET last_seen = excluded.last_seen "
                    "WHERE last_seen < excluded.last_seen", (workspace, today)).rowcount
        finally:
            connection.close()
        return changed > 0

    def last_seen(self) -> dict[str, str]:
        connection = self._connect()
        try:
            return dict(connection.execute("SELECT workspace, last_seen FROM activity"))
        finally:
            connection.close()

    def prune_events(self, days: int = EVENT_DAYS, now: datetime | None = None) -> int:
        """Delete usage events older than `days` (longer than any limit's window)."""
        cutoff = _iso((now or datetime.now(timezone.utc)) - timedelta(days=days))
        connection = self._connect()
        try:
            with connection:
                return connection.execute("DELETE FROM events WHERE at < ?",
                                          (cutoff,)).rowcount
        finally:
            connection.close()

    def forget(self, workspace: str) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute("DELETE FROM activity WHERE workspace = ?", (workspace,))
        finally:
            connection.close()

    def usage(self, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        connection = self._connect()
        try:
            day = now - timedelta(days=1)
            return {
                "gemini_day": self._count(connection, "gemini", day),
                "gemini_month": self._count(connection, "gemini", month),
                "collect_day": self._count(connection, "collect", day),
                "workspaces": connection.execute(
                    "SELECT count(DISTINCT workspace) FROM events").fetchone()[0],
                "limits": self.limits,
            }
        finally:
            connection.close()
