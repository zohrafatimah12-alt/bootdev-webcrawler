
from urllib.parse import urlsplit, urljoin
from bs4 import BeautifulSoup, Tag
from typing import TypedDict
import requests
import asyncio
import aiohttp

class PageData(TypedDict):
    url: str
    heading: str
    first_paragraph: str
    outgoing_links: list[str]
    image_urls: list[str]


def normalize_url(url: str) -> str:
    parsed_url = urlsplit(url)
    domain = parsed_url.netloc.lower()
    path = parsed_url.path.rstrip("/")
    return domain + path


def get_heading_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    h_tag = soup.find("h1")

    if not isinstance(h_tag, Tag):
        h_tag = soup.find("h2")

    return h_tag.get_text(strip=True) if isinstance(h_tag, Tag) else ""


def get_first_paragraph_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    main_tag = soup.find("main")

    if isinstance(main_tag, Tag):
        p_tag = main_tag.find("p")
    else:
        p_tag = soup.find("p")

    return p_tag.get_text(strip=True) if isinstance(p_tag, Tag) else ""


def get_urls_from_html(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    urls = []

    for tag in soup.find_all("a"):
        href = tag.get("href")

        if href:
            absolute_url = urljoin(base_url, href)
            urls.append(absolute_url)

    return urls


def get_images_from_html(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    image_urls = []

    for tag in soup.find_all("img"):
        src = tag.get("src")

        if src:
            absolute_url = urljoin(base_url, src)
            image_urls.append(absolute_url)

    return image_urls


def extract_page_data(html: str, page_url: str) -> PageData:
    return {
        "url": page_url,
        "heading": get_heading_from_html(html),
        "first_paragraph": get_first_paragraph_from_html(html),
        "outgoing_links": get_urls_from_html(html, page_url),
        "image_urls": get_images_from_html(html, page_url),
    }


def get_html(url: str) -> str:
    response = requests.get(
        url,
        headers={"User-Agent": "BootCrawler/1.0"}
    )

    response.raise_for_status()

    content_type = response.headers.get("Content-Type", "")

    if not content_type.startswith("text/html"):
        raise ValueError("Response content type is not text/html")

    return response.text

def crawl_page(base_url, current_url=None, page_data=None):
    # First call: start crawling from the base URL
    if current_url is None:
        current_url = base_url

    # Create the dictionary on the first call
    if page_data is None:
        page_data = {}

    # Check whether current_url belongs to the same domain
    base_domain = urlsplit(base_url).hostname
    current_domain = urlsplit(current_url).hostname

    if current_domain != base_domain:
        return page_data

    # Normalize the current URL
    normalized_url = normalize_url(current_url)

    # Don't crawl a page we've already visited
    if normalized_url in page_data:
        return page_data

    # Show which page is currently being crawled
    print(f"Crawling: {current_url}")

    # Get the HTML from the current page
    try:
        html = get_html(current_url)
    except Exception as e:
        print(f"Error crawling {current_url}: {e}")
        return page_data

    # Extract all the useful information from the page
    extracted_data = extract_page_data(html, current_url)

    # Store the extracted information using the normalized URL
    page_data[normalized_url] = extracted_data

    # Get all outgoing links from this page
    outgoing_links = extracted_data["outgoing_links"]
    # Recursively crawl each outgoing link
    for link in outgoing_links:
        crawl_page(base_url, link, page_data)

    return page_data


class AsyncCrawler:
    def __init__(self, base_url, max_concurrency=3, max_pages=10):
        self.base_url = base_url
        self.base_domain = urlsplit(base_url).hostname

        self.page_data = {}
        self.visited = set()

        self.lock = asyncio.Lock()

        self.max_concurrency = max_concurrency
        self.semaphore = asyncio.Semaphore(max_concurrency)

        self.max_pages = max_pages
        self.should_stop = False
        self.all_tasks = set()

        self.session = None

    async def __aenter__(self):
        self.session = aiohttp.ClientSession()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.session.close()

    async def add_page_visit(self, normalized_url):
        async with self.lock:
            # Stop if another task has already reached the limit
            if self.should_stop:
                return False

            # Stop if we've reached the maximum number of pages
            if len(self.visited) >= self.max_pages:
                self.should_stop = True
                print("Reached maximum number of pages to crawl.")
                return False

            # Don't schedule a URL more than once
            if normalized_url in self.visited:
                return False

            self.visited.add(normalized_url)
            return True

    async def get_html(self, url):
        async with self.session.get(
            url,
            headers={"User-Agent": "BootCrawler/1.0"}
        ) as response:
            response.raise_for_status()

            content_type = response.headers.get("Content-Type", "")

            if not content_type.lower().startswith("text/html"):
                raise ValueError(
                    "Response content type is not text/html"
                )

            return await response.text()

    async def crawl_page(self, current_url):
        current_task = asyncio.current_task()

        try:
            # Stop immediately if the page limit has been reached
            if self.should_stop:
                return

            # Only crawl pages on the original domain
            current_domain = urlsplit(current_url).hostname

            if current_domain != self.base_domain:
                return

            # Normalize the URL
            normalized_url = normalize_url(current_url)

            # Record this URL before fetching it
            is_new_page = await self.add_page_visit(normalized_url)

            if not is_new_page:
                return

            # Limit concurrent HTTP requests
            async with self.semaphore:
                print(f"Crawling: {current_url}")

                try:
                    html = await self.get_html(current_url)
                except Exception as e:
                    print(f"Error crawling {current_url}: {e}")
                    return

                # Extract information from the page
                extracted_data = extract_page_data(html, current_url)

                # Safely store the extracted page data
                async with self.lock:
                    self.page_data[normalized_url] = extracted_data

            # Schedule tasks for all outgoing links
            tasks = []

            for link in extracted_data["outgoing_links"]:
                if self.should_stop:
                    break

                task = asyncio.create_task(self.crawl_page(link))

                # Keep track of every task we've created
                self.all_tasks.add(task)
                tasks.append(task)

            # Wait for all child tasks to finish
            if tasks:
                await asyncio.gather(*tasks)

        finally:
            # Remove this task from the set when it finishes
            if current_task is not None:
                self.all_tasks.discard(current_task)

    async def crawl(self):
        await self.crawl_page(self.base_url)
        return self.page_data


async def crawl_site_async(base_url, max_concurrency, max_pages):
    async with AsyncCrawler(
        base_url,
        max_concurrency=max_concurrency,
        max_pages=max_pages
    ) as crawler:
        return await crawler.crawl()

