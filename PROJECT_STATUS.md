# BizLens AI: project status

Last updated: 2026-11-29

## Completed

### Phase 0: project preparation
- Created `bizlens/` (with `analysis/` and `web/`), `tests/` and `data/` (gitignored).
- Added `CLAUDE.md`.
- Renamed the first duplicate `TestCrawl` class to `TestCrawlBasics`, so all 36
  original tests run (previously 23).
- `crawl.py`, `main.py` and `json_report.py` are unchanged.

### Phase 1: landing page
- `aiohttp` web server (`uv run -m bizlens.web.app`); no new Python packages.
- Landing page recreating the Dribbble reference, with CSS/SVG artwork.
- Responsive layout; mobile menu, features dropdown, label-card arrows.
- Company URL field checks the address format only. **Nothing is crawled yet.**
- Web tests in `tests/test_web.py`.

Checked with headless Chrome on Windows: screenshots at 360, 390, 1024 and 1440px;
no horizontal overflow, broken in-page links or navigation overlap at 320-1920px;
menu, URL validation, dropdown and card arrows (with smooth scrolling off).
Not checked: Firefox, Safari, real phones, a screen reader.

### Known differences from the reference
- Product text and artwork are adapted to BizLens. Brand logos became source
  types; testimonials and photo became claim-label cards.
- No login, pricing, trial or social media icons.
- The hero button is a URL field with an Analyze button.
- Artwork, icons, glows and the light beam are hand-built approximations.
- Fonts (Urbanist, General Sans) were identified by eye and load from Google
  Fonts and Fontshare; offline, system fonts are used.
- The reference's motion, hover states, dashboard and mobile design are unknown
  or not shown.

### Phase 2: safe collector and SQLite
- `SafeCrawler`, built on the original `AsyncCrawler`; crawler files unchanged.
- Private-address and port blocking (including redirects and DNS results),
  `robots.txt`, timeouts, size limit, request delay, overall time limit.
- Start-URL redirect handling, login/cart/profile/file skipping, page priority,
  extra official URLs (stored as `user_provided`), duplicate detection.
- Full page text, metadata, JSON-LD, page types; SQLite schema and storage.
- CLI: `uv run -m bizlens.collector URL`.

Checked: tests against local test sites; disabling the numeric-host, resolver,
robots or manual-redirect protection makes tests fail. Live runs (2026-11-29):
the Boot.dev practice site saved 12 pages; boot.dev saved 8 pages;
`www.swiggy.com` answered **HTTP 403**, so nothing was saved (not bypassed).

Known limits:
- Sites that refuse automated visitors or need JavaScript cannot be analysed.
- PDFs are skipped. No sitemap reading. Only the start host (with or without
  `www`) and hosts from `--extra` are crawled.
- Page types come from URL paths (mostly English); many pages are `other`.
- Page text includes menus and footers; filter repeated lines in Phase 3.
- The web page's Analyze field is not connected to the collector yet.

### Phase 3: Gemini integration, overview and products
- Provider interface; Gemini provider with `google-genai==3.6.1`
  (default `gemini-3.5-flash-lite`, optional `gemini-3.8-flash`).
- `.env` settings (`.env.example` provided; `.env` ignored).
- Python checks: quotes must exist in one block of the cited saved page; figures,
  quantities, currencies and mid-sentence names are checked; prices need price
  evidence; missing overview fields are marked Not found.
- Analysis CLI with a no-send preview; one request per live run.
- Database upgraded to schema version 2 (`source_stated` label).

Automated tests use mocks. The user ran the first live test on 2026-11-29
(boot.dev, `gemini-3.5-flash-lite`): 11 statements passed, 5 rejected. An audit
found 5 accepted statements with details their quotes did not show.

Known limits:
- Verification cannot judge whether a quote fully supports a statement; a name
  starting a sentence or an invented lowercase detail can pass.
- Strict checks will also reject some correct statements.
- Only a selection of text is sent (15 pages, 60,000 characters).
- Contact redaction and the people-page filter do not remove every name.
- Results are shown in the terminal; the web UI is not connected.

### Phase 4: evidence fixes, business model, SWOT, competitors
- Wording screen with Needs review; Not verified separate from Not found.
- Short price and statistic quotes; testimonial and review-card filtering.
- Schema 3 with automatic backup; analysis history with request, reply, usage
  and rejected proposals; free `--show`, `--history`, `--recheck`, `--review`.
- Business model fields; more product pages; price currency and period.
- SWOT as a second request, from reviewed claims, linked to their evidence.
- Competitor candidates from user entry and quoted comparison wording.

Checked: tests with mocks and outside network blocked; disabling the new
safeguards makes tests fail. The real database was upgraded; the original
report, claims, quotes, products and pages match the backup
(`data/backups/bizlens-before-phase4.db`). The offline recheck flagged 8
statements: the 5 from the audit and 3 more.

**No live Gemini request has been made with the Phase 4 prompts or schema.**
Unverified: that Gemini accepts them, analysis quality, and token use.

Known limits:
- The wording screen flags honest paraphrases and cannot judge meaning.
- SWOT needs 3 reviewed claims. The current saved data has 2, so it needs a new
  live analysis or the user's review first.
- Testimonial filtering is a heuristic based on first-person text and ratings.
- Competitor leads are comparison phrases and often name no competitor.
- Rejected proposals from the Phase 3 run were never saved.
- Results are terminal-only; the web UI is not connected.

## Remaining

- [ ] **Live test of Phase 4** (up to 2 requests; needs explicit approval)
- [ ] **Phase 5:** dashboard screens, evidence screen, charts
- [ ] **Phase 6:** competitors and comparison
- [ ] **Phase 7:** exports and polish

Deployment is not part of the plan unless requested. Nothing has been deployed.
Phase 5 starts only after the user reviews Phase 4.
