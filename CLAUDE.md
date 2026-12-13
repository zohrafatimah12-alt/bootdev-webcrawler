# BizLens AI

A company research and business analysis platform. A user enters a public company
website URL; BizLens crawls it and produces an evidence-backed business report in
plain language. It is **not** an SEO checker or a page-count dashboard.

It is built on top of the original Boot.dev Python web crawler in this repository.

Current progress lives in [PROJECT_STATUS.md](PROJECT_STATUS.md). Read it first.

## Commands

```bash
uv sync                                   # install dependencies
uv run python -m tests.run_offline        # all tests, outside network refused
uv run -m bizlens.dbtool check|backup|restore BACKUP --to NEW
uv run -m bizlens.dbtool turso-status|turso-pull --to NEW|turso-push FILE
uv run main.py URL max_concurrency max_pages   # original CLI crawler -> report.json
uv run -m bizlens.web.app                 # dashboard on http://127.0.0.1:8000
uv run -m bizlens.web.app --port 8080     # other port
uv run -m bizlens.collector URL           # safe crawl -> data/bizlens.db
#   options: --max-pages 20 --concurrency 3 --delay 0.5 --extra URL --db PATH
uv run -m bizlens.analyze                 # preview the company request
uv run -m bizlens.analyze --show-payload  # print exactly what would be sent
uv run -m bizlens.analyze --live          # ONE real request: overview, business, products
uv run -m bizlens.analyze --swot [--live] # preview, or ONE real request: SWOT
uv run -m bizlens.analyze --insights [--live]   # same for business insights
uv run -m bizlens.analyze --show          # saved results (free; also --history)
uv run -m bizlens.analyze --recheck       # re-screen saved results offline (free)
uv run -m bizlens.analyze --review ID --decision approve|reject
#   --company DOMAIN picks a company; --run ID picks a crawl
uv run -m bizlens.competitors leads|add|confirm|reject|remove|list --company DOMAIN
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
  db.py, schema.sql                 SQLite storage, verified backups, upgrades (schema 5)
  turso.py                          snapshots of the database in Turso Free
  dbtool.py                         check, backup, restore (never overwrites)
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
  research.py                       queries and report view model
  compare.py                        two-company comparison (no AI, no scores)
  datasets.py, charts.py            Pandas/SQL datasets, Plotly figures
  export.py                         JSON and CSV zip (HTML is a template)
  analysis/reasoned.py              shared checks for SWOT and insights
  analysis/insights.py              business insights prompt
  web/app.py                        routes (aiohttp + Jinja2)
  web/security.py                   host check, CSRF, headers
  web/jobs.py                       one background job at a time
  web/public.py, web/persist.py     public mode settings; saving copies to Turso
  web/workspaces.py, web/quota.py   visitor workspaces; shared limits
  web/regions.py                    countries allowed Gemini free-tier requests
  web/signed.py, web/ingress.py     signed front-end requests; Cloudflare check
  geoip.py                          DB-IP country table (built in the Docker image)
Dockerfile, .dockerignore           SnapDeploy container (no secrets, no data)
frontend/                           Vercel signed proxy (no npm packages)
  web/templates/                    dashboard pages and export
  web/static/css/tokens.css         shared design tokens
  web/static/css/styles.css         landing page
  web/static/css/dashboard.css      workspace
  web/static/                       landing page, JavaScript, img/arcs.svg
docs/                               USER_GUIDE.md, OPERATIONS.md
tests/                              BizLens tests
data/                               local databases and exports (gitignored)
```

## Architecture

URL -> safe collector -> text and page types -> SQLite -> evidence-checked
analysis -> Pandas datasets -> web pages, Plotly charts and exports.

- **Collector:** `SafeCrawler` subclasses `crawl.AsyncCrawler`. It reuses
  `normalize_url`, `extract_page_data` and the parent's state; it overrides
  `__aenter__`, `get_html`, `add_page_visit` and `crawl` (own priority queue).
  `max_pages` counts saved pages; attempts are capped at three times that.
- **Database (SQLite):** `companies`, `crawl_runs`, `pages`, `sources`,
  `analyses`, `claims`, `claim_evidence`, `claim_basis`, `review_events`,
  `rejected_items`, `products`, `competitors`, `collection_attempts`,
  `fetch_failures`; `reports` and `comparison_metrics` are legacy or unused.
- **A research version** is a saved `profile` analysis. Never edit old ones.
- **Data:** Pandas, NumPy, SQL, Plotly.
- **Web:** aiohttp (kept instead of FastAPI) with Jinja2. Server-rendered; a
  little plain JavaScript for charts and job progress. Plotly.js is served from
  the installed `plotly` package.
- **Screens:** landing, dashboard, overview, products, business model, SWOT,
  insights, competitors, comparison, evidence, history, saved reports/exports,
  settings, analysis preview, job progress.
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
- Response size is limited after decompression, which the collector does itself
  with a bounded decoder (`auto_decompress=False`).
- Before exposing the app beyond localhost, complete the list in
  `docs/OPERATIONS.md` (it has no authentication).

## AI rules (non-negotiable)

- **Free only.** No paid APIs, subscriptions, billing activation, paid models or
  paid fallbacks. No Claude API.
- **No live call** until the user has added a key and explicitly approved that
  test. Tests always use mocks and must never read the real `.env`.
- Models come from `ALLOWED_FREE_MODELS` in `analysis/gemini.py`
  (`gemini-3.5-flash-lite` default, `gemini-3.8-flash`). Before adding or
  keeping one, recheck https://ai.google.dev/gemini-api/docs/pricing and
  /models, then update `FREE_TIER_CHECKED` (last: 2026-12-13).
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

## Research pipeline rules

