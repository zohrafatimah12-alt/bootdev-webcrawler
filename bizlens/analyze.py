"""Analyze a saved crawl. Only --live sends anything to Gemini.

    uv run -m bizlens.analyze                  preview the company request
    uv run -m bizlens.analyze --live           ONE request: overview, business, products
    uv run -m bizlens.analyze --swot           preview the SWOT request
    uv run -m bizlens.analyze --swot --live    ONE request: SWOT
    uv run -m bizlens.analyze --insights       preview or (--live) insights
    uv run -m bizlens.analyze --show           read saved results (free)
    uv run -m bizlens.analyze --history        past attempts (free)
    uv run -m bizlens.analyze --recheck        re-screen saved results (free)
    uv run -m bizlens.analyze --review 12 --decision approve
"""

import argparse
import sys
from pathlib import Path

from bizlens import db
from bizlens.analysis import service, view
from bizlens.analysis.gemini import (
    DEFAULT_MODEL,
    FREE_TIER_CHECKED,
    GeminiProvider,
    check_model,
)
from bizlens.analysis.provider import ProviderConfigError, ProviderError, QuotaExceededError
from bizlens.config import Settings, load_settings


def make_provider(settings: Settings, model: str):
    """The only place that picks a provider."""
    if not settings.gemini_api_key:
        raise ProviderConfigError(
            "No GEMINI_API_KEY found. Copy .env.example to .env and add your key.")
    if not settings.free_tier_confirmed:
        raise ProviderConfigError(
            "Confirm that billing is OFF for your key's Google project (AI Studio should "
            "show it on the free tier), then set GEMINI_FREE_TIER_CONFIRMED=yes in .env. "
            "BizLens cannot check this itself, and a project with billing can be charged.")
    return GeminiProvider(settings.gemini_api_key, model)


def find_run(connection, run: int | None, company: str | None):
    return connection.execute(
        "SELECT r.id, c.domain FROM crawl_runs r JOIN companies c ON c.id = r.company_id "
        "WHERE (? IS NULL OR r.id = ?) AND (? IS NULL OR c.domain = ?) "
        "ORDER BY r.id DESC LIMIT 1", (run, run, company, company)).fetchone()


def preview_and_send(connection, run_id: int, args) -> int:
    settings = load_settings()
    model = check_model(settings.gemini_model or DEFAULT_MODEL)
    step = "swot" if args.swot else "insights" if args.insights else None
    if step:
        _, claims, request = service.reasoned_request(connection, run_id, step)
        print(f"{step} request built from {len(claims)} reviewed claims")
    else:
        pages, request = service.profile_request(connection, run_id)
        print(f"Pages to send: {len(pages)}")
        for page in pages:
            print(f"  {page.ref} {page.page_type}: {page.url}")
    system, prompt, _ = request
    characters = len(system) + len(prompt)
    print(f"Model: {model} (listed free on {FREE_TIER_CHECKED}; check Google's pricing "
          "page for changes)")
    print(f"Size: {characters:,} characters (very roughly {characters // 4:,} tokens)")
    if args.show_payload:
        print(f"\n----- system -----\n{system}\n----- prompt -----\n{prompt}")
    if not args.live:
        print("\nPreview only: nothing was sent. Add --live to send one request.")
        return 0

    provider = make_provider(settings, model)
    print("\nSending one request. On the free tier, Google may use this content to "
          "improve its products, and people may review it.")
    if step:
        service.analyze_reasoned(connection, run_id, step, provider)
    else:
        service.analyze_run(connection, run_id, provider)
    view.show(connection, run_id)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bizlens.analyze", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", type=int, help="crawl run id (default: latest)")
    parser.add_argument("--company", help="use the latest crawl of this domain")
    parser.add_argument("--db", default=str(db.DEFAULT_DB))
    second = parser.add_mutually_exclusive_group()
    second.add_argument("--swot", action="store_true", help="work on the SWOT step")
    second.add_argument("--insights", action="store_true", help="work on business insights")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--live", action="store_true",
                        help="send one request to Gemini (uses your free quota)")
    action.add_argument("--show", action="store_true", help="read saved results")
    action.add_argument("--history", action="store_true", help="list past attempts")
    action.add_argument("--recheck", action="store_true",
                        help="apply the current checks to saved results, offline")
    action.add_argument("--review", type=int, metavar="CLAIM_ID")
    parser.add_argument("--decision", choices=["approve", "reject"])
    parser.add_argument("--show-payload", action="store_true",
                        help="print the exact text that would be sent")
    args = parser.parse_args(argv)
    if (args.review is None) != (args.decision is None):
        parser.error("--review and --decision go together")

    if args.db != ":memory:" and not Path(args.db).is_file():
        print(f"No database at {args.db}. First run: uv run -m bizlens.collector URL")
        return 1
    connection = db.connect(args.db)
    try:
        if args.review is not None:
            service.review_claim(connection, args.review, args.decision == "approve")
            print(f"Recorded: you {args.decision}d claim {args.review}.")
            return 0
        row = find_run(connection, args.run, args.company)
        if row is None:
            print("No such crawl. First run: uv run -m bizlens.collector URL")
            return 1
        print(f"Crawl run {row['id']}: {row['domain']}")
        if args.show:
            return 0 if view.show(connection, row["id"]) else 1
        if args.history:
            view.history(connection, row["id"])
            return 0
        if args.recheck:
            analysis_id, flagged = service.recheck(connection, row["id"])
            print(f"Saved analysis {analysis_id}; the earlier one is unchanged. "
                  f"{len(flagged)} statement(s) now need review. No request was sent.")
            return 0
        return preview_and_send(connection, row["id"], args)
    except QuotaExceededError as error:
        print(f"\nSTOPPED: {error}")
        return 3
    except ProviderError as error:
        print(f"\n{error}")
        return 2
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
