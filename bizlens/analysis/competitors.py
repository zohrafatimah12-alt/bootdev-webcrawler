"""Competitor candidates: only what you enter or what a saved page words as a
comparison. Nothing comes from an AI model's memory or from a paid search."""

import re
import sqlite3
from urllib.parse import urlsplit

from bizlens.analysis.evidence import contains_phrase
from bizlens.analysis.prompts import testimonial_lines
from bizlens.analysis.provider import ProviderError
from bizlens.safety import FetchError, SafetyPolicy, validate_url

COMPARISON = re.compile(
    r"\b(?:alternatives? to|competitors?|compared (?:to|with)|versus|vs\.?|unlike|"
    r"instead of|better than|we(?:'re| are|’re) not an?|switch(?:ing)? from)(?!\w)", re.I)
MAX_LEADS = 30


def find_leads(connection: sqlite3.Connection, run_id: int) -> list[dict]:
    """Comparison wording on saved pages. A lead is a line to read, not a finding."""
    leads, seen = [], set()
    for row in connection.execute(
            "SELECT url, text, source_id FROM pages WHERE crawl_run_id = ? ORDER BY id",
            (run_id,)):
        lines = row["text"].split("\n")
        testimonials = testimonial_lines(lines)
        for index, line in enumerate(lines):
            if (index not in testimonials and len(line) <= 400
                    and COMPARISON.search(line) and line not in seen):
                seen.add(line)
                leads.append({"excerpt": line, "url": row["url"],
                              "source_id": row["source_id"]})
    return leads[:MAX_LEADS]


def company_id(connection: sqlite3.Connection, domain: str) -> int:
    row = connection.execute("SELECT id FROM companies WHERE domain = ?", (domain,)).fetchone()
    if row is None:
        raise ProviderError(f"{domain} has not been collected yet.")
    return row[0]


def latest_run(connection: sqlite3.Connection, domain: str) -> int:
    return connection.execute(
        "SELECT MAX(id) FROM crawl_runs WHERE company_id = ?",
        (company_id(connection, domain),)).fetchone()[0]


def add(connection: sqlite3.Connection, domain: str, name: str, url: str | None = None,
        lead: dict | None = None) -> None:
    """Add a candidate as a hypothesis. Nothing is fetched."""
    name = " ".join(name.split())
    if not name:
        raise ProviderError("A competitor needs a name.")
    if lead and not contains_phrase(lead["excerpt"], name):
        raise ProviderError("That name does not appear in the chosen lead.")
    if url:
        url = url if "://" in url else f"https://{url}"
        try:
            validate_url(url, SafetyPolicy())
        except FetchError as error:
            raise ProviderError(f"Unsupported competitor address ({error}).") from error
    try:
        with connection:
            connection.execute(
                "INSERT INTO competitors (company_id, name, status, url, origin, excerpt, "
                "source_id) VALUES (?, ?, 'hypothesis', ?, ?, ?, ?)",
                (company_id(connection, domain), name, url,
                 "source_lead" if lead else "user",
                 lead["excerpt"] if lead else None, lead["source_id"] if lead else None))
    except sqlite3.IntegrityError:
        raise ProviderError(f"{name} is already listed for {domain}.") from None


def change(connection: sqlite3.Connection, domain: str, name: str, action: str) -> None:
    statement = {
        "confirm": "UPDATE competitors SET status = 'user_confirmed'",
        "reject": "UPDATE competitors SET status = 'user_rejected'",
        "remove": "DELETE FROM competitors",
    }[action]
    with connection:
        changed = connection.execute(
            f"{statement} WHERE company_id = ? AND name = ?",
            (company_id(connection, domain), name)).rowcount
    if not changed:
        raise ProviderError(f"{name} is not listed for {domain}.")


def listing(connection: sqlite3.Connection, domain: str) -> list[dict]:
    rows = [dict(r) for r in connection.execute(
        "SELECT k.*, s.url AS source_url FROM competitors k "
        "LEFT JOIN sources s ON s.id = k.source_id WHERE k.company_id = ? ORDER BY k.id",
        (company_id(connection, domain),))]
    for row in rows:
        host = (urlsplit(row["url"]).hostname or "").removeprefix("www.") if row["url"] else ""
        found = connection.execute(
            "SELECT id FROM companies WHERE domain = ?", (host,)).fetchone()
        row["domain"] = host
        row["collected"] = found is not None
        if found and row["competitor_company_id"] != found[0]:
            with connection:
                connection.execute(
                    "UPDATE competitors SET competitor_company_id = ? WHERE id = ?",
                    (found[0], row["id"]))
    return rows
