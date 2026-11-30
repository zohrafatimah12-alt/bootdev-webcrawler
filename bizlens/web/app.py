"""BizLens AI web server, built on aiohttp (already used by the crawler)."""

import argparse
from pathlib import Path

from aiohttp import web

STATIC_DIR = Path(__file__).parent / "static"


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


async def add_security_headers(
    request: web.Request, response: web.StreamResponse
) -> None:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    # Always revalidate so design changes show up on refresh.
    response.headers["Cache-Control"] = "no-cache"


def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_static("/static/", STATIC_DIR)
    app.on_response_prepare.append(add_security_headers)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the BizLens AI web UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    web.run_app(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
