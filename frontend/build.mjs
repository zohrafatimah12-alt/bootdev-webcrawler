// Vercel build: copies the landing page and static assets from the Python app
// (the single source of truth) into public/. No packages are installed.
import { cpSync, rmSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, "..", "bizlens", "web", "static");
const out = join(here, "public");

const origin = process.env.BIZLENS_BACKEND_ORIGIN || "";
if (process.env.VERCEL && !/^https:\/\/[a-z0-9.-]+$/.test(origin)) {
  throw new Error("Set BIZLENS_BACKEND_ORIGIN to the backend, e.g. https://NAME.containers.snapdeploy.app");
}
if (process.env.VERCEL && (process.env.BIZLENS_PROXY_SECRET || "").length < 32) {
  throw new Error("Set BIZLENS_PROXY_SECRET (the same value as on the backend, 32+ characters)");
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
cpSync(join(source, "index.html"), join(out, "index.html"));
cpSync(source, join(out, "static"), {
  recursive: true,
  filter: (path) => !path.endsWith("index.html"),
});
console.log("Copied the landing page and static assets to public/.");
