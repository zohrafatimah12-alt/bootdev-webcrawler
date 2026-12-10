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
| `GEMINI_MODEL` | `.env` or environment | Optional; must be on the free list |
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
| `BIZLENS_PROXY_SECRET` | 32+ characters shared with the Vercel front end. When set, every request except `GET /healthz` must carry it in `X-BizLens-Proxy`; then (and only then) `X-Forwarded-Host`, the first `X-Forwarded-For` entry and `X-Vercel-IP-Country` are trusted |
| `BIZLENS_BACKEND_HOST` | This server's own host name (Render sets `RENDER_EXTERNAL_HOSTNAME`, which is used instead) |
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

AI analysis is offered only when the verified proxy reports a country listed in
`bizlens/web/regions.py`: Google's available regions minus the EEA, Switzerland
and the UK (Gemini API terms allow only paid services there). Unknown countries
are refused, so without the proxy nobody gets AI analysis. Recheck that list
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

**Retention.** Ten minutes after start and then every six hours, workspaces not used
for `RETENTION_DAYS` days are deleted: the local file, every Turso copy and its
activity record. "Used" is the latest of the recorded day (one write per
workspace per day), this process's memory of requests, the file's change time
and the newest Turso copy. Never deleted: a workspace with a running job or
unsaved changes, one visited inside the window, the shared `control` file, the
template, or anything not named `w-<22 characters>.db`. Turso deletion accepts
only `w-` names. While saving is paused, nothing is deleted.

Pages for visitors: `/guide` (steps and a clearly labelled fictional sample that
is never stored) and `/privacy`.

### Turso snapshots (`TURSO_DATABASE_URL` set)

Render Free wipes the disk on every restart and after 15 idle minutes. BizLens
then keeps using SQLite locally and stores verified, compressed copies of the
whole file in Turso (`bizlens/turso.py`), using `requests` and Turso's HTTP API.

| Setting | Meaning |
|---|---|
| `TURSO_DATABASE_URL` | `libsql://NAME-ORG.turso.io` (the token is only sent to `*.turso.io` over HTTPS) |
| `TURSO_AUTH_TOKEN` | Database token from `turso db tokens create NAME` |
| `TURSO_FREE_PLAN_CONFIRMED` | `yes` only after checking: Free plan, no card, overages **not** enabled |
| `BIZLENS_SNAPSHOT_KEEP` | Optional. 0 (default) never deletes snapshots; `render.yaml` sets 3 (the newest 3 copies of each file are kept) |

- **Start:** if the local file is missing, the newest snapshot is downloaded,
  checked (SHA-256 and `integrity_check`) and written. An existing file is never
  overwritten; saving is then off. If the restore fails, the app does not start.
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

### Render Free (`render.yaml`)

Free web service, no card: 512 MB RAM, sleeps after 15 idle minutes (about a
minute to wake), 750 hours a month, 5 GB outbound bandwidth, ephemeral disk.
Render may suspend free services with unusually heavy outbound traffic, which is
why visitor collections are small. Secrets are entered in Render's dashboard
(`sync: false`), never in Git.

### Still open before going public

- [ ] Render account and a live deployment tested (Turso connection checked with
      `turso-status` only; tests use a fake Turso)
- [ ] Gemini terms: the EEA/CH/UK rule rests on visitors' self-declaration
- [ ] Egress is limited by the app's own address checks only (no network rules)
- [ ] Fonts load from Google; self-host them if that matters to you

### Checklist for a private (tunnel-only) host

- [ ] `uv sync --frozen`, then `uv run python -m tests.run_offline`
- [ ] Persistent disk for `BIZLENS_DB`; scheduled off-machine backups
- [ ] `.env` readable only by the service user; billing off
- [ ] Bind stays on 127.0.0.1; firewall closed; access by SSH only

## Known limitations

See PROJECT_STATUS.md.
