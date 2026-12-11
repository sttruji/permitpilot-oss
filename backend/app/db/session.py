"""
SQLAlchemy async session factory.

DATABASE_URL drives the backend:
  sqlite+aiosqlite:///./data/permitpilot.db   — local dev (default, no setup needed)
  postgresql+asyncpg://user:pass@host/db       — production
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from ..core.config import settings

# SQLite needs StaticPool + check_same_thread=False to share one connection
# across the async event loop. Postgres uses a real pool sized for prod load
# (see db_pool_size / db_max_overflow / db_pool_recycle_seconds in config).
_engine_kwargs: dict = {"echo": settings.debug}

if settings.database_url.startswith("sqlite"):
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
    _engine_kwargs["poolclass"] = StaticPool
    # Ensure the parent directory exists before the engine is created
    import re as _re
    _db_path_match = _re.search(r"sqlite\+aiosqlite:///(.+)", settings.database_url)
    if _db_path_match:
        from pathlib import Path as _Path
        _Path(_db_path_match.group(1)).parent.mkdir(parents=True, exist_ok=True)
else:
    _engine_kwargs["pool_size"] = settings.db_pool_size
    _engine_kwargs["max_overflow"] = settings.db_max_overflow
    _engine_kwargs["pool_recycle"] = settings.db_pool_recycle_seconds
    _engine_kwargs["pool_pre_ping"] = True  # detect stale conns before use

engine = create_async_engine(settings.database_url, **_engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def get_db() -> AsyncSession:
    """FastAPI dependency — yields a DB session and closes it after the request."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
