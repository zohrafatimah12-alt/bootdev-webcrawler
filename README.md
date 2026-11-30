# Python Web Crawler

A concurrent web crawler built with Python as part of the Boot.dev learning curriculum.

## Features

- Extracts headings and first paragraphs from web pages.
- Collects outgoing links and image URLs.
- Normalizes URLs to avoid duplicate crawling.
- Crawls pages recursively within the same domain.
- Uses asyncio and aiohttp for concurrent requests.
- Uses a semaphore to control concurrency.
- Uses a maximum page limit to prevent excessive crawling.
- Exports extracted page data into a sorted JSON report.

## Technologies

- Python
- asyncio
- aiohttp
- BeautifulSoup
- Requests
- JSON

## Setup

Clone the repository:

```bash
git clone YOUR_REPOSITORY_URL
cd webcrawler
```

Create a virtual environment and install dependencies:

```bash
uv sync
```

## Usage

```bash
uv run main.py URL max_concurrency max_pages
```

Example:

```bash
uv run main.py https://learnwebscraping.dev/practice/ecommerce/ 3 20
```

The crawler generates a `report.json` file containing the extracted page data.

## Run tests

```bash
uv run -m unittest -v
```

## Learning Outcomes

This project helped me practise Python, web scraping, recursion, asynchronous programming, concurrency, HTTP requests, URL handling, and JSON file generation.

## BizLens AI

A local company research app built on this crawler. It collects a public
website and, only when you confirm, uses the Gemini API free tier to draft a
report. Each statement stays linked to quotes from the collected pages, and only
you can mark one verified. The automatic checks cannot prove a statement is true.
The command-line crawler above works as before.

```bash
uv sync
uv run -m bizlens.web.app --port 8765
```

Open http://127.0.0.1:8765.

- Multi-company workspace, saved research versions and version comparison
- Overview, products, business model, SWOT, insights and competitors
- Comparison of up to four companies, without scores or rankings
- Evidence library, review history, charts with table views
- Printable/PDF, HTML, JSON and CSV reports

Guides: [user guide](docs/USER_GUIDE.md) (workflow, labels, testing each
feature, Gemini limits) and [operations](docs/OPERATIONS.md) (installation,
configuration, backup and restore, testing, deployment preparation). Status and
known limitations: [PROJECT_STATUS.md](PROJECT_STATUS.md). Architecture and
development rules: [CLAUDE.md](CLAUDE.md).

**Local use only:** there is no login. Do not expose the app to a network.

Tests: `uv run python -m tests.run_offline`.

The visual direction is informed by concepts on Dribbble by
[QClay](https://dribbble.com/shots/26366960-Data-Analytics-Website),
[Eloqwnt](https://dribbble.com/shots/27815098-Resona-Synthetic-Customers-Lab),
[SuperDesign](https://dribbble.com/shots/27011214-AI-Data-Science-Consulting-Website),
[tubik](https://dribbble.com/shots/26822043-Data-Visualization-Website-Interactive-Fragments-Page)
([navigation](https://dribbble.com/shots/26818093-Data-Visualization-Website-Interactive-Navigation))
and
[Kyryll Kreitser](https://dribbble.com/shots/27911292-AI-Website-Hero-Pennaweir).
Artwork and code are original.
