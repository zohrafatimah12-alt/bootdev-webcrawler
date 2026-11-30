"""Read saved research and shape it for the dashboard, comparison and exports.

Everything here comes from SQLite. Missing information is described, never
filled in.
"""

import sqlite3
from difflib import SequenceMatcher

from bizlens.analysis import insights, prompts, reasoned, store, swot

STATES = {
    "not_analyzed": "Not analyzed yet",
    "not_found": "Not found in the analyzed text",
    "not_verified": "Not verified: proposed, but it failed the checks",
}
# "Verified" is reserved for the user. Passing the automatic checks is not it.
STATUS_LABELS = {
    "approved_by_you": "Verified by you",
    "rejected_by_you": "Rejected by you",
    "company_stated": "Company-stated, unverified",
    "source_stated": "Source-stated, unverified",
    "independently_supported": "Independently supported",
    "interpretation": "Interpretation",
    "hypothesis": "Hypothesis",
    "needs_review": "Needs review",
}
VERIFICATION = {
    "verified": "Verified by you",
    "unverified": "Unverified (passed automatic checks)",
    "needs_review": "Needs review",
    "hypothesis": "Hypothesis",
    "rejected": "Rejected by you",
}


def verification(claim: dict) -> str:
    if claim.get("human_review"):
        return "verified" if claim["human_review"] == "approved" else "rejected"
    if claim["label"] in ("needs_review", "hypothesis"):
        return claim["label"]
    return "unverified"


SWOT_GROUPS = {q: q.title() for q in swot.QUADRANTS}
FIELD_GROUPS = (
    ("overview", "Company overview", prompts.OVERVIEW_FIELDS),
    ("business", "Business model", prompts.BUSINESS_FIELDS),
)


def asked_fields(prompt_version: str) -> dict[str, set[str]]:
    """Which fields a prompt version asked about. Others were never analyzed."""
    overview = set(prompts.OVERVIEW_FIELDS)
    business = set(prompts.BUSINESS_FIELDS)
    product = set(prompts.PRODUCT_FIELDS)
    if prompt_version == "phase3":
        business, product = set(), product - {"features", "category"}
    elif prompt_version.startswith("phase4"):
        business, product = business - {"operations"}, product - {"features", "category"}
    elif prompt_version.startswith("phase6"):
        product = product - {"category"}
    return {"overview": overview, "business": business, "product": product}


def _origin_version(connection, analysis) -> str:
    """A recheck inherits the questions of the analysis it re-screened."""
    while analysis["engine"] == "python-recheck" and analysis["based_on_id"]:
        analysis = connection.execute(
            "SELECT * FROM analyses WHERE id = ?", (analysis["based_on_id"],)).fetchone()
    return analysis["prompt_version"]


def companies(connection: sqlite3.Connection) -> list[dict]:
    rows = [dict(r) for r in connection.execute(
        "SELECT c.id, c.domain, c.name, c.website_url, "
        "COUNT(r.id) AS crawls, MAX(r.id) AS latest_run, MAX(r.finished_at) AS collected_at "
        "FROM companies c JOIN crawl_runs r ON r.company_id = c.id "
        "GROUP BY c.id ORDER BY collected_at DESC")]
    for row in rows:
        found = versions(connection, row["id"])
        latest = found[-1] if found else None
        row["versions"] = len(found)
        row["analyzed_run"] = latest["crawl_run_id"] if latest else None
        row["analyzed_at"] = latest["created_at"] if latest else None
        analysis_id = latest["id"] if latest else -1
        row["counts"] = {r["status"]: r["n"] for r in connection.execute(
            "SELECT CASE WHEN human_review IS NULL THEN label "
            "ELSE human_review || '_by_you' END AS status, COUNT(*) AS n FROM claims "
            "WHERE analysis_id = ? AND label NOT IN ('not_found', 'not_verified') "
            "GROUP BY status ORDER BY MIN(id)", (analysis_id,))}
        row["industry"] = [r[0] for r in connection.execute(
            "SELECT statement FROM claims c WHERE analysis_id = ? "
            "AND section = 'overview:industry' AND label NOT IN ('not_found', 'not_verified') "
            "AND COALESCE(human_review, '') != 'rejected' "
            "AND EXISTS (SELECT 1 FROM claim_evidence e WHERE e.claim_id = c.id)",
            (analysis_id,))]
        row["researched_at"] = max(row["collected_at"], row["analyzed_at"] or "")
        attempt = connection.execute(
            "SELECT status, message FROM collection_attempts WHERE domain = ? "
            "ORDER BY id DESC LIMIT 1", (row["domain"],)).fetchone()
        row["collection_status"] = attempt["status"] if attempt else "saved"
        last = connection.execute(
            "SELECT a.status, a.kind FROM analyses a JOIN crawl_runs r "
            "ON r.id = a.crawl_run_id WHERE r.company_id = ? AND a.engine != 'python-recheck' "
            "ORDER BY a.id DESC LIMIT 1", (row["id"],)).fetchone()
        if latest is None:
            row["analysis_status"] = "Analysis failed" if last else "Not analyzed yet"
        elif latest["crawl_run_id"] != row["latest_run"]:
            row["analysis_status"] = "Newer collection not analyzed"
        elif last and last["status"] != "saved":
            row["analysis_status"] = "Analyzed (a later attempt failed)"
        else:
            row["analysis_status"] = "Analyzed"
    return rows


