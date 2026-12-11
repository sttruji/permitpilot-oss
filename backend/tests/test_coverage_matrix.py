"""
The coverage matrix is a progress tracker, so it has to track.

`docs/coverage_matrix.md` records how much of each city and permit type we
actually cover. Its whole value is that the numbers move as coverage fills in —
which means a stale copy is worse than none, because it reports progress that
did not happen.

Nothing about adding a slot, a capability or a jurisdiction would otherwise
fail. This is what fails. When it does, the fix is one command:

    python scripts/coverage_matrix.py

The script is run as a subprocess rather than imported: it chdir's into
`backend/` so the app can resolve its data files, and a test suite should not
inherit that.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "scripts" / "coverage_matrix.py"
DOC = ROOT / "docs" / "coverage_matrix.md"


def test_the_generator_and_the_doc_both_exist():
    assert SCRIPT.exists(), f"missing {SCRIPT}"
    assert DOC.exists(), (
        f"missing {DOC} — run `python scripts/coverage_matrix.py`"
    )


def test_coverage_matrix_is_current():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert done.returncode == 0, (
        "docs/coverage_matrix.md no longer matches the code.\n"
        "Coverage changed and the tracker did not. Rerun:\n"
        "    python scripts/coverage_matrix.py\n\n"
        f"{done.stdout}{done.stderr}"
    )


def test_the_doc_says_it_is_generated():
    """A hand-edit is a silent revert next time the script runs."""
    head = DOC.read_text()[:400]
    assert "Do not edit by hand" in head
    assert "scripts/coverage_matrix.py" in head
