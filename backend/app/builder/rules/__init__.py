"""
Per-city rule modules. Dropping a file in here registers that city.

Importing this package imports every sibling module, so a new jurisdiction is
one file and no edit anywhere else. That is deliberate: the alternative is a
hand-maintained import list, which is one more place to forget, and forgetting
here means the city silently reports as unsupported rather than failing where
the omission is.

Each module must call `register_envelope(slug, EnvelopeRules(...))` and
`register_triggers(slug, evaluator)` at import time. See `austin_reference` in
the package docstring of `app/builder/jurisdictions.py` for the contract, and
`evaluate_austin_triggers` in `austin.py` for a worked example.
"""

from __future__ import annotations

import importlib
import pkgutil

for _mod in pkgutil.iter_modules(__path__):
    if not _mod.name.startswith("_"):
        importlib.import_module(f".{_mod.name}", __name__)
