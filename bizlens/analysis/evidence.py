"""Python checks applied to everything an AI provider returns.

`support_gaps` is a wording screen, not proof of meaning: it lists words and
negations that the shown quotes don't account for.

What these checks prove: each excerpt really appears in the cited saved page,
and the statement adds no figures, amounts or capitalised names that its
sources don't contain. What they do NOT prove: that a source is true, or that
the excerpt fully supports the statement. Always show both side by side.
"""

import re
import unicodedata

MIN_QUOTE_CHARS = 12
MIN_QUOTE_WORDS = 2
MAX_QUOTE_CHARS = 400
MIN_SHORT_QUOTE_CHARS = 5   # prices and statistics, e.g. "$9/mo", "30 Hours"

_PUNCTUATION = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", " ": " ",
})
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
MAGNITUDES = {
    "hundred", "thousand", "million", "billion", "trillion", "lakh", "lakhs",
    "crore", "crores", "percent", "%", "dozen", "half", "double", "triple",
}
CURRENCIES = re.compile(
    r"[$€£¥₹]|\b(?:usd|eur|gbp|inr|jpy|rs\.?|rupees?|dollars?|euros?|pounds?)(?!\w)",
    re.I,
)
# Words that may be capitalised in a sentence without naming anything.
COMMON_CAPITALS = {"a", "an", "the", "it", "its", "they", "their", "this", "these",
                   "company", "users", "customers", "i"}
PRICE_WORDS = {"price", "priced", "prices", "pricing", "cost", "costs", "fee", "fees"}
# Money people earn is not a price the company charges.
INCOME_WORDS = {"salary", "salaries", "earn", "earns", "earning", "wage", "wages"}
EARNING_WORDS = PRICE_WORDS | {
    "subscription", "subscriptions", "subscribe", "commission", "commissions", "pay",
    "pays", "paid", "payment", "payments", "purchase", "purchases", "buy", "billed",
    "charge", "charges", "plan", "plans", "sell", "sells", "sales", "license",
    "licensing", "advertising", "membership",
}
PERIODS = (
    ("month", re.compile(r"(?:/|\bper |\ba )\s*(?:month|mo)\b|\bmonthly\b", re.I)),
    ("year", re.compile(r"(?:/|\bper |\ba )\s*(?:year|yr)\b|\byearly\b|\bannually\b", re.I)),
    ("week", re.compile(r"(?:/|\bper |\ba )\s*week\b|\bweekly\b", re.I)),
    ("one-time", re.compile(r"\bone[- ]time\b|\blifetime\b", re.I)),
)
CURRENCY_CODES = {"\u20b9": "INR", "inr": "INR", "rs": "INR", "rupee": "INR", "rupees": "INR",
                  "\u20ac": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
                  "\u00a3": "GBP", "gbp": "GBP", "usd": "USD", "jpy": "JPY"}
STOPWORDS = {
    "that", "this", "with", "from", "their", "they", "have", "your", "which",
    "company", "also", "such", "into", "over", "more", "than", "about", "offers",
    "provides", "users", "customers",
}


def _normalize(text: str) -> tuple[str, list[int]]:
    """Normalise for matching, remembering where each character came from."""
    chars: list[str] = []
    origin: list[int] = []
    for index, original in enumerate(text):
        folded = unicodedata.normalize("NFKC", original).translate(_PUNCTUATION).casefold()
        for char in folded:
            if char.isspace():
                if not chars or chars[-1] == " ":
                    continue
                char = " "
            chars.append(char)
            origin.append(index)
    return "".join(chars), origin


def _long_enough(quote: str) -> bool:
    words = quote.split()
    if len(quote) >= MIN_QUOTE_CHARS and len(words) >= MIN_QUOTE_WORDS:
        return True
    # A short quote must carry a figure with a currency or a second word.
    return (len(quote) >= MIN_SHORT_QUOTE_CHARS and bool(NUMBER.search(quote))
            and (bool(CURRENCIES.search(quote)) or len(words) >= MIN_QUOTE_WORDS))


def is_short_label(excerpt: str) -> bool:
    """A quote too short to carry its own context."""
    return not _long_enough(_normalize(excerpt)[0].strip())


def is_free(text: str) -> bool:
    return any(contains_phrase(text, words)
               for words in ("free", "no cost", "no-cost", "free of charge"))


def find_excerpt(page_text: str, quote: str) -> str | None:
    """Return the page's own wording for `quote`, or None if it isn't there.

    The match must sit inside one text block, so separate menu items or
    paragraphs cannot be stitched into a sentence the page never said.
    """
    wanted = _normalize(quote)[0].strip()
    if not wanted or len(wanted) > MAX_QUOTE_CHARS:
        return None
    if not _long_enough(wanted):
        # A short label such as "No cost" counts only as a whole block of two or
        # more words, so nothing can be cut out of a longer sentence.
        if len(wanted.split()) < MIN_QUOTE_WORDS:
            return None
        return next((block for block in page_text.split("\n")
                     if _normalize(block)[0].strip() == wanted), None)
    for block in page_text.split("\n"):
        text, origin = _normalize(block)
        start = text.find(wanted)
        while start >= 0:
            end = start + len(wanted)
            # "10 million" must not match inside "110 million".
            cut_start = start > 0 and text[start - 1].isalnum() and wanted[0].isalnum()
            cut_end = end < len(text) and text[end].isalnum() and wanted[-1].isalnum()
            number_start = (start > 1 and wanted[0].isdigit()
                            and text[start - 1] in ".," and text[start - 2].isdigit())
            number_end = (end + 1 < len(text) and wanted[-1].isdigit()
                          and text[end] in ".," and text[end + 1].isdigit())
            if not (cut_start or cut_end or number_start or number_end):
                return block[origin[start]:origin[end - 1] + 1]
            start = text.find(wanted, start + 1)
    return None


