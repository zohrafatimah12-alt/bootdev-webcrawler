// BizLens front end: Vercel Routing Middleware that forwards requests to the
// Python backend and signs each one (see bizlens/web/signed.py).
//
// Only a short list of request headers is forwarded. Forwarded, X-Forwarded-For,
// CF-Connecting-IP and every x-bizlens-* header a visitor sends are dropped. The
// country and address come from headers Vercel sets; the backend receives the
// country and a keyed hash of the address, never the address. No packages.
import { createHash, createHmac, randomBytes } from "node:crypto";

export const config = {
  runtime: "nodejs",
  // Everything except the landing page and static files, which Vercel serves.
  matcher: ["/((?!static/|index\\.html$).+)"],
};

const MAX_BODY = 64 * 1024; // the backend's own limit
const TIMEOUT_MS = 25_000;
const METHODS = new Set(["GET", "HEAD", "POST"]);
const FORWARD = ["accept", "accept-language", "content-type", "cookie", "origin", "referer",
  "sec-fetch-dest", "sec-fetch-mode", "sec-fetch-site", "user-agent"];
const refuse = (status, message) => new Response(message, {
  status,
  headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
});

async function readBody(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request.body ?? []) {
    size += chunk.length;
    if (size > MAX_BODY) return null;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

export default async function middleware(request) {
  const secret = process.env.BIZLENS_PROXY_SECRET ?? "";
  const origin = process.env.BIZLENS_BACKEND_ORIGIN ?? "";
  // Plain http only for a test backend on this computer, never on Vercel.
  const allowed = process.env.VERCEL ? /^https:\/\/[a-z0-9.-]+$/
    : /^(https:\/\/[a-z0-9.-]+|http:\/\/127\.0\.0\.1:\d+)$/;
  if (secret.length < 32 || !allowed.test(origin)) return refuse(503, "This site is not configured.");
  if (!METHODS.has(request.method)) return refuse(405, "Method not allowed.");

  const url = new URL(request.url);
  const path = url.pathname + url.search;
  let body = Buffer.alloc(0);
  if (request.method === "POST") {
    const type = (request.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
    if (type !== "application/x-www-form-urlencoded") return refuse(415, "Unsupported form type.");
    body = await readBody(request);
    if (body === null) return refuse(413, "The request is too large.");
  }

  const headers = new Headers({ "accept-encoding": "identity" });
  for (const name of FORWARD) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  const hmac = (text) => createHmac("sha256", secret).update(text).digest("hex");
  // Vercel overwrites X-Forwarded-For and sets the country header itself.
  const address = (request.headers.get("x-forwarded-for") ?? "").split(",")[0].trim();
  const reported = request.headers.get("x-vercel-ip-country") ?? "";
  const country = /^[A-Z]{2}$/.test(reported) ? reported : "";
  const visitor = hmac(`visitor:${address || "unknown"}`).slice(0, 32);
  const timestamp = String(Math.floor(Date.now() / 1000));
  const nonce = randomBytes(18).toString("base64url");
  const message = ["v1", request.method, path, url.host, timestamp, nonce, country, visitor,
    createHash("sha256").update(body).digest("hex")].join("\n");
  headers.set("x-bizlens-timestamp", timestamp);
  headers.set("x-bizlens-nonce", nonce);
  headers.set("x-bizlens-country", country);
  headers.set("x-bizlens-visitor", visitor);
  headers.set("x-bizlens-signature", hmac(message));

  let upstream;
  try {
    upstream = await fetch(origin + path, {
      method: request.method,
      headers,
      body: request.method === "POST" ? body : undefined,
      redirect: "manual",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    return refuse(502, "BizLens is not answering. It may be waking up; try again shortly.");
  }
  const reply = new Headers(upstream.headers);
  for (const name of ["content-encoding", "content-length", "transfer-encoding", "connection"]) {
    reply.delete(name);
  }
  return new Response(upstream.body, { status: upstream.status, headers: reply });
}
