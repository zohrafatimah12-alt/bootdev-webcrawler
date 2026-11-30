"""Check, back up and restore the BizLens database safely.

    uv run -m bizlens.dbtool check                      read-only checks
    uv run -m bizlens.dbtool backup                     verified copy in data/backups/
    uv run -m bizlens.dbtool restore BACKUP --to NEW    copy a backup to a NEW file

Restore never overwrites or deletes any file. To use a restored database, stop
the app, then start it with --db NEW.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

from bizlens import db


def open_read_only(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise db.DatabaseError(f"No database at {path}.")
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def verify(path: Path) -> tuple[int, dict[str, int]]:
    """Check a database without changing it. Raises if it is not sound."""
    try:
        connection = open_read_only(path)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            problems = db.check(connection)
            counts = db.row_counts(connection)
        finally:
            connection.close()
    except sqlite3.DatabaseError as error:
        raise db.DatabaseError(f"{path} is not a readable database ({error}).") from error
    if not 1 <= version <= db.SCHEMA_VERSION:
        problems.append(f"unsupported schema version {version}")
    if problems:
        raise db.DatabaseError(f"{path} failed checks: {'; '.join(problems)}")
    return version, counts


def restore(source: Path, target: Path) -> dict[str, int]:
    """Copy a verified backup to a new file and verify the copy."""
    _, expected = verify(source)
    if target.exists():
        raise db.DatabaseError(f"{target} already exists. Restore never overwrites files.")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Claim the name exclusively so a concurrent file cannot be overwritten.
    target.touch(exist_ok=False)
    origin = open_read_only(source)
    copy = sqlite3.connect(target)
    try:
        origin.backup(copy)
    finally:
        copy.close()
        origin.close()
    _, counts = verify(target)
    if counts != expected:
        raise db.DatabaseError("The restored copy does not match the backup.")
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bizlens.dbtool", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["check", "backup", "restore"])
    parser.add_argument("source", nargs="?", help="backup file to restore")
    parser.add_argument("--db", default=str(db.DEFAULT_DB))
    parser.add_argument("--to", help="new file for a restore")
    args = parser.parse_args(argv)
    try:
        if args.action == "restore":
            if not args.source or not args.to:
                parser.error("restore needs BACKUP and --to NEW_FILE")
            counts = restore(Path(args.source), Path(args.to))
            print(f"Restored to {args.to} and verified: {counts}")
            print(f"Nothing else was changed. To use it: uv run -m bizlens.web.app --db {args.to}")
            return 0
        path = Path(args.db)
        version, counts = verify(path)
        print(f"{path}: version {version}, checks passed. {counts}")
        if args.action == "backup":
            connection = open_read_only(path)
            try:
                print(f"Verified backup: {db.backup(connection, path, 'manual')}")
            finally:
                connection.close()
        return 0
    except db.DatabaseError as error:
        print(error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
