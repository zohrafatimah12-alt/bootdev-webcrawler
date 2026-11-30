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

**BizLens is a single-user local application. It is not safe to expose to a
network or the internet as it is.** It has no login, sessions, user accounts or
per-user separation, and it refuses non-loopback `--host` values and non-local
Host headers on purpose.

Supported today: running on your own machine, or on a server you reach only
through an SSH tunnel (`ssh -L 8765:127.0.0.1:8765 you@server`). Anyone who can
reach the port can do everything, including spending your Gemini quota.

### Required before any public hosting (not implemented)

- [ ] Authentication, authorisation and per-user data separation
- [ ] HTTPS through a reverse proxy, secure session cookies, allowed-host config
- [ ] Per-user and per-IP rate limits (current limits are per server process:
      one job at a time, 30 collections and 10 analyses per hour)
- [ ] A persistent job queue (jobs are held in memory)
- [ ] Network-level egress rules blocking private ranges, in addition to the app
- [ ] A review of Gemini terms: paid services are required for users in the EEA,
      Switzerland and the UK, which conflicts with the free-only policy
- [ ] A privacy notice and retention policy for collected page text
- [ ] Legal review of collecting third-party sites and of the design references
- [ ] Self-hosted fonts if visitors' requests to Google are a concern
- [ ] Dependency vulnerability scanning in CI
- [ ] A new security review

### Checklist for a private (tunnel-only) host

- [ ] `uv sync --frozen`, then `uv run python -m tests.run_offline`
- [ ] Persistent disk for `BIZLENS_DB`; scheduled off-machine backups
- [ ] `.env` readable only by the service user; billing off
- [ ] Run as an unprivileged user under a process supervisor
- [ ] Bind stays on 127.0.0.1; firewall closed; access by SSH only
- [ ] Test a restore on a copy

Hosting needs: a machine that stays running, Python 3.13, about 500 MB of disk for
the environment plus the database, and outbound HTTPS. Nothing has been deployed.

## Known limitations

See PROJECT_STATUS.md.
