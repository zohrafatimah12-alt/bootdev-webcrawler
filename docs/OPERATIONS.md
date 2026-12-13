# Installing, operating and preparing deployment

## Install and run locally

Needs Python 3.13 or newer and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp -n .env.example .env
uv run -m bizlens.web.app --port 8765
```

Open http://127.0.0.1:8765. Collection, viewing, comparison and export work
without a Gemini key. The original crawler is unchanged:
`uv run main.py URL max_concurrency max_pages`.

Fonts load from Google Fonts; offline, system fonts are used.

## Configuration

| Setting | Where | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | `.env` or environment | Server-side only. Never shown or sent to the browser |
| `GEMINI_FREE_TIER_CONFIRMED` | `.env` or environment | Must be `yes` for a live request |
| `GEMINI_MODEL` | `.env` or environment | Optional model ID on the free list (leave unset for `gemini-3.5-flash-lite`). Not the name of an API key. A rejected value is never displayed |
| `BIZLENS_DB` | environment only | Database path (default `data/bizlens.db`) |
| `BIZLENS_PORT` | environment only | Port (default 8000) |
| `BIZLENS_LOG_LEVEL` | environment only | DEBUG, INFO, WARNING or ERROR |

`--db` and `--port` override the environment. Restrict the key file:
`chmod 600 .env`.

## Storage, backup and restore

Everything is in one SQLite file. Keep it on a **persistent local disk** (not a
temporary container filesystem or a network share), and back it up elsewhere:
`data/` is ignored by git.

```bash
uv run -m bizlens.dbtool check
uv run -m bizlens.dbtool backup
```

BizLens also makes a verified backup in `data/backups/` before any schema
upgrade. The upgrade runs in one transaction and rolls back on failure.

### Restore

1. Stop the app (Ctrl+C).
2. Restore to a **new** file. The tool never overwrites:

   ```bash
   uv run -m bizlens.dbtool restore data/backups/BACKUP.db --to data/restored.db
   ```

3. Start with it and check your reports:

   ```bash
   uv run -m bizlens.web.app --db data/restored.db --port 8765
   ```

4. Keep the old file until you are satisfied. To make the restored file the
   default, move files yourself; BizLens does not delete or replace databases.

An older backup is upgraded (and backed up again) when the app opens it.

Backup schedule suggestion: before upgrades (automatic), after review sessions
(manual), and a copy on another device.

## Logs and errors

Logs go to standard output: startup, interrupted collections, and for errors only
the exception type and route. Request bodies, page text, the key and access logs
are not written. Users see a generic message for unexpected errors.
`GET /healthz` returns `{"status": "ok"}` or HTTP 503.

If the server stops during a collection, nothing from it is saved; it is marked
"interrupted" at the next start. A Gemini request already sent cannot be undone:
check History before sending again.

## Testing

```bash
uv run python -m tests.run_offline    # all tests, outside network refused
uv run -m unittest test_crawl         # original crawler tests only
```

## Deployment readiness

Without configuration BizLens is a single-user local app: loopback hosts only, no
login. **Public mode** (built, not yet deployed) turns it into a public demo.

### Public mode (`BIZLENS_PUBLIC_HOST` set)

Anyone can use the site without an account. Each browser gets a **private
workspace**: a random id in a signed, HttpOnly, SameSite=Lax cookie, and its
own SQLite file under `BIZLENS_WORKSPACES`. The site only opens the file named
by a valid cookie, so visitors cannot read or change each other's research.
Pages read an empty template until the visitor changes something; the owner's
`data/bizlens.db` is never opened in public mode. Clearing cookies loses access
to a workspace (there is no login to prove ownership).

| Setting (server environment only) | Meaning |
|---|---|
| `BIZLENS_PUBLIC_HOST` | The one host name answered. Binds 0.0.0.0 on `PORT` |
| `BIZLENS_OWNER_CODE` | Owner code (24+ characters) for `/owner`; only Settings and usage need it |
| `BIZLENS_SECRET_KEY` | 32+ random characters, different from the owner code. Signs cookies and hashes addresses; changing it detaches every visitor from their workspace |
| `BIZLENS_WORKSPACES` | Folder for workspace files and `control.db` |
| `BIZLENS_CLOUDFLARE_INGRESS` | 0 (default) or 1: take the visitor address from `CF-Connecting-IP` behind the checks below. Do not combine with proxy hops or a proxy secret |
| `BIZLENS_PROXY_HOPS` | 0 (default): forwarded headers are ignored and the socket address is the visitor. N: the Nth `X-Forwarded-For` entry from the right is the visitor (the one the outermost trusted proxy appended). Set only after the check in DEPLOYMENT.md "Deploy", step 5 |
| `BIZLENS_GEOIP` | The DB-IP country table built by `python -m bizlens.geoip fetch` (the Dockerfile sets it). Missing or damaged: AI is refused for everyone |
| `BIZLENS_PROXY_SECRET`, `BIZLENS_BACKEND_HOST` | Optional: the signed front-end proxy (`frontend/`). With the secret set, only requests it signed are answered (plus `/` and `/healthz`). `BIZLENS_BACKEND_HOST` is this server's own host name; `BIZLENS_PUBLIC_HOST` is then the front end's host name. See "Front-end proxy" |
| `BIZLENS_LIMIT_REQUESTS_PER_VISITOR_MINUTE`, `BIZLENS_LIMIT_REQUESTS_PER_MINUTE` | Behind the front end only: 120 and 600 |
| `BIZLENS_LIMIT_*` | Optional limits, below |

Shared limits live in `control.db` (copied to Turso, so restarts do not reset
them). Addresses are stored only as keyed hashes.

| `BIZLENS_LIMIT_...` | Default | Applies to |
|---|---|---|
| `GEMINI_PER_DAY` / `GEMINI_PER_MONTH` | 20 / 300 | whole site, including the owner |
| `GEMINI_PER_VISITOR_DAY` | 3 | each address and each workspace |
| `AI_PAUSE_MINUTES` | 60 | AI stops for everyone after Google reports a quota error |
| `COLLECT_PER_VISITOR_HOUR` / `_DAY` | 3 / 10 | each address |
| `COLLECT_PER_HOUR` / `_DAY` | 10 / 60 | whole site |
| `COLLECT_PER_DOMAIN_DAY` | 3 | one target website, whole site |
| `MAX_PAGES` / `MAX_EXTRA_URLS` | 10 / 2 | per collection |
| `WORKSPACE_MB` | 8 | one workspace file |
| `RETENTION_DAYS` | 30 | unused workspaces are deleted (never less than 7) |

AI analysis is offered only when the visitor's estimated country is listed in
`bizlens/web/regions.py`: Google's available regions minus the EEA, Switzerland
and the UK (Gemini API terms allow only paid services there). The estimate comes
from the offline DB-IP table (`bizlens/geoip.py`, CC BY 4.0, attribution on
every public page) and the address chosen by `BIZLENS_PROXY_HOPS`. Unknown
countries are refused, so with no table or no trusted address nobody gets AI. Recheck that list
against https://aistudio.google.com/docs/available-regions and the terms before
changing it. Public pages are sent with `Cache-Control: private, no-store` so no
shared cache keeps one visitor's page. The form token is derived from
`BIZLENS_SECRET_KEY`, so open forms survive the free service sleeping.

Gemini's real free limits are per Google project and shown only in AI Studio;
set `GEMINI_PER_DAY` below the requests-per-day shown there. Requests count
when sent, so failures use the allowance too. A visitor cannot re-send a step
for a collection that already has a saved result. One job runs at a time for
the whole site; job pages are private to their workspace. Visitors must confirm
they are 18+ and not in the EEA, Switzerland or the UK before an AI request
(Google's free-tier terms); this is a self-declaration, not a check.

**Retention.** Ten minutes after start and then every six hours (on SnapDeploy,
every wake lasts at least 15 minutes, so it runs on each wake), workspaces not used
for `RETENTION_DAYS` days are deleted: the local file, every Turso copy and its
activity record. "Used" is the latest of the recorded day (one write per
workspace per day), this process's memory of requests, the file's change time
and the newest Turso copy. Never deleted: a workspace with a running job or
unsaved changes, one visited inside the window, the shared `control` file, the
template, or anything not named `w-<22 characters>.db`. Turso deletion accepts
only `w-` names. While saving is paused, nothing is deleted.

**Network diagnostic** (`/owner/network`, owner sign-in only; 404 in local
mode). Describes the request that opened it: `X-Forwarded-For` lines and entry
types, which entry `BIZLENS_PROXY_HOPS` selects, `CF-Connecting-IP`, `X-Real-IP`
and `Forwarded` (type and matching position only) and a country-table check.
Addresses and header values are never shown, logged or stored; it opens no
workspace and changes nothing. It never changes which address is trusted. The
Cloudflare ranges it uses for labelling are a copy of cloudflare.com/ips-v4 and
ips-v6 (read 2026-12-13). Procedure: DEPLOYMENT.md "Deploy", step 5.

**Visitor address on SnapDeploy (`BIZLENS_CLOUDFLARE_INGRESS`, default 0).**
With `1`, `CF-Connecting-IP` is used only when the app's peer is private,
`X-Forwarded-For` is one line holding one Cloudflare address, there is one public
`CF-Connecting-IP` outside Cloudflare's ranges and no `CF-Worker` header
(`bizlens/web/ingress.py`); otherwise the country is unknown and AI is refused.
It cannot be combined with `BIZLENS_PROXY_HOPS` or `BIZLENS_PROXY_SECRET`.
`Forwarded` and `X-Real-IP` are never read.

**Do not enable it on SnapDeploy (2026-12-13).** Live, three conditions hold
and the fourth fails: requests arrive with `CF-Worker`, which Cloudflare adds to
Worker subrequests, so a Worker (presumably the platform's) is in the path. What
the origin receives in `CF-Connecting-IP` then depends on that Worker's code and
how it reaches the origin; Cloudflare documents that a Worker can change it.
SnapDeploy documents none of this. The `CF-Worker` value is a zone name, not a
credential. So the check stays as it is, the mode stays off and AI stays refused.

What was verified on the live site (2026-12-13): the app's peer is private; a
forged `X-Forwarded-For` sent through Cloudflare did not reach the app; a
request carrying its own `CF-Connecting-IP` is refused by Cloudflare (403, error
1000); a forged `Forwarded` header does reach the app.

What was **not** verified, and cannot be from inside the app:

- Direct access to the platform. SnapDeploy runs a public proxy of its own
  (custom domains point an A record straight at it), so Cloudflare is probably
  not the only way in. The check relies on that proxy writing the caller's real
  address into `X-Forwarded-For` on a direct connection too, which has not been
  tested on a direct path.
- Other Cloudflare customers. The address ranges are shared. A Worker request to
  another zone is documented to carry `2a06:98c0:3600::103` and `CF-Worker`, and
  is refused; a paid Cloudflare product able to send chosen headers from those
  ranges to the platform's address is not ruled out. Cloudflare itself advises
  not treating visitor address headers as authentication.

The result of a successful forgery is that one visitor passes the country check
(they must still confirm age and residence); a VPN already achieves the same.
For a cryptographically verified boundary use the front-end proxy instead.

### Front-end proxy (Vercel, `frontend/`)

```text
Browser ─> Vercel (static landing page; middleware.js) ─signed─> SnapDeploy app
```

`frontend/middleware.js` forwards a short list of headers and signs method,
path, host, time, a one-use nonce, the country Vercel reports, a keyed hash of
the visitor's address and the body with `BIZLENS_PROXY_SECRET`
(`bizlens/web/signed.py`). The app refuses anything unsigned, altered, older
than 60 seconds or replayed, never receives the address, and reads no forwarded
header. The Gemini key, Turso token and owner code stay on the app only.

**Before deploying** (all must hold, otherwise stop):

- Vercel plan is **Hobby** and Settings -> Billing shows **no payment method**.
  Hobby cannot buy extra usage; it pauses a team that exceeds its limits.
- The project is personal and **non-commercial** (Vercel's Terms require this
  for Hobby).
- Limits seen on 2026-12-13: 1,000,000 function invocations and requests, 4
  CPU-hours, 100 GB transfer a month. Every dynamic page and job-status poll
  counts. Recheck https://vercel.com/docs/plans/hobby.

**Deploy:**

1. Import the repository in Vercel: Root Directory `frontend`, preset "Other".
   Set the two variables from `frontend/README.md` for Production only, then
   deploy. Note the address, such as `NAME.vercel.app`.
2. On SnapDeploy set `BIZLENS_PUBLIC_HOST=NAME.vercel.app`,
   `BIZLENS_BACKEND_HOST=<app>.containers.snapdeploy.app` and the same
   `BIZLENS_PROXY_SECRET`. Keep `BIZLENS_PROXY_HOPS=0`,
   `BIZLENS_CLOUDFLARE_INGRESS` unset and `GEMINI_FREE_TIER_CONFIRMED=no`.

**Verify on the live site** before any AI request:

1. Pages load, a form works and the owner can sign in through the Vercel address.
2. The SnapDeploy address refuses `/research` (403).
3. `/owner/network`: "Signed front-end request: yes", your country; through a
   VPN, the VPN's country. Run the forged-header test: no **Unsafe** banner. It
   sends a false `X-Vercel-IP-Country`; Vercel's documentation does not say it
   overwrites one, so this test is what shows it.
4. Only then confirm billing is off in AI Studio and set
   `GEMINI_FREE_TIER_CONFIRMED=yes`. Pages drop their "AI is unavailable"
   notice by themselves; edit the two such sentences on the landing page
   (`bizlens/web/static/index.html`) and the README by hand.

**Limits of this setup**

- A country estimate is not proof: a VPN shows its exit country.
- SnapDeploy blocks an address for 10 minutes after more than 100 requests a
  minute on its shared domain. Behind a proxy, many visitors arrive from the few
  addresses of Vercel, so the whole site could be blocked briefly. The app cannot
  prevent this. A custom domain is exempt but costs money.
- Visitors' workspaces are tied to a cookie for one host name. Cookies from the
  SnapDeploy address do not move to the Vercel address. Nothing is deleted
  early, but unused workspaces go after the usual 30 days.
- Replay memory is per process; changes signed before a restart are refused.
- To go back, unset `BIZLENS_PROXY_SECRET` and `BIZLENS_BACKEND_HOST` and set
  `BIZLENS_PUBLIC_HOST` to the SnapDeploy host again.

Pages for visitors: `/guide` (steps and a clearly labelled fictional sample that
is never stored) and `/privacy`.

### Turso snapshots (`TURSO_DATABASE_URL` set)

Free container hosts wipe the disk on every restart, redeploy and wake. BizLens
then keeps using SQLite locally and stores verified, compressed copies of the
whole file in Turso (`bizlens/turso.py`), using `requests` and Turso's HTTP API.

| Setting | Meaning |
|---|---|
| `TURSO_DATABASE_URL` | `libsql://NAME-ORG.turso.io` (the token is only sent to `*.turso.io` over HTTPS) |
| `TURSO_AUTH_TOKEN` | Database token from `turso db tokens create NAME` |
| `TURSO_FREE_PLAN_CONFIRMED` | `yes` only after checking: Free plan, no card, overages **not** enabled |
| `BIZLENS_SNAPSHOT_KEEP` | Optional. 0 (default) never deletes snapshots; set 3 on SnapDeploy (the newest 3 copies of each file are kept) |

