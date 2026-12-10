"""Python verification of the overview, business model and products answer."""

from bizlens.analysis import prompts
from bizlens.analysis.evidence import (
    contains_phrase,
    find_excerpt,
    is_free,
    is_short_label,
    shows_earning,
    shows_price,
    statement_problem,
    support_gaps,
)
from bizlens.analysis.models import Claim, Evidence, Product, Report
from bizlens.analysis.prompts import SourcePage, testimonial_lines

MAX_PRODUCTS = 25
MAX_CLAIMS = 80
MAX_PER_FIELD = 6
MAX_STATEMENT_CHARS = 300
RANKING_WORDS = ("main", "primary", "largest", "biggest", "majority", "most", "core")
HEDGES = ("may", "might", "could", "possible", "possibly", "likely", "potential",
          "potentially", "risk", "if", "whether")


def items(value) -> list[dict]:
    """The model's answer is untrusted: keep only the expected shapes."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def clean_text(value) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def is_hedged(statement: str) -> bool:
    return any(contains_phrase(statement, word) for word in HEDGES)


def _company_voice(page: SourcePage, excerpt: str) -> bool:
    lines = page.text.split("\n")
    marked = testimonial_lines(lines)
    return any(excerpt in line and i not in marked for i, line in enumerate(lines))


def verify_claim(raw: dict, section: str, field_name: str, subject: str,
                 pages: dict[str, SourcePage], report: Report) -> Claim | None:
    statement = clean_text(raw.get("statement"))
    offered = [{"source_id": clean_text(i.get("source_id")), "quote": str(i.get("quote"))[:600]}
               for i in items(raw.get("evidence"))[:8]]

    def reject(reason: str) -> None:
        report.reject(section, statement, reason, offered)

    kind = raw.get("kind")
    if not statement or len(statement) > MAX_STATEMENT_CHARS:
        return reject("empty or too long (one short statement per claim)")
    if kind not in ("fact", "interpretation", "hypothesis"):
        return reject("unknown kind")
    if kind != "fact" and field_name in prompts.FACT_ONLY:
        return reject("this field must be stated directly by a source")
    if kind == "hypothesis" and field_name != "cost_driver":
        return reject("hypotheses are only accepted for cost drivers and SWOT")

    evidence: list[Evidence] = []
    cited: dict[str, SourcePage] = {}
    testimonial_only = False
    for item in offered:
        page = pages.get(item["source_id"])
        if page is None:
            continue
        excerpt = find_excerpt(page.text, item["quote"])
        if excerpt and not _company_voice(page, excerpt):
            testimonial_only = True
        elif excerpt and all(e.excerpt != excerpt for e in evidence):
            evidence.append(Evidence(page.source_id, page.url, page.source_type, excerpt))
            cited[item["source_id"]] = page
    if not evidence:
        return reject("the quote looks like a user testimonial" if testimonial_only
                      else "no quote was found in the cited saved page")

    excerpts = [e.excerpt for e in evidence]
    source_text = "\n".join(f"{p.title}\n{p.text}" for p in cited.values())
    if field_name == "company_name":
        if not any(contains_phrase(excerpt, statement) for excerpt in excerpts):
            return reject("the name does not appear in the quoted evidence")
    elif problem := statement_problem(statement, excerpts, source_text):
        return reject(problem)
    if field_name == "pricing":
        if not any(shows_price(e) for e in excerpts):
            return reject("the quoted evidence shows no price")
        if not (any(c.isdigit() for c in statement) or is_free(statement)):
            return reject("the statement gives no price")
    if field_name == "revenue_stream":
        if not any(shows_earning(e) for e in excerpts):
            return reject("the quotes do not show how the company is paid")
        quoted = "\n".join(excerpts)
        if any(contains_phrase(statement, w) and not contains_phrase(quoted, w)
               for w in RANKING_WORDS):
            return reject("ranks revenue streams without evidence")

    note = ""
    if field_name == "cost_driver" and kind != "fact":
        if not is_hedged(statement):
            return reject("an unstated cost driver must be worded as a possibility")
        label = "hypothesis"
    elif kind == "interpretation":
        label = "interpretation"
    else:
        label = ("company_stated"
                 if any(e.source_type == "company_website" for e in evidence)
                 # A page the user supplied: ownership has not been verified.
                 else "source_stated")
        if field_name != "company_name" and (
                gaps := support_gaps(statement, excerpts, subject)):
            label = "needs_review"
            note = "not shown by the quotes: " + ", ".join(gaps)
    if (label in ("company_stated", "source_stated") and field_name != "company_name"
            and all(is_short_label(e) for e in excerpts)):
        label = "needs_review"
        note = "the only evidence is a short label without surrounding context"
    return Claim(section, statement, label, evidence, note)


def _fields(raw_claims, prefix: str, fields: dict, subject: str,
            pages: dict[str, SourcePage], report: Report) -> list[Claim]:
    kept: list[Claim] = []
    # The company name goes first so it can be the subject of other claims.
    for raw in sorted(items(raw_claims)[:MAX_CLAIMS],
                      key=lambda r: r.get("field") != "company_name"):
        name = raw.get("field")
        if name not in fields:
            report.reject(f"{prefix}:unknown", clean_text(raw.get("statement")), "unknown field")
            continue
        section = f"{prefix}:{name}"
        known = next((c.statement for c in kept if c.section == "overview:company_name"), "")
        claim = verify_claim(raw, section, name, f"{subject} {known}", pages, report)
        if claim is None:
            continue
        same = [c for c in kept if c.section == section]
        if any(c.statement == claim.statement for c in same) or len(same) >= MAX_PER_FIELD:
            report.reject(section, claim.statement, "duplicate or over the limit for this field")
            continue
        kept.append(claim)
    return kept


def placeholder(section: str, rejected: list[dict]) -> Claim:
    """Written by Python, never by the model."""
    if any(r["section"] == section for r in rejected):
        return Claim(section, "Not verified: something was proposed but failed the checks.",
                     "not_verified")
    return Claim(section, "Not found in the analyzed text.", "not_found")


def verify(answer: dict, pages: list[SourcePage], company: str = "") -> Report:
    by_ref = {page.ref: page for page in pages}
    report = Report()

    for attribute, key, prefix, fields in (
        ("overview", "overview", "overview", prompts.OVERVIEW_FIELDS),
        ("business", "business_model", "business", prompts.BUSINESS_FIELDS),
    ):
        claims = _fields(answer.get(key), prefix, fields, company, by_ref, report)
        company = company or next(
            (c.statement for c in claims if c.section == "overview:company_name"), "")
        covered = {c.section for c in claims}
        claims += [placeholder(f"{prefix}:{name}", report.rejected)
                   for name in fields if f"{prefix}:{name}" not in covered]
        setattr(report, attribute, claims)

    names: set[str] = set()
    for position, raw in enumerate(items(answer.get("products"))):
        name = clean_text(raw.get("name"))
        if position >= MAX_PRODUCTS or not name or len(name) > 120 or name.casefold() in names:
            report.reject(f"product:{name[:120]}", name,
                          "empty, duplicate or over the product limit")
            continue
        claims: list[Claim] = []
        for item in items(raw.get("claims"))[:MAX_CLAIMS]:
            field_name = item.get("field")
            section = f"product:{name}:{field_name}"
            if field_name not in prompts.PRODUCT_FIELDS:
                report.reject(section, clean_text(item.get("statement")), "unknown field")
                continue
            claim = verify_claim(item, section, field_name, name, by_ref, report)
            if claim and not any(c.statement == claim.statement for c in claims) \
                    and sum(c.section == section for c in claims) < MAX_PER_FIELD:
                claims.append(claim)
        # The product must be named in a page that supports one of its claims.
        cited_ids = {e.source_id for c in claims for e in c.evidence}
        if not any(contains_phrase(f"{p.title}\n{p.text}", name)
                   for p in pages if p.source_id in cited_ids):
            report.reject(f"product:{name}", name,
                          "product name is not supported by verified evidence")
            for claim in claims:
                report.reject(claim.section, claim.statement,
                              "dropped because the product name was not supported",
                              [{"quote": e.excerpt, "url": e.url} for e in claim.evidence])
            continue
        names.add(name.casefold())
        report.products.append(Product(name, claims))
    return report
