"""SQLite storage for crawl results."""

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bizlens.collector import CrawlResult

SCHEMA = Path(__file__).parent / "schema.sql"
DEFAULT_DB = Path("data") / "bizlens.db"


SCHEMA_VERSION = 3


def connect(path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        connection.close()
        raise RuntimeError("this database was created by a newer version of BizLens")
    if 0 < version < SCHEMA_VERSION:
        if str(path) != ":memory:":
            backup(connection, Path(path), version)
        _upgrade(connection)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA.read_text(encoding="utf-8"))
    return connection


def backup(connection: sqlite3.Connection, path: Path, version: int) -> Path:
    """Copy the database before changing its structure. Never overwrites."""
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    target = folder / f"{path.stem}-v{version}-{stamp}.db"
    copy = sqlite3.connect(target)
    try:
        connection.backup(copy)
    finally:
        copy.close()
    return target


def _table_sql(name: str) -> str:
    script = SCHEMA.read_text(encoding="utf-8")
    match = re.search(rf"CREATE TABLE IF NOT EXISTS {name} \(.*?\n\);", script, re.S)
    return match.group(0)


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def _upgrade(connection: sqlite3.Connection) -> None:
    """Upgrade version 1 or 2 to 3 in one transaction, keeping existing rows."""
    connection.isolation_level = None   # manage the transaction by hand
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        for table in ("analyses", "claim_basis", "rejected_items"):
            connection.execute(_table_sql(table))

        # SQLite cannot change a CHECK constraint, so rebuild the claims table.
        connection.execute(_table_sql("claims").replace(
            "IF NOT EXISTS claims", "claims_new"))
        connection.execute(
            "INSERT INTO claims_new (id, crawl_run_id, section, statement, label) "
            "SELECT id, crawl_run_id, section, statement, label FROM claims")
        connection.execute("DROP TABLE claims")
        connection.execute("ALTER TABLE claims_new RENAME TO claims")

        for table, column in (
            ("products", "analysis_id INTEGER REFERENCES analyses(id) ON DELETE CASCADE"),
            ("reports", "analysis_id INTEGER REFERENCES analyses(id)"),
            ("competitors", "url TEXT"),
            ("competitors", "origin TEXT NOT NULL DEFAULT 'user' "
                            "CHECK (origin IN ('user', 'source_lead'))"),
            ("competitors", "excerpt TEXT"),
            ("competitors", "source_id INTEGER REFERENCES sources(id)"),
        ):
            if column.split()[0] not in _columns(connection, table):
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {column}")

        # Turn each Phase 3 report into an analysis. The report row is not edited
        # apart from its new link.
        reports = connection.execute("SELECT * FROM reports ORDER BY id").fetchall()
        for report in reports:
            run_id = report["crawl_run_id"]
            analysis_id = connection.execute(
                "INSERT INTO analyses (crawl_run_id, kind, engine, created_at, status, "
                "prompt_version) VALUES (?, 'profile', ?, ?, 'saved', 'phase3')",
                (run_id, report["engine"], report["created_at"])).lastrowid
            connection.execute("UPDATE reports SET analysis_id = ? WHERE id = ?",
                               (analysis_id, report["id"]))
            for table in ("claims", "products"):
                connection.execute(
                    f"UPDATE {table} SET analysis_id = ? WHERE crawl_run_id = ?",
                    (analysis_id, run_id))
            for item in json.loads(report["content"]).get("rejected", []):
                connection.execute(
                    "INSERT INTO rejected_items (analysis_id, section, statement, reason) "
                    "VALUES (?, ?, ?, ?)",
                    (analysis_id, item["section"], item["statement"], item["reason"]))

        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("upgrade would break links between records")
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()
        raise
    connection.isolation_level = ""


def save_crawl(connection: sqlite3.Connection, result: "CrawlResult") -> int:
    """Store one crawl in a single transaction and return the run id."""
    if not result.pages:
        raise ValueError("refusing to save a crawl with no pages")
    with connection:
        connection.execute(
            "INSERT INTO companies (domain, website_url, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(domain) DO UPDATE SET website_url = excluded.website_url",
            (result.domain, result.resolved_url, result.started_at),
        )
        company_id = connection.execute(
            "SELECT id FROM companies WHERE domain = ?", (result.domain,)
        ).fetchone()["id"]
        run_id = connection.execute(
            "INSERT INTO crawl_runs (company_id, requested_url, resolved_url, status, "
            "started_at, finished_at, warnings) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (company_id, result.requested_url, result.resolved_url, result.status,
             result.started_at, result.finished_at, json.dumps(result.warnings)),
        ).lastrowid

        for page in result.pages:
            source_id = connection.execute(
                "INSERT INTO sources (company_id, url, name, source_type, accessed_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(company_id, url, accessed_at) DO UPDATE SET name = excluded.name "
                "RETURNING id",
                (company_id, page.url, page.title or page.heading or page.url,
                 page.source_type, page.accessed_at),
            ).fetchone()["id"]
            connection.execute(
                "INSERT INTO pages (crawl_run_id, source_id, url, page_key, page_type, "
                "depth, title, meta_description, heading, first_paragraph, text, "
                "text_truncated, content_hash, json_ld, outgoing_links, image_urls) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, source_id, page.url, page.key, page.page_type, page.depth,
                 page.title, page.meta_description, page.heading, page.first_paragraph,
                 page.text, int(page.text_truncated), page.content_hash,
                 json.dumps(page.json_ld), json.dumps(page.outgoing_links),
                 json.dumps(page.image_urls)),
            )

        connection.executemany(
            "INSERT INTO fetch_failures (crawl_run_id, url, reason, detail, status) "
            "VALUES (?, ?, ?, ?, ?)",
            [(run_id, f.url, f.reason, f.detail, f.status) for f in result.failures],
        )
    return run_id