- **Start:** if the local file is missing, the newest snapshot is downloaded,
  checked (SHA-256 and `integrity_check`) and written. An existing file is never
  overwritten; saving is then off. In public mode, if Turso cannot be reached
  (down, archived, token revoked), the site still starts but shows "Storage is
  unavailable" and refuses every change, so an empty file never replaces a
  saved one. The single-database mode still refuses to start.
- **Changes:** about 2 seconds after any change (and at shutdown), a new snapshot
  is saved if the file changed. If another copy saved a newer snapshot meanwhile,
  saving stops instead of replacing it.
- **Costs:** BizLens stops at its own budgets (100,000 row writes a month, 500 MB
  stored, far below Turso Free's 10 million and 5 GB). A Turso `BLOCKED` reply
  also stops saving. While stopped, the site refuses changes with a message and
  stays readable. Code cannot see Turso billing; never enable overages.
- Turso archives free databases after 10 days without use (Turso docs); unarchive
  them in the Turso dashboard or CLI.
- Commands (read the Turso variables from the environment, not `.env`):

  ```bash
  uv run -m bizlens.dbtool turso-status
  uv run -m bizlens.dbtool turso-pull --to data/from-turso.db   # never overwrites
  uv run -m bizlens.dbtool turso-push data/bizlens.db           # asks you to type upload
  ```

  Pulling to a new file is also an off-site backup you can keep.

### SnapDeploy free tier (`Dockerfile`)

Checked 2026-12-10 on snapdeploy.dev (docs "last verified 28 September 2026"):
no card; 512 MB RAM, 0.25 vCPU; up to 4 containers; **100 container-hours a
month per account**, counted only while running, refreshed every 30 days; when
used up, containers cannot start until the refresh (no charge, no automatic
upgrade); sleeps after about 15 idle minutes; a sleeping container answers every
request with a 503 wake page and only a browser visit wakes it (60–90 seconds;
about 2 minutes after 14 idle days); filesystem reset on restart, redeploy and
wake; at most 100 requests a minute from one address (HTTP 429 for 10 minutes);
5 deploys in 12 hours; outbound TCP 1–27017 except 3333 and 9000–9099; AWS
US-East. Not documented: health-check path (BizLens answers `/` and `/healthz`
on any host), stop signal and grace period, forwarded headers, request timeout.

The image (`Dockerfile`): `python:3.13-slim`, dependencies from `uv.lock`, the
DB-IP table downloaded and converted at build time (the build fails if it
cannot be downloaded), an unprivileged user, Python as PID 1 so `SIGTERM` runs
the shutdown save. `.dockerignore` keeps `.env`, `data/`, databases and Git
history out of the build. Secrets are entered in SnapDeploy's settings only.
The image sets `BIZLENS_REQUIRE_PUBLIC=1`: without `BIZLENS_PUBLIC_HOST` the
container exits with "BIZLENS_PUBLIC_HOST is not set" instead of starting the
local mode on 127.0.0.1, which the platform cannot reach. Public mode binds
`0.0.0.0` on `PORT` (8000).

Rebuild about once a month (any redeploy) so the country table stays current;
DB-IP publishes a new Lite file each month.

### Still open before going public

- [ ] SnapDeploy account and a live deployment tested (tests use a fake Turso;
      the Docker image has not been built locally)
- [ ] Visitor address verified with the network diagnostic (hops or Cloudflare checks)
- [ ] Gemini terms: the EEA/CH/UK rule rests on an IP country estimate and the
      visitor's self-declaration; neither is proof of location
- [ ] Egress is limited by the app's own address checks only (no network rules)
- [ ] Fonts load from Google; self-host them if that matters to you

### Checklist for a private (tunnel-only) host

- [ ] `uv sync --frozen`, then `uv run python -m tests.run_offline`
- [ ] Persistent disk for `BIZLENS_DB`; scheduled off-machine backups
- [ ] `.env` readable only by the service user; billing off
- [ ] Bind stays on 127.0.0.1; firewall closed; access by SSH only

## Known limitations

See PROJECT_STATUS.md.
