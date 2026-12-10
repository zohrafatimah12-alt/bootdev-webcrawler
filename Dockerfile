# BizLens AI: one container serving the whole public site (SnapDeploy free tier).
# No secrets are baked in: SnapDeploy injects them as environment variables when
# the container starts. The owner's local database is never copied (.dockerignore).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_LINK_MODE=copy

WORKDIR /app
RUN pip install --no-cache-dir uv==0.13.10

# Dependencies first (pinned by uv.lock), so code changes rebuild quickly.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project && rm -rf /root/.cache

COPY crawl.py main.py json_report.py ./
COPY bizlens ./bizlens

# DB-IP "IP to Country Lite" (CC BY 4.0, attribution shown on the site),
# downloaded at build time and converted to a compact table. If it cannot be
# downloaded the build fails, so a deployment never runs without it silently.
RUN /app/.venv/bin/python -m bizlens.geoip fetch --out /app/geoip/country.bin

# Run as an unprivileged user; only /app/data is writable (temporary files:
# workspaces are restored from Turso after every start).
RUN useradd --create-home --uid 10001 bizlens \
    && mkdir -p /app/data/workspaces && chown -R bizlens:bizlens /app/data
USER bizlens

ENV BIZLENS_WORKSPACES=/app/data/workspaces \
    BIZLENS_DB=/app/data/bizlens.db \
    BIZLENS_GEOIP=/app/geoip/country.bin \
    BIZLENS_REQUIRE_PUBLIC=1 \
    PORT=8000
EXPOSE 8000

# Exec form: Python is PID 1 and receives SIGTERM, so pending copies are saved
# to Turso before the container stops.
CMD ["/app/.venv/bin/python", "-m", "bizlens.web.app"]