- Terms, privacy and login pages are never sent. "_" in addresses counts as "-".
- Sitemap links obey the same robots, scope and address checks as page links.
- Each distinct page description is sent once and is part of the quotable text.
- A quote under the usual minimum is allowed only if it is a whole block of two
  or more words. A fact backed only by such labels is Needs review.
- Improve results through collection, selection and prompts, never by loosening
  evidence checks or filling gaps. JavaScript-only content is not read; warn.

## Web rules (do not weaken)

- Local by default: loopback hosts, no login. Public hosting only through public
  mode (`web/public.py`): one allowed host; a private workspace file per signed
  cookie (`web/workspaces.py`) and never the owner's database; shared limits in
  `control.db` (`web/quota.py`); Settings only for the signed-in owner; AI needs
  the 18+/not-EEA-CH-UK confirmation and a country from `web/regions.py`
  (fail closed; country from the offline DB-IP table in `geoip.py`, with its
  CC BY 4.0 attribution on public pages). Forwarded addresses are trusted only
  per `BIZLENS_PROXY_HOPS` (default 0). Behind the front end
  (`BIZLENS_PROXY_SECRET`), country and visitor come only from inside a valid
  request signature (`web/signed.py`); never trust a header outside it, and
  never send the secret to the browser. If
  Turso is unreachable, start but refuse changes; never write over a lost
  copy. Never loosen these.
- Retention (user's decision, 2026-12-10): workspaces unused for 30 days are
  deleted, locally and in Turso; Turso keeps 3 copies per file; usage events
  go after 40 days. Cleanup may only delete `w-<22 chars>` names, never a
  workspace with a running job, unsaved changes or a visit inside the window.
- Turso (`bizlens/turso.py`): snapshots of the SQLite file only. Never overwrite
  a local file, never save over a newer snapshot, stop at the budgets or a
  BLOCKED reply, never enable overages, never delete snapshots unless
  `BIZLENS_SNAPSHOT_KEEP` is set (or by workspace retention). The token only
  goes to `*.turso.io`.
- Keep the Host check (DNS rebinding), CSRF token plus Origin/Sec-Fetch-Site
  checks on every POST, the CSP (no inline scripts) and
  `Referrer-Policy: same-origin` (`no-referrer` breaks form Origin headers).
- GET never changes research data or sends anything (competitor listing only
  records which candidates have been collected). Only
  `POST /c/{domain}/analyze` can reach Gemini: it needs ready settings, the
  consent box and the hash of the previewed request. UI tests must inject a fake
  or refusing provider.
- Jinja autoescape stays on; never use `|safe`. Links go through `safe_url`.
  CSV cells that look like formulas are prefixed.
- Never show, accept or edit the API key in the browser.
- Unavailable data reads "Not analyzed yet", "Not found" or "Not verified",
  never zero. Do not chart a company that has not been analyzed.
- Charts describe the research (statuses, coverage, pages), never invented
  company metrics. A chart without enough data returns a reason, not zeros.
- **Only the user verifies.** Automatic labels display as "Unverified". Keep
  `review_events`; carry a decision only when section, statement and all quotes
  are identical, within one company.
- Filter every query by company. The `evidence_same_company` trigger is a
  backstop, not a replacement.
- Prices are compared only from pricing statements the user verified.
- Sending needs consent, the preview hash and a one-use nonce.
- Collector reads with `auto_decompress=False` and limits decompressed bytes. Validate any new series colours for colour-blind safety and
  keep a table view.
- Comparisons never score or rank. Unconfirmed or rejected pairs say so.
- Insights follow the SWOT rules; risks, growth and limitations are always
  hypotheses; unsupported financial or market terms are rejected.

## Database rules

- Bump `SCHEMA_VERSION`, freeze the old schema in `tests/fixtures/`, upgrade in
  one transaction, never delete rows to make a constraint fit, and test failure.
- `db.connect` must not write to an up-to-date database.
- Never delete or overwrite databases or backups. Restore only to new files.
- Browser tests use a copy of the database with a refusing provider.

## Coding rules

- Do not delete, replace or rewrite `crawl.py`, `main.py` or `json_report.py`.
  Extend through subclassing in `bizlens/`. Keep the CLI behaviour unchanged.
- Python >= 3.13, type hints, `unittest`. Add tests with each phase.
- Reuse installed packages. Justify every new dependency; pin it in `pyproject.toml`.
- No front-end build step. Jinja templates, plain CSS and JavaScript.
- Insert crawled text into pages with escaping / `textContent`, never `innerHTML`.

- Work one phase at a time. Test, report, then wait for the user's review.
- Never claim something works or is deployed without verifying it.
- Do not commit or push unless the user asks.

## Design system: Editorial Research Archive (2026-11-30)

- **Documents and data (primary):** the user's screenshot of tubik "Interactive
  Navigation" (cobalt binder, punched ivory sheet, italic serif status, stamp
  box, pink excerpt, yellow slip, red side tabs).
- **Landing hero:** Imran Hossen "AI Agent Website" 27701680 (warm light on
  near-black, wide uppercase headline with a dimmed second half).
- Findings are punched documents; fields with research are tabbed folders; gaps
  are dashed empty slips, never styled as documents; source words appear only as
  pink excerpts with a yellow source slip.
- Tokens `static/css/tokens.css`; workspace `dashboard.css`; landing
  `styles.css`. Edit rules in place; do not add override stylesheets. Fonts:
  Newsreader, IBM Plex Mono, Inter, Archivo. Artwork is original CSS.
- Status is always written, with a symbol and border style as well as colour.
- Unused: `js/art.js`, `img/squares.svg`, `img/arcs.svg`.
- Copy describes only what exists. No invented metrics, logos or customers.
