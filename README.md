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
