"""BizLens AI web app (aiohttp + Jinja2). Local and single-user, or a public
demo with an owner sign-in when BIZLENS_PUBLIC_HOST is set (see web/public.py)."""

import argparse
import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import plotly
from aiohttp import web
from jinja2 import Environment, FileSystemLoader, select_autoescape

from bizlens import charts, compare, db, export, research, turso
from bizlens.analysis import competitors, service
from bizlens.analysis.gemini import (
    ALLOWED_FREE_MODELS,
    DEFAULT_MODEL,
    FREE_TIER_CHECKED,
    check_model,
    shown_model,
)
from bizlens.analysis.provider import ProviderError
from bizlens.analyze import make_provider
from bizlens.config import ENV_FILE, load_settings
from bizlens.safety import FetchError, SafetyPolicy, validate_url
from bizlens.web.jobs import JobBusy, JobManager, mark_interrupted
from bizlens.web.persist import Persister
from bizlens.web.public import (
    OWNER_COOKIE,
    SESSION_SECONDS,
    PublicConfig,
    RateLimiter,
    client_ip,
    GEO_KEY,
    gemini_requests_last_day,
    visitor_country,
)
from bizlens.web.quota import Quota
from bizlens.web.regions import ai_allowed
from bizlens import geoip
from bizlens.web import diagnostic, signed
from bizlens.web import workspaces as workspace_cookies
from bizlens.web.workspaces import Workspaces
from bizlens.analysis import store as analysis_store
from bizlens.web.security import (
    CSRF_KEY,
    HOSTS_KEY,
    HOPS_KEY,
    HTTPS_KEY,
    INGRESS_KEY,
    PROXY_KEY,
    REQUEST_LIMIT_KEY,
    LOCAL_HOSTS,
    add_security_headers,
    new_token,
    protect,
)

WEB_DIR = Path(__file__).parent
STATIC_DIR = WEB_DIR / "static"
PLOTLY_JS = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"
MAX_PAGES = 50
MAX_EXTRA_URLS = 5

DB_KEY = web.AppKey("db_path", str)
JOBS_KEY = web.AppKey("jobs", JobManager)
TEMPLATES_KEY = web.AppKey("templates", Environment)
SETTINGS_KEY = web.AppKey("settings_loader", object)
NONCES_KEY = web.AppKey("send_nonces", dict)
PUBLIC_KEY = web.AppKey("public", object)          # PublicConfig or None
LIMITER_KEY = web.AppKey("limiter", RateLimiter)
PERSIST_KEY = web.AppKey("persist", Persister)
WORKSPACES_KEY = web.AppKey("workspaces", object)   # Workspaces or None
QUOTA_KEY = web.AppKey("quota", object)             # Quota or None
MAX_NONCES = 200
EVIDENCE_PAGE_SIZE = 25
log = logging.getLogger("bizlens.web")

SECTIONS = (
    ("overview", "Company overview"), ("products", "Products & services"),
    ("business", "Business model"), ("swot", "SWOT analysis"),
    ("insights", "Business insights"), ("competitors", "Competitors"),
    ("evidence", "Evidence & sources"), ("history", "Research history"),
)
STEPS = {"profile": "Company, business model and products", "swot": "SWOT",
         "insights": "Business insights"}
# Filters follow verification state. "Verified" only ever means "by you".
FILTERS = tuple(research.VERIFICATION)


def safe_url(url) -> str:
    """Only web links are ever rendered as links."""
    return url if isinstance(url, str) and urlsplit(url).scheme in ("http", "https") else ""


def status_label(status: str) -> str:
    return research.STATUS_LABELS.get(status, status.replace("_", " ").capitalize())


def claims_with_status(claims, wanted: str) -> list:
    return [c for c in claims if research.verification(c) == wanted]


def json_list(value) -> list:
    try:
        found = json.loads(value or "[]")
    except ValueError:
        return []
    return found if isinstance(found, list) else []


def templates() -> Environment:
    environment = Environment(
        loader=FileSystemLoader(WEB_DIR / "templates"),
        autoescape=select_autoescape(default=True, default_for_string=True))
    environment.filters.update(
        safe_url=safe_url, status_label=status_label,
        status=research.effective_status, section_name=research.describe_section,
        selectattr_status=claims_with_status, from_json_list=json_list,
        verification=research.verification,
        state_label=lambda key: research.VERIFICATION.get(key, key).split(" (")[0])
    environment.tests["startingwith"] = lambda value, prefix: str(value).startswith(prefix)
    return environment


def connect(request: web.Request):
    """The database of this request: the visitor's own workspace in public mode."""
    return db.connect(request.get("db_path") or request.app[DB_KEY])


def workspace_of(request: web.Request) -> str:
    return request.get("workspace", "")


def visible_job(request: web.Request, job):
    """Jobs are private to the workspace that started them."""
    return job if job is not None and job.workspace == workspace_of(request) else None


def render(request: web.Request, name: str, status: int = 200, **context) -> web.Response:
    html = request.app[TEMPLATES_KEY].get_template(name).render(
        csrf=request.app[CSRF_KEY], path=request.path, sections=SECTIONS, dict=dict,
        active_job=visible_job(request, request.app[JOBS_KEY].active),
        other_job=bool(request.app[JOBS_KEY].active)
        and not visible_job(request, request.app[JOBS_KEY].active),
        owner=is_owner(request),
        public=request.app[PUBLIC_KEY], saving_paused=request.app[PERSIST_KEY].paused,
        ai_open=ai_open(request), **context)
    return web.Response(text=html, content_type="text/html", status=status)


def ai_open(request: web.Request) -> bool:
    """Whether this visitor could send an AI request now (setup and country).
    Pages use it so they never suggest AI works when it does not."""
    return not readiness(request.app[SETTINGS_KEY]()) and not region_refusal(request)


