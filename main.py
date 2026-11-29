
import sys
import asyncio
from crawl import crawl_site_async
from json_report import write_json_report


async def main():
    if len(sys.argv) < 4:
        print("Usage: uv run main.py URL max_concurrency max_pages")
        return

    base_url = sys.argv[1]
    max_concurrency = int(sys.argv[2])
    max_pages = int(sys.argv[3])

    print(f"Starting crawl of: {base_url}")
    print(f"Maximum concurrency: {max_concurrency}")
    print(f"Maximum pages: {max_pages}\n")

    page_data = await crawl_site_async(
        base_url,
        max_concurrency,
        max_pages
    )

    # Generate the JSON report
    write_json_report(page_data)

    print("\nCrawl complete!")
    print(f"Total pages found: {len(page_data)}")
    print("Report saved to report.json")


if __name__ == "__main__":
    asyncio.run(main())

