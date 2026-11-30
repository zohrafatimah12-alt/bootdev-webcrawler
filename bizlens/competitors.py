"""Manage competitor candidates. No AI and no network requests.

    uv run -m bizlens.competitors leads   --company boot.dev
    uv run -m bizlens.competitors add     --company boot.dev --name NAME --url URL
    uv run -m bizlens.competitors confirm --company boot.dev --name NAME
    uv run -m bizlens.competitors list    --company boot.dev
"""

import argparse
import sys
from pathlib import Path

from bizlens import db
from bizlens.analysis import competitors
from bizlens.analysis.provider import ProviderError

NOTE = ("Confirming is your judgement. Collecting a site shows what it says, not that it "
        "competes. This is not a complete market search.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bizlens.competitors", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["leads", "add", "confirm", "reject", "remove", "list"])
    parser.add_argument("--company", required=True, help="collected domain, e.g. boot.dev")
    parser.add_argument("--name")
    parser.add_argument("--url")
    parser.add_argument("--lead", type=int, help="lead number the name comes from")
    parser.add_argument("--db", default=str(db.DEFAULT_DB))
    args = parser.parse_args(argv)
    if args.action in ("add", "confirm", "reject", "remove") and not args.name:
        parser.error("--name is required")
    if not Path(args.db).is_file():
        print(f"No database at {args.db}. First run: uv run -m bizlens.collector URL")
        return 1

    connection = db.connect(args.db)
    try:
        if args.action == "leads":
            leads = competitors.find_leads(
                connection, competitors.latest_run(connection, args.company))
            print(f"{len(leads)} line(s) with comparison wording. These are leads to read; "
                  "most name no competitor.")
            for number, lead in enumerate(leads, 1):
                print(f'{number}. "{lead["excerpt"]}"\n   {lead["url"]}')
        elif args.action == "add":
            lead = None
            if args.lead is not None:
                leads = competitors.find_leads(
                    connection, competitors.latest_run(connection, args.company))
                if not 1 <= args.lead <= len(leads):
                    raise ProviderError("No lead has that number.")
                lead = leads[args.lead - 1]
            competitors.add(connection, args.company, args.name, args.url, lead)
            print(f"Added {args.name} as a HYPOTHESIS. {NOTE}")
        elif args.action in ("confirm", "reject", "remove"):
            competitors.change(connection, args.company, args.name, args.action)
            done = {"confirm": "Confirmed", "reject": "Rejected", "remove": "Removed"}
            print(f"{done[args.action]} {args.name}. {NOTE}")
        else:
            rows = competitors.listing(connection, args.company)
            if not rows:
                print("No competitors listed.")
            for row in rows:
                status = {"user_confirmed": "Confirmed by you",
                          "user_rejected": "Rejected by you"}.get(row["status"], "Hypothesis")
                print(f"{row['name']} [{status}] {row['url'] or '(no address)'}")
                if row["excerpt"]:
                    print(f'   lead: "{row["excerpt"]}" {row["source_url"]}')
                if row["collected"]:
                    print(f"   site collected. Analyze it: uv run -m bizlens.analyze "
                          f"--company {row['domain']}")
                elif row["url"]:
                    print(f"   not collected yet: uv run -m bizlens.collector {row['url']}")
            print(NOTE)
        return 0
    except ProviderError as error:
        print(error)
        return 2
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
