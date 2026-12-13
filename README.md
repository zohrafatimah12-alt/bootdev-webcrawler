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

Hosted architecture (one container, no proxy):

```text
Browser ──HTTPS──> SnapDeploy load balancer ──> one container (Dockerfile)
                     Python aiohttp app: landing page, workspace, jobs,
                     exports, guide and privacy pages, all server-rendered
                     ├─ collector (robots.txt, address checks), Gemini free tier
                     ├─ country estimate: offline DB-IP table (AI eligibility)
                     ├─ one SQLite file per visitor workspace + control.db
                     └─ copies of each file ──HTTPS──> Turso Free
                         (restored when the container starts or a visitor returns)
```

The browser talks to one address, so the workspace cookie is first-party and no
cross-site requests or CORS are involved. Secrets stay in the container's
environment and never reach the browser.

| Part | Technology |
|---|---|
| Web app | Python 3.13, aiohttp, Jinja2 (server-rendered, plain CSS and JavaScript) |
| Hosting | One Docker container on SnapDeploy's free tier (`Dockerfile`) |
| Country estimate | DB-IP IP to Country Lite, CC BY 4.0, downloaded at image build |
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
   Switzerland or the UK, then send one request. AI is also refused when the
   site's country estimate is in those places, where Google does not offer
   Gemini, or unknown. The privacy page shows your estimate.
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
- **Country estimate:** the server looks up the visitor's address in an
  offline DB-IP table, only to decide whether AI may be offered; the estimate
  is not stored. "IP Geolocation by DB-IP" is credited on every public page.
- **Other services:** fonts load from Google Fonts, the container runs on
  SnapDeploy (AWS, United States) and backups are stored in Turso.

The full notice is at `/privacy` in the app.

## Free-tier hosting limitations

The hosted version is built to cost nothing and to stop rather than incur
charges.

- **SnapDeploy free tier** (checked 2026-12-10; the provider was founded in
  2026, so check its current terms):
  - No card. 512 MB memory and 0.25 CPU, so collections are slower than on a
    laptop; the app uses about 120 MB.
  - **100 running hours a month** for the account. The container sleeps after
    about 15 idle minutes, and sleeping time is free. Each visit therefore
    costs its own length plus about 15 minutes: roughly 200–240 separate short
    visits a month. When the hours run out the site stays off until they reset
    (every 30 days); nothing is charged.
  - **Cold starts:** a sleeping site shows SnapDeploy's wake page (HTTP 503)
    for about 60–90 seconds, or up to about 2 minutes after 14 quiet days, and
    then reloads. Only a browser visit wakes it; monitors and scripts do not.
  - The disk is wiped on every restart, redeploy and wake: everything is
    restored from Turso.
  - One address may send at most 100 requests a minute; job pages poll every 2
    seconds to stay far below that.
  - Not documented by SnapDeploy: its health-check path, how long it waits
    after asking the app to stop, and which forwarded headers it sets. BizLens
    answers `/` and `/healthz` on any host, saves changes within seconds, and
    trusts forwarded addresses only after you verify them (see Deploy).
- **Turso Free:**
  - Workspaces and limits are saved there as verified, compressed copies and
    restored after a restart.
  - BizLens stops saving at its own budgets, far below the free limits, or when
    Turso refuses. The site then stays readable but refuses changes.
  - Overages must stay off.
  - Turso archives free databases after 10 days without use. If that happens,
    the site starts but shows "Storage is unavailable" and refuses changes
    until you unarchive the database in the Turso dashboard. It never starts
    over with empty data.
- **Gemini free tier:** the limits are set per Google project and can change.
  When they run out, analysis stops until the next day.
- **Country estimates** use DB-IP's free Lite data, which DB-IP describes as
  less accurate than its paid data. VPNs and some mobile networks are placed
  wrongly; an unknown country is always refused.
- **Pages that need JavaScript** are not read, and some websites refuse automated
  visitors. BizLens says so instead of getting around it.
