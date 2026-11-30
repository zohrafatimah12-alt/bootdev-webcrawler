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
                "INSERT INTO claim_evidence (claim_id, source_id, excerpt) VALUES (?, ?, ?)",
                [(claim_id, e.source_id, e.excerpt) for e in claim.evidence])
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


def latest(connection: sqlite3.Connection, run_id: int, kind: str):
    return connection.execute(
        "SELECT * FROM analyses WHERE crawl_run_id = ? AND kind = ? AND status = 'saved' "
        "ORDER BY id DESC LIMIT 1", (run_id, kind)).fetchone()


def load_claims(connection: sqlite3.Connection, analysis_id: int) -> list[dict]:
    claims = [dict(row) for row in connection.execute(
        "SELECT * FROM claims WHERE analysis_id = ? ORDER BY id", (analysis_id,))]
    for claim in claims:
        claim["evidence"] = [dict(row) for row in connection.execute(
            "SELECT e.source_id, e.excerpt, s.url, s.source_type, s.accessed_at "
            "FROM claim_evidence e JOIN sources s ON s.id = e.source_id "
            "WHERE e.claim_id = ? ORDER BY e.id", (claim["id"],))]
        claim["basis"] = [row[0] for row in connection.execute(
            "SELECT basis_claim_id FROM claim_basis WHERE claim_id = ? "
            "ORDER BY basis_claim_id", (claim["id"],))]
    return claims


def load_rejected(connection: sqlite3.Connection, analysis_id: int) -> list[dict]:
    return [{**dict(row), "proposed": json.loads(row["proposed"])}
            for row in connection.execute(
                "SELECT section, statement, reason, proposed FROM rejected_items "
                "WHERE analysis_id = ? ORDER BY id", (analysis_id,))]
