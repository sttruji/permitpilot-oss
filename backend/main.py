"""PermitPilot FastAPI application entry point."""

from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from sqlalchemy import text

from app.api.v1 import v1_router
from app.core.config import settings
from app.models import (  # noqa: F401 — ensure create_all sees all models
    BuilderDraft,
    BuilderProject,
    BuilderProjectShare,
    BuilderSlotAssignment,
    BuilderSlotFile,
    ComplimentaryScanRedemption,
    OnboardingResponse,
    RefreshToken,
    Review,
    ScanCredit,
    User,
)
from app.core.observability import (
    configure_logging,
    init_sentry,
    request_id_var,
)
from app.core.rate_limit import limiter
from app.core.storage import ensure_dirs
from app.db import Base, engine

# Structured logging + optional Sentry. Both no-op unless explicitly configured.
configure_logging()
init_sentry()


# ── app factory ───────────────────────────────────────────────────────────────

app = FastAPI(
    title="PermitPilot API",
    version="0.1.0",
    description="Pre-submission permit packet readiness review for San José ADU projects.",
    docs_url=None if settings.hide_docs else "/docs",
    redoc_url=None if settings.hide_docs else "/redoc",
    openapi_url=None if settings.hide_docs else "/openapi.json",
)

# ── rate limiting ─────────────────────────────────────────────────────────────
app.state.limiter = limiter
async def _rate_limit_handler(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, RateLimitExceeded):
        return JSONResponse({"error": "Rate limit exceeded"}, status_code=429)
    # Redis ConnectionError or other limiter backend failure — log and fail open.
    logging.getLogger(__name__).warning("[rate-limit] limiter backend error: %s", exc)
    return JSONResponse({"error": "Service temporarily unavailable"}, status_code=503)

app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)
app.add_middleware(SlowAPIMiddleware)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Trusted hosts ─────────────────────────────────────────────────────────────
# Defeats Host header injection (cache poisoning, password-reset spoofing).
# Dev keeps "*" so localhost / 127.0.0.1 / *.ngrok all work; prod env sets
# allowed_hosts to the real domain list.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)


# ── HTTPS redirect ────────────────────────────────────────────────────────────
@app.middleware("http")
async def enforce_https(request: Request, call_next) -> Response:
    """
    301 redirect to HTTPS when force_https=True. Respects X-Forwarded-Proto
    so we work behind reverse proxies / Cloud Run / CDN (the proxy terminates
    TLS and forwards the original scheme via the header).

    /health is exempt — load balancer health checks usually hit it on HTTP.
    """
    if not settings.force_https or request.url.path == "/health":
        return await call_next(request)

    proto = (
        request.headers.get("x-forwarded-proto")
        or request.url.scheme
    ).lower()
    if proto == "https":
        return await call_next(request)

    https_url = request.url.replace(scheme="https")
    return RedirectResponse(url=str(https_url), status_code=301)

# ── Request ID ────────────────────────────────────────────────────────────────
@app.middleware("http")
async def attach_request_id(request: Request, call_next) -> Response:
    """
    Stamp every request with a short id, propagate via contextvar so all logs
    in the request share it, and echo it back on `X-Request-Id`.
    Honour an inbound `X-Request-Id` so we can trace through reverse proxies.
    """
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    token = request_id_var.set(rid)
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    response.headers["X-Request-Id"] = rid
    return response


# ── Request body size cap ─────────────────────────────────────────────────────
_MAX_REQUEST_BODY_BYTES = settings.max_request_body_mb * 1024 * 1024


@app.middleware("http")
async def enforce_body_size(request: Request, call_next) -> Response:
    """
    Fast-reject oversize requests by Content-Length so we never even start
    parsing a 5GB upload. The streaming chunked reader in core/storage
    enforces the same cap as a backstop against lying headers (chunked
    transfer encoding), so this is the first of two defences.

    In prod, the reverse proxy / Cloud Run should *also* enforce a hard
    body limit — this middleware is the application-layer backstop.
    """
    cl = request.headers.get("content-length")
    if cl is not None:
        try:
            if int(cl) > _MAX_REQUEST_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={
                        "detail": f"Request body exceeds the {settings.max_request_body_mb} MB limit.",
                    },
                )
        except ValueError:
            pass  # malformed Content-Length, let the framework handle it
    return await call_next(request)


