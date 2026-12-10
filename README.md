# BizLens AI

Evidence-backed company research from a public website. Enter a company's web
address; BizLens collects its public pages and, only when you confirm, asks an AI
model to draft a business report. Every statement stays linked to the exact
quote it came from, and only you can mark a statement verified.

BizLens is built on top of a Python web crawler I wrote for the Boot.dev course.
The original crawler still works as before (see [The original crawler](#the-original-crawler)).

> A matching quote shows what a page said, not that it is true. BizLens is a
> research aid, not a source of verified facts or investment advice.

## Features

- **Safe website collection:** follows `robots.txt`, identifies itself as
  `BizLensBot`, checks every address and redirect, never gets around bot
  protection, and limits page count and size.
- **Company report:** overview, products and prices, business model, SWOT and
  business insights.
- **Evidence for every statement:**
  - Each statement carries its source page, access date and an excerpt.
  - Python confirms the excerpt appears in the stored page text; otherwise the
    statement is shown as *Not verified*.
  - Weaknesses, opportunities, threats and risks are always labelled hypotheses.
- **Your review:** you verify or reject each statement, and your decisions are
  kept with their history.
- **Competitors:** competitors come from you, or from comparison wording quoted
  in the collected pages. They stay hypotheses until you confirm them.
- **Comparison:** compare up to four companies side by side, with no scores or
  rankings.
- **History and exports:** saved research versions, an evidence library, charts
  with table views, and HTML or printable PDF, JSON and CSV exports.
- **Honest gaps:** missing information reads *Not found* or *Not analyzed yet*,
  never zero or invented values.

## Screenshots

No screenshots are in the repository yet.
<!-- Add real screenshots under docs/screenshots/ and link them here. -->

## How it works

```text
URL -> safe collector -> page text and page types -> SQLite
    -> one AI request (previewed and confirmed) -> evidence checks in Python
    -> your review -> reports, comparisons, charts and exports
```

Hosted architecture:

```text
Browser ──HTTPS──> Vercel (frontend/)
                   ├─ landing page, CSS, JavaScript, images: served by Vercel
                   └─ every other path: forwarded to Render, with a secret
                      x-bizlens-proxy header, visitor address and country
Render (Python, aiohttp) ── refuses requests without the secret
   ├─ server-rendered pages and JSON job status
   ├─ collector, Gemini requests (free tier), evidence checks
   ├─ one SQLite file per visitor workspace + control.db (limits)
   └─ copies of each file ──> Turso (restored after restarts)
```

The browser only talks to the Vercel address, so the workspace cookie is a
normal first-party cookie and no cross-site requests or CORS are involved.

| Part | Technology |
|---|---|
| Web app | Python 3.13, aiohttp, Jinja2 (server-rendered, plain CSS and JavaScript) |
| Front end hosting | Vercel (static assets and a forwarding proxy, `frontend/`) |
| Storage | SQLite; optional Turso copies for hosting |
| Data and charts | Pandas, NumPy, Plotly |
| AI | Google Gemini API **free tier** (no paid models, no retries, no tools) |
| Tests | `unittest`; no network access, AI and Turso are faked |

## Run it on your computer

You need [uv](https://docs.astral.sh/uv/) and Python 3.13.

```bash
uv sync
```

```bash
uv run -m bizlens.web.app
```

Open http://127.0.0.1:8000. Local mode listens only on your computer and
has no login, so do not expose it to a network.

You can collect websites and browse without an AI key. To run AI analysis:

1. Create a free Gemini API key in Google AI Studio, in a project **without
   billing**.
2. Copy `.env.example` to `.env` (ignored by Git) and set `GEMINI_API_KEY`.
3. Set `GEMINI_FREE_TIER_CONFIRMED=yes` only after confirming billing is off for
   that project.

Never commit `.env` or paste the key anywhere else.

Run the tests (any outside network connection is refused):

```bash
uv run python -m tests.run_offline
```

```bash
uv run -m unittest test_crawl
```

More detail: [user guide](docs/USER_GUIDE.md), [operations](docs/OPERATIONS.md),
[project status and limitations](PROJECT_STATUS.md).

## Public visitor workflow

The hosted version needs no account:

1. **Add a company.** Enter its website. BizLens collects up to 10 pages,
   following `robots.txt`.
2. **Preview the AI request.** You see the exact text that would be sent.
3. **Confirm and send.** Tick that you are 18 or older and not in the EEA,
   Switzerland or the UK, then send one request. AI is also refused when
   Vercel's country estimate is in those places, where Google does not offer
   Gemini, or unknown.
4. **Read and review.** Check each statement against its quote, then verify or
   reject it.
5. **Compare and export.** Add a second company, compare the two, and download
   reports.

The in-app guide at `/guide` walks through these steps. It includes a clearly
labelled fictional sample, which is never stored or used as real analysis.

**Shared limits** keep the site free and fair. The owner can change them.

| What | Default |
|---|---|
| AI requests | 3 per visitor per day; 20 per day and 300 per month for the whole site |
| After Google reports its quota is used up | AI pauses for everyone for 60 minutes; no retries, no paid fallback |
| Collections | 10 pages each; 3 per visitor per hour, 10 per day; one website at most 3 times a day |
| Jobs | one collection or analysis at a time for the whole site |
| Workspace size | 8 MB |

## Privacy, data retention and Gemini

These points apply to the hosted version.

- **Private workspaces:**
  - Each browser gets a random workspace id in a signed, HttpOnly cookie.
  - Its research is kept in its own database file, which other visitors cannot
    open.
  - There is no account, so clearing cookies or switching browsers loses access.
- **What is stored:** the public page text you collected, your research and
  decisions, and usage counts for limits. Usage counts hold your workspace id,
  the website's domain and a keyed hash of your internet address, never the
  address itself.
- **Retention:**
  - A workspace not used for 30 days is deleted automatically, with all its
    backup copies.
  - The backup service keeps at most the 3 newest copies of each workspace.
  - Usage counts are deleted after 40 days.
- **Owner access:** the site owner can technically access stored files on the
  server and in Turso, but the site has no screen for browsing visitors'
  research.
- **Gemini free tier:**
  - The previewed page text is sent to Google only after you confirm.
  - Google may use free-tier content to improve its products, and people may
    review it.
  - Contact details are filtered first, but some names may remain.
  - Google's terms require users to be 18 or older and do not allow free-tier
    apps for people in the EEA, Switzerland or the UK. The site asks visitors to
    confirm this. It cannot check it.
- **Other services:** fonts load from Google Fonts, Vercel serves the site and
  estimates the visitor's country (used only for the AI check, not stored), the
  server runs on Render and backups are stored in Turso.

The full notice is at `/privacy` in the app.

## Free-tier hosting limitations

The hosted version is built to cost nothing and to stop rather than incur
charges.

- **Vercel Hobby:** free with usage caps; a Hobby account that exceeds them can
  be paused rather than charged. Forwarded requests time out after 120 seconds.
- **Render Free:**
  - The service sleeps after 15 idle minutes, and the first visit then takes
    about a minute.
  - It has 512 MB of memory and its disk is wiped on every restart.
- **Turso Free:**
  - Workspaces and limits are saved there as verified, compressed copies and
    restored after a restart.
  - BizLens stops saving at its own budgets, far below the free limits, or when
    Turso refuses. The site then stays readable but refuses changes.
  - Overages must stay off.
  - Turso archives free databases after 10 days without use.
- **Gemini free tier:** the limits are set per Google project and can change.
  When they run out, analysis stops until the next day.
- **Pages that need JavaScript** are not read, and some websites refuse automated
  visitors. BizLens says so instead of getting around it.
- **Owner database:** the owner's local research database is never uploaded or
  opened by the hosted version, which starts with an empty Turso database.

## Deploy (Vercel Hobby, Render Free, Turso Free)

No billing card is needed for any of these. Check each provider's current
free-plan terms first, and never add a payment method or enable overages.

1. **Turso:** create a Free database and a database token; confirm overages are
   **off**. Optionally check it with `uv run -m bizlens.dbtool turso-status`
   (with `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` set in your shell); it only
   creates empty tables. Never run `turso-push` for the public site.
2. **Gemini:** create a key in a Google AI Studio project without billing and
   note the requests-per-day limit AI Studio shows.
3. **Render:** New > Blueprint, pick this repository. `render.yaml` creates the
   Free web service `bizlens-api`, generates `BIZLENS_OWNER_CODE`,
   `BIZLENS_SECRET_KEY` and `BIZLENS_PROXY_SECRET`, and asks for:

   | Setting | Value |
   |---|---|
   | `BIZLENS_PUBLIC_HOST` | the Vercel host name, e.g. `bizlens-ai.vercel.app` |
   | `GEMINI_API_KEY`, `GEMINI_FREE_TIER_CONFIRMED` | your key, and `yes` once billing is confirmed off |
   | `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `TURSO_FREE_PLAN_CONFIRMED` | your database, token, and `yes` |

   The limits in `render.yaml` are the tested defaults; lower
   `BIZLENS_LIMIT_GEMINI_PER_DAY` below your AI Studio limit if needed.
4. **Vercel:** Add New > Project, import this repository, set Root Directory to
   `frontend` and Framework Preset to "Other". Add environment variables
   `BIZLENS_API_ORIGIN` (`https://<service>.onrender.com`) and
   `BIZLENS_PROXY_SECRET` (copy it from Render's Environment page). Deploy.
5. **Check:** `https://<service>.onrender.com/healthz` responds; opening any
   other Render address directly is refused; through the Vercel address, two
   browsers each research a company and cannot see each other's work;
   comparison, exports and limits work; research is still there after a manual
   restart on Render.

See [frontend/README.md](frontend/README.md) and
[docs/OPERATIONS.md](docs/OPERATIONS.md#public-mode-bizlens_public_host-set).

## The original crawler

A concurrent crawler from the Boot.dev curriculum, kept unchanged in `crawl.py`,
`main.py` and `json_report.py`. It uses asyncio, aiohttp, a semaphore to limit
concurrency, URL normalization and a page limit, and writes a sorted
`report.json` with each page's heading, first paragraph, links and images.

```bash
uv run main.py https://learnwebscraping.dev/practice/ecommerce/ 3 20
```

```bash
uv run -m unittest test_crawl
```

## Credits

The visual direction is informed by concepts on Dribbble by
[tubik](https://dribbble.com/shots/26818093-Data-Visualization-Website-Interactive-Navigation)
and [Imran Hossen](https://dribbble.com/shots/27701680-AI-Agent-Website), with
earlier references by
[QClay](https://dribbble.com/shots/26366960-Data-Analytics-Website),
[Eloqwnt](https://dribbble.com/shots/27815098-Resona-Synthetic-Customers-Lab),
[SuperDesign](https://dribbble.com/shots/27011214-AI-Data-Science-Consulting-Website)
and [Kyryll Kreitser](https://dribbble.com/shots/27911292-AI-Website-Hero-Pennaweir).
All artwork and code are original.
