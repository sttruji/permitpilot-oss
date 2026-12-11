"""
Every checklist id a review agent cites must be a real row on that city's lists.

The review agents cite checklist ids so Risk Scoring can charge one requirement
once — the Missing Document agent reporting "Asbestos Investigation (ACP-5) —
missing" and the New York review agent reporting "No asbestos investigation for
a pre-1987 building" are the same requirement, and before they shared an id they
both deducted.

A typo in one of those ids fails *silently*: Risk Scoring drops an id that is
not on the packet's checklist, so a misspelled one just goes back to deducting
twice and the score quietly drifts down. Nothing raises, nothing logs, and the
only symptom is a number that reads a little worse than it should. So the ids
get checked against the YAML rather than trusted.
"""

import ast
import pathlib

import pytest
import yaml

BACKEND = pathlib.Path(__file__).resolve().parents[1]
CHECKLISTS = BACKEND / "data" / "checklists"

#: review agent module -> the checklist directory whose ids it may cite
REVIEW_AGENTS = {
    "nyc_review.py": "nyc",
    "austin_review.py": "austin",
    "sf_review.py": "san_francisco",
}


def _checklist_ids(city_dir: str) -> set[str]:
    ids: set[str] = set()
    for path in (CHECKLISTS / city_dir).glob("*.yaml"):
        for item in yaml.safe_load(path.read_text()).get("documents", []):
            ids.add(item["id"])
    return ids


def _module_dicts(tree: ast.Module) -> dict[str, list[str]]:
    """
    Module-level `NAME = {...}` string values, keyed by NAME.

    Annotated (`NAME: dict[str, str] = {...}`) and bare assignments are both
    collected — the lookup tables here carry annotations, and reading only bare
    Assign nodes found none of them.
    """
    out: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        elif isinstance(node, ast.Assign):
            targets = node.targets
        else:
            continue
        if not isinstance(node.value, ast.Dict):
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                out[target.id] = [
                    v.value for v in node.value.values
                    if isinstance(v, ast.Constant) and isinstance(v.value, str)
                ]
    return out


def _cited_ids(module: str) -> tuple[set[str], list[str]]:
    """
    Every string an agent could hand to `checklist_id`, and anything it hands
    over in a shape this test cannot read.

    Two shapes appear today: a literal on the keyword, and a module-level dict
    keyed by permit type, because the same requirement is a different checklist
    row on different lists — the tabulation an Austin addition owes is FAR and
    building coverage, the one an ADU owes also counts units.

    Resolving the lookup tables *through the call site* rather than by scanning
    every module-level dict matters: the first version of this test collected
    all of them and choked on the human-readable review-discipline labels,
    which are dicts of prose and have nothing to do with checklists. Following
    the reference means no naming convention to maintain and nothing to skip.

    A third shape appearing later is reported rather than ignored — an
    unreadable value is the one case where this test would pass while checking
    nothing.
    """
    tree = ast.parse((BACKEND / "app" / "agents" / module).read_text())
    tables = _module_dicts(tree)
    cited: set[str] = set()
    unreadable: list[str] = []

    for node in ast.walk(tree):
        if not (isinstance(node, ast.keyword) and node.arg == "checklist_id"):
            continue
        value = node.value

        # checklist_id="rdp_sealed_drawings"
        if isinstance(value, ast.Constant):
            if isinstance(value.value, str):
                cited.add(value.value)
            continue  # an explicit None is a deliberate "no checklist row"

        # checklist_id=_FAR_TABULATION_ID.get(permit_type)
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Attribute)
            and value.func.attr == "get"
            and isinstance(value.func.value, ast.Name)
            and value.func.value.id in tables
        ):
            cited.update(tables[value.func.value.id])
            continue

        unreadable.append(f"line {value.lineno}: {ast.unparse(value)}")

    return cited, unreadable


@pytest.mark.parametrize("module,city_dir", sorted(REVIEW_AGENTS.items()))
def test_every_cited_checklist_id_exists(module, city_dir):
    cited, unreadable = _cited_ids(module)
    real = _checklist_ids(city_dir)
    assert cited, f"{module} cites no checklist ids at all"
    assert not unreadable, (
        f"{module} passes checklist_id in a shape this test cannot resolve, so "
        f"those ids are going unchecked: {unreadable}. Teach _cited_ids the "
        f"new shape rather than leaving it unverified."
    )
    unknown = sorted(cited - real)
    assert not unknown, (
        f"{module} cites checklist ids that are on no {city_dir} checklist: "
        f"{unknown}. These fail silently — Risk Scoring ignores an id the "
        f"packet's checklist never listed, so the finding goes back to "
        f"double-deducting against its Missing Document twin."
    )
