"""`core/submission/`'s first production caller, and the five ways it must refuse to overstate.

B8 §9.6 built the gap analysis a human reads before deciding anything — `build_board` and
`build_tag_checklist` — and until `core/runtime/handoff.py` nothing outside `tests/` imported either.
A run reached a candidate, told the operator that `APPROVE_FINAL_SUBMISSION` was theirs, and stopped.
The procedure was already written; it just had no way to the screen.

What these tests hold is the seam and its refusals, not the board's own content: `test_b8_submission`
owns whether a band reads correctly, and duplicating that here would be a second opinion on B8 from a
module with no standing to give one.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from core.gates.contracts import LadderReport
from core.queue import job_kinds
from core.runtime import run
from core.runtime.handoff import Handoff, submission_handoff
from core.runtime.result import HUMAN_DECISION_REQUIRED, QUALIFIED_RESULT

from .test_runtime_autonomy import research, rig

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _clean_registry():
    """B4's handler registry is process-global and `build_runtime` fills it."""
    job_kinds.clear_handlers()
    yield
    job_kinds.clear_handlers()


def _ladder(**overrides: Any) -> LadderReport:
    """A real nine-rung report, borrowed from B8's own fixtures rather than shaped here.

    Built through `test_b8_submission`'s helper so that a change to `LadderReport`'s contract fails
    this module too. A ladder assembled locally would keep passing after the type moved on. With no
    overrides it clears every step, so a test that needs a failure has to ask for one.
    """
    from .test_b8_submission import ladder

    return ladder(**overrides)


# -- the seam -----------------------------------------------------------------


def test_the_submission_board_has_a_production_caller():
    """`build_board` and `build_tag_checklist` are reachable from something that is not a test.

    Asserted over the import graph rather than by running a board, because the failure this catches
    is a *disconnection*: both functions passed their own tests for the whole of B8 while no shipped
    code path could reach them. A green suite is exactly what that looks like from the inside.
    """
    wanted = {"build_board", "build_tag_checklist"}
    callers: dict[str, set[str]] = {name: set() for name in wanted}
    for path in sorted(REPO.glob("core/**/*.py")) + sorted(REPO.glob("gui/**/*.py")):
        if path.match("core/submission/*"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and "submission" in (node.module or ""):
                for alias in node.names:
                    if alias.name in wanted:
                        callers[alias.name].add(str(path.relative_to(REPO)))
    for name, found in callers.items():
        assert found, f"{name} still has no production caller; it is reachable only from tests"


def test_the_controller_is_the_caller_and_carries_both_halves(tmp_path):
    """One real run, and the two fields a reader needs are populated from B8's own functions."""
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    assert result.state in (HUMAN_DECISION_REQUIRED, QUALIFIED_RESULT), result.reason
    assert result.candidates, "this rig is supposed to reach a gate"
    reported = [item for item in result.candidates if item.submission_gaps or item.human_steps]
    assert reported, "every candidate came back with no board and no procedure"
    item = reported[0]
    assert item.human_steps, "a candidate with gaps and no steps tells a human nothing to do"
    assert any(step.startswith("name_alpha:") for step in item.human_steps), item.human_steps
    for step in item.human_steps:
        assert ":" in step, step
    assert item.to_dict()["human_steps"] == list(item.human_steps), "--json must carry it too"


def test_no_ladder_is_no_board_rather_than_an_empty_one():
    """`None`, not a `Handoff` with nine unmeasured steps shown as nine unproblematic ones.

    `build_board` raises on a missing ladder deliberately. Swallowing that into an empty board is the
    one failure mode that would make this module worse than not existing.
    """
    assert submission_handoff("cand-1", None) is None


def test_a_board_that_refuses_becomes_a_note_and_not_a_lost_run():
    """A bystander to the research: the run is over by the time this is called.

    Exercised with a ladder-shaped object that is not a `LadderReport`, so `build_board` raises
    somewhere inside B8. The `Handoff` still comes back, still names the failure, and claims nothing
    about the candidate — `classification` is `UNKNOWN` rather than a guess.
    """

    class NotALadder:
        weight_band = "NOT_EVALUATED"
        clears_at = None

    found = submission_handoff("cand-1", NotALadder())

    assert isinstance(found, Handoff)
    assert found.classification == "UNKNOWN"
    assert found.gaps == () and found.steps == ()
    assert found.notes and "refused to build" in found.notes[0], found.notes


def test_nothing_on_the_checklist_arrives_ticked():
    """`build_tag_checklist` produces instructions; ticking one needs the name of who did it.

    Read off the rendered lines rather than off a `Checklist`, because the rendered line is what an
    operator sees. A step that arrived pre-ticked would be this system recording a human act.
    """
    found = submission_handoff("cand-1", _ladder(), config={"expression": "rank(close)"})

    assert found is not None and found.steps
    for step in found.steps:
        lowered = step.lower()
        assert "checked_by" not in lowered
        assert not lowered.startswith("[x]")


def test_the_handoff_manufactures_no_credential_shaped_text():
    """I7 at the one surface that renders free text from three B8 dataclasses at once."""
    found = submission_handoff(
        "cand-1", _ladder(), config={"expression": "rank(close)"}, fields=["close"],
    )

    assert found is not None
    haystack = repr(found.to_dict()).lower()
    for needle in ("authorization", "bearer ", "api_key", "apikey", "sk-", "cookie", "password",
                   "secret=", "token=", "persona"):
        assert needle not in haystack, needle


def test_the_gaps_quote_the_platforms_own_remedy_verbatim():
    """E-20: the remedy is B1's string, carried through rather than reflowed.

    Run against a ladder with a *real* failure — `_ladder()` alone clears every step, so a loop over
    its `failures` would assert nothing and pass — and the assertion is that every failing step
    reaches `gaps` with its own remedy text intact. A report that summarised the remedy would be
    quoting the platform inexactly on the one screen where a human decides whether its words apply.
    """
    report = _ladder(max_weight=0.5, correlation=0.95)
    assert report.failures, "this fixture must fail a step or the loop below proves nothing"
    found = submission_handoff("cand-1", report, config={"expression": "rank(close)"})

    assert found is not None
    for step in report.failures:
        remedy = step.remedy or "(no remedy recorded)"
        assert any(str(step.name) in gap and remedy in gap for gap in found.gaps), (
            step.name, remedy, found.gaps,
        )