def is_owner(request: web.Request) -> bool:
    """Locally there is one user, the owner. In public mode, a signed-in owner."""
    config = request.app[PUBLIC_KEY]
    return config is None or config.session_valid(request.cookies.get(OWNER_COOKIE))


def message_page(request, title: str, message: str, status: int = 400,
                 back: str = "/research") -> web.Response:
    return render(request, "message.html", status=status, title=title,
                  message=message, back=back)


def integer(value, default: int | None = None) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if 0 <= number < 2**62 else default


def text_field(form, name: str, limit: int = 500) -> str:
    value = form.get(name, "")
    return value.strip()[:limit] if isinstance(value, str) else ""


def company_or_404(request, connection, run: int | None = None,
                   version: int | None = None) -> dict:
    context = research.load(connection, request.match_info["domain"], run, version)
    if context is None:
        raise web.HTTPNotFound(text="No saved research for that company, collection or version.")
    return context


def requested(request) -> tuple[int | None, int | None]:
    """(crawl run, saved version) from the query string. Bad values are an error,
    never silently replaced by the latest report."""
    found = []
    for name in ("run", "version"):
        raw = request.query.get(name)
        number = integer(raw)
        if raw is not None and number is None:
            raise web.HTTPNotFound(text=f"Not a valid {name} number.")
        found.append(number)
    return found[0], found[1]


def scope(context: dict) -> str:
    """The query string that keeps navigation on what is being viewed."""
    if context["version"] and not context["is_latest"]:
        return f"version={context['version']['id']}"
    return f"run={context['run']['id']}"


def company_url(domain: str, section: str, run: int | None = None) -> str:
    return f"/c/{quote(domain)}/{section}" + (f"?run={run}" if run else "")


# ---- pages ------------------------------------------------------------------

async def landing(request):
    return web.FileResponse(STATIC_DIR / "index.html")


async def dashboard(request):
    query = {k: request.query.get(k, "").strip()[:100]
             for k in ("q", "industry", "since", "until")}
    connection = connect(request)
    try:
        everything = research.companies(connection)
        attempts = [dict(r) for r in connection.execute(
            "SELECT * FROM collection_attempts WHERE status != 'saved' "
            "ORDER BY id DESC LIMIT 6")]
        totals = [
            ("Companies researched", len(everything)),
            ("Research versions", sum(c["versions"] for c in everything)),
            ("Company statements verified by you",
             sum(c["counts"].get("approved_by_you", 0) for c in everything)),
            ("Company statements needing review",
             sum(c["counts"].get("needs_review", 0) for c in everything)),
        ]
    finally:
        connection.close()
    return render(
        request, "dashboard.html", companies=research.search(everything, **{
            "text": query["q"], "industry": query["industry"],
            "since": query["since"], "until": query["until"]}),
        total=len(everything), totals=totals, attempts=attempts, query=query,
        industries=sorted({i for c in everything for i in c["industry"]}),
        prefill=request.query.get("url", "")[:500], **collection_limits(request))


async def company_page(request):
    section = request.match_info["section"]
    if section not in dict(SECTIONS):
        raise web.HTTPNotFound(text="No such page.")
    wanted = request.query.get("status", "")
    wanted = wanted if wanted in FILTERS else ""
    run, version = requested(request)
    connection = connect(request)
    try:
        context = company_or_404(request, connection, run, version)
        company_id, run_id = context["company"]["id"], context["run"]["id"]
        statements = research.all_statements(context)
        extra = {"report": context, "section": section, "wanted": wanted,
                 "filters": FILTERS, "scope": scope(context), "statements": statements,
                 "switcher": research.company_names(connection)}
        if section in ("overview", "evidence"):
            extra["pages"] = research.pages(connection, run_id)
        if section == "overview":
            extra["charts"] = [charts.verification_status(context), charts.coverage(context),
                               charts.page_types(extra["pages"])]
            extra["metrics"] = [
                ("Pages collected", len(extra["pages"])),
                ("Statements saved", len(statements)),
                ("Source quotes", len(research.sources_used(statements))),
                ("Verified by you",
                 sum(research.verification(c) == "verified" for c in statements)),
                ("Needs review",
                 sum(research.verification(c) == "needs_review" for c in statements)),
            ]
        if section == "evidence":
            extra["sources"] = research.sources_used(statements)
            extra["reviews"] = research.review_history(connection, [c["id"] for c in statements])
        if section == "business":
            extra["revenue_reason"] = charts.REVENUE_REASON
        if section == "insights":
            extra["gaps"] = research.gaps(context)
        if section == "competitors":
            domain = context["company"]["domain"]
            extra["competitors"] = competitors.listing(connection, domain)
            for rival in extra["competitors"]:
                rival["profile"] = research.load(connection, rival["domain"]) \
                    if rival["collected"] else None
            extra["leads"] = competitors.find_leads(connection, run_id)
            extra["collected"] = [c for c in extra["switcher"] if c["id"] != company_id]
        if section == "history":
            extra["analyses"] = research.history(connection, company_id)
            extra["runs"] = research.crawl_runs(connection, company_id)
    finally:
        connection.close()
    return render(request, f"{section}.html", **extra)


async def version_diff(request):
    old, new = integer(request.query.get("old")), integer(request.query.get("new"))
    connection = connect(request)
    try:
        context = company_or_404(request, connection)
        domain = context["company"]["domain"]
        if old is None or new is None or old == new:
            return message_page(request, "Choose two versions",
                                "Pick two different saved versions to compare.",
                                back=f"/c/{quote(domain)}/history")
        first = company_or_404(request, connection, version=old)
        second = company_or_404(request, connection, version=new)
        difference = research.compare_versions(first, second)
        switcher = research.company_names(connection)
    finally:
        connection.close()
    return render(request, "diff.html", report=context, section="history",
                  scope=scope(context), old=first, new=second, diff=difference,
                  switcher=switcher)


