"""Side-by-side comparison of two to four companies from their saved claims.

No AI is involved and nothing is scored or ranked. The first company is the one
the others are compared with.
"""

import json
import sqlite3

from bizlens.analysis.evidence import billing_period, price_currency, shows_price
from bizlens.research import verification

MAX_COMPANIES = 4


def _cell(fields: list[dict]) -> dict:
    """Combine report fields into one comparison cell."""
    claims = [c for f in fields for c in f["claims"] if c["human_review"] != "rejected"]
    if claims:
        return {"state": "found", "message": "", "claims": claims}
    if any(f["claims"] for f in fields):
        return {"state": "not_verified", "message": "You rejected the saved statements",
                "claims": []}
    states = {f["state"] for f in fields}
    for state in ("not_verified", "not_found", "not_analyzed"):
        if state in states:
            message = next(f["message"] for f in fields if f["state"] == state)
            return {"state": state, "message": message, "claims": []}
    return {"state": "not_analyzed", "message": "Not analyzed yet", "claims": []}


def _pick(context: dict, prefix: str, *keys: str) -> list[dict]:
    return [f for f in context[prefix] if f["key"] in keys]


def _product_fields(context: dict, *keys: str) -> list[dict]:
    fields = [
        {**item, "claims": [{**c, "product": product["name"]} for c in item["claims"]]}
        for product in context["products"] for item in product["fields"] if item["key"] in keys]
    if fields:
        return fields
    state = "not_found" if context["profile"] else "not_analyzed"
    message = "Not found in the analyzed text" if context["profile"] else "Not analyzed yet"
    return [{"state": state, "message": message, "claims": []}]


def _group(context: dict, kind: str, *keys: str) -> list[dict]:
    return [g for g in context[kind]["groups"] if g["key"] in keys]


DIMENSIONS = (
    ("products", "Products and services",
     lambda c: _product_fields(c, "description", "category")),
    ("pricing", "Pricing", lambda c: _product_fields(c, "pricing")),
    ("audience", "Target audience", lambda c: _pick(c, "overview", "target_customers")
     + _product_fields(c, "users")),
    ("segments", "Customer segments", lambda c: _pick(c, "business", "customer_group")),
    ("model", "Business model", lambda c: _pick(c, "business", "model_type", "operations",
                                                "value_creation")),
    ("revenue", "Revenue streams", lambda c: _pick(c, "business", "revenue_stream")),
    ("features", "Features", lambda c: _product_fields(c, "features")),
    ("positioning", "Market positioning", lambda c: _pick(c, "overview", "value_proposition")
     + _group(c, "insights", "positioning", "differentiation")),
    ("strengths", "Strengths", lambda c: _group(c, "swot", "strengths")),
    ("weaknesses", "Weaknesses", lambda c: _group(c, "swot", "weaknesses")),
)


def verified_prices(context: dict) -> set[tuple]:
    """(currency, period) read from pricing quotes the user has verified."""
    found = set()
    for field in _product_fields(context, "pricing"):
        for claim in field["claims"]:
            if verification(claim) == "verified":
                found |= {(price_currency(e["excerpt"]), billing_period(e["excerpt"]))
                          for e in claim["evidence"] if shows_price(e["excerpt"])}
    return found


def price_note(contexts: list[dict]) -> str:
    sets = [verified_prices(c) for c in contexts]
    if not all(sets):
        return ("Prices are not compared: every company needs a pricing statement that "
                "you have verified.")
    if all(len(s) == 1 for s in sets) and len(set.union(*sets)) == 1:
        currency, period = next(iter(sets[0]))
        if currency and period and currency != "$":
            return (f"All verified prices are in {currency} per {period}. Check that the plans "
                    "cover similar things and that regional pricing matches.")
    return ('Not directly comparable: currency or billing period differs or is unclear ("$" '
            "is used by many currencies).")