def company_names(connection) -> list[dict]:
    """Just enough for the company switcher."""
    return [dict(r) for r in connection.execute(
        "SELECT id, domain, name FROM companies ORDER BY COALESCE(name, domain)")]


def search(rows: list[dict], text: str = "", industry: str = "",
           since: str = "", until: str = "") -> list[dict]:
    """Filter the workspace. A company with no industry never matches one."""
    text = text.strip().casefold()
    return [
        r for r in rows
        if (not text or text in (r["name"] or "").casefold() or text in r["domain"].casefold())
        and (not industry or industry in r["industry"])
        and (not since or r["researched_at"][:10] >= since)
        and (not until or r["researched_at"][:10] <= until)
    ]


def versions(connection, company_id: int) -> list[dict]:
    """Saved company analyses, oldest first. Each one is a research version."""
    rows = [dict(r) for r in connection.execute(
        "SELECT a.id, a.crawl_run_id, a.engine, a.created_at, a.prompt_version, "
        "a.based_on_id, r.finished_at AS collected_at "
        "FROM analyses a JOIN crawl_runs r ON r.id = a.crawl_run_id "
        "WHERE r.company_id = ? AND a.kind = 'profile' AND a.status = 'saved' "
        "ORDER BY a.id", (company_id,))]
    for number, row in enumerate(rows, 1):
        row["number"] = number
    return rows


def analyzed_run(connection, company_id: int) -> int | None:
    found = versions(connection, company_id)
    return found[-1]["crawl_run_id"] if found else None


def effective_status(claim: dict) -> str:
    if claim["human_review"]:
        return f"{claim['human_review']}_by_you"
    return claim["label"]