# ── Security headers ──────────────────────────────────────────────────────────
@app.middleware("http")
async def add_security_headers(request: Request, call_next) -> Response:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
    # Only send HSTS over real HTTPS (not localhost)
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    # Narrow CSP — API only serves JSON, so this is restrictive
    response.headers["Content-Security-Policy"] = "default-src 'none'"
    return response

# ── Routes ────────────────────────────────────────────────────────────────────
app.include_router(v1_router)


# ── Lifecycle ─────────────────────────────────────────────────────────────────
# Additive column migrations, applied on every boot.
#
# `Base.metadata.create_all` creates missing TABLES but never adds columns to
# tables that already exist, so any new column needs an entry here or prod
# starts 500ing on the first query that selects it. Keep these additive and
# nullable (or defaulted) — this runs against a live database with no
# transactional rollback story.
_ADDITIVE_COLUMNS: dict[str, list[tuple[str, str]]] = {
    # builder_drafts gained the authenticated identity behind an acceptance
    # on 2026-08-18. `accepted_by` was already there and is a typed label;
    # this is who was actually signed in when it was clicked.
    "builder_drafts": [
        ("accepted_by_user_id", "VARCHAR(36)"),
    ],
    # Invite expiry, 2026-08-18. Both nullable: an existing share with no
    # expires_at simply never expires, which is the pre-change behaviour.
    # Assignment completion, 2026-08-18.
    "builder_slot_assignments": [
        ("completed_at", "TIMESTAMP"),
        ("completed_by_user_id", "VARCHAR(36)"),
    ],
    # One document can satisfy several requirements, 2026-08-26. `source`
    # distinguishes a person saying so from a classifier proposing it; NULL is
    # every row written before, all of which were user-chosen.
    "builder_slot_files": [
        ("source", "VARCHAR(16)"),
        ("dismissed_at", "TIMESTAMP"),
    ],
    "builder_project_shares": [
        ("expires_at", "TIMESTAMP"),
        ("first_accessed_at", "TIMESTAMP"),
    ],
    # A user-typed project name, 2026-08-23, so saved projects are
    # distinguishable on the dashboard. Nullable: existing projects have no
    # name and fall back to their site address, which is derived on read.
    "builder_projects": [
        ("name", "VARCHAR(200)"),
    ],
    "users": [
        ("stripe_customer_id", "VARCHAR(255)"),
        ("stripe_subscription_id", "VARCHAR(255)"),
        ("subscription_tier", "VARCHAR(50)"),
        ("subscription_status", "VARCHAR(50)"),
        ("scans_remaining", "INTEGER NOT NULL DEFAULT 0"),
        ("period_end", "DATETIME"),
        ("failed_login_count", "INTEGER NOT NULL DEFAULT 0"),
        ("locked_until", "DATETIME"),
        ("email_verify_token", "VARCHAR(64)"),
        ("email_verify_sent_at", "DATETIME"),
        ("password_reset_token", "VARCHAR(64)"),
        ("password_reset_sent_at", "DATETIME"),
        # Jurisdiction expansion (2026-07-28) — the user's saved default,
        # prefilled into the new-review form.
        ("default_jurisdiction", "VARCHAR(50)"),
        # Acquisition attribution (2026-07-31). Captured client-side on the
        # first page of the session and posted with the signup. Nullable and
        # free-text because it is diagnostic only — nothing branches on it, so
        # a missing or malformed value must never block account creation.
        ("attribution", "VARCHAR(120)"),
        ("attribution_landing", "VARCHAR(255)"),
    ],
    "reviews": [
        # Nullable on purpose: reviews created before this column existed are
        # San José by definition, and the pipeline backfills NULL via
        # LEGACY_DEFAULT_JURISDICTION rather than requiring a data migration.
        ("jurisdiction", "VARCHAR(50)"),
        # Set when the review was launched from a builder project, so the
        # project can show its own scan history. 2026-08-21.
        ("builder_project_id", "VARCHAR(36)"),
    ],
}


async def _migrate(conn) -> None:
    """
    Idempotent additive column migrations for SQLite AND Postgres.

    Previously SQLite-only, which was survivable while every new column landed
    on a table that create_all happened to be creating fresh. It stopped being
    survivable once `reviews` gained a column: Railway runs Postgres against a
    table that already exists.

    SQLite can't do `ADD COLUMN IF NOT EXISTS`, so it gets a PRAGMA existence
    check; Postgres does support it, so it gets the one-shot form.
    """
    is_sqlite = settings.database_url.startswith("sqlite")

    for table, columns in _ADDITIVE_COLUMNS.items():
        if is_sqlite:
            result = await conn.execute(text(f"PRAGMA table_info({table})"))
            existing = {row[1] for row in result.fetchall()}
            for col, col_type in columns:
                if col not in existing:
                    await conn.execute(
                        text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                    )
        else:
            for col, col_type in columns:
                # DATETIME isn't a Postgres type name; map it on the way out.
                pg_type = col_type.replace("DATETIME", "TIMESTAMP")
                await conn.execute(
                    text(
                        f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {pg_type}"
                    )
                )