- **Owner database:** the owner's local research database is never uploaded or
  opened by the hosted version, which starts with an empty Turso database.

## Deploy (SnapDeploy free tier and Turso Free)

No billing card is needed. Check each provider's current free-plan terms first,
and never add a payment method, buy hours or enable overages.

1. **Turso:** create a Free database and a new database token; confirm
   overages are **off**. Never run `turso-push` for the public site: it starts
   empty.
2. **Gemini:** create a key in a Google AI Studio project without billing and
   note the requests-per-day limit AI Studio shows.
3. **Two secrets, made on your own computer** (run twice, keep each result in
   your password manager, never paste them into chat):

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

4. **SnapDeploy:** sign up with GitHub (no card), create a container from this
   repository (it uses the `Dockerfile`; port 8000), and add these environment
   variables in its settings:

   | Variable | Value |
   |---|---|
   | `BIZLENS_PUBLIC_HOST` | the container's host name, e.g. `bizlens.containers.snapdeploy.app` |
   | `BIZLENS_OWNER_CODE` | the first secret (owner sign-in for Settings) |
   | `BIZLENS_SECRET_KEY` | the second secret (signs visitor cookies; changing it detaches every visitor) |
   | `BIZLENS_SNAPSHOT_KEEP` | `3` |
   | `BIZLENS_PROXY_HOPS` | `0` at first (see step 5) |
   | `GEMINI_API_KEY`, `GEMINI_FREE_TIER_CONFIRMED` | your key, and `yes` once billing is confirmed off |
   | `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `TURSO_FREE_PLAN_CONFIRMED` | your database, token, and `yes` |
   | `BIZLENS_LIMIT_GEMINI_PER_DAY` | optional, below your AI Studio daily limit (default 20) |

   Every other limit has a tested default (see docs/OPERATIONS.md).
5. **Verify the forwarded address before enabling AI.** With
   `BIZLENS_PROXY_HOPS=0` the country cannot be estimated and AI is refused for
   everyone. Do not guess another number: look at what actually arrives.

   1. Keep `GEMINI_FREE_TIER_CONFIRMED=no` until every check below passes, so
      no AI request can be sent while the country might be wrong.
   2. Open `/owner`, sign in with the owner code, and follow **Network
      diagnostic** (`/owner/network`). It shows how your own request arrived:
      header lines and entries, each entry's type (internal, public,
      Cloudflare, with a port, malformed) and country, which entry the current
      setting selects, and whether the country table knows public test
      addresses. It never shows, logs or stores an address.
   3. Press **Run the forged-header test**. The page sends itself a made-up
      documentation address, so you can see where a value written by a visitor
      lands. Entries at or left of it cannot be trusted.
   4. Act on what it shows:

      | Finding | Meaning and action |
      |---|---|
      | A table check says `fail` | The country table is the problem; redeploy and check the build log |
      | **Unsafe** banner | The setting trusts a forged value: set hops back to `0` |
      | Your country appears on an entry to the right of the test value, with only internal or Cloudflare entries after it | A candidate: that entry's position is a hop count to verify (below) |
      | No entry shows your country, or entries carry ports, or there are several header lines | Changing the number will not help; the code needs a change first. Leave `0` |

   5. Verify a candidate N (1 to 3): set `BIZLENS_PROXY_HOPS=N`, restart, open
      the diagnostic with no VPN. **Selected type** must be public, **Country
      found** your own, and after the forged test there must be no Unsafe
      banner. A Cloudflare server can be in your country, so the selected entry
      must not be of type Cloudflare. Then repeat through a VPN in another
      country: the country found must follow the VPN.
   6. Only then set `GEMINI_FREE_TIER_CONFIRMED=yes`.

6. **Check the site:** `/healthz` responds; two browsers each research a
   company and cannot see each other's work; comparison, exports and limits
   work; after a restart in SnapDeploy, research comes back.

See [docs/OPERATIONS.md](docs/OPERATIONS.md#public-mode-bizlens_public_host-set).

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
