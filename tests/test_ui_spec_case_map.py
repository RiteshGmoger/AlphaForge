"""§43's twenty-five acceptance criteria, resolved against the tests that measure them.

`docs/UI_DESIGN_SPECIFICATION.md` §43 is an acceptance bar — "The UI specification is satisfied only
when:" followed by twenty-five numbered criteria — and it is the only such bar in this repository
that had no evidence index. B6, B7 and B8 each carry two maps parsed by a test; the UI carried none,
and no review gate names a single `gui/` test module. So a renamed UI test failed nothing: the
whole-suite floor notices a *deleted* test because the count drops and notices a *renamed* one not at
all, which is precisely the rot the three backend maps resolve citations against the AST to catch.

This module is `docs/UI_SPEC_CASE_MAP.md`'s guard. It checks four things a passing suite cannot:
that the map's rows are §43's own twenty-five and no others, that every cited node id is a function
really defined in the cited module, that the map's closing tallies are re-derived from its table
rather than maintained beside it, and that the one claim divergence 3 rests on — fifteen command
contracts existing in `core/` — is measured rather than asserted.

`docs/DOC_CODE_RECONCILIATION.md` F21.
"""

from __future__ import annotations

import ast
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[1]
SPEC = REPO / "docs" / "UI_DESIGN_SPECIFICATION.md"
CASE_MAP = REPO / "docs" / "UI_SPEC_CASE_MAP.md"
UI_PACKAGE = REPO / "gui" / "alphaforge_ui"

#: A criterion row: number, body, and the substrate word in the last column. The substrate is part of
#: the pattern rather than parsed out of the body, so a row that loses its column is an unmatched row
#: and fails the coverage assertion rather than defaulting to the weaker value.
_CRITERION_ROW = re.compile(r"^\|\s*(\d{1,2})\s*\|(.*)\|\s*(BOTH|FIXTURE)\s*\|\s*$", re.MULTILINE)

#: `tests/<module>.py::<function>`, the citation form all four maps in this repository use.
_NODE_ID = re.compile(r"`tests/([A-Za-z0-9_]+)\.py::(test_[A-Za-z0-9_]+)`")

#: The fifteen commands §42 says must wait for a backend contract. Divergence 3 in the map states
#: that all fifteen contracts now exist, and a divergence resting on an unmeasured claim is the thing
#: `docs/REVIEW_PASSES.md` forbids — "a finding states what was measured, not what was inferred".
BACKEND_GATED_COMMANDS: tuple[str, ...] = (
    "START_RESEARCH", "FREEZE_PREREGISTRATION", "GENERATE_TEMPLATES", "APPROVE_TEMPLATE_SET",
    "START_CAMPAIGN", "PAUSE_HYPOTHESIS", "RESUME_HYPOTHESIS", "STOP_HYPOTHESIS",
    "KILL_HYPOTHESIS", "REVIVE_HYPOTHESIS", "CANCEL_QUEUED_JOB", "RETRY_FAILED_JOB",
    "RECONCILE_EXTERNAL_STATE", "APPROVE_FINAL_SUBMISSION", "AUTHORIZE_SWEEP",
)

