"""
Rate limiter — slowapi with Redis backend when REDIS_URL is set, memory otherwise.

Hybrid keying: when a request carries a valid Bearer JWT we key by user_id,
otherwise we fall back to the client IP. This prevents a team behind a
single corporate NAT from sharing one bucket while still rate-limiting
unauthenticated traffic by IP.

Usage in route files:
    from ..core.rate_limit import limiter

    @router.post("/signup")
    @limiter.limit("5/minute")
    async def signup(request: Request, ...):
        ...

The Request parameter must be present in the function signature for slowapi
to extract the client identity.
"""

from __future__ import annotations

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from .config import settings


def _hybrid_key(request: Request) -> str:
    """Return `user:<id>` when a valid access token is present, else `ip:<addr>`."""
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        token = auth.split(" ", 1)[1]
        try:
            # Imported lazily to avoid a circular import (security ← config)
            from .security import decode_access_token

            payload = decode_access_token(token)
            sub = payload.get("sub")
            if sub:
                return f"user:{sub}"
        except Exception:
            # Invalid / expired tokens fall through to IP keying.
            pass
    return f"ip:{get_remote_address(request)}"


import logging as _logging

_log = _logging.getLogger(__name__)
_storage_uri = "memory://"

if settings.redis_url:
    try:
        import redis as _redis
        _r = _redis.from_url(settings.redis_url, socket_connect_timeout=2)
        _r.ping()
        _storage_uri = settings.redis_url
        _log.info("[rate-limit] Redis connected at startup — using Redis backend")
    except Exception as _e:
        _log.warning("[rate-limit] Redis unreachable (%s) — falling back to in-memory limiter", _e)

limiter = Limiter(
    key_func=_hybrid_key,
    storage_uri=_storage_uri,
    default_limits=["200/minute"],  # global fallback per key (user or IP)
)
