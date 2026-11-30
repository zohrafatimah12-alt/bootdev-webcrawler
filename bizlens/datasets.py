"""Structured datasets (Pandas over SQL) for exploration, charts and CSV export."""

import sqlite3

import numpy as np
import pandas as pd

QUERIES = {
    "company": (
        "SELECT c.domain, c.name, c.website_url, r.id AS crawl_run, r.status, "
        "r.started_at, r.finished_at FROM companies c "
        "JOIN crawl_runs r ON r.company_id = c.id WHERE r.id = :run"),
    "website_pages": (
        "SELECT p.url, p.page_type, p.depth, p.title, LENGTH(p.text) AS characters, "
        "s.source_type, s.accessed_at FROM pages p "
        "JOIN sources s ON s.id = p.source_id WHERE p.crawl_run_id = :run ORDER BY p.id"),
    "claims_and_evidence": (
        "SELECT x.id AS claim_id, a.kind AS analysis, x.section, x.statement, x.label, "
        "x.human_review, x.review_note, e.excerpt, s.name AS source_name, "
        "s.url AS source_url, s.source_type, s.accessed_at "
        "FROM claims x JOIN analyses a ON a.id = x.analysis_id "
        "LEFT JOIN claim_evidence e ON e.claim_id = x.id "
        "LEFT JOIN sources s ON s.id = e.source_id "
        "WHERE x.analysis_id IN (:profile, :swot, :insights) ORDER BY x.id, e.id"),
    # SWOT and insight items cite other claims instead of quoting pages directly.
    "reasoning_links": (
        "SELECT b.claim_id, b.basis_claim_id FROM claim_basis b "
        "JOIN claims x ON x.id = b.claim_id "
        "WHERE x.analysis_id IN (:swot, :insights) ORDER BY b.claim_id"),
    "products_and_services": (
        "SELECT name, description, users, benefits, price AS price_source_text, "
        "price_currency, price_unit, role FROM products "
        "WHERE analysis_id = :profile ORDER BY id"),
    "research_versions": (
        "SELECT a.id AS analysis_id, a.crawl_run_id, a.engine, a.prompt_version, "
        "a.created_at AS analyzed_at, r.finished_at AS collected_at FROM analyses a "
        "JOIN crawl_runs r ON r.id = a.crawl_run_id WHERE a.kind = 'profile' "
        "AND a.status = 'saved' AND r.company_id = "
        "(SELECT company_id FROM crawl_runs WHERE id = :run) ORDER BY a.id"),
    "review_history": (
        "SELECT v.claim_id, v.decision, v.previous, v.note, v.created_at "
        "FROM review_events v JOIN claims x ON x.id = v.claim_id "
        "WHERE x.analysis_id IN (:profile, :swot, :insights) ORDER BY v.id"),
    "competitors": (
        "SELECT k.name, k.status, k.url, k.origin, k.excerpt AS lead_excerpt, "
        "s.url AS lead_url FROM competitors k LEFT JOIN sources s ON s.id = k.source_id "
        "WHERE k.company_id = (SELECT company_id FROM crawl_runs WHERE id = :run) "
        "ORDER BY k.id"),
}


def _params(context: dict) -> dict:
    def analysis_id(entry):
        return entry["id"] if entry else -1
    return {"run": context["run"]["id"], "profile": analysis_id(context["profile"]),
            "swot": analysis_id(context["swot"]["analysis"]),
            "insights": analysis_id(context["insights"]["analysis"])}


def frames(connection: sqlite3.Connection, context: dict) -> dict[str, pd.DataFrame]:
    params = _params(context)
    result = {name: pd.read_sql_query(query, connection, params=params)
              for name, query in QUERIES.items()}
    result["comparison_metrics"] = coverage(context)
    return result


def coverage(context: dict) -> pd.DataFrame:
    """How much of each report area has accepted statements. Research coverage,
    not a measure of the company."""
    areas = {
        "Overview": context["overview"],
        "Business model": context["business"],
        "Products": [f for p in context["products"] for f in p["fields"]],
        "SWOT": context["swot"]["groups"],
        "Insights": context["insights"]["groups"],
    }
    frame = pd.DataFrame(
        [{"area": area, "state": f["state"]} for area, fields in areas.items() for f in fields],
        columns=["area", "state"])
    grouped = (frame.assign(found=frame["state"].eq("found"),
                            analyzed=~frame["state"].eq("not_analyzed"))
               .groupby("area")[["found", "analyzed"]].sum()
               .reindex(list(areas), fill_value=0))
    grouped["fields"] = frame.groupby("area").size().reindex(list(areas), fill_value=0)
    grouped = grouped.astype(int).reset_index()
    # No analyzed fields means no percentage, not zero percent.
    grouped["percent_with_information"] = np.where(
        grouped["analyzed"] > 0,
        np.round(100 * grouped["found"] / grouped["analyzed"].clip(lower=1)), np.nan)
    return grouped
