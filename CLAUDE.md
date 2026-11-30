# BizLens AI

A company research and business analysis platform. A user enters a public company
website URL; BizLens crawls it and produces an evidence-backed business report in
plain language. It is **not** an SEO checker or a page-count dashboard.

It is built on top of the original Boot.dev Python web crawler in this repository.

Current progress lives in [PROJECT_STATUS.md](PROJECT_STATUS.md). Read it first.

## Commands

```bash
uv sync                                   # install dependencies
uv run -m unittest -v                     # all tests (crawler + BizLens)
uv run main.py URL max_concurrency max_pages   # original CLI crawler -> report.json
uv run -m bizlens.web.app                 # web UI on http://127.0.0.1:8000
uv run -m bizlens.web.app --port 8080     # other port
uv run -m bizlens.collector URL           # safe crawl -> data/bizlens.db
#   options: --max-pages 20 --concurrency 3 --delay 0.5 --extra URL --db PATH
uv run -m bizlens.analyze                 # preview the company request
uv run -m bizlens.analyze --show-payload  # print exactly what would be sent
uv run -m bizlens.analyze --live          # ONE real request: overview, business, products
uv run -m bizlens.analyze --swot [--live] # preview, or ONE real request: SWOT
uv run -m bizlens.analyze --show          # saved results (free; also --history)
uv run -m bizlens.analyze --recheck       # re-screen saved results offline (free)
uv run -m bizlens.analyze --review ID --decision approve|reject
#   --company DOMAIN picks a company; --run ID picks a crawl
uv run -m bizlens.competitors leads|add|confirm|remove|list --company DOMAIN
```

Run all commands from the repository root.

## Layout

```text
crawl.py, main.py, json_report.py   original crawler (do not rewrite)
test_crawl.py                       original 36 tests
bizlens/
  safety.py                         URL, port and address rules; SafeResolver
  robots.py                         RFC 9309 robots.txt matching
  collector.py                      SafeCrawler(AsyncCrawler) and CLI
  extract.py                        page text, link cleaning, page types
  db.py, schema.sql                 SQLite storage and upgrades (schema version 3)
  config.py                         .env settings
  analyze.py                        analysis CLI; make_provider() picks the provider
  analysis/provider.py              provider interface and errors
  analysis/gemini.py                Google Gemini (google-genai SDK)
  analysis/prompts.py               page selection, redaction, prompt, JSON schema
  analysis/evidence.py              quote and statement checks
  analysis/models.py                Report, Claim, Product
  analysis/profile.py               verify overview, business model, products
  analysis/swot.py                  SWOT prompt and verification
  analysis/service.py               requests, recheck, human review
  analysis/store.py, view.py        history and offline display
  analysis/competitors.py           user entries and comparison-wording leads
  competitors.py                    competitor CLI (no AI, no network)
  web/app.py                        aiohttp web server
  web/static/index.html             landing page content
  web/static/css/styles.css         design tokens, layout, responsive rules
  web/static/js/app.js              menu, URL form, card carousel
  web/static/js/art.js              inline SVG product artwork
  web/static/img/                   decorative SVG assets
tests/                              BizLens tests
data/                               local databases and exports (gitignored)
```

Planned modules, added in their phase (do not create empty placeholders):
`datasets.py`,
`charts.py` (Phase 5); `export.py` (Phase 7). The web UI is not connected to the
collector yet.

## Architecture

URL -> safe collector -> text and page types -> SQLite -> evidence-checked
analysis -> Pandas datasets -> web pages, Plotly charts and exports.

- **Collector:** `SafeCrawler` subclasses `crawl.AsyncCrawler`. It reuses
  `normalize_url`, `extract_page_data` and the parent's state; it overrides
  `__aenter__`, `get_html`, `add_page_visit` and `crawl` (own priority queue).
  `max_pages` counts saved pages; attempts are capped at three times that.
