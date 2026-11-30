"""Analysis history in SQLite. Analyses are added, never overwritten."""

import json
import sqlite3
from datetime import datetime, timezone

from bizlens.analysis.evidence import billing_period, price_currency, shows_price
from bizlens.analysis.models import Report


def save_analysis(
    connection: sqlite3.Connection, run_id: int, kind: str, engine: str, *,
    status: str, prompt_version: str, report: Report | None = None,
    request: tuple[str, str, dict] | None = None, response_text: str | None = None,
    usage: dict | None = None, error: str | None = None, based_on: int | None = None,
) -> int:
    system, prompt, schema = request or (None, None, None)
    with connection:
        analysis_id = connection.execute(
            "INSERT INTO analyses (crawl_run_id, kind, engine, created_at, status, "
            "prompt_version, based_on_id, request_system, request_prompt, request_schema, "
            "response_text, usage, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, kind, engine, datetime.now(timezone.utc).isoformat(timespec="seconds"),
             status, prompt_version, based_on, system, prompt,
             json.dumps(schema) if schema else None, response_text,
             json.dumps(usage) if usage else None, error)).lastrowid
        if report is None:
            return analysis_id

        connection.executemany(
            "INSERT INTO rejected_items (analysis_id, section, statement, reason, proposed) "
            "VALUES (?, ?, ?, ?, ?)",
            [(analysis_id, r["section"], r["statement"], r["reason"],
              json.dumps(r.get("proposed", []), ensure_ascii=False))
             for r in report.rejected])
        if status != "saved":
            return analysis_id

        ids: dict[int, int] = {}
        for claim in report.claims():
            claim_id = connection.execute(
                "INSERT INTO claims (crawl_run_id, analysis_id, section, statement, label, "
                "review_note) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, analysis_id, claim.section, claim.statement, claim.label,
                 claim.review_note)).lastrowid
            ids[id(claim)] = claim_id
            connection.executemany(
                "INSERT OR IGNORE INTO claim_evidence (claim_id, source_id, excerpt) "
                "VALUES (?, ?, ?)",
                [(claim_id, e.source_id, e.excerpt) for e in claim.evidence])
            _carry_decision(connection, run_id, claim_id, claim)
            connection.executemany(
                "INSERT INTO claim_basis (claim_id, basis_claim_id) VALUES (?, ?)",
                [(claim_id, basis) for basis in claim.basis])

        for product in report.products:
            def text(field_name: str) -> str | None:
                # Unreviewed statements stay out of the products table.
                found = [c.statement for c in product.of(field_name)
                         if c.label != "needs_review"]
                return " ".join(found) or None

            # Price columns hold the source's own words, not the model's.
            prices = list(dict.fromkeys(
                e.excerpt for c in product.of("pricing") for e in c.evidence
                if shows_price(e.excerpt)))
            single = prices[0] if len(prices) == 1 else ""
            description = next(iter(product.of("description")), None)
            connection.execute(
                "INSERT INTO products (crawl_run_id, analysis_id, name, description, users, "
                "benefits, price, price_currency, price_unit, role, claim_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, analysis_id, product.name, text("description"), text("users"),
                 text("benefits"), " | ".join(prices) or None,
                 price_currency(single) if single else None,
                 billing_period(single) if single else None, text("role"),
                 ids[id(description)] if description else None))

        names = [c.statement for c in report.overview
                 if c.section == "overview:company_name"
                 and c.label in ("company_stated", "source_stated")]
        if names:
            connection.execute(
                "UPDATE companies SET name = ? WHERE id = "
                "(SELECT company_id FROM crawl_runs WHERE id = ?)", (names[0], run_id))
    return analysis_id


def record_review(connection, claim_id: int, decision, previous, note: str = "") -> None:
    connection.execute(
        "INSERT INTO review_events (claim_id, decision, previous, note, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (claim_id, decision, previous, note[:500],
         datetime.now(timezone.utc).isoformat(timespec="seconds")))


def _carry_decision(connection, run_id: int, claim_id: int, claim) -> None:
    """Re-apply the user's earlier decision only when the company, section,
    statement and every quote are identical. Anything else needs a new review."""
    if not claim.evidence:
        return
    wanted = {(e.url, e.excerpt) for e in claim.evidence}
    candidates = connection.execute(
        "SELECT x.id, x.human_review FROM claims x JOIN crawl_runs r ON r.id = x.crawl_run_id "
        "WHERE r.company_id = (SELECT company_id FROM crawl_runs WHERE id = ?) "
        "AND x.section = ? AND x.statement = ? AND x.id != ? "
        "AND x.human_review IS NOT NULL ORDER BY x.id DESC",
        (run_id, claim.section, claim.statement, claim_id)).fetchall()
    for earlier in candidates:
        quotes = {tuple(r) for r in connection.execute(
            "SELECT s.url, e.excerpt FROM claim_evidence e JOIN sources s ON s.id = e.source_id "
            "WHERE e.claim_id = ?", (earlier["id"],))}
        if quotes == wanted:
            connection.execute("UPDATE claims SET human_review = ? WHERE id = ?",
                               (earlier["human_review"], claim_id))
            record_review(connection, claim_id, earlier["human_review"], None,
                          f"Carried from claim #{earlier['id']}: identical statement and quotes")
            return


def latest(connection: sqlite3.Connection, run_id: int, kind: str):
    return connection.execute(
        "SELECT * FROM analyses WHERE crawl_run_id = ? AND kind = ? AND status = 'saved' "
        "ORDER BY id DESC LIMIT 1", (run_id, kind)).fetchone()


def load_claims(connection: sqlite3.Connection, analysis_id: int) -> list[dict]:
    """Claims with their evidence and basis, in three queries however many there are."""
    claims = [dict(row) for row in connection.execute(
        "SELECT * FROM claims WHERE analysis_id = ? ORDER BY id", (analysis_id,))]
    by_id = {c["id"]: c for c in claims}
    for claim in claims:
        claim["evidence"], claim["basis"] = [], []
    for row in connection.execute(
            "SELECT e.claim_id, e.source_id, e.excerpt, s.url, s.name AS source_name, "
            "s.source_type, s.accessed_at FROM claim_evidence e "
            "JOIN claims c ON c.id = e.claim_id JOIN sources s ON s.id = e.source_id "
            "WHERE c.analysis_id = ? ORDER BY e.id", (analysis_id,)):
        item = dict(row)
        by_id[item.pop("claim_id")]["evidence"].append(item)
    for row in connection.execute(
            "SELECT b.claim_id, b.basis_claim_id FROM claim_basis b "
            "JOIN claims c ON c.id = b.claim_id WHERE c.analysis_id = ? "
            "ORDER BY b.basis_claim_id", (analysis_id,)):
        by_id[row[0]]["basis"].append(row[1])
    return claims


def load_rejected(connection: sqlite3.Connection, analysis_id: int) -> list[dict]:
    return [{**dict(row), "proposed": json.loads(row["proposed"])}
            for row in connection.execute(
                "SELECT section, statement, reason, proposed FROM rejected_items "
                "WHERE analysis_id = ? ORDER BY id", (analysis_id,))]