def _numbers(text: str) -> set[str]:
    return {match.replace(",", "") for match in NUMBER.findall(text)}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]+|%", _normalize(text)[0]))


def contains_phrase(text: str, phrase: str) -> bool:
    wanted = _normalize(phrase)[0].strip()
    if not wanted:
        return False
    return re.search(
        rf"(?<!\w){re.escape(wanted)}(?!\w)", _normalize(text)[0]
    ) is not None


def _currencies(text: str) -> set[str]:
    return {match.lower().rstrip(".") for match in CURRENCIES.findall(text)}


def shows_price(excerpt: str) -> bool:
    """A bare number ("30 minutes") is not a price."""
    if _words(excerpt) & INCOME_WORDS:
        return False
    if is_free(excerpt):
        return True
    return bool(_numbers(excerpt)) and bool(
        _currencies(excerpt) or _words(excerpt) & PRICE_WORDS)


def shows_earning(excerpt: str) -> bool:
    """Does the quote show a way the company is paid?"""
    words = _words(excerpt)
    if words & INCOME_WORDS:
        return False
    priced = bool(_numbers(excerpt) and _currencies(excerpt) and billing_period(excerpt))
    return priced or bool(words & EARNING_WORDS)


def billing_period(excerpt: str) -> str | None:
    found = [name for name, pattern in PERIODS if pattern.search(excerpt)]
    return found[0] if len(found) == 1 else None


def price_currency(excerpt: str) -> str | None:
    """Read from the quote only. "$" stays "$": many countries use it."""
    found = {CURRENCY_CODES.get(c, c) for c in _currencies(excerpt)}
    return found.pop() if len(found) == 1 else None


def _capitalised_names(statement: str) -> list[str]:
    names = []
    for sentence in re.split(r"(?<=[.!?])\s+", statement.strip()):
        for position, word in enumerate(re.findall(r"[^\W_][\w&'-]*", sentence)):
            word = re.sub(r"'s$", "", word)
            inner_capital = any(c.isupper() for c in word[1:])
            if (position == 0 and not inner_capital) or word.casefold() in COMMON_CAPITALS:
                continue
            if word[0].isupper() or inner_capital:
                names.append(word)
    return names


def statement_problem(statement: str, excerpts: list[str], source_text: str) -> str | None:
    """Return why a statement cannot be accepted, or None.

    `excerpts` are verified quotes; `source_text` is the full text of the pages
    they came from.
    """
    quoted = "\n".join(excerpts)
    if extra := _numbers(statement) - _numbers(quoted):
        return f"figure not in the quoted evidence: {', '.join(sorted(extra))}"
    if extra := (_words(statement) & MAGNITUDES) - _words(quoted):
        return f"quantity not in the quoted evidence: {', '.join(sorted(extra))}"
    if extra := _currencies(statement) - _currencies(quoted):
        return f"currency not in the quoted evidence: {', '.join(sorted(extra))}"
    for name in _capitalised_names(statement):
        if not contains_phrase(source_text, name):
            return f"name not found in the cited pages: {name}"
    # A cheap guard against quotes unrelated to the statement.
    stems = lambda text: {w[:4] for w in _words(text) if len(w) >= 4 and w not in STOPWORDS}
    if not stems(statement) & stems(quoted):
        return "quoted evidence shares no key words with the statement"
    return None


# Words that carry no factual detail of their own.
FILLER = set("""a an the and or of to in on for with by from at as is are be been being it its
they their them this that these those which who whom can will may also such other into
through about than more all any each both while so we our you your he she his her i
offer offers offering provide provides providing include includes including has have
having company website designed intended aim aims help helps helping let lets allow
allows use uses using do does not no never without cannot per""".split())
NEGATION = re.compile(r"\b(?:not|no|never|without|cannot|nor)\b|n't\b")


def _stem(word: str) -> str:
    for suffix, replacement in (("ies", "y"), ("ing", ""), ("ers", ""), ("ed", ""),
                                ("er", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)] + replacement
            break
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "ls":
        word = word[:-1]
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def _content_words(text: str) -> list[str]:
    normalized = _normalize(text)[0].replace("n't", " not")
    return [w for w in re.findall(r"[^\W\d_]+", normalized)
            if len(w) > 1 and w not in FILLER]


def support_gaps(statement: str, excerpts: list[str], subject: str = "") -> list[str]:
    """Return what the quotes don't account for. Empty means the wording matches.

    `subject` is the product or company the statement is about. This cannot judge
    meaning: matching words can still be arranged into a different claim.
    """
    available = {_stem(w) for text in [*excerpts, subject] for w in _content_words(text)}
    gaps = list(dict.fromkeys(
        w for w in _content_words(statement) if _stem(w) not in available))
    quoted = _normalize("\n".join(excerpts))[0]
    if bool(NEGATION.search(_normalize(statement)[0])) != bool(NEGATION.search(quoted)):
        gaps.append("(negation differs)")
    return gaps