- **Database (SQLite):** `companies`, `crawl_runs`, `pages`, `sources`, `claims`,
  `claim_evidence`, `products`, `competitors`, `comparison_metrics`, `reports`.
- **Data:** Pandas, NumPy, SQL, Plotly.
- **Web:** the approved plan named FastAPI + Jinja2. Phase 1 is a static page, so
  it uses the already-installed `aiohttp.web`. Revisit in Phase 5; stay on aiohttp
  unless there is a concrete need.
- **Screens:** Home, Overview, Business Model, Products, SWOT & Insights,
  Competitors, Compare, Evidence, Export (HTML, JSON, CSV, print-to-PDF).
- **Analysis engine:** Google Gemini **free tier** (user's decision; replaces the
  earlier Claude proposal). No Claude API.

## Evidence rules (non-negotiable)

1. Never use fake or sample data in place of real company analysis. Show an empty
   state or "Not found".
2. Every factual claim stores source name, URL, access date and an excerpt.
3. Code must confirm the excerpt appears in the stored page text, otherwise the
   claim is not shown as fact.
4. Labels: Company-stated, Source-stated (user-supplied page, ownership not
   verified), Independently supported (not assigned yet), Interpretation,
   Hypothesis, Needs review, Not verified (proposed but failed checks), Not
   found (nothing proposed from the analyzed text).
5. A matching quote shows what a source said, not that it is true. Say so in the UI.
6. Missing values are never zero. No invented scores. Compare prices only when
   unit and currency match.
7. Suggested competitors stay hypotheses until the user confirms and they are
   crawled.
8. Source priority: official sites, annual reports and filings, official
   competitor sites, government and regulators, reputable research.
9. Never bypass bot protection. If a site cannot be read, say so.

## Collector safety rules (do not weaken)

- Validate URLs with `yarl`, the parser aiohttp uses.
- aiohttp skips the resolver for numeric-looking hosts (`127.1`, `2130706433`),
  so `validate_url` must check them itself. `SafeResolver` covers names.
- Redirects are followed by hand: every hop is checked for address, scope and
  `robots.txt` **before** it is requested.
- `trust_env=False`: a proxy would bypass the address checks.
- `robots.txt`: 401/403 or server/network errors mean do not crawl; other 4xx
  means no restrictions. Do not use `urllib.robotparser` (no wildcards on 3.13).
- Identify honestly as `BizLensBot`. Never imitate a browser to get past a block.
- `SafetyPolicy.test_exceptions` is for tests only; never expose it to users.
- Known limit: response size is checked after decompression, chunk by chunk.
- Review these rules again before the web UI is allowed to start crawls or the
  app is exposed beyond localhost (add per-user rate limits then).

## AI rules (non-negotiable)

- **Free only.** No paid APIs, subscriptions, billing activation, paid models or
  paid fallbacks. No Claude API.
- **No live call** until the user has added a key and explicitly approved that
  test. Tests always use mocks and must never read the real `.env`.
- Models come from `ALLOWED_FREE_MODELS` in `analysis/gemini.py`
  (`gemini-3.5-flash-lite` default, `gemini-3.8-flash`). Before adding or
  keeping one, recheck https://ai.google.dev/gemini-api/docs/pricing and
  /models, then update `FREE_TIER_CHECKED` (last: 2026-11-29).
- Free-tier limits are per project and shown only in AI Studio
  (https://aistudio.google.com/rate-limit). Do not hardcode numbers.
- Code cannot detect billing. A listed-free model is charged on a billed
  project, so live runs require `GEMINI_FREE_TIER_CONFIRMED=yes`.
- One request per analysis. On 429: explain and stop. No retries or fallback.
  Use only the SDK's synchronous client with `attempts=1` (the async path can
  retry on its own). Keep `vertexai=False`, the explicit key and `base_url`:
  without them environment variables can route requests to paid Vertex AI.
