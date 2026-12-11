"""
Anthropic client wrapper — single point for retry, timeout, and cost tracking.

The Anthropic SDK retries 429s and 5xx with exponential backoff out of the
box; we just bump `max_retries` above its default of 2 and set a longer
timeout for our larger prompts. On top of that we log token usage and
estimated cost per call so a prompt regression that blows up token counts
is visible immediately.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

import anthropic
from anthropic import APIConnectionError, APIStatusError, RateLimitError

from .config import settings

log = logging.getLogger(__name__)

# Process-wide cap on concurrent in-flight Anthropic API calls. Acts as
# burst control under load: SDK retry can recover individual 429s, but
# without a hard concurrency cap a burst of 100 users would generate
# enough simultaneous requests to blow far past our Tier 1 RPM and
# cascade into a wall of failures. Threading semaphore (not asyncio)
# because call_claude runs inside the LangGraph thread.
_CALL_SEMAPHORE = threading.Semaphore(settings.anthropic_max_concurrent_calls)
# How long we will wait for a slot before logging a noisy warning.
_SLOW_ACQUIRE_WARN_SECONDS = 5.0


# USD per million tokens — current public pricing as of 2026-05.
# Update if Anthropic changes prices.
_PRICING: dict[str, dict[str, float]] = {
    "claude-opus-4-7":           {"in": 15.0, "out": 75.0},
    "claude-sonnet-4-6":         {"in":  3.0, "out": 15.0},
    "claude-sonnet-4-5":         {"in":  3.0, "out": 15.0},
    "claude-haiku-4-5":          {"in":  0.80, "out":  4.0},
    "claude-haiku-4-5-20251001": {"in":  0.80, "out":  4.0},
    "claude-3-5-sonnet-20241022": {"in":  3.0, "out": 15.0},
    "claude-3-5-haiku-20241022":  {"in":  0.80, "out":  4.0},
}


_client: Optional[anthropic.Anthropic] = None


def get_claude_client() -> anthropic.Anthropic:
    """Return a process-wide Anthropic client with production retry config."""
    global _client
    if _client is None:
        _client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key,
            max_retries=settings.anthropic_max_retries,
            timeout=settings.anthropic_timeout_seconds,
        )
    return _client


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Approximate USD cost. Returns 0.0 for unknown models."""
    pricing = _PRICING.get(model)
    if not pricing:
        return 0.0
    return (input_tokens * pricing["in"] + output_tokens * pricing["out"]) / 1_000_000


def call_claude(
    *,
    review_id: Optional[str] = None,
    agent_name: Optional[str] = None,
    **kwargs: Any,
) -> Any:
    """
    Drop-in replacement for `client.messages.create(**kwargs)`.

    On top of the underlying call:
      - SDK handles exponential backoff for 429/5xx transient failures
      - Token usage + estimated cost are logged for every call
      - Expensive calls (above `anthropic_single_call_cost_warn_usd`) log a WARN
      - Permanent failures bubble up so the caller can record an agent error
    """
    client = get_claude_client()
    wait_started = time.monotonic()
    acquired = _CALL_SEMAPHORE.acquire()
    wait_elapsed = time.monotonic() - wait_started
    if wait_elapsed > _SLOW_ACQUIRE_WARN_SECONDS:
        log.warning(
            "[claude] waited %.1fs for concurrency slot review=%s agent=%s (cap=%d)",
            wait_elapsed, review_id, agent_name, settings.anthropic_max_concurrent_calls,
        )

    started = time.monotonic()
    try:
        try:
            msg = client.messages.create(**kwargs)
        except RateLimitError as exc:
            log.warning(
                "[claude] rate-limited after %d retries review=%s agent=%s: %s",
                settings.anthropic_max_retries, review_id, agent_name, exc,
            )
            raise
        except APIConnectionError as exc:
            log.error(
                "[claude] connection error review=%s agent=%s: %s",
                review_id, agent_name, exc,
            )
            raise
        except APIStatusError as exc:
            log.error(
                "[claude] api status=%s review=%s agent=%s: %s",
                getattr(exc, "status_code", "?"), review_id, agent_name, exc,
            )
            raise
    finally:
        if acquired:
            _CALL_SEMAPHORE.release()

    elapsed = time.monotonic() - started
    model = getattr(msg, "model", kwargs.get("model", "unknown"))
    usage = getattr(msg, "usage", None)
    in_tokens = int(getattr(usage, "input_tokens", 0) or 0)
    out_tokens = int(getattr(usage, "output_tokens", 0) or 0)
    cost = estimate_cost(model, in_tokens, out_tokens)

    log.info(
        "[claude] review=%s agent=%s model=%s in=%d out=%d cost=$%.4f elapsed=%.2fs",
        review_id, agent_name, model, in_tokens, out_tokens, cost, elapsed,
    )
    if cost > settings.anthropic_single_call_cost_warn_usd:
        log.warning(
            "[claude] expensive call cost=$%.4f review=%s agent=%s tokens=%d/%d",
            cost, review_id, agent_name, in_tokens, out_tokens,
        )
    return msg
