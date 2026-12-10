"""Page text, metadata, link cleaning and page type classification."""

import json
import re
from html import unescape
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Comment

from crawl import (
    PageData,
    extract_page_data,
    get_first_paragraph_from_html,
    get_heading_from_html,
    normalize_url,
)

MAX_TEXT_CHARS = 200_000
BLOCK_TAGS = (
    "address article aside blockquote br caption dd details div dl dt figcaption "
    "figure footer h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section "
    "summary table td th tr ul"
).split()

# (type, priority, words). Lower priority is crawled first. Order matters.
# Words are compared with "_" read as "-".
PAGE_TYPES = (
    ("legal", 8, {"privacy", "terms", "legal", "cookies", "cookie-policy", "privacy-policy",
                  "terms-of-service", "terms-of-use", "terms-and-conditions", "tos",
                  "disclaimer", "acceptable-use"}),
    ("careers", 6, {"careers", "career", "jobs", "hiring", "culture", "life-at"}),
    ("blog", 7, {"blog", "blogs", "articles"}),
    ("investors", 2, {"investors", "investor", "investor-relations", "ir", "annual-report", "annual-reports", "financials", "shareholders"}),
    ("about", 0, {"about", "about-us", "aboutus", "company", "who-we-are", "our-story", "story", "mission", "overview"}),
    ("pricing", 1, {"pricing", "plans", "price", "prices", "fees", "subscription", "subscriptions", "membership"}),
    ("products", 1, {"products", "product", "services", "service", "features", "platform", "offerings", "courses", "course", "catalog", "paths", "learning-paths", "collections", "programs", "certifications"}),
    ("solutions", 2, {"solutions", "solution", "industries", "industry", "use-cases", "usecases", "customers", "customer-stories", "case-studies", "for-teams", "enterprise", "education"}),
    ("partners", 2, {"partners", "partner", "partnerships", "integrations", "business", "business-model", "how-it-works", "merchants", "sellers", "for-partners", "for-business"}),
    ("press", 4, {"press", "news", "newsroom", "media", "stories"}),
    ("contact", 5, {"contact", "contact-us", "locations", "offices"}),
)
DEFAULT_PRIORITY = 5

SKIP_SEGMENTS = {
    "login", "log-in", "signin", "sign-in", "signup", "sign-up", "register",
    "users-sign-in", "join",
    "logout", "log-out", "signout", "account", "my-account", "cart", "basket",
    "checkout", "auth", "oauth", "password", "forgot-password",
    "reset-password", "wishlist", "search", "wp-admin", "wp-login.php",
}
ICON_CLASSES = re.compile(r"material-(icons|symbols)|google-material|(^|\s)fa-(solid|regular|brands)")
# Cookie and consent banners (common consent tools and naming). Matched on id
# and class names only, never on visible words, so a page about cookies stays.
CONSENT_NAMES = re.compile(
    r"onetrust|cookiebot|cybotcookie|cookieconsent|cookie-?(?:banner|consent|notice|bar|"
    r"law|popup|modal|notification|disclaimer)|cc-(?:window|banner)|gdpr-?(?:banner|consent)"
    r"|consent-?(?:banner|manager|popup|modal)|truste-consent|osano-cm|usercentrics|didomi"
    r"|qc-cmp|cmp-?banner", re.I)
PLACEHOLDER_LINES = {"loading...", "loading…", "no results found."}
# Individual people's profiles are not company research.
PROFILE_SEGMENTS = {"u", "user", "profile", "profiles"}
SKIP_EXTENSIONS = (
    ".7z", ".apk", ".avi", ".bmp", ".css", ".csv", ".dmg", ".doc", ".docx",
    ".exe", ".gif", ".gz", ".ico", ".jpeg", ".jpg", ".js", ".json", ".mov",
    ".mp3", ".mp4", ".pdf", ".png", ".ppt", ".pptx", ".rar", ".svg", ".tar",
    ".webm", ".webp", ".xls", ".xlsx", ".xml", ".zip",
)
TRACKING_PARAMS = re.compile(r"^(utm_.*|gclid|fbclid|msclkid|mc_cid|mc_eid|ref|sessionid|sid)$", re.I)


def clean_url(url: str) -> str:
    """Drop the fragment and tracking parameters; sort the rest."""
    parts = urlsplit(url)
    query = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not TRACKING_PARAMS.match(key)
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(query), ""))


def page_key(url: str) -> str:
    """The original crawler's normalisation, plus the meaningful query string."""
    cleaned = clean_url(url)
    query = urlsplit(cleaned).query
    return normalize_url(cleaned) + (f"?{query}" if query else "")