- No tools or search grounding.
- `GEMINI_API_KEY` lives only in `.env` (ignored). Never print, log, commit or
  send it to the browser. Never ask the user to paste it into chat.
- Free-tier content may be used by Google to improve products and may be read by
  reviewers. Send only public page text; keep contact redaction and the
  people-page filter (neither removes every personal name).
- Terms: users must be 18+. Apps offered to users in the EEA, Switzerland or UK
  must use paid services, so a free-tier build must not be offered there.
- All verification stays in Python. The model never assigns labels, writes
  "Not found", or supplies saved excerpts or prices. No competitor output yet.
- Checks are not proof: they cannot judge meaning, and a name at the very start
  of a sentence or an invented lowercase detail can slip through. UI and exports
  must show each statement beside its excerpt and say it is AI-written.
- New provider: implement `AnalysisProvider`, change `make_provider()` only, and
  apply these rules.

## Analysis rules (Phase 4)

- A fact is Company/Source-stated only if `support_gaps` finds no unquoted
  content words or negation mismatch. Otherwise it is Needs review. The screen
  is deliberately strict and cannot judge meaning or word order. Do not loosen
  it to make particular results pass.
- Only the user changes review decisions (`--review`). Never approve claims on
  their behalf. The automatic label is kept next to their decision.
- Never edit or delete saved analyses. Re-runs and rechecks add new ones; views
  show the latest `saved` one. Store request, reply, usage and rejected
  proposals. Never store the key.
- Schema changes: bump the version, back up before upgrading, upgrade in one
  transaction, and test from the previous schema (`tests/fixtures/`).
- Revenue streams need evidence of how the company is paid; salaries are not
  prices. Price currency and period come from the quote, never from the model.
  Prices can vary by region.
- SWOT uses only reviewed claims. Weaknesses, opportunities and threats are
  always hypotheses. Items start with a fixed neutral word so names are checked.
  Empty quadrants are valid.
- Competitors come from the user or from quoted comparison wording. No model
  memory, no paid search. Candidates are hypotheses until the user confirms.

## Coding rules

- Do not delete, replace or rewrite `crawl.py`, `main.py` or `json_report.py`.
  Extend through subclassing in `bizlens/`. Keep the CLI behaviour unchanged.
- Python >= 3.13, type hints, `unittest`. Add tests with each phase.
- Reuse installed packages. Justify every new dependency; pin it in `pyproject.toml`.
- No front-end build step. Plain HTML, CSS and JavaScript.
- Insert crawled text into pages with escaping / `textContent`, never `innerHTML`.
  (`art.js` uses `innerHTML` only for its own constant strings.)
- Work one phase at a time. Test, report, then wait for the user's review.
- Never claim something works or is deployed without verifying it.
- Do not commit or push unless the user asks.

## Design system

Reference: "Website design for AI Researching Tool for Business Analysis" by
Omotive, https://dribbble.com/shots/26425819 . It shows a landing page only, at
1024px wide; dashboard screens and mobile layouts are our adaptation. Artwork is
recreated in CSS/SVG. Do not copy the designer's files, logos, photo or
testimonials. Keep the footer credit.

- **Units:** at desktop widths `1rem` = 10px of the 1024px reference. It scales
  with the viewport up to 14.0625px (a 1440px layout). At 820px and below it is
  fixed at 10px and sections stack.
- **Artwork:** `art.js` draws in reference pixels inside SVG `viewBox`es, so it
  scales without extra CSS.
- **Colours:** background `#010626`; pink `#f0489e`, violet `#8f6fd8`, blue
  `#3b86f6`, cyan `#8fe9ff`. Tokens are at the top of `styles.css`.
- **Type:** Urbanist (headings), General Sans (body), identified by eye. Loaded
  from Google Fonts and Fontshare, with system fallbacks.
- **Copy:** only describe unfinished features as part of a preview. No customer
  logos, testimonials, trial offers or metrics.
