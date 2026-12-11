"""
Shared test configuration.

The permit builder's chat gained a model-assisted extraction pass that runs
after the deterministic patterns. Left enabled, every test that exercises a
chat turn would make a real Anthropic call: the suite would need network and an
API key to pass, would cost money to run, and would go red for reasons that
have nothing to do with the change under test.

The deterministic patterns are the contract almost every test is asserting
against, so they are what the suite exercises. Tests that specifically cover
the model path enable the flag themselves and stub the call.
"""

import asyncio

import pytest

from app.core.config import settings


@pytest.fixture(autouse=True)
def _no_model_extraction_in_tests(monkeypatch):
    monkeypatch.setattr(settings, "builder_llm_extraction", False, raising=False)


@pytest.fixture(scope="session", autouse=True)
def _dispose_engine_at_exit():
    """
    Give the database engine back before the interpreter tries to shut down.

    `app/db/session.py` builds its async engine at import, and nothing ever
    disposed it. aiosqlite services each connection from its own worker
    thread, so an undisposed engine leaves live non-daemon threads behind and
    the interpreter blocks forever joining them — AFTER pytest has printed its
    summary.

    The symptom is badly misleading: the run reports "1526 passed in 37s" and
    then the process simply never exits. With `-q` the summary sits in a pipe
    buffer that is never flushed, so from outside it looks like a suite that
    hangs for twenty minutes rather than one that finished in well under a
    minute. Every run also leaked a process holding `data/permitpilot.db`
    open; twenty-seven of them had accumulated over twelve days, which then
    looked like the cause rather than the consequence.

    Session-scoped and autouse: no test should have to remember this.
    """
    yield
    from app.db.session import engine

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(engine.dispose())
    finally:
        loop.close()