def status_counts(claims: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for claim in claims:
        if claim["label"] not in ("not_found", "not_verified"):
            status = effective_status(claim)
            counts[status] = counts.get(status, 0) + 1
    return counts


def _field(claims, rejected, section: str, asked: bool, analyzed: bool) -> dict:
    found = [c for c in claims if c["section"] == section
             and c["label"] not in ("not_found", "not_verified")]
    if found:
        state = "found"
    elif not analyzed or not asked:
        state = "not_analyzed"
    elif (any(r["section"] == section for r in rejected)
          or any(c["section"] == section and c["label"] == "not_verified" for c in claims)):
        state = "not_verified"
    else:
        state = "not_found"
    return {"section": section, "state": state, "message": STATES.get(state, ""),
            "claims": found}


def load(connection: sqlite3.Connection, domain: str, run_id: int | None = None,
         analysis_id: int | None = None) -> dict | None:
    """Everything known about one company. `analysis_id` reopens that saved
    version; `run_id` picks a crawl. Neither needs any API request."""
    company = connection.execute(
        "SELECT * FROM companies WHERE domain = ?", (domain,)).fetchone()
    if company is None:
        return None
    history_of = versions(connection, company["id"])
    newest = connection.execute(
        "SELECT MAX(id) FROM crawl_runs WHERE company_id = ?", (company["id"],)).fetchone()[0]

    version = None
    if analysis_id is not None:
        # Only this company's own versions can be opened under its address.
        version = next((v for v in history_of if v["id"] == analysis_id), None)
        if version is None:
            return None
        run_id = version["crawl_run_id"]
    chosen = run_id or (history_of[-1]["crawl_run_id"] if history_of else newest)
    run = connection.execute(
        "SELECT * FROM crawl_runs WHERE id = ? AND company_id = ?",
        (chosen, company["id"])).fetchone()
    if run is None:
        return None
    if version is None:
        version = next((v for v in reversed(history_of)
                        if v["crawl_run_id"] == run["id"]), None)

    profile = connection.execute(
        "SELECT * FROM analyses WHERE id = ?", (version["id"],)).fetchone() if version else None
    claims = store.load_claims(connection, profile["id"]) if profile else []
    rejected = store.load_rejected(connection, profile["id"]) if profile else []
    asked = asked_fields(_origin_version(connection, profile)) if profile else None

    is_latest = not history_of or (version is not None and version["id"] == history_of[-1]["id"])
    context = {
        "company": dict(company), "run": dict(run),
        "newer_run": newest if newest > run["id"] and (version is None or is_latest) else None,
        "profile": dict(profile) if profile else None, "claims": claims, "rejected": rejected,
        "counts": status_counts(claims), "version": version, "versions": history_of,
        "is_latest": is_latest,
    }
    for prefix, _, fields in FIELD_GROUPS:
        context[prefix] = [
            {"key": key, "title": title,
             **_field(claims, rejected, f"{prefix}:{key}",
                      bool(asked) and key in asked[prefix], bool(profile))}
            for key, title in fields.items()]

    names = dict.fromkeys(
        c["section"][len("product:"):].rsplit(":", 1)[0]
        for c in claims if c["section"].startswith("product:"))
    context["products"] = []
    for name in names:
        row = connection.execute(
            "SELECT price, price_currency, price_unit FROM products "
            "WHERE analysis_id = ? AND name = ?", (profile["id"], name)).fetchone()
        context["products"].append({
            "name": name,
            "price": dict(row) if row and row["price"] else None,
            "fields": [
                {"key": key, "title": title,
                 **_field(claims, rejected, f"product:{name}:{key}",
                          key in asked["product"], True)}
                for key, title in prompts.PRODUCT_FIELDS.items()],
        })

    for kind, groups in (("swot", SWOT_GROUPS), ("insights", insights.CATEGORIES)):
        context[kind] = _reasoned(connection, run["id"], kind, groups, profile, is_latest)
    context["usable_claims"] = len(reasoned.usable_claims(claims))
    return context


def _reasoned(connection, run_id: int, kind: str, groups: dict, profile, is_latest) -> dict:
    # Prefer the result reasoned from this very version.
    analysis = connection.execute(
        "SELECT * FROM analyses WHERE kind = ? AND status = 'saved' AND based_on_id = ? "
        "ORDER BY id DESC LIMIT 1", (kind, profile["id"] if profile else -1)).fetchone()
    if analysis is None and is_latest:
        analysis = store.latest(connection, run_id, kind)   # shown as out of date
    claims = store.load_claims(connection, analysis["id"]) if analysis else []
    rejected = store.load_rejected(connection, analysis["id"]) if analysis else []
    basis = {}
    if analysis:
        basis = {c["id"]: c for c in store.load_claims(connection, analysis["based_on_id"])}
    for claim in claims:
        claim["basis_claims"] = [basis[i] for i in claim["basis"] if i in basis]
    old_prompt = bool(analysis) and analysis["prompt_version"] == "phase6-insights-1"
    return {
        "analysis": dict(analysis) if analysis else None,
        "stale": bool(analysis and profile and analysis["based_on_id"] != profile["id"]),
        "rejected": rejected,
        "groups": [
            {"key": key, "title": title,
             **_field(claims, rejected, f"{kind}:{key}",
                      not (old_prompt and key in ("advantages", "opportunities")),
                      bool(analysis))}
            for key, title in groups.items()],
    }


def all_statements(context: dict) -> list[dict]:
    """Every accepted statement, including SWOT and insights."""
    found = [c for c in context["claims"] if c["label"] not in ("not_found", "not_verified")]
    for kind in ("swot", "insights"):
        found += [c for g in context[kind]["groups"] for c in g["claims"]]
    return found


def describe_section(section: str) -> str:
    kind, _, rest = section.partition(":")
    if kind == "product":
        name, _, key = rest.rpartition(":")
        return f"{name}: {prompts.PRODUCT_FIELDS.get(key, key)}" if name else f"Product: {rest}"
    titles = {"overview": prompts.OVERVIEW_FIELDS, "business": prompts.BUSINESS_FIELDS,
              "swot": SWOT_GROUPS, "insights": insights.CATEGORIES}
    return titles.get(kind, {}).get(rest, section)


def gaps(context: dict) -> list[dict]:
    """What a reader still doesn't know. Computed in Python, not by AI."""
    missing = [{"area": area, "title": f["title"], "state": f["state"], "message": f["message"]}
               for prefix, area, _ in FIELD_GROUPS for f in context[prefix]
               if f["state"] != "found"]
    for product in context["products"]:
        missing += [{"area": product["name"], "title": f["title"], "state": f["state"],
                     "message": f["message"]}
                    for f in product["fields"] if f["state"] != "found"]
    return missing


def history(connection, company_id: int | None = None) -> list[dict]:
    return [dict(r) for r in connection.execute(
        "SELECT a.id, a.kind, a.engine, a.created_at, a.status, a.error, a.usage, "
        "a.crawl_run_id, c.domain, c.name, "
        "(SELECT COUNT(*) FROM claims x WHERE x.analysis_id = a.id AND x.label NOT IN "
        " ('not_found', 'not_verified')) AS accepted, "
        "(SELECT COUNT(*) FROM rejected_items x WHERE x.analysis_id = a.id) AS rejected "
        "FROM analyses a JOIN crawl_runs r ON r.id = a.crawl_run_id "
        "JOIN companies c ON c.id = r.company_id "
        "WHERE (? IS NULL OR c.id = ?) ORDER BY a.id DESC", (company_id, company_id))]


def crawl_runs(connection, company_id: int | None = None) -> list[dict]:
    return [dict(r) for r in connection.execute(
        "SELECT r.*, c.domain, "
        "(SELECT COUNT(*) FROM pages p WHERE p.crawl_run_id = r.id) AS pages, "
        "(SELECT COUNT(*) FROM fetch_failures f WHERE f.crawl_run_id = r.id) AS failures "
        "FROM crawl_runs r JOIN companies c ON c.id = r.company_id "
        "WHERE (? IS NULL OR c.id = ?) ORDER BY r.id DESC", (company_id, company_id))]


def pages(connection, run_id: int) -> list[dict]:
    return [dict(r) for r in connection.execute(
        "SELECT p.url, p.page_type, p.title, LENGTH(p.text) AS characters, "
        "s.source_type, s.accessed_at FROM pages p JOIN sources s ON s.id = p.source_id "
        "WHERE p.crawl_run_id = ? ORDER BY p.id", (run_id,))]


# ---- version comparison -----------------------------------------------------

def _words(statement: str) -> str:
    return " ".join(statement.casefold().split())


def compare_versions(old: dict, new: dict) -> dict:
    """What differs between two versions of one company's research.

    "Changed" pairs two statements in the same section that read alike; it is a
    text comparison, not a judgement about meaning.
    """
    def grouped(context):
        found: dict[str, list[dict]] = {}
        for claim in all_statements(context):
            found.setdefault(claim["section"], []).append(claim)
        return found

    before, after = grouped(old), grouped(new)
    result = {"added": [], "removed": [], "changed": [], "status_changed": [], "unchanged": []}
    for section in dict.fromkeys([*before, *after]):
        olds, news = list(before.get(section, [])), list(after.get(section, []))
        for claim in list(news):
            match = next((o for o in olds if _words(o["statement"]) == _words(claim["statement"])),
                         None)
            if match:
                olds.remove(match)
                news.remove(claim)
                same = effective_status(match) == effective_status(claim) and (
                    {e["excerpt"] for e in match["evidence"]}
                    == {e["excerpt"] for e in claim["evidence"]})
                result["unchanged" if same else "status_changed"].append(
                    {"section": section, "old": match, "new": claim})
        for claim in list(news):
            scored = [(SequenceMatcher(None, _words(o["statement"]),
                                       _words(claim["statement"])).ratio(), i)
                      for i, o in enumerate(olds)]
            best = max(scored, default=(0, -1))
            if best[0] >= 0.55:
                result["changed"].append(
                    {"section": section, "old": olds.pop(best[1]), "new": claim})
                news.remove(claim)
        result["added"] += [{"section": section, "old": None, "new": c} for c in news]
        result["removed"] += [{"section": section, "old": c, "new": None} for c in olds]
    return result


def review_history(connection, claim_ids: list[int]) -> dict[int, list[dict]]:
    found: dict[int, list[dict]] = {}
    for start in range(0, len(claim_ids), 500):
        batch = claim_ids[start:start + 500]
        marks = ",".join("?" * len(batch))   # placeholders only, never values
        for row in connection.execute(
                f"SELECT * FROM review_events WHERE claim_id IN ({marks}) ORDER BY id", batch):
            found.setdefault(row["claim_id"], []).append(dict(row))
    return found


def library(connection) -> list[dict]:
    """Every statement in the latest version of every company, kept per company."""
    found = []
    for company in companies(connection):
        if not company["versions"]:
            continue
        context = load(connection, company["domain"])
        for claim in all_statements(context):
            found.append({**claim, "domain": company["domain"],
                          "company": company["name"] or company["domain"]})
    return found


def sources_used(statements: list[dict]) -> list[dict]:
    """Each source and quote once, with the statements that rely on it."""
    found: dict[tuple, dict] = {}
    for claim in statements:
        for item in claim["evidence"]:
            key = (item["url"], item["excerpt"], item["accessed_at"])
            entry = found.setdefault(key, {**item, "claims": []})
            entry["claims"].append(claim["id"])
    return list(found.values())
