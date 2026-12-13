// Runs the real frontend/middleware.js for one request described on stdin, the
// way Vercel would, and prints what it answered. Used by tests/test_frontend.py.
import { readFileSync } from "node:fs";

const { url, method = "GET", headers = [], body = null } = JSON.parse(readFileSync(0, "utf8"));
const { default: middleware } = await import("../frontend/middleware.js");
const reply = await middleware(new Request(url, { method, headers, body }));
process.stdout.write(JSON.stringify({
  status: reply.status,
  headers: Object.fromEntries(reply.headers),
  cookies: reply.headers.getSetCookie(),
  body: await reply.text(),
}));