def _audit_security_config() -> None:
    """
    Run on startup. Refuses to boot in production with weak secrets so a
    misconfigured deploy fails loudly instead of shipping with a public JWT
    signing key. Logs warnings (not errors) for prod-recommended toggles
    that are still off.
    """
    log = logging.getLogger(__name__)
    if settings.dev_mode:
        # Dev mode is permissive on purpose; nothing to audit.
        return

    errors: list[str] = []
    warnings: list[str] = []

    # Secret key — refuse to boot if still the default or obviously weak.
    if settings.secret_key.startswith("change-me") or len(settings.secret_key) < 32:
        errors.append(
            "SECRET_KEY is the default placeholder or too short. Generate "
            "a strong value: `openssl rand -hex 32`."
        )

    # Trusted hosts — wildcard is fine in dev but should be locked down in prod.
    if "*" in settings.allowed_hosts:
        warnings.append(
            "ALLOWED_HOSTS is '*' in production — set to your real domain list."
        )

    # CORS — explicit "*" disables origin checks entirely.
    if "*" in settings.allowed_origins:
        warnings.append("ALLOWED_ORIGINS contains '*' — restrict to your frontend origin(s).")

    # HTTPS redirect — should usually be on in prod.
    if not settings.force_https:
        warnings.append("FORCE_HTTPS=False — enable when behind a TLS-terminating proxy.")

    # /docs exposure — leaks API surface in prod.
    if not settings.hide_docs:
        warnings.append("HIDE_DOCS=False — consider hiding /docs and /openapi.json in prod.")

    # Displayed price vs charged price, at BOOT rather than only on /health.
    #
    # `pricing_config_warnings()` has always reported this, and reporting it
    # only on an endpoint means it is found by somebody who already suspects
    # something. The drift it detects is a customer being charged an amount the
    # page did not show them, which is the kind of thing that should be in the
    # deploy log the moment it becomes true.
    #
    # Logged at ERROR only for the drifting case and left non-fatal: refusing
    # to boot would take the whole product down over a market's price, which is
    # worse than serving the other markets correctly while this is loud.
    from app.services.pricing import pricing_config_warnings

    for w in pricing_config_warnings():
        if "while the UI advertises a different price" in w:
            log.error("[pricing-audit] %s", w)
        else:
            log.info("[pricing-audit] %s", w)

    for w in warnings:
        log.warning("[security-audit] %s", w)
    if errors:
        for e in errors:
            log.error("[security-audit] %s", e)
        raise RuntimeError(
            "Refusing to start in production with insecure config: "
            + "; ".join(errors)
        )


@app.on_event("startup")
async def startup() -> None:
    _audit_security_config()
    ensure_dirs()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _migrate(conn)
    mode = "dev (payment + email verify skipped)" if settings.dev_mode else "production"
    logging.getLogger(__name__).info("PermitPilot API started — mode=%s", mode)

    # Reviews a restart left mid-flight. Nothing resumes a pipeline on its own:
    # BackgroundTasks runs in the process that served the request, so a deploy
    # or a crash leaves the review `processing` forever and the applicant
    # watching a spinner. Bounded to one retry each — see the docstring.
    from app.workers.tasks import recover_stranded_reviews

    try:
        await recover_stranded_reviews()
    except Exception:
        # A recovery sweep that fails must not stop the API booting. The
        # stranded reviews stay stranded, which is the status quo, and the
        # trace says why.
        logging.getLogger(__name__).exception(
            "[startup] stranded-review recovery failed"
        )


def _build_sha() -> str:
    """
    The commit this process was built from, or "unknown".

    Read from the platform's environment rather than by shelling out to git:
    the container has no .git directory, and a subprocess call on a health
    check is a liability on a route that gets polled.
    """
    import os

    for name in (
        "RAILWAY_GIT_COMMIT_SHA",
        "SOURCE_COMMIT",
        "GIT_COMMIT",
        "VERCEL_GIT_COMMIT_SHA",
        "HEROKU_SLUG_COMMIT",
    ):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value[:12]
    return "unknown"


