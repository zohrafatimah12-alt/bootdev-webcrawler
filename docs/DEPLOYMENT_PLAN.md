# BizLens AI: security audit and deployment plan

Written 2026-12-10. Approved: Turso Free, local commit, public mode. Phases 1-3
are built and tested locally (see docs/OPERATIONS.md); nothing is pushed or deployed.

## 1. Audit findings

| Area | Finding |
|---|---|
| Architecture | One aiohttp + Jinja2 server renders every page and serves the CSS/JS. There is no separate frontend, so **one host is enough** and CORS is not needed. |
| Startup | `uv run -m bizlens.web.app`. `--host` only accepts loopback names and the Host check rejects any other name, so the app **cannot run on a public host today**. |
| Health | `GET /healthz` exists (database check, no details leaked). |
| Database | One SQLite file, `data/bizlens.db` (3.4 MB, schema 5, 2 companies, 3 analyses), plus `data/backups/`. Both are gitignored. |
| Secrets | `.env` holds a real Gemini key. It is gitignored and the key is **not in any commit or in the current changes**. No other key-shaped strings, databases, backups or `.env` files exist anywhere in Git history. |
| Git | Remote `zohrafatimah12-alt/bootdev-webcrawler` is **already public**. `main` is 2 commits ahead of it (Phases 0-9); the redesign and research fixes are still uncommitted. Commits carry your Git e-mail address, as the commit already on GitHub does. |
| Tests | 244 BizLens tests passed, 0 failed, 0 skipped, no outside connections; original crawler: 36 passed. |
| README | Still describes only the Boot.dev crawler. |
| Deploy files | None (no Dockerfile, render.yaml or Procfile). |

## 2. Hosting research (official pages, checked 2026-12-10)

| Provider | ₹0, no card | HTTPS | Outbound internet (needed to crawl) | Persistent storage | Verdict |
|---|---|---|---|---|---|
| **Render Free** | Yes (card optional; without one, overage suspends instead of billing) | Yes | Yes, but Render "may suspend" a free service with "uncommonly high" outbound traffic | **No.** Filesystem is wiped on restart, redeploy and every spin-down (15 min idle); no disks on free | **Best fit** |
| Hugging Face Spaces | Docker/Gradio on free CPU now needs a paid subscription | Yes | Yes | Not on free | Rejected |
| Koyeb | Official FAQ says a card is required | Yes | Yes | Small | Rejected |
| PythonAnywhere Free | Yes | Yes | **Allowlisted sites only**, so it cannot crawl company sites | Yes | Rejected |
| Fly.io, Railway, Cloud Run | Card or trial credit | | | | Rejected |

Render Free also gives 750 instance hours a month, 5 GB outbound bandwidth and 500 build minutes; a cold start takes about a minute.

**Database options:**
- **A. Turso Free** (libSQL, SQLite-compatible, "no credit card required", 5 GB). It needs a database-layer change and a new dependency. The page does not clearly say whether going over a free limit blocks or bills, so that must be confirmed in your account first. Turso is now part of Supabase.
- **B. No persistent database.** Research made on the live site disappears after 15 minutes without visitors. Your local research stays on your computer. Simplest and safest, but a weak demo.

Committing the database to Git is **not** an option: your rules forbid it, and it holds full saved page text.

## 3. Risks of a public deployment, and the protections required

Your own rules (CLAUDE.md, docs/OPERATIONS.md) say the app must not be deployed without authentication, per-user limits and a new review. The plan meets that with a **public mode**, switched on only by an environment variable:

| Risk | Protection |
|---|---|
| Strangers spend your Gemini free quota | Gemini analysis only for the **owner**, signed in with a long access code stored as a Render secret; plus a daily cap on requests. Visitors never trigger Gemini. |
| Gemini terms forbid offering free-tier apps to users in the EEA, Switzerland or the UK; free-tier content may be read by Google reviewers | Owner-only Gemini means visitors are not using it. Visitors still see AI-written results, labelled as such. Google says it cannot give legal advice on these terms, so this is a reasonable reading, not a guarantee. |
| Crawling abuse, or Render suspending the service for outbound traffic | Visitor collections capped (for example 10 pages), plus per-visitor and site-wide hourly limits, one job at a time (already built). The existing SSRF, robots.txt and size limits stay unchanged. |
| Visitors approving, rejecting or deleting research | Review decisions, competitor confirmation and deletion become owner-only. |
| Host header / DNS rebinding | Replace the loopback-only check with an allow-list of your Render hostname. |
| Client IP for limits | Use Render's forwarded IP (last proxy hop only). |
| Error details | Already generic; keep. |
| Key exposure | Key only in Render's secret environment variables. Never in Git, logs or the browser. |

**What visitors could do:** enter two company URLs, collect both, browse pages and evidence, compare them side by side and export. Business analysis, SWOT and insights appear only for companies the owner has analyzed. Others read "Not analyzed yet", never sample data.

## 4. Proposed phases (after your approval)

1. **Commit** the current redesign and research work (local only).
2. **Public mode** (backend change): host allow-list, `PORT` and `0.0.0.0` only in public mode, owner sign-in, visitor limits, Gemini daily cap, `render.yaml`, tests for each. Update CLAUDE.md and OPERATIONS.md.
3. **Database:** A (Turso) or B (temporary), as you choose. If A: moving your local research there needs separate approval.
4. **README** rewrite with screenshots and limitations.
5. **Push** to GitHub after a final secret scan and your confirmation.
6. **Deploy on Render** (you sign in with GitHub and paste the secrets into Render yourself), then test the live URL, health check, two-company collection, comparison, exports, invalid URLs, limits, restart persistence and a separate browser.
7. **Portfolio entry and LinkedIn post** as drafts for your review. Nothing is posted.

## 5. Things only you can do

- Create a Render account (GitHub sign-in; do not add a card).
- If option A: create a Turso account and check its overage setting.
- Enter `GEMINI_API_KEY`, the owner access code and `GEMINI_FREE_TIER_CONFIRMED=yes` in Render's dashboard. Never paste them into chat.
- Decide whether to keep the repository name `bootdev-webcrawler` or rename it.

## Revision 2026-12-10: genuinely public use

The user asked for anyone to use every feature without an account, with their
own research kept private and not uploaded. Built and tested locally:
private workspace per browser, public AI analysis under shared limits, a guide
with a labelled fictional sample, and a privacy notice. Turso starts empty; the
owner's `data/bizlens.db` stays local and is never opened in public mode. See
docs/OPERATIONS.md, "Public mode". Not pushed or deployed.