def relation(connection: sqlite3.Connection, a: dict, b: dict) -> dict:
    """How the user has classified the pair, in either direction."""
    rows = connection.execute(
        "SELECT status, url, company_id, name FROM competitors WHERE company_id IN (?, ?)",
        (a["company"]["id"], b["company"]["id"])).fetchall()
    found = []
    for row in rows:
        other = b if row["company_id"] == a["company"]["id"] else a
        host = (row["url"] or "").split("//")[-1].split("/")[0].removeprefix("www.")
        names = {other["company"]["domain"], (other["company"]["name"] or "").casefold()}
        if host == other["company"]["domain"] or row["name"].casefold() in names - {""}:
            found.append(row["status"])
    if "user_confirmed" in found:
        return {"status": "confirmed",
                "message": "You confirmed these as competitors. That is your judgement, "
                           "not an independently verified fact."}
    if "user_rejected" in found:
        return {"status": "rejected",
                "message": "You rejected this competitor suggestion. This is a "
                           "comparison you chose, not a competitor finding."}
    message = ("This competitor is an unconfirmed hypothesis."
               if found else "These companies are not listed as competitors.")
    return {"status": "unconfirmed",
            "message": f"{message} Treat this as a comparison you chose."}


def basis(connection: sqlite3.Connection, context: dict, label: str) -> dict:
    """What a company's comparison rests on: its crawl and its statements."""
    run = context["run"]
    pages = connection.execute(
        "SELECT COUNT(*) FROM pages WHERE crawl_run_id = ?", (run["id"],)).fetchone()[0]
    failed = connection.execute(
        "SELECT COUNT(*) FROM fetch_failures WHERE crawl_run_id = ?", (run["id"],)).fetchone()[0]
    try:
        warnings = [str(w) for w in json.loads(run.get("warnings") or "[]")]
    except ValueError:
        warnings = []
    shown = [c for c in context["claims"] if c["label"] not in ("not_found", "not_verified")]
    verified = sum(verification(c) == "verified" for c in shown)
    limits = []
    if not context["profile"]:
        limits.append("Not analyzed yet, so nothing can be compared.")
    elif not verified:
        limits.append("You have not verified any statement yet. Every statement shown is "
                      "AI-written and only checked against quotes.")
    if run["status"] == "partial":
        limits.append("The collection stopped early, so some pages were not read.")
    return {"label": label, "pages": pages, "failed": failed, "statements": len(shown),
            "verified": verified, "status": run["status"], "warnings": warnings,
            "limits": limits}


def label_of(context: dict) -> str:
    return context["company"]["name"] or context["company"]["domain"]


def compare(connection: sqlite3.Connection, contexts: list[dict]) -> dict:
    if not 2 <= len(contexts) <= MAX_COMPANIES:
        raise ValueError(f"compare two to {MAX_COMPANIES} companies")
    labels = [label_of(c) for c in contexts]
    rows = []
    for key, title, pick in DIMENSIONS:
        rows.append({"key": key, "title": title, "cells": [_cell(pick(c)) for c in contexts],
                     "note": price_note(contexts) if key == "pricing" else ""})

    summary, missing = [], []
    for index, (context, label) in enumerate(zip(contexts, labels)):
        have = [r for r in rows if r["cells"][index]["state"] == "found"]
        if context["profile"]:
            summary.append(f"{label} has saved statements for {len(have)} of {len(rows)} "
                           "dimensions.")
        else:
            summary.append(f"{label} has not been analyzed yet.")
        missing.append({"label": label, "items": [
            f"{r['title']}: {r['cells'][index]['message']}"
            for r in rows if r["cells"][index]["state"] != "found"]})
    shared = [r["title"].lower() for r in rows
              if all(cell["state"] == "found" for cell in r["cells"])]
    summary.append(f"All of them have information on: {', '.join(shared)}." if shared
                   else "No dimension has information for every company.")
    summary.append("This describes how much research exists. It does not rank the companies, "
                   "and missing information does not mean a company lacks something.")
    relations = [{"with": labels[i], **relation(connection, contexts[0], contexts[i])}
                 for i in range(1, len(contexts))]
    return {"rows": rows, "labels": labels, "relations": relations, "summary": summary,
            "missing": missing,
            "basis": [basis(connection, c, label) for c, label in zip(contexts, labels)]}
