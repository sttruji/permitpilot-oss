"""
Every third-party module app/ imports is installable from requirements.txt.

Written after the 2026-09-03 launch, which failed like this:

    app/api/v1/__init__.py:33   from .builder import router
    app/builder/handoff.py:28   from reportlab.lib import colors
    ModuleNotFoundError: No module named 'reportlab'

`reportlab` was installed on the dev machine and absent from requirements.txt,
so all 1421 tests passed and the Railway image did not contain it. The whole
API crash-looped on boot — not just the builder — because the router import is
unconditional once ENABLE_PERMIT_BUILDER is on.

Two things made it invisible until the flag flipped:

  * A test suite that runs in an environment nobody built from
    requirements.txt cannot tell you what requirements.txt is missing. It
    imports what is *installed*, and the dev machine had more installed than
    the image ever would.

  * The feature flag deferred the failure rather than preventing it. While the
    builder was off its imports never ran, so a missing dependency inside
    app/builder/ was unobservable in production by construction. Turning the
    flag on is what executed that import for the first time in a built image.

This test reads the source rather than the environment, which is the only way
to catch the first case, and it covers app/ whole rather than the currently
reachable subset, which is the only way to catch the second.
"""

import ast
import importlib.util
import pathlib
import re

import pytest

BACKEND = pathlib.Path(__file__).resolve().parent.parent
APP = BACKEND / "app"
REQUIREMENTS = BACKEND / "requirements.txt"

#: import name -> distribution name, where they differ.
DISTRIBUTION_NAME = {
    "PIL": "pillow",
    "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "fitz": "pymupdf",
    "fpdf": "fpdf2",
    "jose": "python-jose",
    "jwt": "pyjwt",
    "magic": "python-magic",
    "multipart": "python-multipart",
    "yaml": "pyyaml",
}

#: Third-party imports that arrive as somebody else's dependency, each with the
#: package that pulls it in. Listing them here is a claim being made on
#: purpose — "this is transitive" is exactly the reasoning that was wrong about
#: reportlab, so it has to be written down and attributable rather than assumed.
TRANSITIVE = {
    "langchain_core": "langchain / langgraph",
    "typing_extensions": "pydantic",
}

#: Imports guarded by try/except or performed inside a function, so a missing
#: module degrades a feature instead of killing the process. `sentry-sdk` is
#: commented out in requirements.txt on purpose and imported inside
#: `app/core/observability.py`'s setup function.
OPTIONAL = {"sentry_sdk"}


def _top_level_imports() -> dict[str, set[pathlib.Path]]:
    """Every absolute top-level module name imported anywhere under app/."""
    found: dict[str, set[pathlib.Path]] = {}
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                # level > 0 is a relative import — our own code.
                if node.level or not node.module:
                    continue
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                found.setdefault(name, set()).add(path.relative_to(BACKEND))
    return found


def _is_third_party(module: str) -> bool:
    """True if the module resolves into site-packages rather than the stdlib."""
    if module in ("app", "main", "tests"):
        return False
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        return False
    if spec is None:
        return False
    return "site-packages" in (spec.origin or "")


def _declared() -> set[str]:
    text = REQUIREMENTS.read_text()
    names = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # "sqlalchemy[asyncio]>=2.0.0  # comment" -> "sqlalchemy"
        name = re.split(r"[\[><=!;\s]", line, maxsplit=1)[0]
        if name:
            names.add(name.lower())
    return names


THIRD_PARTY = sorted(m for m in _top_level_imports() if _is_third_party(m))


def test_there_are_imports_to_check():
    """A guard on the guard: the sweep below passes vacuously on an empty list."""
    assert len(THIRD_PARTY) > 5, THIRD_PARTY


@pytest.mark.parametrize("module", THIRD_PARTY)
def test_import_is_declared_in_requirements(module):
    if module in TRANSITIVE or module in OPTIONAL:
        return
    declared = _declared()
    candidates = {
        module.lower(),
        DISTRIBUTION_NAME.get(module, module).lower(),
        module.lower().replace("_", "-"),
    }
    where = sorted(str(p) for p in _top_level_imports()[module])[:3]
    assert candidates & declared, (
        f"{module!r} is imported by {', '.join(where)} but nothing in "
        f"requirements.txt provides it. It works here because it is installed "
        f"on this machine; the deployed image installs requirements.txt and "
        f"nothing else, so this is a boot crash in production.\n\n"
        f"Add it to requirements.txt, or — if it genuinely arrives as another "
        f"package's dependency — add it to TRANSITIVE in this file naming the "
        f"package that brings it."
    )


def test_reportlab_specifically_is_declared():
    """
    The regression this file was written for.

    Kept as its own named test rather than left to the parametrized sweep so
    that the failure says what actually happened on 2026-09-03 rather than
    reading as one more parametrized case.
    """
    assert "reportlab" in _declared(), (
        "reportlab is missing from requirements.txt. app/builder/handoff.py "
        "imports it at module scope, app/api/v1/builder.py imports handoff, "
        "and with ENABLE_PERMIT_BUILDER on that import runs at boot — so the "
        "entire API fails to start, scanner included."
    )
