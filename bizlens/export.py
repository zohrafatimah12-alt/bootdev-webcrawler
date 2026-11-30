"""Export one company's saved research as JSON, CSV (zip) or printable HTML."""

import io
import json
import sqlite3
import zipfile
from datetime import datetime, timezone

from bizlens import compare, datasets, research
from bizlens.analysis import competitors

CAVEAT = ("Statements are AI-written from collected web pages. Matching quotes and "
          "wording do not prove that a statement is true or means the same as its source.")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(value):
    """Stop spreadsheet programs treating website text as a formula."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def to_json(connection: sqlite3.Connection, context: dict) -> str:
    data = {name: json.loads(frame.to_json(orient="records"))
            for name, frame in datasets.frames(connection, context).items()}
    return json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "caveat": CAVEAT, "domain": context["company"]["domain"],
        "datasets": data}, ensure_ascii=False, indent=2)


def to_csv_zip(connection: sqlite3.Connection, context: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, frame in datasets.frames(connection, context).items():
            archive.writestr(f"{name}.csv", frame.map(_safe_cell).to_csv(index=False))
        archive.writestr("README.txt", CAVEAT + "\n")
    return buffer.getvalue()


def report_model(connection: sqlite3.Connection, context: dict) -> dict:
    """Everything the printable report shows. Only analyzed sections appear;
    what is missing is listed under limitations."""
    statements = research.all_statements(context)
    sources: dict[str, dict] = {}
    for claim in statements:
        for item in [*claim["evidence"],
                     *(e for b in claim.get("basis_claims", []) for e in b["evidence"])]:
            sources.setdefault(item["url"], {"number": len(sources) + 1, "url": item["url"],
                                             "name": item["source_name"],
                                             "accessed_at": item["accessed_at"],
                                             "type": item["source_type"]})

    def pick(*prefixes):
        return [c for c in statements
                if c["section"].startswith(prefixes) and c["human_review"] != "rejected"]

    sections = [(title, claims) for title, claims in (
        ("Company overview", pick("overview:company_name", "overview:what_it_does",
                                  "overview:problems_solved", "overview:value_proposition",
                                  "overview:geographic_presence")),
        ("Industry and target customers",
         pick("overview:industry", "overview:target_customers")),
        ("Products and services", pick("product:")),
        ("Business model", [c for c in pick("business:")
                            if c["section"] != "business:revenue_stream"]),
        ("Revenue streams", pick("business:revenue_stream")),
        ("SWOT analysis", pick("swot:")),
        ("Business insights", pick("insights:")),
    ) if claims]

    rivals = competitors.listing(connection, context["company"]["domain"])
    analyzed = []
    for rival in rivals:
        if rival["status"] == "user_confirmed" and rival["collected"]:
            other = research.load(connection, rival["domain"])
            if other and other["profile"] and other["company"]["id"] != context["company"]["id"]:
                analyzed.append(other)
    comparison = (compare.compare(connection, [context, *analyzed[:compare.MAX_COMPANIES - 1]])
                  if analyzed and context["profile"] else None)

    rejected_by_you = sum(c["human_review"] == "rejected" for c in statements)
    states = [research.verification(c) for c in statements]
    summary = pick("overview:what_it_does", "overview:industry", "overview:value_proposition")
    limitations = [
        CAVEAT,
        "Only collected public web pages were analyzed; JavaScript, PDFs and pages the "
        "website refused are missing.",
        f"{states.count('verified')} of {len(states)} statements have been verified by "
        "the user. The others are unverified.",
    ]
    if rejected_by_you:
        limitations.append(f"{rejected_by_you} statement(s) you rejected are left out.")
    if not context["is_latest"]:
        limitations.append("This is an older research version; a newer one exists.")
    if context["swot"]["stale"] or context["insights"]["stale"]:
        limitations.append("SWOT or insights were made from an earlier company analysis.")
    if any(c["label"] == "needs_review" and not c["human_review"] for c in statements):
        limitations.append("Statements marked Needs review contain wording their quotes "
                           "do not show.")
    names = {"business": "Business model", "swot": "SWOT analysis",
             "insights": "Business insights"}
    if not context["profile"]:
        limitations.append("This company has not been analyzed.")
    else:
        if all(f["state"] == "not_analyzed" for f in context["business"]):
            limitations.append(f"{names['business']}: not analyzed yet.")
        limitations += [f"{names[k]}: not analyzed yet." for k in ("swot", "insights")
                        if not context[k]["analysis"]]

    return {"report": context, "sections": sections, "summary": summary, "states": states,
            "sources": sources, "rivals": rivals, "comparison": comparison,
            "limitations": limitations, "gaps": research.gaps(context), "caveat": CAVEAT,
            "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
