"""
Observability primitives:

- `request_id_var` contextvar so every log emitted during a request is tagged
  with the same id (set by middleware in main.py).
- `JsonFormatter` for production — one JSON object per line, parseable by
  Logtail / Datadog / Cloud Logging.
- `pipeline_metrics` ring buffer that powers /health latency percentiles.
- `init_sentry()` — no-op unless both SENTRY_DSN is set AND `sentry_sdk` is
  installed. We don't require the dependency; prod adds it when ready.

Kept deliberately dependency-light so dev works with zero external services.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Deque, Dict, Optional

from .config import settings

log = logging.getLogger(__name__)


# ── Request ID ────────────────────────────────────────────────────────────────

request_id_var: ContextVar[Optional[str]] = ContextVar("request_id", default=None)


class RequestIdFilter(logging.Filter):
    """Logging filter that attaches the current request_id to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get() or "-"
        return True


# ── Formatters ────────────────────────────────────────────────────────────────

class JsonFormatter(logging.Formatter):
    """One JSON object per log line — production-friendly."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    """Install the chosen formatter + request_id filter on the root logger."""
    root = logging.getLogger()
    # Replace the default basicConfig handler so we don't double-print.
    for h in list(root.handlers):
        root.removeHandler(h)

    handler = logging.StreamHandler()
    if settings.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s [req=%(request_id)s] %(message)s"
            )
        )
    handler.addFilter(RequestIdFilter())
    root.addHandler(handler)
    root.setLevel(logging.INFO)


# ── Sentry (optional) ─────────────────────────────────────────────────────────

def init_sentry() -> bool:
    """Initialise Sentry only if DSN is set AND sentry_sdk is installed."""
    if not settings.sentry_dsn:
        return False
    try:
        import sentry_sdk  # type: ignore[import-untyped]
    except ImportError:
        log.info("[observability] SENTRY_DSN set but sentry-sdk not installed — skipping")
        return False
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        traces_sample_rate=0.1,
        profiles_sample_rate=0.0,
        send_default_pii=False,
    )
    log.info("[observability] Sentry initialised")
    return True


# ── Pipeline metrics ──────────────────────────────────────────────────────────

_lock = threading.Lock()
_durations: Deque[float] = deque(maxlen=settings.metrics_window_size)
_success_count = 0
_failure_count = 0


def record_pipeline_outcome(duration_seconds: float, *, success: bool) -> None:
    """Record one pipeline result for the metrics window."""
    global _success_count, _failure_count
    with _lock:
        _durations.append(duration_seconds)
        if success:
            _success_count += 1
        else:
            _failure_count += 1


def _percentile(values: list, pct: float) -> float:
    if not values:
        return 0.0
    idx = max(0, min(len(values) - 1, math.ceil(pct / 100.0 * len(values)) - 1))
    return values[idx]


def pipeline_metrics_snapshot() -> Dict[str, Any]:
    """Snapshot for /health — durations + counts + failure rate over the window."""
    with _lock:
        durations = sorted(_durations)
        succ = _success_count
        fail = _failure_count
    total = succ + fail
    failure_rate = (fail / total) if total > 0 else 0.0
    return {
        "completed_total": total,
        "success": succ,
        "failure": fail,
        "failure_rate": round(failure_rate, 4),
        "window_size": len(durations),
        "p50_seconds": round(_percentile(durations, 50), 2),
        "p95_seconds": round(_percentile(durations, 95), 2),
        "p99_seconds": round(_percentile(durations, 99), 2),
    }