async def evidence_library(request):
    chosen = request.query.get("company", "")[:253]
    state = request.query.get("status", "")
    state = state if state in FILTERS else ""
    text = request.query.get("q", "").strip()[:100]
    page = max(1, integer(request.query.get("page"), 1))
    connection = connect(request)
    try:
        everything = research.library(connection)
        found = research.companies(connection)
        needle = text.casefold()
        matched = [
            c for c in everything
            if (not chosen or c["domain"] == chosen)
            and (not state or research.verification(c) == state)
            and (not needle or needle in c["statement"].casefold()
                 or any(needle in e["excerpt"].casefold() for e in c["evidence"]))]
        pages = max(1, -(-len(matched) // EVIDENCE_PAGE_SIZE))
        page = min(page, pages)
        shown = matched[(page - 1) * EVIDENCE_PAGE_SIZE:page * EVIDENCE_PAGE_SIZE]
        reviews = research.review_history(connection, [c["id"] for c in shown])
    finally:
        connection.close()
    query = {"company": chosen, "status": state, "q": text}
    return render(request, "library.html", shown=shown, matched=len(matched),
                  everything=everything, companies=found, query=query, page=page,
                  pages=pages, reviews=reviews, filters=FILTERS,
                  link=urlencode({k: v for k, v in query.items() if v}))


async def compare_page(request):
    wanted = [v for key in ("a", "b", "c", "d") if (v := request.query.get(key, "")[:253])]
    connection = connect(request)
    try:
        found = research.companies(connection)
        result, shown_charts, error, contexts = None, [], "", []
        if len(wanted) >= 2:
            contexts = [research.load(connection, domain) for domain in wanted]
            if len(set(wanted)) != len(wanted):
                error = "Choose different companies."
            elif any(c is None for c in contexts):
                error = "Every chosen company must be collected first."
            else:
                result = compare.compare(connection, contexts)
                shown_charts = [charts.comparison_coverage(contexts, result["labels"])]
        elif wanted:
            error = "Choose at least two companies."
    finally:
        connection.close()
    return render(request, "compare.html", companies=found, chosen=wanted, result=result,
                  error=error, charts=shown_charts)


async def reports_page(request):
    connection = connect(request)
    try:
        found = research.companies(connection)
        for company in found:
            company["version_list"] = research.versions(connection, company["id"])
        extra = {"companies": found, "analyses": research.history(connection),
                 "runs": research.crawl_runs(connection)}
    finally:
        connection.close()
    return render(request, "reports.html", **extra)


async def health(request):
    try:
        connection = connect(request)
        try:
            connection.execute("SELECT 1 FROM companies LIMIT 1").fetchall()
        finally:
            connection.close()
    except Exception:   # details belong in the server log, not the reply
        log.error("health check failed")
        return web.json_response({"status": "unavailable"}, status=503)
    return web.json_response({"status": "ok"})


async def switch_company(request):
    """Open the same section for another company (a plain GET form)."""
    domain = request.query.get("company", "")[:253]
    section = request.query.get("section", "overview")
    section = section if section in dict(SECTIONS) else "overview"
    connection = connect(request)
    try:
        found = connection.execute(
            "SELECT domain FROM companies WHERE domain = ?", (domain,)).fetchone()
    finally:
        connection.close()
    if not found:
        raise web.HTTPNotFound(text="No saved research for that company.")
    raise web.HTTPSeeOther(f"/c/{quote(found['domain'])}/{section}")


async def settings_page(request):
    """Shows configuration status only. The key is never read into the page."""
    settings = request.app[SETTINGS_KEY]()
    model = settings.gemini_model or DEFAULT_MODEL
    return render(
        request, "settings.html", key_present=bool(settings.gemini_api_key),
        confirmed=settings.free_tier_confirmed, model=shown_model(model),
        model_allowed=model in ALLOWED_FREE_MODELS, allowed=ALLOWED_FREE_MODELS,
        checked=FREE_TIER_CHECKED, env_path=str(ENV_FILE),
        db_path=str(request.get("db_path") or request.app[DB_KEY]),
        storage=storage_status(request), gemini_today=gemini_today(request),
        usage=request.app[QUOTA_KEY].usage() if request.app[QUOTA_KEY] else None)


def storage_status(request) -> dict:
    persister = request.app[PERSIST_KEY]
    if not persister.enabled:
        return {"kind": "local"}
    return {"kind": "turso", "paused": persister.paused,
            "last": persister.last_message or "No change saved since this start."}


def gemini_today(request) -> int:
    connection = connect(request)
    try:
        return gemini_requests_last_day(connection)
    finally:
        connection.close()


def collection_limits(request) -> dict:
    config = request.app[PUBLIC_KEY]
    if config is None or is_owner(request):
        return {"max_pages": MAX_PAGES, "max_extra": MAX_EXTRA_URLS}
    return {"max_pages": config.limits.max_pages, "max_extra": config.limits.max_extra_urls}


def visitor_of(request) -> str:
    return request.app[WORKSPACES_KEY].visitor_hash(client_ip(request))


def target_domain(url: str) -> str:
    host = urlsplit(url if "://" in url else f"https://{url}").hostname or ""
    return host.removeprefix("www.")


# ---- collection and analysis ---------------------------------------------

async def start_collection(request):
    form = await request.post()
    url = text_field(form, "url", 2000)
    extras = [line.strip() for line in text_field(form, "extra", 4000).splitlines()
              if line.strip()]
    max_pages = integer(form.get("max_pages"), 20)
    limits = collection_limits(request)
    if not url:
        return message_page(request, "Address needed", "Enter a company website address.")
    if len(extras) > limits["max_extra"]:
        return message_page(request, "Too many addresses",
                            f"Add at most {limits['max_extra']} extra pages.")
    policy = request.app[JOBS_KEY].collector_options.get("policy") or SafetyPolicy()
    for address in [url, *extras]:
        try:
            validate_url(address if "://" in address else f"https://{address}", policy)
        except FetchError:
            return message_page(
                request, "Address not allowed",
                f"{address} is not a public web address that BizLens can collect.")
    config, quota = request.app[PUBLIC_KEY], request.app[QUOTA_KEY]
    workspace, domain = workspace_of(request), target_domain(url)
    if config is not None:
        if request.app[JOBS_KEY].active:
            return message_page(request, "Another job is running",
                                "BizLens runs one job at a time for everyone. Try again in "
                                "a minute. Nothing was started.", 409)
        if request.app[WORKSPACES_KEY].size_mb(workspace) >= config.limits.workspace_mb:
            return message_page(request, "Workspace full",
                                "Your workspace has reached its size limit. Export what you "
                                "need; nothing was started.", 413)
        if reason := quota.collect_refusal(workspace, visitor_of(request), domain,
                                           is_owner(request)):
            return message_page(request, "Limit reached", f"{reason} Nothing was started.", 429)
    try:
        job = request.app[JOBS_KEY].collect(
            url, max(1, min(max_pages, limits["max_pages"])), extras,
            db_path=request.get("db_path"), workspace=workspace)
    except JobBusy as error:
        return message_page(request, "A job is running", str(error), 409)
    if quota is not None:
        quota.record("collect", workspace, visitor_of(request), domain)
        request.app[PERSIST_KEY].schedule("control", quota.path)
    raise web.HTTPSeeOther(f"/jobs/{job.id}")


def find_job(request):
    job = visible_job(request, request.app[JOBS_KEY].jobs.get(
        integer(request.match_info["job"], -1)))
    if job is None:
        raise web.HTTPNotFound(
            text="That job is no longer tracked. Saved results are under Reports.")
    return job


async def job_page(request):
    return render(request, "job.html", job=find_job(request).snapshot())


async def job_cancel(request):
    job = find_job(request)
    if not request.app[JOBS_KEY].cancel(job):
        return message_page(request, "Cannot cancel",
                            "Only a running website collection can be cancelled.",
                            back=f"/jobs/{job.id}")
    raise web.HTTPSeeOther(f"/jobs/{job.id}")


async def job_status(request):
    return web.json_response(find_job(request).snapshot(),
                             headers={"Cache-Control": "no-store"})


def payload_hash(request_parts) -> str:
    return hashlib.sha256((request_parts[0] + request_parts[1]).encode()).hexdigest()


def build_preview(connection, run_id: int, step: str) -> dict:
    pages, claim_count = [], 0
    if step == "profile":
        pages, parts = service.profile_request(connection, run_id)
    else:
        _, claims, parts = service.reasoned_request(connection, run_id, step)
        claim_count = len(claims)
    return {"pages": pages, "claim_count": claim_count, "system": parts[0],
            "prompt": parts[1], "hash": payload_hash(parts),
            "characters": len(parts[0]) + len(parts[1])}


def region_refusal(request) -> str:
    """Public mode: Gemini's free tier only where Google offers it and never in
    the EEA, Switzerland or the UK (Gemini API terms). Unknown places are refused."""
    if request.app[PUBLIC_KEY] is None or ai_allowed(visitor_country(request)):
        return ""
    return ("AI analysis is only offered where Google's free Gemini service may be "
            "used. It is not available in the EEA, Switzerland, the UK or where your "
            "location is unknown. You can still collect, read, compare and export.")


def already_analyzed(connection, run_id: int, step: str) -> bool:
    """A saved result for this collection and step exists (visitors re-send nothing)."""
    found = analysis_store.latest(connection, run_id, step)
    return found is not None and found["status"] == "saved"


def readiness(settings) -> list[str]:
    problems = []
    if not settings.gemini_api_key:
        problems.append("No GEMINI_API_KEY is set in .env.")
    if not settings.free_tier_confirmed:
        problems.append("GEMINI_FREE_TIER_CONFIRMED is not set to yes in .env.")
    if settings.gemini_model and settings.gemini_model not in ALLOWED_FREE_MODELS:
        problems.append("GEMINI_MODEL is not on the free-tier list.")
    return problems


def issue_nonce(request, payload: str) -> str:
    """A single-use ticket tying one confirmation to one previewed request."""
    nonces = request.app[NONCES_KEY]
    nonce = secrets.token_urlsafe(18)
    nonces[nonce] = payload
    while len(nonces) > MAX_NONCES:
        del nonces[next(iter(nonces))]
    return nonce


async def analyze_preview(request):
    """Builds and shows the request. Nothing is sent from this page."""
    step = request.query.get("step", "profile")
    if step not in STEPS:
        raise web.HTTPNotFound(text="No such step.")
    run, version = requested(request)
    connection = connect(request)
    try:
        context = company_or_404(request, connection, run, version)
        switcher = research.company_names(connection)
        try:
            preview, error = build_preview(connection, context["run"]["id"], step), ""
        except ProviderError as problem:
            preview, error = None, str(problem)
    finally:
        connection.close()
    settings = request.app[SETTINGS_KEY]()
    problems = readiness(settings)
    if problems and request.app[PUBLIC_KEY] is not None and not is_owner(request):
        problems = ["AI analysis is currently unavailable on this public demo."]
    if not problems and (reason := region_refusal(request)):
        problems = [reason]
    if preview and not problems:
        preview["nonce"] = issue_nonce(request, preview["hash"])
    return render(request, "analyze.html", report=context, section="analyze",
                  scope=scope(context), switcher=switcher,
                  step=step, steps=STEPS, preview=preview, error=error,
                  problems=problems, model=shown_model(settings.gemini_model))


async def analyze_start(request):
    """The only route that can lead to a Gemini request."""
    form = await request.post()
    step = text_field(form, "step", 20)
    connection = connect(request)
    try:
        context = company_or_404(request, connection, integer(form.get("run")))
        domain, run_id = context["company"]["domain"], context["run"]["id"]
        back = f"/c/{quote(domain)}/analyze?step={quote(step)}&run={run_id}"
        if step not in STEPS:
            raise web.HTTPNotFound(text="No such step.")
        if form.get("consent") != "send-one-request":
            return message_page(request, "Confirmation needed",
                                "Tick the confirmation box. Nothing was sent.", back=back)
        public = request.app[PUBLIC_KEY] is not None
        if public and form.get("eligible") != "yes":
            return message_page(request, "Confirmation needed",
                                "Confirm that you are 18 or older and not in the EEA, "
                                "Switzerland or the UK. Nothing was sent.", back=back)
        if reason := region_refusal(request):
            return message_page(request, "AI analysis is not available here",
                                f"{reason} Nothing was sent.", 403, back)
        if problems := readiness(request.app[SETTINGS_KEY]()):
            if public and not is_owner(request):
                problems = ["AI analysis is currently unavailable on this public demo."]
            return message_page(request, "Gemini is not set up",
                                " ".join(problems) + " Nothing was sent.", back=back)
        if public and not is_owner(request) and already_analyzed(connection, run_id, step):
            return message_page(request, "Already analyzed",
                                "This collection already has a saved result for this step. "
                                "Collect a new version to analyze again. Nothing was sent.",
                                409, back)
        try:
            preview = build_preview(connection, run_id, step)
        except ProviderError as problem:
            return message_page(request, "Cannot analyze", str(problem), back=back)
    finally:
        connection.close()
    if not hmac.compare_digest(text_field(form, "payload", 64).encode(),
                               preview["hash"].encode()):
        return message_page(request, "The request changed",
                            "Review the new preview first. Nothing was sent.", back=back)
    nonces, nonce = request.app[NONCES_KEY], text_field(form, "nonce", 64)
    if nonces.get(nonce) != preview["hash"]:
        return message_page(
            request, "Already used or expired",
            "This confirmation was already used. Open the preview again to send "
            "another request. Nothing was sent now.", 409, back)
    if request.app[JOBS_KEY].active:
        return message_page(request, "A job is running",
                            "Wait for it to finish. Nothing was sent.", 409, back)
    quota = request.app[QUOTA_KEY]
    if quota is not None and (reason := quota.ai_refusal(
            workspace_of(request), visitor_of(request), is_owner(request))):
        return message_page(request, "AI limit reached", f"{reason} Nothing was sent.",
                            429, back)
    del nonces[nonce]
    try:
        job = request.app[JOBS_KEY].analyze(domain, run_id, step,
                                            db_path=request.get("db_path"),
                                            workspace=workspace_of(request))
    except JobBusy as error:
        return message_page(request, "Not started", str(error), 409, back)
    if quota is not None:
        # Counted when sent, so failed and refused requests use the allowance too.
        quota.record("gemini", workspace_of(request), visitor_of(request), domain)
        request.app[PERSIST_KEY].schedule("control", quota.path)
    raise web.HTTPSeeOther(f"/jobs/{job.id}")


# ---- user decisions -------------------------------------------------------

async def review(request):
    form = await request.post()
    claim_id, decision = integer(form.get("claim")), form.get("decision")
    back = text_field(form, "back", 300)
    # Local report and evidence pages only; no header injection or other hosts.
    if (not back.startswith(("/c/", "/evidence")) or "\\" in back
            or any(ord(char) < 32 for char in back)):
        back = "/research"
    choices = {"approve": True, "reject": False, "clear": None}
    if claim_id is None or decision not in choices:
        return message_page(request, "Invalid review", "Nothing was changed.")
    connection = connect(request)
    try:
        service.review_claim(connection, claim_id, choices[decision],
                             text_field(form, "note", 500))
    except ProviderError as error:
        return message_page(request, "Not changed", str(error), back=back)
    finally:
        connection.close()
    raise web.HTTPSeeOther(f"{back}#claim-{claim_id}")


async def competitor_add(request):
    form = await request.post()
    connection = connect(request)
    try:
        context = company_or_404(request, connection, integer(form.get("run")))
        domain = context["company"]["domain"]
        back = company_url(domain, "competitors", context["run"]["id"])
        lead = None
        if (number := integer(form.get("lead"))) is not None:
            leads = competitors.find_leads(connection, context["run"]["id"])
            if not 1 <= number <= len(leads):
                return message_page(request, "Lead not found", "Reload the page.", back=back)
            lead = leads[number - 1]
        try:
            competitors.add(connection, domain, text_field(form, "name", 120),
                            text_field(form, "url", 500) or None, lead)
        except ProviderError as error:
            return message_page(request, "Not added", str(error), back=back)
    finally:
        connection.close()
    raise web.HTTPSeeOther(back)


async def competitor_status(request):
    form = await request.post()
    action = form.get("action")
    domain = request.match_info["domain"]
    back = company_url(domain, "competitors")
    if action not in ("confirm", "reject"):
        return message_page(request, "Invalid action", "Nothing was changed.", back=back)
    connection = connect(request)
    try:
        competitors.change(connection, domain, text_field(form, "name", 120), action)
    except ProviderError as error:
        return message_page(request, "Not changed", str(error), back=back)
    finally:
        connection.close()
    raise web.HTTPSeeOther(back)


async def export_report(request):
    domain, form = request.match_info["domain"], request.match_info["format"]
    run, version = requested(request)
    connection = connect(request)
    try:
        context = company_or_404(request, connection, run, version)
        if form == "json":
            body, kind = export.to_json(connection, context).encode(), "application/json"
        elif form == "csv.zip":
            body, kind = export.to_csv_zip(connection, context), "application/zip"
        else:
            body = request.app[TEMPLATES_KEY].get_template("export.html").render(
                **export.report_model(connection, context)).encode()
            kind = "text/html"
    finally:
        connection.close()
    # The domain comes from the database, but keep the filename strictly simple.
    safe = "".join(c if c.isalnum() or c in ".-" else "-" for c in domain)
    number = f"-v{context['version']['number']}" if context["version"] else ""
    disposition = "inline" if form == "html" and "print" in request.query else "attachment"
    response = web.Response(body=body, content_type=kind, headers={
        "Content-Disposition": f'{disposition}; filename="bizlens-{safe}{number}.{form}"'})
    if form != "csv.zip":
        response.enable_compression()
    return response


async def plotly_js(request):
    return web.FileResponse(PLOTLY_JS, headers={"Cache-Control": "max-age=86400"})


@web.middleware
async def error_pages(request, handler):
    """Friendly errors that never expose tracebacks or internal details."""
    try:
        response = await handler(request)
    except web.HTTPNotFound as error:
        if request.path.startswith(("/static/", "/vendor/")):
            raise
        message = error.text if error.text and error.text != "404: Not Found" \
            else "That page does not exist."
        return message_page(request, "Not found", message, 404)
    except web.HTTPException:
        raise
    except db.DatabaseError as error:
        log.error("database problem on %s", request.path)
        detail = "" if request.app[PUBLIC_KEY] else f": {error}"
        return web.Response(status=503, text=f"Database problem{detail}")
    except Exception as error:
        # The type and route only: messages could contain page or request content.
        log.error("%s on %s %s", type(error).__name__, request.method,
                  request.match_info.route.resource.canonical
                  if request.match_info.route.resource else "?")
        return web.Response(status=500, text="Something went wrong. Your saved research "
                                             "was not changed by this error.")
    if isinstance(response, web.Response) and response.content_type == "text/html":
        response.enable_compression()
    return response


# ---- public mode: workspaces, owner sign-in and saving copies -------------

def owner_only(request: web.Request) -> bool:
    return request.method == "GET" and request.path == "/settings"


@web.middleware
async def public_rules(request, handler):
    """Picks the visitor's private workspace, keeps Settings for the owner,
    refuses changes while saving is paused and saves a copy after each change."""
    app, new_cookie = request.app, None
    workspaces = app[WORKSPACES_KEY]
    changes = request.method == "POST" and not request.path.startswith("/owner")
    # The network diagnostic is read-only: no workspace is opened or marked used.
    if workspaces is not None and request.path != diagnostic.PATH \
            and not request.path.startswith(("/static/", "/vendor/")):
        workspace = workspaces.verify(request.cookies.get(workspace_cookies.COOKIE))
        if workspace is None:
            workspace = new_cookie = Workspaces.new_id()
        request["workspace"] = workspace
        # Remembered before the file is opened, so retention never deletes a
        # workspace that a visitor is using right now.
        used_today = not new_cookie and workspaces.mark_used(workspace)
        if changes and not app[PERSIST_KEY].paused:
            try:
                request["db_path"] = str(await workspaces.write_path(workspace))
            except turso.TursoError as error:
                return message_page(request, "Saving is paused",
                                    f"{error} Nothing was changed or charged.", 503)
        elif new_cookie:
            request["db_path"] = str(workspaces.template)
        else:
            request["db_path"] = str(await workspaces.read_path(workspace))
        quota = app[QUOTA_KEY]
        if (used_today or (new_cookie and changes)) and (changes or workspaces.has_data(
                workspace)) and quota.touch(workspace):
            app[PERSIST_KEY].schedule("control", quota.path)
    if owner_only(request) and not is_owner(request):
        return message_page(request, "Owner only",
                            "Settings are only for the owner of this site.", 403, back="/owner")
    if changes and (reason := app[PERSIST_KEY].paused):
        return message_page(request, "Saving is paused",
                            f"{reason} Nothing was changed or charged.", 503)

    def finish(response):
        if new_cookie:
            response.set_cookie(
                workspace_cookies.COOKIE, workspaces.sign(new_cookie),
                max_age=workspace_cookies.COOKIE_SECONDS, httponly=True,
                secure=app[HTTPS_KEY], samesite="Lax", path="/")
        if changes and response.status < 400:
            if workspaces is not None:
                app[PERSIST_KEY].schedule(Workspaces.name(request["workspace"]),
                                          request["db_path"])
            else:
                app[PERSIST_KEY].schedule()
        return response
    try:
        response = await handler(request)
    except web.HTTPException as error:
        if error.status < 400:
            finish(error)
        raise
    return finish(response)


async def owner_page(request):
    if request.app[PUBLIC_KEY] is None:
        raise web.HTTPSeeOther("/research")
    return render(request, "owner.html", signed_in=is_owner(request))


async def owner_sign_in(request):
    config = request.app[PUBLIC_KEY]
    if config is None:
        raise web.HTTPSeeOther("/research")
    limiter, ip = request.app[LIMITER_KEY], client_ip(request)
    if not (limiter.allow(f"signin:{ip}", 5, 900) and limiter.allow("signin", 20, 3600)):
        return message_page(request, "Too many attempts", "Try again later.", 429, "/owner")
    form = await request.post()
    if not config.code_matches(text_field(form, "code", 500)):
        return message_page(request, "Not signed in", "That code is not correct.", 403, "/owner")
    response = web.HTTPSeeOther("/settings")
    response.set_cookie(OWNER_COOKIE, config.session_value(), max_age=SESSION_SECONDS,
                        httponly=True, secure=request.app[HTTPS_KEY], samesite="Strict",
                        path="/")
    raise response


async def owner_sign_out(request):
    response = web.HTTPSeeOther("/")
    response.del_cookie(OWNER_COOKIE, path="/")
    raise response


async def network_page(request):
    """Owner-only description of this request's proxy headers (see web/diagnostic.py)."""
    if request.app[PUBLIC_KEY] is None:
        raise web.HTTPNotFound()
    if not is_owner(request):
        return message_page(request, "Owner only",
                            "This page is only for the owner of this site.", 403, back="/owner")
    forged = request.query.get("forged") == "1"
    return render(request, "network.html", net=diagnostic.report(request, forged))


async def guide_page(request):
    return render(request, "guide.html")


async def privacy_page(request):
    country = visitor_country(request) if request.app[PUBLIC_KEY] else ""
    return render(request, "privacy.html", country=country,
                  ai_here=bool(country) and ai_allowed(country),
                  geo=request.app.get(GEO_KEY) is not None,
                  signed_front=request.app.get(PROXY_KEY) is not None)


def load_country_table(path: str):
    """The DB-IP country table, or None (then AI requests are refused)."""
    if not path:
        return None
    try:
        table = geoip.CountryTable.load(path)
    except (OSError, ValueError) as error:
        log.error("Country table unusable (%s); AI analysis is refused.",
                  type(error).__name__)
        return None
    log.info("Country table: %s ranges from %s", len(table), table.meta.get("source"))
    return table


RETENTION_FIRST_SECONDS = 600          # first check ten minutes after start
RETENTION_EVERY_SECONDS = 6 * 3600


async def run_retention(app: web.Application) -> list[str]:
    """Delete visitor workspaces unused for the retention period (public mode).

    Never touches a workspace with a running job or changes not yet saved, the
    shared limits file or the owner's database (they never match a workspace)."""
    workspaces, quota, persister = app[WORKSPACES_KEY], app[QUOTA_KEY], app[PERSIST_KEY]
    if workspaces is None or persister.paused:
        return []
    active = app[JOBS_KEY].active
    keep = {name[2:] for name in persister.pending() if name.startswith("w-")}
    if active is not None and active.workspace:
        keep.add(active.workspace)
    try:
        deleted = await workspaces.cleanup(quota, quota.limits.retention_days,
                                           keep=frozenset(keep))
    except turso.TursoError as error:
        log.warning("retention stopped: %s", error)
        return []
    if quota.prune_events() or deleted:
        persister.schedule("control", quota.path)
    return deleted


async def retention_task(app: web.Application):
    async def loop():
        await asyncio.sleep(RETENTION_FIRST_SECONDS)
        while True:
            try:
                await run_retention(app)
            except Exception as error:   # never stop the site over cleanup
                log.error("retention failed: %s", type(error).__name__)
            await asyncio.sleep(RETENTION_EVERY_SECONDS)
    task = asyncio.create_task(loop())
    yield
    task.cancel()


def create_app(
    db_path: str | Path = db.DEFAULT_DB,
    *,
    provider_factory=None,
    settings_loader=load_settings,
    collector_options: dict | None = None,   # tests only
    public: PublicConfig | None = None,
    snapshots: turso.SnapshotStore | None = None,
    https: bool = False,
    workspaces_root: str | Path | None = None,
) -> web.Application:
    """Local mode uses `db_path`. Public mode keeps each visitor's research in its
    own file under `workspaces_root` and never opens `db_path`."""
    def default_provider():
        settings = settings_loader()
        return make_provider(settings, check_model(settings.gemini_model or DEFAULT_MODEL))

    app = web.Application(middlewares=[error_pages, protect, public_rules],
                          client_max_size=64 * 1024)
    app[NONCES_KEY] = {}
    app[PUBLIC_KEY] = public
    app[LIMITER_KEY] = RateLimiter()
    app[HTTPS_KEY] = https
    app[WORKSPACES_KEY] = app[QUOTA_KEY] = None
    if public is not None:
        root = Path(workspaces_root or Path(db_path).parent / "workspaces")
        app[WORKSPACES_KEY] = Workspaces(root, public.secret, snapshots)
        control = root / "control.db"
        if snapshots is not None and "control" not in snapshots.base_ids:
            # Shared limits come back from Turso first, so a restart cannot reset
            # them. An existing local file is kept and saving is paused instead.
            # If Turso cannot be reached (down, archived, token revoked), the site
            # still starts so visitors see why, but refuses every change.
            try:
                log.info("limits: %s", snapshots.restore(control, "control"))
            except turso.TursoError as error:
                snapshots.paused = (f"Storage is unavailable ({error}). Research "
                                    "cannot be changed until it is back.")
                log.error("Turso restore failed at start; changes are refused.")
        app[QUOTA_KEY] = Quota(control, public.limits)
        app[HOSTS_KEY] = frozenset({public.host})
        app[HOPS_KEY] = public.forwarded_hops
        app[INGRESS_KEY] = public.cloudflare_ingress
        app[GEO_KEY] = load_country_table(public.geoip_path)
        if public.proxy_secret:
            app[PROXY_KEY] = signed.Verifier(public.proxy_secret, public.host,
                                             public.backend_hosts)
            app[REQUEST_LIMIT_KEY] = (public.limits.requests_per_visitor_minute,
                                      public.limits.requests_per_minute, RateLimiter())
        db_path = app[WORKSPACES_KEY].template      # never the owner's database
        app[PERSIST_KEY] = Persister(snapshots)
    else:
        app[PERSIST_KEY] = Persister(snapshots, db_path)
    app[CSRF_KEY] = public.csrf_token() if public is not None else new_token()
    app[DB_KEY] = str(db_path)
    app[TEMPLATES_KEY] = templates()
    app[SETTINGS_KEY] = settings_loader
    app[JOBS_KEY] = JobManager(str(db_path), provider_factory or default_provider,
                               collector_options)

    def job_ended(job):
        if public is None:
            app[PERSIST_KEY].schedule()
        elif job.workspace:
            app[PERSIST_KEY].schedule(Workspaces.name(job.workspace), job.db_path)

    def quota_used_up():
        if app[QUOTA_KEY] is not None:
            app[QUOTA_KEY].pause_ai("Google reported that the free quota is used up.")
            app[PERSIST_KEY].schedule("control", app[QUOTA_KEY].path)
    app[JOBS_KEY].on_change = job_ended
    app[JOBS_KEY].on_quota = quota_used_up

    get, post = app.router.add_get, app.router.add_post
    get("/", landing)
    get("/research", dashboard)
    get("/compare", compare_page)
    get("/evidence", evidence_library)
    get("/healthz", health)
    get("/guide", guide_page)
    get("/privacy", privacy_page)
    get("/owner", owner_page)
    post("/owner", owner_sign_in)
    post("/owner/sign-out", owner_sign_out)
    get(diagnostic.PATH, network_page)
    get("/switch", switch_company)
    get("/c/{domain}/diff", version_diff)
    post("/jobs/{job:\\d+}/cancel", job_cancel)
    get("/reports", reports_page)
    get("/settings", settings_page)
    get("/jobs/{job:\\d+}", job_page)
    get("/jobs/{job:\\d+}/status", job_status)
    post("/collect", start_collection)
    post("/review", review)
    get("/c/{domain}/analyze", analyze_preview)
    post("/c/{domain}/analyze", analyze_start)
    post("/c/{domain}/competitors", competitor_add)
    post("/c/{domain}/competitors/status", competitor_status)
    get("/c/{domain}/{section}", company_page)
    get("/export/{domain}.{format:json|csv\\.zip|html}", export_report)
    get("/vendor/plotly.min.js", plotly_js)
    app.router.add_static("/static/", STATIC_DIR)
    app.on_response_prepare.append(add_security_headers)

    if public is not None:
        app.cleanup_ctx.append(retention_task)

    async def close_jobs(application):
        await application[JOBS_KEY].close()
        await application[PERSIST_KEY].flush()
    app.on_shutdown.append(close_jobs)
    return app


def main() -> None:
    environment = os.environ
    parser = argparse.ArgumentParser(description="Run the BizLens AI web app.")
    parser.add_argument("--host", default="127.0.0.1", choices=sorted(LOCAL_HOSTS),
                        help="local addresses only; public hosting uses BIZLENS_PUBLIC_HOST")
    parser.add_argument("--port", type=int,
                        default=int(environment.get("BIZLENS_PORT", "8000")))
    parser.add_argument("--db", default=environment.get("BIZLENS_DB", str(db.DEFAULT_DB)))
    args = parser.parse_args()
    level = environment.get("BIZLENS_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=level if level in ("DEBUG", "INFO", "WARNING", "ERROR") else "INFO",
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Library request logs could include page content, so keep them quiet.
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "google_genai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    try:
        public = PublicConfig.from_environment(environment)
        snapshots = turso.store_from_environment(environment)
    except (ValueError, turso.TursoError) as error:
        sys.exit(f"Cannot start: {error}")
    if public is None and environment.get("BIZLENS_REQUIRE_PUBLIC") == "1":
        # The container image: local mode would bind 127.0.0.1 (unreachable) and
        # has no visitor isolation, so it must never serve a hosted site.
        sys.exit("Cannot start: BIZLENS_PUBLIC_HOST is not set. Hosted containers "
                 "run only in public mode, on 0.0.0.0 and PORT. Add it (with "
                 "BIZLENS_OWNER_CODE and BIZLENS_SECRET_KEY) in the host's settings.")
    host, port = args.host, args.port
    if public is not None:
        # The platform's proxy reaches the app on all interfaces, on its PORT.
        host, port = "0.0.0.0", int(environment.get("PORT", args.port))
        if snapshots is None:
            log.warning("Public mode without Turso: research is lost on every restart.")
        if not public.proxy_secret and not public.geoip_path:
            log.warning("No country source (BIZLENS_GEOIP): AI analysis is refused "
                        "for everyone.")
        if not (public.proxy_secret or public.forwarded_hops or public.cloudflare_ingress):
            log.warning("BIZLENS_PROXY_HOPS is 0: visitor addresses are the socket "
                        "address, so per-visitor limits act site-wide and countries "
                        "are unknown. Set it after checking the forwarded headers.")
    if public is not None:
        root = Path(environment.get("BIZLENS_WORKSPACES", Path(args.db).parent / "workspaces"))
        if snapshots is not None and root.exists() and any(root.glob("*.db")):
            # Render starts with an empty disk. Old local files could not be matched
            # to their Turso copies safely, so refuse rather than risk replacing one.
            sys.exit(f"Cannot start: {root} already holds databases. Public mode with "
                     "Turso expects an empty folder (use a new BIZLENS_WORKSPACES).")
        try:
            app = create_app(args.db, public=public, snapshots=snapshots, https=True,
                             workspaces_root=root)
        except turso.TursoError as error:
            sys.exit(f"Cannot start: the Turso restore failed: {error}")
        web.run_app(app, host=host, port=port, access_log=None)
        return
    if snapshots is not None:
        try:
            log.info("%s", snapshots.restore(Path(args.db)))
        except turso.TursoError as error:
            # Starting empty could later replace the real copy, so stop instead.
            sys.exit(f"Cannot start: the Turso restore failed: {error}")

    # Upgrade (with a backup) and check before serving, so problems stop startup.
    try:
        connection = db.connect(args.db)
        try:
            problems = db.check(connection)
        finally:
            connection.close()
    except db.DatabaseError as error:
        sys.exit(f"Cannot start: {error}")
    if problems:
        sys.exit(f"Cannot start, the database failed checks: {'; '.join(problems)}. "
                 "See the restore guide in docs/OPERATIONS.md.")
    if interrupted := mark_interrupted(args.db):
        log.warning("%s earlier collection(s) were interrupted", interrupted)
    app = create_app(args.db, snapshots=snapshots)
    web.run_app(app, host=host, port=port, access_log=None)


if __name__ == "__main__":
    sys.exit(main())
