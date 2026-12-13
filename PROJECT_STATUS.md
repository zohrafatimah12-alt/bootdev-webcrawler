# BizLens AI: project status

**Current state (2026-11-30): Phases 0-9 built. Phases 5-9 are uncommitted on
top of checkpoint `baad206`. Waiting for the user's review. Details for Phases
8-9 are at the end; older sections describe the state at their time.**

Last updated: 2026-11-30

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

### Phase 5: dashboard
- All requested pages, connected to SQLite; collection from the browser with
  progress and errors; status filters; claim review; empty and error states.
- Analysis preview and a consent-protected single request from the browser.
- Pandas datasets, Plotly charts with table views, HTML/JSON/CSV exports and a
  printable report (use the browser's Save as PDF).
- Local-only security: host check, CSRF, CSP, escaping.

### Phase 6: business intelligence
- New fields: product features, how the company operates (prompt
  `phase6-profile-1`); business insights as a separate request; a
  missing-information table computed in Python. Schema 4.

### Phase 7: competitor intelligence
- Manual entry, quoted comparison leads, confirm/reject, collecting a
  competitor site, and a nine-dimension side-by-side comparison.

Checked: automated tests with mocks and outside network blocked; disabling web
safeguards makes tests fail. Headless Chrome on Windows (database copy, Gemini
disabled): 15 pages at 360/768/1024/1440px without horizontal overflow, charts,
filters, a real form-posted 6-page practice-site collection, competitor
confirm, comparison. Not checked: Firefox, Safari, real phones, screen readers,
the print/PDF layout, or the analysis button against real Gemini.

The real database was upgraded to version 4 with an automatic backup in
`data/backups/`; all existing rows match it.

Known limits:
- **No live Gemini request has been made with the Phase 4 or Phase 6 prompts.**
  The saved Boot.dev report predates business model, features, SWOT and
  insights, so those show "Not analyzed yet".
- SWOT and insights need 3 reviewed claims; the saved report has 2.
- Job progress is kept in memory and is lost when the server restarts.
- Competitor discovery is limited to your entries and comparison wording.
- Comparison shows sourced statements side by side; it writes no AI verdict.
- Sites that block crawlers or need JavaScript still cannot be analyzed.

## Phase 8: research workspace and reporting

- Workspace with search, industry and date filters, status, company switcher.
- Version timeline; old versions reopen without AI; version comparison (added,
  removed, changed wording, changed state or quotes).
- Verification states; review of any statement with notes, clearing and history.
- Evidence library across companies; each quote listed once per report.
- Evidence square map, business model map, product research map, SWOT and
  insight tiles, charts with tables or a stated reason when not drawable.
- Competitor profiles; comparison of 2-4 companies; verified-only price notes.
- New fields: product category; insight categories advantages, opportunities.
- Report with cover, summary, analyzed sections, competitors, comparison,
  sources, limitations and page numbers; versioned HTML/JSON/CSV exports.
- Redesign to the six approved references.
- Company deletion was deliberately not implemented (optional in the brief).

## Phase 9: security, reliability, deployment preparation

- `aiohttp` 3.12.12 -> 3.14.5 (published advisories).
- Bounded decompression; collection records, cancel and interrupted marking;
  hourly job limits; one-use send confirmations; generic error pages; extra
  security headers; `/healthz`; environment configuration and logging.
- Schema 5: review history, collection records, indexes, unique evidence,
  cross-company evidence trigger; reads no longer write.
- Verified backups; `bizlens.dbtool` check, backup and non-overwriting restore.
- `docs/USER_GUIDE.md`, `docs/OPERATIONS.md`, `tests/run_offline.py`.

## Test results (2026-11-30)

- `uv run python -m tests.run_offline`: 230 run, 230 passed, 0 failed,
  0 skipped, 0 outside connections attempted. Includes the 36 original tests.
- Headless Chrome on Windows, database copy plus invented test companies, Gemini
  refused: 29 pages at 360/375/430/768/1366/1440/1920px without overflow or
  clipped controls; labels/names/headings check clean; no measured contrast
  failures at 375 and 1440px (text over gradients not measured); interactions,
  review, search, switcher, versions, collection and cancel worked; no console
  messages. A 7-page Boot.dev PDF rendered with page numbers.
- Real database upgraded 4 -> 5 with automatic backup; existing rows identical.
  All four earlier backups restored to new files and verified.

## Known limitations

- **No live Gemini request has been made with the Phase 4, 6 or 8 prompts.**
  (True when written. The user has since run one live Phase 8 profile analysis;
  see the last section.)
  Gemini's acceptance of them, quality and token use are unverified.
- The saved Boot.dev report predates business model, features, categories, SWOT
  and insights. SWOT/insights need 3 usable statements; it has 2, until the
  user approves a flagged claim or runs a new analysis.
- No automatic check can judge whether a quote supports a statement.
- Sites that refuse crawlers or need JavaScript fail; PDFs are not read; no
  sitemap; competitor discovery is manual or from comparison wording.
- Industry filter uses the AI's industry text, so wording variants differ.
- Version comparison matches text, not meaning.
- Jobs are in memory; limits are per server process.
- Local single-user app: no login. Not deployable publicly (docs/OPERATIONS.md).
- Not tested: Firefox, Safari, real phones, screen readers, full WCAG audit,
  contrast over gradients, load with concurrent users.
- No dependency vulnerability scanner was run; only aiohttp advisories were
  searched.
- Unused leftovers: `web/static/js/art.js`, `web/static/img/squares.svg`.

## Next

- Await the user's review. Do not commit, push or deploy without being asked.
- A live Gemini test (up to 3 requests per company) needs separate approval.

## Research quality and archive redesign (2026-11-30, uncommitted on `29e6a43`)

The user ran a live analysis of skills.google (prompt `phase8-profile-1`), which
Gemini accepted: 7 statements accepted, 3 rejected.

Causes of thin results found in that saved data:
terms of service (not recognised because of "_") was about half the text sent;
login pages and listing variants used collection slots; catalog, paths,
subscriptions and collections had no page type; no sitemap discovery; page
descriptions were never sent; short quotes such as "No cost" were rejected; the
model proposed only 9 items; the site shows loading placeholders (JavaScript).

Fixed (prompt `phase8-profile-2`): "_" addresses, new page types and link-text
hints, sitemap discovery (same safety rules), crowding and near-copy limits,
icon/placeholder cleanup and a JavaScript warning, page descriptions sent and
quotable, whole-line two-word quotes (marked Needs review), "No cost" as a
price, a more thorough prompt.

Measured offline: replaying the saved reply gives 8 accepted, 2 rejected; the
terms of service is no longer sent. One live crawl of skills.google saved 6
pages with about 9,000 characters to send: **JavaScript content is still
missing**. The new prompt has **not** been tried against Gemini.

Not done: the user's research-quality brief was cut off after the page list, so
any later items are unknown. JavaScript rendering and PDF reading are not built.

Redesign: see CLAUDE.md. Overview now opens with a company brief.
Tests: 244 passed offline, 0 failed, 0 skipped. Browser (headless Chrome, copy of
data): 29 pages at 360-1920px without overflow; no measured contrast failures
(text over gradients not measured); interactions passed; no console messages.

## Public mode and Turso snapshots (2026-12-10, local only)

Approved by the user: Turso Free, local commit, public mode; no push or deploy yet.
Built: owner sign-in and visitor limits (`web/public.py`), Turso snapshot storage
(`turso.py`, `web/persist.py`), `dbtool turso-*` commands, `render.yaml`.
Tested only against a fake Turso in memory and a local public-mode process. No
Turso or Render account has been used; nothing has been pushed or deployed.

Revision (same day): public mode now gives every visitor a private workspace and
public AI analysis under shared limits (`web/workspaces.py`, `web/quota.py`),
plus `/guide` and `/privacy`. Turso stores named files ("w-...", "control");
the user's research is not uploaded. Tested locally with a fake Turso and local
test websites; no real Turso, Render or Gemini use.

Retention (approved 2026-12-10, not committed yet): visitor workspaces unused
for 30 days are deleted locally and in Turso (checked ten minutes after start,
then every six hours); Turso keeps the newest 3 copies of each file; usage
events are deleted after 40 days. Also fixed: shutdown `flush` could return
before a save already under way had finished. README rewritten for the public
version (no screenshots yet).

Deployment split (2026-12-10): Vercel serves static assets and forwards all
other requests to the Render backend with a secret header (`frontend/`).
The backend refuses requests without it, trusts forwarded host, address and
country only with it, offers AI only in Gemini free-tier countries (fail
closed), sends private pages uncached and keeps form tokens across restarts.

Hosting change (2026-12-10, not committed): Render needs card verification,
which the user refuses, so the public site is one SnapDeploy free container
(`Dockerfile`) with Turso and Gemini free tier; the Vercel front end and
`render.yaml` were removed (the optional proxy support stays in the code).
Country for the AI check: offline DB-IP Lite table built at image build (CC BY
4.0, attributed), fail closed. Forwarded addresses trusted only per
`BIZLENS_PROXY_HOPS` (default 0, verify after deploy). If Turso is unreachable
the site starts but refuses changes. Job polling every 2 seconds. Not built or
deployed: the Docker image build (downloads the base image and DB-IP file) runs
first on SnapDeploy.

Country detection on SnapDeploy (2026-12-13, not committed): unknown with
`BIZLENS_PROXY_HOPS` 1 and 2; cause not yet known. Added the owner-only
`/owner/network` diagnostic (no addresses shown, logged or stored). Next: deploy
it, read what arrives, then decide the fix. AI stays off and hops stays 0.
Audit (2026-12-13): the single forwarded entry is Cloudflare's address. Added an
opt-in verified `CF-Connecting-IP` check (`BIZLENS_CLOUDFLARE_INGRESS`, off).
Direct platform access cannot be ruled out; see docs/OPERATIONS.md.
Live result: `CF-Worker` is present, so the fourth condition fails. Do not enable
the mode; AI stays refused until a verifiable boundary or another decision.
Option B (2026-12-13, inactive and not deployed): signed Vercel front end in
`frontend/` and `web/signed.py`, replacing the old fixed proxy secret. Tested
locally only. Next: user checks Hobby billing and non-commercial use, then
deploy and verify as in docs/OPERATIONS.md.
