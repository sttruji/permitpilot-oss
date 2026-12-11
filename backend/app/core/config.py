"""Application settings — loaded from environment / .env file."""

from __future__ import annotations

from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ───────────────────────────────────────────────────────────────────
    debug: bool = False

    # ── AI ────────────────────────────────────────────────────────────────────
    anthropic_api_key: str
    # Built-in SDK retry — Anthropic's client retries 429/5xx with exponential
    # backoff. Bumped above the default of 2 for production stability.
    anthropic_max_retries: int = 5
    anthropic_timeout_seconds: float = 120.0
    # Model-assisted fact extraction in the permit builder chat. The
    # deterministic patterns always run; this decides whether Haiku gets a
    # second pass at what they missed. Off in tests so the suite stays
    # hermetic and does not spend money, on in normal running.
    builder_llm_extraction: bool = True
    # Soft cost cap. Single Anthropic call > this logs a warning so we can
    # spot prompt regressions before they nuke the bill.
    anthropic_single_call_cost_warn_usd: float = 0.50
    # Concurrency caps for graceful behaviour under bursts on Tier 1
    # (50 RPM ceiling per model). The Anthropic cap is per-process burst
    # control; pipeline cap is admission control so excess users see
    # `queued` status instead of failing pipelines.
    anthropic_max_concurrent_calls: int = 8
    max_concurrent_pipelines: int = 4

    # ── DB pool (Postgres prod) ───────────────────────────────────────────────
    # Defaults sized for 100 concurrent users on a small Cloud SQL instance.
    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle_seconds: int = 1800  # 30min — handles cloud idle timeouts

    # Hard cap on the total request body, enforced before FastAPI parses it.
    # Defaults to max_upload_mb * (max_files + 1 for multipart overhead).
    max_request_body_mb: int = 550  # 50MB × 10 files + 50MB overhead

    # ── Observability ─────────────────────────────────────────────────────────
    # `text` = human-readable (dev). `json` = one JSON object per line (prod) —
    # needed by Logtail / Datadog / Cloud Run log aggregation.
    log_format: str = "text"
    # Set to a Sentry DSN to enable error reporting. Requires `pip install
    # sentry-sdk` — if the package is not installed we just skip.
    sentry_dsn: str = ""
    # Pipeline duration ring buffer size — drives p50/p95/p99 reporting.
    metrics_window_size: int = 200

    # ── Stripe ────────────────────────────────────────────────────────────────
    # Leave empty to run in dev mode: payment is skipped, pipeline runs
    # immediately after upload.
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_light_price_id: str = ""   # Light Scan product price (San José)
    stripe_deep_price_id: str = ""    # Deep Scan product price (San José)
    # Austin launch pricing — a deliberate near-cost experiment to test whether
    # price is what's blocking adoption ($5 light / $7.50 deep vs San José's
    # standard tier). Falls back to the San José price IDs when unset, so a
    # missing env var under-charges nobody and never 503s a checkout.
    stripe_austin_light_price_id: str = ""
    stripe_austin_deep_price_id: str = ""
    # NYC launch pricing. Unset until the user confirms creating live Stripe
    # Prices — an outward-facing action. While unset these fall back to the San
    # José price IDs, which is why `pricing.py` displays the San José amounts
    # for NYC: showing $5 while the fallback charges $25 is exactly the
    # display-vs-charge drift that module exists to prevent.
    stripe_nyc_light_price_id: str = ""
    stripe_nyc_deep_price_id: str = ""
    # Same story for San Francisco (added 2026-08-15): unset, so SF checkouts
    # fall back to the San José Price IDs and are charged $25/$50, which is
    # what pricing.py displays.
    stripe_sf_light_price_id: str = ""
    stripe_sf_deep_price_id: str = ""

    # ── Displayed scan amounts, in USD cents ─────────────────────────────────
    #
    # 0 means "not overridden — use the default in services/pricing.py".
    #
    # Until 2026-08-14 only the Price *IDs* were configurable, which left the
    # thing pricing.py exists to prevent wide open: set a market's Price ID in
    # prod without also editing the hardcoded table, and the UI advertises one
    # number while Stripe charges another. The customer discovers it at
    # checkout. These make a price change a config change, and
    # `pricing_config_warnings()` now flags the half-configured state on
    # /health — a Price ID set with no matching display amount.
    #
    # They must agree with the amount on the Stripe Price. Stripe remains the
    # source of truth for what is actually charged; this is only what we say.
    stripe_light_cents: int = 0
    stripe_deep_cents: int = 0
    stripe_austin_light_cents: int = 0
    stripe_austin_deep_cents: int = 0
    stripe_nyc_light_cents: int = 0
    stripe_nyc_deep_cents: int = 0
    stripe_sf_light_cents: int = 0
    stripe_sf_deep_cents: int = 0

    # ── City open-data ────────────────────────────────────────────────────────
    #
    # Socrata serves both San Francisco's parcel dataset and New York's PLUTO.
    # Unauthenticated reads are rate limited, and the limit is announced as an
    # HTML **403** rather than a 429 — so a throttled lookup looks like a
    # forbidden one, and neither looks like data. Measured while building the
    # San Francisco integration: a handful of queries in quick succession was
    # enough to trip it.
    #
    # An app token is free, carries no permissions and identifies the caller
    # for rate-limiting only. Empty is a supported state: the lookups still
    # work, they are just throttled sooner, and a throttled lookup reports
    # UNAVAILABLE rather than inventing an answer.
    socrata_app_token: str = ""

    # ── Storage ───────────────────────────────────────────────────────────────
    storage_backend: str = "local"   # "local" | "s3"
    s3_bucket: str = ""
    s3_endpoint_url: str = ""        # Cloudflare R2 endpoint or AWS default
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""

    # ── Paths (resolved relative to process cwd at startup) ──────────────────
    data_dir: Path = Path("data")

    # ── Limits ────────────────────────────────────────────────────────────────
    max_upload_mb: int = 50
    max_files_per_review: int = 10

    # ── Database ──────────────────────────────────────────────────────────────
    # SQLite for local dev (zero setup). Set to postgresql+asyncpg://... for prod.
    database_url: str = "sqlite+aiosqlite:///./data/permitpilot.db"

    # ── Auth / JWT ────────────────────────────────────────────────────────────
    secret_key: str = "change-me-in-production-use-openssl-rand-hex-32"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

    # ── Google OAuth ──────────────────────────────────────────────────────────
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/auth/google/callback"

    # ── Email (Resend) ────────────────────────────────────────────────────────
    # Leave empty to disable transactional email (dev-friendly no-op).
    resend_api_key: str = ""
    resend_from_email: str = "PermitPilot <noreply@permitpilot.example>"

    # ── Redis ─────────────────────────────────────────────────────────────────
    # Leave empty to use in-memory rate limiting (no Redis required in dev)
    redis_url: str = ""

    # ── Frontend ──────────────────────────────────────────────────────────────
    frontend_url: str = "http://localhost:3000"

    # ── CORS ──────────────────────────────────────────────────────────────────
    allowed_origins: List[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
    ]
    # Host header allow-list — defeats Host header injection attacks. In
    # prod set this to ["api.permitpilot.ai"] etc. "*" disables the check.
    allowed_hosts: List[str] = ["*"]
    # When True, requests arriving over plain HTTP (per X-Forwarded-Proto)
    # are redirected to HTTPS. Off in dev to keep localhost working.
    force_https: bool = False
    # When True, hide /docs, /redoc, /openapi.json — prod hardening.
    hide_docs: bool = False

    # ── Beta ──────────────────────────────────────────────────────────────────
    # AI-assisted permit builder. Mounts /api/v1/builder/*, Austin + NYC only
    # (see LAUNCH_JURISDICTIONS in app/builder/jurisdictions.py).
    #
    # This defaulted False while the routes were unauthenticated and kept
    # projects in process memory. Both conditions it was waiting on are now
    # met: the router carries `dependencies=[Depends(get_current_user)]`, so
    # every route including /capabilities and /options requires a session, and
    # projects persist through get_db.
    #
    # Defaulted True at the 2026-09-03 beta launch. It stays a setting because
    # it is now the *off* switch — ENABLE_PERMIT_BUILDER=false unmounts the
    # routes without a revert. The frontend needs no matching flag: Navbar and
    # Dashboard probe /builder/options and hide the entry point when it 404s.
    enable_permit_builder: bool = True

    # ── Derived ───────────────────────────────────────────────────────────────
    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def reviews_dir(self) -> Path:
        return self.data_dir / "reviews"

    @property
    def dev_mode(self) -> bool:
        """When True, Stripe payment is bypassed and the pipeline runs immediately."""
        return not self.stripe_secret_key

    @field_validator("database_url", mode="before")
    @classmethod
    def _fix_db_url(cls, v: str) -> str:
        # Railway (and most Postgres providers) give a plain postgresql:// URL.
        # asyncpg requires the +asyncpg driver prefix.
        if isinstance(v, str) and v.startswith("postgresql://"):
            return v.replace("postgresql://", "postgresql+asyncpg://", 1)
        return v

    @field_validator("storage_backend")
    @classmethod
    def _validate_backend(cls, v: str) -> str:
        allowed = {"local", "s3"}
        if v not in allowed:
            raise ValueError(f"storage_backend must be one of {allowed}")
        return v


settings = Settings()
