# Hosting and deploying BizLens AI

Moved from the README. Operational detail is in [OPERATIONS.md](OPERATIONS.md).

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

   Every other limit has a tested default (see OPERATIONS.md).
5. **AI stays off on SnapDeploy for now.** The visitor's country cannot be
   established reliably there, so AI is refused for everyone. Leave
   `BIZLENS_PROXY_HOPS=0`, `BIZLENS_CLOUDFLARE_INGRESS` unset and
   `GEMINI_FREE_TIER_CONFIRMED=no`. See "Visitor address on SnapDeploy" in
   [OPERATIONS.md](OPERATIONS.md). The owner's **Network diagnostic**
   (`/owner/network`) shows how a request arrives.

6. **Check the site:** `/healthz` responds; two browsers each research a
   company and cannot see each other's work; comparison, exports and limits
   work; after a restart in SnapDeploy, research comes back.

See [OPERATIONS.md](OPERATIONS.md#public-mode-bizlens_public_host-set).
