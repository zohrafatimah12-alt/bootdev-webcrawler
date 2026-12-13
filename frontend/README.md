# BizLens front end (Vercel)

Vercel serves the landing page and static files. `middleware.js` forwards every
other request to the Python backend and signs it (`bizlens/web/signed.py`), so
the backend can trust the visitor's country and refuses anything else. The
browser never sees the secret. No npm packages.

Before deploying, check all three (see docs/OPERATIONS.md, "Front-end proxy"):
the Vercel account is on **Hobby** with **no payment method**; the project is
personal and **non-commercial**, as Hobby requires; you accept the limits.

Project settings: Root Directory `frontend`, Framework Preset "Other".
Environment variables (**Production only**, so previews cannot reach the backend):

| Name | Value |
|---|---|
| `BIZLENS_BACKEND_ORIGIN` | `https://<your app>.containers.snapdeploy.app` (no trailing slash) |
| `BIZLENS_PROXY_SECRET` | 32+ random characters, the same value as on the backend |

Type the secret into the two dashboards yourself. No Gemini, Turso or owner
secrets belong here.
