"""Run analyses: build one request, verify the answer in Python, keep history."""

import sqlite3

from bizlens.analysis import insights, profile, prompts, reasoned, store, swot
from bizlens.analysis.evidence import support_gaps
from bizlens.analysis.models import Claim, Evidence, Product, Report
from bizlens.analysis.prompts import SourcePage
from bizlens.analysis.provider import AnalysisProvider, ProviderError

RECHECK_ENGINE = "python-recheck"
RECHECK_VERSION = "support-screen-1"


def load_pages(connection: sqlite3.Connection, run_id: int) -> list[SourcePage]:
    rows = connection.execute(
        "SELECT p.url, p.page_type, p.depth, p.title, p.text, p.meta_description, "
        "p.source_id, s.source_type "
        "FROM pages p JOIN sources s ON s.id = p.source_id WHERE p.crawl_run_id = ?",
        (run_id,),
    ).fetchall()
    return prompts.select_pages(rows)


def company_name(connection: sqlite3.Connection, run_id: int) -> str:
    row = connection.execute(
        "SELECT c.name FROM companies c JOIN crawl_runs r ON r.company_id = c.id "
        "WHERE r.id = ?", (run_id,)).fetchone()
    return (row[0] or "") if row else ""


def profile_request(connection, run_id: int):
    pages = load_pages(connection, run_id)
    if not pages:
        raise ProviderError("This crawl has no pages with enough text to analyze. "
                            "No request was sent.")
    return pages, (prompts.SYSTEM, prompts.build_prompt(pages), prompts.SCHEMA)


# Second-step analyses reason from reviewed claims, never from raw pages.
REASONED = {"swot": swot, "insights": insights}


def reasoned_request(connection, run_id: int, kind: str):
    module = REASONED[kind]
    base = store.latest(connection, run_id, "profile")
    if base is None:
        raise ProviderError("Run the company analysis first. No request was sent.")
    claims = reasoned.usable_claims(store.load_claims(connection, base["id"]))
    if len(claims) < reasoned.MIN_CLAIMS:
        raise ProviderError(
            f"This step needs at least {reasoned.MIN_CLAIMS} reviewed claims; there are "
            f"{len(claims)}. Review flagged claims first, or run a new company analysis. "
            "No request was sent.")
    request = (module.SYSTEM, reasoned.build_prompt(claims, prompts.redact_contacts),
               module.SCHEMA)
    return base["id"], claims, request


def swot_request(connection, run_id: int):
    return reasoned_request(connection, run_id, "swot")


def _run(connection, run_id: int, kind: str, version: str, provider: AnalysisProvider,
         request, verify, based_on: int | None = None) -> Report:
    """Send exactly one request and record what happened, whatever the outcome."""
    engine = f"{provider.name}:{provider.model}"
    common = dict(prompt_version=version, request=request, based_on=based_on)
    try:
        result = provider.generate_json(*request)
    except ProviderError as error:
        store.save_analysis(connection, run_id, kind, engine, status="failed",
                            response_text=error.raw_text, usage=error.usage,
                            error=str(error), **common)
        raise
    report = verify(result.data)
    status = "saved" if report.accepted else "no_accepted"
    store.save_analysis(connection, run_id, kind, engine, status=status, report=report,
                        response_text=result.raw_text, usage=result.usage, **common)
    if not report.accepted:
        raise ProviderError(
            f"No statement passed the evidence checks ({len(report.rejected)} rejected). "
            "Any earlier results are unchanged; this attempt is kept in --history.")
    return report


def analyze_run(connection, run_id: int, provider: AnalysisProvider) -> Report:
    pages, request = profile_request(connection, run_id)
    return _run(connection, run_id, "profile", prompts.PROMPT_VERSION, provider, request,
                lambda data: profile.verify(data, pages))


def analyze_reasoned(connection, run_id: int, kind: str,
                     provider: AnalysisProvider) -> Report:
    module = REASONED[kind]
    base_id, claims, request = reasoned_request(connection, run_id, kind)
    name = company_name(connection, run_id)
    return _run(connection, run_id, kind, module.PROMPT_VERSION, provider, request,
                lambda data: module.verify(data, claims, name), based_on=base_id)


def analyze_swot(connection, run_id: int, provider: AnalysisProvider) -> Report:
    return analyze_reasoned(connection, run_id, "swot", provider)


def recheck(connection: sqlite3.Connection, run_id: int) -> tuple[int, list[Claim]]:
    """Apply the current wording screen to the latest saved analysis, offline.

    Saves a new analysis; the earlier one is not edited.
    """
    base = store.latest(connection, run_id, "profile")
    if base is None:
        raise ProviderError("There is no saved analysis to recheck.")
    if base["engine"] == RECHECK_ENGINE and base["prompt_version"] == RECHECK_VERSION:
        raise ProviderError("The latest analysis has already been rechecked.")
    rejected = store.load_rejected(connection, base["id"])
    name = company_name(connection, run_id)

    report = Report(rejected=rejected)
    products: dict[str, list[Claim]] = {}
    flagged: list[Claim] = []
    for row in store.load_claims(connection, base["id"]):
        section = row["section"]
        claim = Claim(
            section, row["statement"], row["label"],
            [Evidence(e["source_id"], e["url"], e["source_type"], e["excerpt"])
             for e in row["evidence"]], row["review_note"])
        if claim.label == "not_found":
            claim = profile.placeholder(section, rejected)
        subject = name
        if section.startswith("product:"):
            subject = section[len("product:"):].rsplit(":", 1)[0]
        if (claim.label in ("company_stated", "source_stated")
                and section != "overview:company_name"
                and (gaps := support_gaps(
                    claim.statement, [e.excerpt for e in claim.evidence],
                    f"{subject} {name}"))):
            claim.label = "needs_review"
            claim.review_note = "not shown by the quotes: " + ", ".join(gaps)
            flagged.append(claim)
        if section.startswith("product:"):
            products.setdefault(subject, []).append(claim)
        elif section.startswith("business:"):
            report.business.append(claim)
        else:
            report.overview.append(claim)
    report.products = [Product(n, claims) for n, claims in products.items()]
    analysis_id = store.save_analysis(
        connection, run_id, "profile", RECHECK_ENGINE, status="saved",
        prompt_version=RECHECK_VERSION, report=report, based_on=base["id"])
    return analysis_id, flagged


def review_claim(connection: sqlite3.Connection, claim_id: int,
                 approve: bool | None, note: str = "") -> None:
    """Record the user's judgement (None clears it) and keep the history.

    Only the user can make a claim "verified". The automatic label is kept.
    """
    decision = None if approve is None else ("approved" if approve else "rejected")
    with connection:
        row = connection.execute(
            "SELECT label, human_review FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if row is None or row["label"] in ("not_found", "not_verified"):
            raise ProviderError(f"Claim {claim_id} is not a statement that can be reviewed.")
        if row["human_review"] == decision:
            return
        connection.execute(
            "UPDATE claims SET human_review = ? WHERE id = ?", (decision, claim_id))
        store.record_review(connection, claim_id, decision, row["human_review"], note)
