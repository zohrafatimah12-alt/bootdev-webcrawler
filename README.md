# BizLens AI

**Company research you can check.** Enter a company's website; BizLens collects
its public pages and, with your confirmation, asks an AI model to draft a
business report in which every statement is tied to a quote from those pages.

A personal, non-commercial portfolio project, built on top of a Python web
crawler I wrote for the [Boot.dev](https://www.boot.dev) course.

> **Status of the public demo:** **AI analysis is currently unavailable there.**
> You can explore the interface and collect public website pages, but it cannot
> generate new reports. AI analysis works when you run BizLens yourself with your
> own free Google Gemini key.

**[Open the demo](https://bootdev-webcrawler-9fdb5.containers.snapdeploy.app)**
(free hosting: if it is asleep, the first visit takes a minute or two)

## The problem it solves

AI summaries of companies sound confident even when they are wrong. BizLens
keeps each statement beside the words it came from, so you can check it instead
of trusting it.

```text
1. Collect      public pages of a company website, following robots.txt
2. Preview      see the exact text that would be sent to the AI
3. Analyze      one request drafts statements, each with a quote
4. Check        Python confirms the quote really appears on the saved page
5. Review       you verify or reject each statement
6. Compare      read companies side by side and export the report
```

Steps 3 to 5 need AI.

> A matching quote shows what a page said, not that it is true. BizLens is a
> research aid, not a source of verified facts or investment advice.

## Features

| Feature | Needs AI? |
|---|---|
| **Website crawling:** follows `robots.txt`, identifies itself honestly, never gets around bot protection, limits page count and size | No |
| **Collection history:** what was read, when, and what failed | No |
| **Request preview:** the exact text that would be sent | No |
| **Claims with evidence:** source page, access date and quote for every statement | Yes |
| **Reports:** overview, products and prices, business model, SWOT, insights | Yes |
| **Human review:** only you can mark a statement verified | Yes |
| **Comparison:** two to four companies side by side, with no scores or rankings. It compares their checked claims, so companies without analysis show gaps | Yes |
| **Competitors:** you add them, or pick them from comparison wording quoted on collected pages | No |
| **Exports:** printable report, HTML, JSON and CSV | Useful after analysis |

Missing information reads *Not found* or *Not analyzed yet*, never zero or an
invented value.

## Architecture

```mermaid
flowchart LR
    B[Browser] --> W[aiohttp web app<br>Jinja2 pages]
    W --> C[Safe crawler]
    C --> S[(SQLite<br>one private file<br>per visitor)]
    W --> S
    W -. only after you confirm .-> G[Gemini free tier]
    G -.-> V[Quote checks<br>in Python]
    V --> S
    S -. backup copies .-> T[(Turso)]
```

| Part | Technology |
|---|---|
| Web app | Python 3.13, aiohttp, Jinja2, plain CSS and JavaScript (no build step) |
| Data and charts | SQLite, Pandas, NumPy, Plotly |
| AI | Google Gemini API, free tier only |
| Hosting | One Docker container on a free plan; optional backups in Turso |
| Tests | `unittest`, more than 400 tests, outside network access refused |

## Engineering highlights

- **Safe crawling of untrusted addresses:** private and local network addresses
  are blocked, every redirect is checked before it is followed, and response
  sizes are limited after decompression.
- **AI output is not trusted:** the model proposes, Python verifies. It cannot
  label its own statements or supply the saved quotes.
- **Private by default:** each visitor gets a separate database; contact details
  are filtered before anything is sent to AI; unused workspaces are deleted
  after 30 days.
- **Fails closed:** if the site cannot tell that AI may be offered to a visitor,
  it does not offer it.
- **Costs nothing:** free tiers only, no payment card, no paid fallbacks.

## Run it on your computer

You need [uv](https://docs.astral.sh/uv/) and Python 3.13.

```bash
git clone https://github.com/zohrafatimah12-alt/bootdev-webcrawler.git
```

```bash
cd bootdev-webcrawler
```

```bash
uv sync
```

```bash
uv run -m bizlens.web.app
```

Open http://127.0.0.1:8000. This local mode has no login, so keep it on your own
computer.

**To turn on AI analysis locally** (collecting works without it):

1. Create a free Gemini API key in Google AI Studio, in a project **without
   billing**. Google's free-tier terms apply, including age and region rules.
2. Copy `.env.example` to `.env` and set `GEMINI_API_KEY`.
3. Set `GEMINI_FREE_TIER_CONFIRMED=yes` only after checking that billing is off.
4. Restart the app.

`.env` is ignored by Git. Never commit it or paste your key anywhere else. On the
free tier, Google may use what you send to improve its products.

**Run the tests:**

```bash
uv run python -m tests.run_offline
```

```bash
uv run -m unittest test_crawl
```

## Current deployment status

| Part | Status |
|---|---|
| Public demo | Online on a free plan. It may not be running the latest commit |
| AI on the public demo | **Unavailable** |
| Signed front-end proxy (`frontend/`) | Implemented and tested locally. **Not deployed, not active** |

The proxy is an experiment in letting a second server vouch for a visitor's
country with a signed request, which the current host cannot do reliably on its
own.

## Limitations

- No public AI analysis, so the demo cannot show a finished report.
- A matching quote does not prove a statement is true or means the same thing.
- Pages that need JavaScript are not read, and some websites refuse automated
  visitors.
- One collection or analysis runs at a time, and free hosting is slow, sleeps
  when idle and has monthly limits.
- There are no accounts: clearing cookies loses access to your research.
- There are no screenshots in this repository yet.

## More documentation

- [User guide](docs/USER_GUIDE.md)
- [Operations and security](docs/OPERATIONS.md)
- [Hosting and deployment](docs/DEPLOYMENT.md)
- [Project status](PROJECT_STATUS.md)

## The original crawler

The concurrent Boot.dev crawler is kept unchanged in `crawl.py`, `main.py` and
`json_report.py`. It writes a sorted `report.json` with each page's heading,
first paragraph, links and images.

```bash
uv run main.py https://learnwebscraping.dev/practice/ecommerce/ 3 20
```

## Credits

Country estimates: [IP Geolocation by DB-IP](https://db-ip.com), CC BY 4.0.

The visual direction is informed by concepts on Dribbble by
[tubik](https://dribbble.com/shots/26818093-Data-Visualization-Website-Interactive-Navigation)
and [Imran Hossen](https://dribbble.com/shots/27701680-AI-Agent-Website), with
earlier references by
[QClay](https://dribbble.com/shots/26366960-Data-Analytics-Website),
[Eloqwnt](https://dribbble.com/shots/27815098-Resona-Synthetic-Customers-Lab),
[SuperDesign](https://dribbble.com/shots/27011214-AI-Data-Science-Consulting-Website)
and [Kyryll Kreitser](https://dribbble.com/shots/27911292-AI-Website-Hero-Pennaweir).
All artwork and code are original.
