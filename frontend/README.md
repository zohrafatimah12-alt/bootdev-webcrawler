# BizLens front end (Vercel)

Vercel serves the landing page and static assets (copied from
`bizlens/web/static` at build time) and forwards every other request to the
Python backend on Render. The browser only ever talks to the Vercel address, so
the visitor's workspace cookie is first-party.

Every forwarded request gets an `x-bizlens-proxy` header set from
`BIZLENS_PROXY_SECRET` (replacing anything the visitor sent). The backend
refuses requests without it, so the visitor address and country headers Vercel
adds cannot be bypassed.

Vercel project settings: Root Directory `frontend`, Framework Preset "Other".
Environment variables (Production):

| Name | Value |
|---|---|
| `BIZLENS_API_ORIGIN` | `https://<your Render service>.onrender.com` |
| `BIZLENS_PROXY_SECRET` | the same value as `BIZLENS_PROXY_SECRET` on Render |

Neither value reaches the browser. No Gemini, Turso or owner secrets belong here.
