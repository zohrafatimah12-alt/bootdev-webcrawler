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

| Setting (server environment only) | Meaning |
|---|---|
| `BIZLENS_PUBLIC_HOST` | The one host name answered, e.g. `bizlens-ai.onrender.com`. Binds 0.0.0.0 on `PORT` |
| `BIZLENS_OWNER_CODE` | Owner access code, 24+ characters. Signs you in at `/owner` |
| `BIZLENS_PUBLIC_MAX_PAGES` | Visitor collection size (default 10, at most 20) |
| `BIZLENS_VISITOR_COLLECTIONS_PER_HOUR` | Per visitor address (default 3) |
| `BIZLENS_SITE_COLLECTIONS_PER_HOUR` | Whole site (default 10) |
| `BIZLENS_GEMINI_DAILY_LIMIT` | Gemini requests per 24 hours, counted from the database (default 5) |

- Visitors can collect (limited), browse, compare and export.
- Only the signed-in owner can send to Gemini, record review decisions, manage
  competitors and open Settings. The session cookie is signed, HttpOnly,
  Secure and SameSite=Strict, and lasts 12 hours or until the server restarts.
- Sign-in: 5 wrong codes per address per 15 minutes, 20 per hour in total.
- Visitor addresses come from the last `X-Forwarded-For` entry (the platform's
  proxy). `/healthz` answers any host name; nothing else does.
- HSTS is sent; database error details are hidden.

### Turso snapshots (`TURSO_DATABASE_URL` set)

Render Free wipes the disk on every restart and after 15 idle minutes. BizLens
then keeps using SQLite locally and stores verified, compressed copies of the
whole file in Turso (`bizlens/turso.py`), using `requests` and Turso's HTTP API.

| Setting | Meaning |
|---|---|
| `TURSO_DATABASE_URL` | `libsql://NAME-ORG.turso.io` (the token is only sent to `*.turso.io` over HTTPS) |
| `TURSO_AUTH_TOKEN` | Database token from `turso db tokens create NAME` |
| `TURSO_FREE_PLAN_CONFIRMED` | `yes` only after checking: Free plan, no card, overages **not** enabled |
| `BIZLENS_SNAPSHOT_KEEP` | Optional. 0 (default) never deletes snapshots |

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

- [ ] Real Turso and Render accounts tested (only a fake Turso has been used)
- [ ] Gemini terms: owner-only use avoids offering Gemini to visitors, including
      those in the EEA, Switzerland and the UK; visitors only read results
- [ ] A short privacy note on the site about collected page text
- [ ] Egress is limited by the app's own address checks only (no network rules)
- [ ] Fonts load from Google; self-host them if that matters to you

### Checklist for a private (tunnel-only) host

- [ ] `uv sync --frozen`, then `uv run python -m tests.run_offline`
- [ ] Persistent disk for `BIZLENS_DB`; scheduled off-machine backups
- [ ] `.env` readable only by the service user; billing off
- [ ] Bind stays on 127.0.0.1; firewall closed; access by SSH only

## Known limitations

See PROJECT_STATUS.md.