def _defined_functions(module: str, cache: dict[str, set[str] | None]) -> set[str] | None:
    """The names really defined in `tests/<module>.py`, or None if the file is gone.

    Resolved from the AST for the same reason B7's guard is: a citation is supposed to prove a
    *function* exists, and a substring search finds the name in a docstring, in a comment, and in the
    map's own prose, so it would call a renamed test covered.
    """
    if module not in cache:
        path = REPO / "tests" / f"{module}.py"
        if not path.is_file():
            cache[module] = None
        else:
            cache[module] = {
                node.name
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
    return cache[module]


def _rows() -> dict[int, tuple[str, str]]:
    """Every criterion row of the map, as `{number: (body, substrate)}`."""
    text = CASE_MAP.read_text(encoding="utf-8")
    return {
        int(number): (body, substrate)
        for number, body, substrate in _CRITERION_ROW.findall(text)
    }


def _section_43() -> str:
    """§43's block of the specification, from its heading to the next top-level heading.

    Sliced rather than pattern-matched over the whole file because five other sections carry numbered
    lists — §24's eight-step check order, §40's two build sequences, §44's six open questions — and a
    file-wide count of `^\\d+\\. ` would report seventy-odd criteria and pass whatever the map said.
    """
    text = SPEC.read_text(encoding="utf-8")
    start = text.index("## 43. UI Acceptance Criteria")
    end = text.index("\n## ", start + 1)
    return text[start:end]


def test_the_map_covers_every_criterion_section_43_states_and_no_others() -> None:
    """The map's row set must be §43's own numbering, read out of the specification.

    Both directions, because each fails differently. A criterion §43 states and the map omits is an
    acceptance item with no recorded evidence — the gap this file exists to close. A row the map
    states and §43 does not is worse: it reads as coverage of a requirement nobody wrote, and it is
    how a map grows past the document it indexes.

    The count is derived from §43's text rather than written as `25` here, so renumbering the
    specification fails this test instead of silently shrinking the bar.
    """
    assert CASE_MAP.is_file(), f"the UI spec case map is missing: {CASE_MAP}"
    stated = {int(number) for number in re.findall(r"^(\d{1,2})\. ", _section_43(), re.MULTILINE)}
    assert stated == set(range(1, len(stated) + 1)), f"§43's numbering has a gap: {sorted(stated)}"
    assert len(stated) == 25, f"§43 now states {len(stated)} criteria, not 25"

    mapped = _rows()
    assert set(mapped) == stated, (
        f"unmapped: {sorted(stated - set(mapped))}; invented: {sorted(set(mapped) - stated)}"
    )


def test_every_cited_test_function_is_really_defined_in_the_module_it_names() -> None:
    """The assertion that makes this map evidence rather than prose.

    Every row must name at least one node id — a row that cites nothing is an acceptance criterion
    with no test, and leaving it empty is the correct way to record that, which will fail here. That
    is the intended outcome: a red test is worth more than a green document.
    """
    cache: dict[str, set[str] | None] = {}
    for number, (body, _substrate) in sorted(_rows().items()):
        cited = _NODE_ID.findall(body)
        assert cited, f"criterion {number} names no test"
        for module, function in cited:
            defined = _defined_functions(module, cache)
            assert defined is not None, f"criterion {number} cites tests/{module}.py, which is gone"
            assert function in defined, (
                f"criterion {number} cites {function} in tests/{module}.py, which does not define it"
            )


def test_the_maps_closing_counts_are_re_derived_from_its_own_table() -> None:
    """A tally kept by hand beside a machine-readable table drifts. So it is not kept by hand.

    Both the totals and the two explicit criterion lists are checked, because the totals alone are
    satisfied by any twelve-and-thirteen split. The lists are what a reviewer actually reads when
    asking "which criteria have live-store evidence", and they are the half that goes stale when a
    row's substrate is upgraded.

    The two substrate words are anchored in their **bold** form rather than backticked, and the map
    writes them that way on purpose: a backticked `BOTH` reads to `scripts/doc_code_audit.py` as a
    claim that a constant named `BOTH` exists in the code, and the only place it would have resolved
    is this module's own literal — documentation satisfied by the test that parses it, which is the
    circularity that script's `NON_DEFINING_MODULES` exists to refuse.
    """
    text = CASE_MAP.read_text(encoding="utf-8")
    rows = _rows()
    for word in ("BOTH", "FIXTURE"):
        expected = sorted(number for number, (_body, substrate) in rows.items() if substrate == word)
        stated_total = re.search(rf"\*\*{word}\*\*[^*]*\*\*(\d+)\*\* — criteria ([\d, ]+)\.", text)
        assert stated_total, f"the closing counts no longer state a total and a list for {word}"
        assert int(stated_total.group(1)) == len(expected), (
            f"{word} is stated as {stated_total.group(1)} and the table holds {len(expected)}"
        )
        listed = [int(item) for item in stated_total.group(2).replace(" ", "").split(",")]
        assert listed == expected, f"{word} list is {listed}; the table says {expected}"

    total = re.search(r"- Criteria: \*\*(\d+)\*\*", text)
    assert total and int(total.group(1)) == len(rows), "the criterion total is not the table's"


def test_every_command_contract_divergence_3_names_really_exists() -> None:
    """Divergence 3's premise, measured. §42's fifteen contracts are all in `core/` now.

    The divergence says §42's precondition has been satisfied and nobody has decided whether the
    shell's buttons should walk through it. That is only an open question if the contracts are really
    there; if one were missing, §42 would simply still apply to it and there would be nothing to ask.

    Scoped to `core/`, not `core/` plus `gui/`: the UI's own command tables name all fifteen as inert
    labels, so a sweep including `gui/` would find every one of them and prove nothing.
    """
    sources = {
        path: path.read_text(encoding="utf-8", errors="ignore")
        for path in (REPO / "core").rglob("*.py")
    }
    for command in BACKEND_GATED_COMMANDS:
        naming = [path for path, text in sources.items() if command in text]
        assert naming, f"§42 gates {command} on a contract no module under core/ names"


def test_the_specification_does_not_say_the_ui_it_describes_is_unbuilt() -> None:
    """F21: line 3 read "Design only. No code, UI files, or repository changes were made."

    Eighteen modules under `gui/alphaforge_ui/` implement this document and 114 tests across ten
    modules measure them, so the sentence was false in the most consequential way a status line can
    be — it tells a reader that everything below it is a proposal, which is the reading under which
    none of §43's criteria is anybody's obligation.

    The document is correctly *not* in `scripts/doc_code_audit.py`'s `FORWARD_LOOKING` set, and this
    test is the other half of that decision: the audit is right that this document describes shipped
    code, so the document has to say so too.

    Asserted as an absence plus a presence. The absence alone would pass on a status line deleted
    rather than corrected, and a specification with no status line is how the question of whether it
    is a proposal becomes unanswerable again. The module floor is `18` because that is what the
    package holds: the first draft of this test said `19`, counting `__pycache__` as a module, and it
    failed on the first run rather than shipping a wrong number into the status line it guards.
    """
    header = SPEC.read_text(encoding="utf-8").split("\n## ", 1)[0]
    assert re.search(r"^\*\*Status:\*\*", header, re.MULTILINE), "the status line is gone"
    assert "No code, UI files, or repository changes were made" not in header, (
        "the status line still says this specification describes nothing built"
    )

    modules = sorted(path.name for path in UI_PACKAGE.glob("*.py"))
    assert len(modules) >= 18, f"gui/alphaforge_ui/ holds {len(modules)} modules: {modules}"
    assert "shell.py" in modules and "provider_adapter.py" in modules