def _path_segments(url: str) -> list[str]:
    return [segment.replace("_", "-")
            for segment in urlsplit(url).path.lower().split("/") if segment]


def skip_reason(url: str) -> str | None:
    segments = _path_segments(url)
    if any(segment in SKIP_SEGMENTS for segment in segments):
        return "account_or_cart_page"
    if any(segment in PROFILE_SEGMENTS for segment in segments):
        return "personal_profile"
    if segments and segments[-1].endswith(SKIP_EXTENSIONS):
        return "not_a_web_page"
    return None


def classify_page(url: str) -> tuple[str, int]:
    """Return (page_type, crawl_priority) from the URL path."""
    segments = [re.sub(r"\.(html?|php|aspx?)$", "", s) for s in _path_segments(url)]
    if not segments:
        return ("other", DEFAULT_PRIORITY) if urlsplit(url).query else ("home", 3)
    for page_type, priority, words in PAGE_TYPES:
        if any(segment in words for segment in segments):
            return page_type, priority
    return "other", DEFAULT_PRIORITY


def classify_link(url: str, anchor: str = "") -> tuple[str, int]:
    """Use the link's own words when the address says nothing ("/p/123")."""
    found = classify_page(url)
    words = re.sub(r"[^a-z]+", "-", anchor.lower()).strip("-")
    if found[0] == "other" and words and len(words) <= 30:
        for page_type, priority, keys in PAGE_TYPES:
            if words in keys:
                return page_type, priority
    return found


def link_texts(html: str, base_url: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for tag in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        try:
            address = urljoin(base_url, tag["href"].strip())
        except ValueError:
            continue
        found.setdefault(address, tag.get_text(" ", strip=True))
    return found


def sitemap_locations(xml: str) -> list[str]:
    """Addresses listed in a sitemap. Read with a pattern: no XML entities run."""
    return [unescape(value) for value in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)]


def same_content(first: str, second: str) -> bool:
    """True when two pages share nearly all their text lines."""
    a, b = set(first.split("\n")), set(second.split("\n"))
    return bool(a and b) and len(a & b) / len(a | b) >= 0.8


def safe_links(html: str, base_url: str) -> list[str]:
    links = []
    for tag in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        try:
            links.append(urljoin(base_url, tag["href"].strip()))
        except ValueError:
            continue
    return links


def page_data_from_html(html: str, url: str) -> PageData:
    """Use the original extractor; survive malformed links it cannot join."""
    try:
        return extract_page_data(html, url)
    except ValueError:
        return {
            "url": url,
            "heading": get_heading_from_html(html),
            "first_paragraph": get_first_paragraph_from_html(html),
            "outgoing_links": safe_links(html, url),
            "image_urls": [],
        }


def _json_ld(soup: BeautifulSoup) -> list:
    """Structured data the site publishes about itself, kept as written."""
    items = []
    for tag in soup.find_all("script", type="application/ld+json")[:20]:
        try:
            items.append(json.loads(tag.get_text()))
        except (ValueError, RecursionError):
            continue
    return items


def extract_content(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    json_ld = _json_ld(soup)
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    description = soup.find(
        "meta", attrs={"name": re.compile("^description$", re.I)}
    ) or soup.find("meta", attrs={"property": "og:description"})
    description = str(description.get("content", "")).strip() if description else ""

    body = soup.body or soup
    for tag in body.find_all(["script", "style", "noscript", "template", "svg", "iframe"]):
        tag.extract()
    for tag in body.find_all(attrs={"hidden": True}):
        tag.extract()
    # Icon fonts spell their glyph names as text ("check", "navigate_next").
    for tag in body.find_all(class_=ICON_CLASSES):
        tag.extract()
    for tag in [*body.find_all(id=CONSENT_NAMES), *body.find_all(class_=CONSENT_NAMES)]:
        tag.extract()
    for comment in body.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    # Mark block boundaries so inline tags don't split words or sentences.
    for tag in body.find_all(BLOCK_TAGS):
        tag.insert_before("\x00")
        tag.insert_after("\x00")
    lines = (" ".join(chunk.split()) for chunk in body.get_text().split("\x00"))
    kept = [line for line in lines if line]
    placeholders = sum(line.lower() in PLACEHOLDER_LINES for line in kept)
    text = "\n".join(line for line in kept if line.lower() not in PLACEHOLDER_LINES)

    return {
        "title": title,
        "meta_description": description,
        "text": text[:MAX_TEXT_CHARS],
        "text_truncated": len(text) > MAX_TEXT_CHARS,
        "json_ld": json_ld,
        "placeholders": placeholders,
    }