@app.get("/health")
async def health() -> dict:
    import json
    from pathlib import Path

    from app.core.observability import pipeline_metrics_snapshot
    from app.workers.tasks import pipeline_stats

    from app.agents.jurisdictions import data_dir_for
    from app.agents.workflows import iter_workflow_specs
    from app.services.pricing import pricing_config_warnings

    # Every registered workflow needs its checklist and (where declared) its
    # policy corpus present on disk at runtime — policy_retrieval silently
    # no-ops on a missing corpus, and a missing checklist fails the whole
    # missing_document agent. Derive this from the registry rather than a
    # hand-maintained list: the old hardcoded version had already drifted
    # once, and it can't represent per-jurisdiction paths at all.
    data_dir = Path(__file__).parent / "data"
    artifacts: dict = {}
    for spec in iter_workflow_specs():
        jdir = data_dir_for(spec.jurisdiction)
        key = f"{spec.jurisdiction}/{spec.permit_type}"
        entry = {
            "checklist": (
                data_dir / "checklists" / jdir / spec.checklist_filename
            ).exists(),
        }
        # `corpus` is ALWAYS recorded, with three distinguishable states:
        #   True  — declared and present
        #   False — declared and MISSING (a hard failure)
        #   None  — never declared, so this workflow ships no citations at all
        #
        # The None case used to be omitted from the entry entirely, which meant
        # `all(v.values())` passed and /health reported everything healthy. Two
        # San José workflows carried no declaration for months and the check
        # built to catch a corpus problem could not see them, because it only
        # looked at the ones that had asked to be checked.
        #
        # Their reports were not actually citation-less — `policy_retrieval`
        # falls back to `_DEFAULT_CORPUS` — but an implicit dependency on a
        # default in another module is one rename away from silence, and this
        # endpoint could not have told you it happened.
        if spec.policy_corpus_filename:
            entry["corpus"] = (
                data_dir / "embeddings" / jdir / spec.policy_corpus_filename
            ).exists()
        else:
            entry["corpus"] = None
        artifacts[key] = entry

    # A declared-but-missing artifact is a failure. An undeclared corpus is a
    # gap — reported separately so it is visible without being alarming.
    missing = sorted(
        k for k, v in artifacts.items()
        if v.get("checklist") is False or v.get("corpus") is False
    )
    no_corpus = sorted(k for k, v in artifacts.items() if v.get("corpus") is None)

    # Per-jurisdiction corpus summary, so "does this city have citations at all"
    # is answerable from one endpoint rather than from the filesystem.
    corpora: dict = {}
    for spec in iter_workflow_specs():
        jdir = data_dir_for(spec.jurisdiction)
        row = corpora.setdefault(
            spec.jurisdiction,
            {"workflows": 0, "with_corpus": 0, "files": set(), "chunks": 0},
        )
        row["workflows"] += 1
        if spec.policy_corpus_filename:
            row["with_corpus"] += 1
            row["files"].add(spec.policy_corpus_filename)
    for jurisdiction, row in corpora.items():
        jdir = data_dir_for(jurisdiction)
        total = 0
        for name in row["files"]:
            path = data_dir / "embeddings" / jdir / name
            if path.exists():
                try:
                    total += len(json.loads(path.read_text()))
                except Exception:
                    pass
        row["chunks"] = total
        row["files"] = sorted(row["files"])

    return {
        "status": "ok",
        # Which BUILD is answering, so a deploy can be confirmed from outside.
        #
        # Without this, /health being green says the service is up and says
        # nothing about whether it is running the code you just pushed — and a
        # healthy old build looks exactly like a healthy new one. That gap has
        # blocked deploy verification twice: once when a crash-loop left the
        # previous build serving, and once with a change whose only visible
        # surface sits behind auth.
        #
        # Railway injects RAILWAY_GIT_COMMIT_SHA; the others are the usual
        # names elsewhere. Unknown is reported as unknown rather than omitted,
        # because a missing key reads as an old build that never had this.
        "build": _build_sha(),
        "dev_mode": settings.dev_mode,
        "pipelines": pipeline_stats(),
        "metrics": pipeline_metrics_snapshot(),
        "artifacts": artifacts,
        "artifacts_missing": missing,
        "workflows_without_corpus": no_corpus,
        "corpora": corpora,
        "pricing_warnings": pricing_config_warnings(),
    }
