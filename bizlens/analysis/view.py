"""Print saved results. Needs no API key and no network."""

from bizlens.analysis import insights, prompts, store, swot

LABELS = {
    "company_stated": "Company-stated (wording matches quotes)",
    "source_stated": "Source-stated (wording matches quotes; ownership unverified)",
    "independently_supported": "Independently supported",
    "interpretation": "Interpretation",
    "hypothesis": "Hypothesis",
    "needs_review": "NEEDS REVIEW",
}


def _claim(claim: dict) -> None:
    label = LABELS.get(claim["label"], claim["label"])
    if claim["human_review"]:
        label += f" -> {claim['human_review']} by you"
    print(f"  #{claim['id']} [{label}]\n     {claim['statement']}")
    if claim["review_note"]:
        print(f"     Why: {claim['review_note']}")
    for item in claim["evidence"]:
        print(f'     "{item["excerpt"]}"\n     {item["url"]} '
              f'({item["source_type"]}, accessed {item["accessed_at"][:10]})')


def _field(title: str, claims: list[dict], section: str, rejected: list[dict]) -> None:
    found = [c for c in claims if c["section"] == section
             and c["label"] not in ("not_found", "not_verified")]
    print(f"\n{title}:")
    for claim in found:
        _claim(claim)
    if not found:
        failed = any(c["section"] == section and c["label"] == "not_verified" for c in claims)
        if failed or any(r["section"] == section for r in rejected):
            print("  Not verified (proposed, but it failed the checks)")
        else:
            print("  Not found in the analyzed text")


def show_profile(connection, analysis) -> None:
    claims = store.load_claims(connection, analysis["id"])
    rejected = store.load_rejected(connection, analysis["id"])
    print(f"\nAnalysis {analysis['id']} ({analysis['engine']}, {analysis['created_at']})")
    print("\n=== Company overview ===")
    for key, title in prompts.OVERVIEW_FIELDS.items():
        _field(title, claims, f"overview:{key}", rejected)
    print("\n=== Business model ===")
    if not any(c["section"].startswith("business:") for c in claims):
        print("Not analyzed yet (this result predates business model analysis).")
    else:
        for key, title in prompts.BUSINESS_FIELDS.items():
            _field(title, claims, f"business:{key}", rejected)
    print("\n=== Products and services ===")
    names = dict.fromkeys(
        c["section"][len("product:"):].rsplit(":", 1)[0]
        for c in claims if c["section"].startswith("product:"))
    for name in names:
        print(f"\n## {name}")
        for key, title in prompts.PRODUCT_FIELDS.items():
            _field(title, claims, f"product:{name}:{key}", rejected)
        row = connection.execute(
            "SELECT price, price_currency, price_unit FROM products "
            "WHERE analysis_id = ? AND name = ?", (analysis["id"], name)).fetchone()
        if row and row["price"]:
            print(f'  Source price text: "{row["price"]}" '
                  f'(currency: {row["price_currency"] or "unclear"}, '
                  f'period: {row["price_unit"] or "unclear"}; may vary by region)')
    _rejected(rejected)


def show_reasoned(connection, analysis, profile_analysis, title: str,
                  prefix: str, groups: dict[str, str]) -> None:
    claims = store.load_claims(connection, analysis["id"])
    print(f"\n=== {title} (analysis {analysis['id']}) ===")
    if profile_analysis and analysis["based_on_id"] != profile_analysis["id"]:
        print("OUT OF DATE: the company analysis changed after this was made.")
    basis_rows = {c["id"]: c for c in store.load_claims(connection, analysis["based_on_id"])}
    for group, heading in groups.items():
        print(f"\n{heading}:")
        found = [c for c in claims if c["section"] == f"{prefix}:{group}"]
        if not found:
            print("  No supported items")
        for claim in found:
            print(f"  [{LABELS[claim['label']]}] {claim['statement']}")
            for basis in claim["basis"]:
                source = basis_rows[basis]
                if source["human_review"] == "rejected":
                    print(f"     WARNING: you later rejected claim #{basis}")
                print(f"     based on #{basis}: {source['statement']}")
                for item in source["evidence"]:
                    print(f'       "{item["excerpt"]}" {item["url"]}')
    _rejected(store.load_rejected(connection, analysis["id"]))


def _rejected(rejected: list[dict]) -> None:
    if rejected:
        print(f"\nRejected ({len(rejected)}):")
        for item in rejected:
            print(f"  {item['section']}: {item['statement']}\n     {item['reason']}")


def show(connection, run_id: int) -> bool:
    profile_analysis = store.latest(connection, run_id, "profile")
    if profile_analysis is None:
        print("No saved analysis for this crawl.")
        return False
    show_profile(connection, profile_analysis)
    for kind, title, groups in (
        ("swot", "SWOT", {q: q.title() for q in swot.QUADRANTS}),
        ("insights", "Business insights", insights.CATEGORIES),
    ):
        analysis = store.latest(connection, run_id, kind)
        if analysis:
            show_reasoned(connection, analysis, profile_analysis, title, kind, groups)
        else:
            print(f"\n{title}: not analyzed yet.")
    print("\nStatements are AI-written. Matching quotes and wording do not prove that a "
          "statement is true or means the same as its source.")
    return True


def history(connection, run_id: int) -> None:
    for row in connection.execute(
            "SELECT a.*, (SELECT COUNT(*) FROM claims c WHERE c.analysis_id = a.id) claims, "
            "(SELECT COUNT(*) FROM rejected_items r WHERE r.analysis_id = a.id) rejected "
            "FROM analyses a WHERE crawl_run_id = ? ORDER BY id", (run_id,)):
        print(f"{row['id']}: {row['kind']} | {row['engine']} | {row['created_at']} | "
              f"{row['status']} | {row['claims']} entries, {row['rejected']} rejected"
              + (f" | tokens {row['usage']}" if row["usage"] else "")
              + (f"\n   error: {row['error'][:200]}" if row["error"] else ""))
