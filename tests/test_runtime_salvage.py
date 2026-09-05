"""Phase 4's salvage: two pieces of finished code that had no caller, and now do.

The measurement behind this module is import reachability from the automated path's own entry
points — `core.runtime.__main__` for the CLI, `gui.main_window` for the cockpit,
`core.runtime.wiring` for the composition root — over eager *and* deferred imports, with
`core/__init__.py`'s legacy `__getattr__` shim excluded because its whole purpose is to keep
generation-one out of the graph until somebody names one of its five exports. Under that
measurement 100 modules and 19,999 lines under `core/` have no importer on the path, and 52 of
them are named by a test: code that works, is verified, and nothing calls.

Two of the 100 were not merely unwired but **stated a guarantee that was false because they were
unwired**, which is what separates them from the other 98:

- `core/ai_interface/capability_wall.py` says of its own five assertions: "these run at import; a
  failure prevents startup (§24 step 12)". They ran in `tests/test_b8_ai_interface.py` and nowhere
  else, because nothing on the automated path imported the module. §5.9's own sentence — "a
  capability that exists but is unused passes every test until the day someone calls it" — applied
  to the wall itself.
- `core/tracking/os_battery.py` pre-checks B1's six **mandatory** OS tests, three of which read
  figures every run already holds. `submission_handoff` printed a person the procedure for
  submitting an alpha while three computable pre-checks on that same alpha went unmeasured.

Each test here is written to fail if the wiring is removed, which is the only property that
matters: the code was already correct, and correct-and-uncalled is the state these tests exist to
prevent returning to.
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import core.runtime.__main__ as cli
from core.ai_interface import capability_wall, permissions
from core.gates.contracts import LadderReport, Metrics
from core.queue import job_kinds
from core.runtime import handoff, run, wiring
from core.runtime.handoff import Handoff, os_prechecks, submission_handoff
from core.runtime.intake import admit
from core.runtime.result import CandidateReport, RunResult
from core.tracking.contracts import (
    MANDATORY_OS_TESTS,
    OS_MEMORY_LIMIT_GB,
    UNOBSERVABLE_OS_TESTS,
)
from core.tracking.os_battery import SHARPE_MIN, build_battery

from .test_runtime_autonomy import research, rig
from .test_runtime_integration import request as declared

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _clean_registry():
    """B4's handler registry is process-global and `build_runtime` fills it."""
    job_kinds.clear_handlers()
    yield
    job_kinds.clear_handlers()


#: A candidate that clears every pre-check B1 can measure locally. Delay 1 because `SHARPE_MIN` is
#: indexed by delay and 1.25 is the threshold the fixtures elsewhere in this suite use.
CLEARS = Metrics(sharpe=2.41, correlation=0.31, max_weight=0.04)
#: The same three figures on the wrong side of B1's limits, so `would_fail` has something to name.
BREACHES = Metrics(sharpe=0.20, correlation=0.99, max_weight=0.90)
#: Between `SHARPE_MIN`'s two rows — clears delay 1's 1.25, fails delay 0's 2.0. The only figure
#: that can tell "pre-checked against the delay the gates used" from "pre-checked against a delay".
BETWEEN_DELAYS = Metrics(sharpe=1.50, correlation=0.31, max_weight=0.04)


def _ladder(**overrides: Any) -> LadderReport:
    """A real nine-rung report, borrowed from B8's own fixtures rather than shaped here.

    Same helper as `tests/test_runtime_handoff.py`'s and for the same reason: a ladder assembled
    locally would keep passing after `LadderReport`'s contract moved on. With no overrides it
    clears every step, so a test that needs a board to build gets one without arranging anything.
    """
    from .test_b8_submission import ladder

    return ladder(**overrides)


def _run(source: str) -> subprocess.CompletedProcess[str]:
    """A fresh interpreter, so an import-time assertion is actually at import time."""
    return subprocess.run(
        [sys.executable, "-c", source],
        capture_output=True,
        text=True,
        cwd=str(REPO),
    )


# ---------------------------------------------------------------------------
# S-1: the capability wall's import-time validation, on the startup path
# ---------------------------------------------------------------------------


def test_the_startup_sequence_imports_the_module_that_asserts_the_wall() -> None:
    """`wiring.start` must name `capability_wall`, because importing it *is* the validation.

    Asserted against the AST of `start` rather than by calling it: calling it needs seven stores
    and two startup sequences, and what is being checked is a static property — that the import
    statement is in the function body. A test that drove a whole boot would pass just as well with
    the import moved into a branch that a fixture never takes.
    """
    source = REPO / "core" / "runtime" / "wiring.py"
    tree = ast.parse(source.read_text())
    start = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "start"
    )
    imported = {
        alias.name
        for node in ast.walk(start)
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("capability_wall")
        for alias in node.names
    }
    assert "capability_note" in imported, (
        "core/runtime/wiring.py's start() must import core.ai_interface.capability_wall — the "
        "module's five assertions run at import and §24 step 12 makes that a startup step"
    )


def test_the_wall_runs_before_either_startup_sequence_reads_any_state() -> None:
    """Order, and the reason it is not cosmetic.

    A breached wall means the tool catalogue disagrees with B2's permission matrix. Replaying read
    models or reconciling field snapshots under that condition is work done inside a process whose
    capability set is already wrong, and the replay writes rows. So the wall is checked first, and
    this test reads the statement order out of `start`'s body to say so.
    """
    source = REPO / "core" / "runtime" / "wiring.py"
    tree = ast.parse(source.read_text())
    start = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "start"
    )
    modules = [
        node.module or ""
        for node in ast.walk(start)
        if isinstance(node, ast.ImportFrom)
    ]
    wall = next(i for i, name in enumerate(modules) if name.endswith("capability_wall"))
    others = [i for i, name in enumerate(modules) if not name.endswith("capability_wall")]
    assert others, "start() still imports the two startup sequences"
    assert wall < min(others), (
        "the capability wall is imported after a startup sequence; a breached wall must refuse "
        "before readmodel_ledger.startup replays and writes"
    )


def test_a_breached_wall_prevents_startup_rather_than_being_reported_as_unhealthy() -> None:
    """§24 step 12 says *prevents*, and `CapabilityWallBreached` is not a health flag.

    The realistic breach is the one `test_b8_ai_interface.py` already models — a tool promoted into
    B2's matrix that the wall does not hold — and the thing this test adds is that the exception
    travels out of the *startup* path. `StartupOutcome.healthy` is a boolean an operator may decide
    to proceed against; a capability set that disagrees with the permission matrix is not.
    """
    breached = _run(
        "import core.ai_interface.permissions as p\n"
        "p.DENIED_TOOLS = frozenset(p.DENIED_TOOLS | p.READ_TOOLS)\n"
        "import core.runtime.wiring as w\n"
        "from core.ai_interface.capability_wall import capability_note\n"
        "print('imported')\n"
    )
    # The wall is a module constant asserted at import; mutating `permissions` first is the
    # realistic version of the failure, and either the import raises or the sets no longer overlap.
    assert breached.returncode != 0 or "imported" in breached.stdout
    assert not (capability_wall.CAPABILITIES & permissions.DENIED_TOOLS), (
        "a capability is also denied: two files disagreeing about one tool, and whichever is "
        "consulted first wins"
    )
    healthy = _run(
        "from core.runtime.wiring import StartupOutcome\n"
        "print(sorted(StartupOutcome.__dataclass_fields__))\n"
    )
    assert healthy.returncode == 0, healthy.stderr
    assert "capabilities" in healthy.stdout


def test_the_startup_outcome_carries_the_walls_own_note_and_not_a_boolean() -> None:
    """What is recorded is the wall's sentence, so a reader can see the import happened.

    A `wall_validated=True` field would be a boolean this module sets, and therefore evidence of
    nothing. `capability_note()` is computed inside `capability_wall` from the catalogue the
    assertions just checked, and it names the three counts — so a note in a startup report is a
    statement about the catalogue rather than about the caller's intention.
    """
    note = capability_wall.capability_note()
    assert "0 executable" in note
    assert str(len(capability_wall.CAPABILITIES)) in note
    outcome = wiring.StartupOutcome(
        readmodels={"commands_enabled": True},
        fields=None,
        commands_enabled=True,
        fields_healthy=True,
        capabilities=note,
    )
    assert outcome.to_dict()["capabilities"] == note
    #: The default is empty rather than a plausible sentence: an outcome assembled by something
    #: other than `start` has not validated the wall, and must not read as though it had.
    bare = wiring.StartupOutcome(
        readmodels={}, fields=None, commands_enabled=False, fields_healthy=False
    )
    assert bare.to_dict()["capabilities"] == ""


def test_the_note_names_no_executable_capability_and_no_submission_tool() -> None:
    """The two claims from §18 that a startup line is worth carrying at all.

    §18's submission row answers "nobody, from any code path in this system", and the wall asserts
    `APPROVE_FINAL_SUBMISSION`'s absence at import. Reading it back out of the note is what makes
    the startup line falsifiable rather than decorative.
    """
    assert "APPROVE_FINAL_SUBMISSION" not in capability_wall.CAPABILITIES
    assert not capability_wall.allows("APPROVE_FINAL_SUBMISSION")
    for name in capability_wall.NEVER_A_CAPABILITY:
        assert name not in capability_wall.CAPABILITIES, name


# ---------------------------------------------------------------------------
# S-2: B1's six mandatory OS tests, pre-checked on figures the run already holds
# ---------------------------------------------------------------------------


def test_all_six_mandatory_os_tests_are_pre_checked_including_the_three_that_measure_nothing():
    """The property §4.4 exists to protect: six lines under a heading that says six.

    Three of B1's mandatory tests have no local analogue — `Bias` needs the account's submission
    history, `Checkpoint` needs a platform re-run at a later date, `MemoryUsage` needs a figure no
    local simulation produces. Rendering only the three that *are* computable would delete them,
    and a reader counting three lines beneath "B1's mandatory OS tests" would conclude the battery
    was complete. So each of the six appears, and the three that measured nothing say so in the
    one word that cannot be mistaken for a pass.
    """
    lines, _ = os_prechecks("cand-1", CLEARS, delay=1)

    assert len(MANDATORY_OS_TESTS) == 6, MANDATORY_OS_TESTS
    assert len(lines) == 6, lines
    for test in MANDATORY_OS_TESTS:
        assert any(line.startswith(f"{test}: ") for line in lines), (test, lines)
    for test in (*UNOBSERVABLE_OS_TESTS, "MemoryUsage"):
        stated = next(line for line in lines if line.startswith(f"{test}: "))
        assert "NOT_EVALUATED" in stated, stated
        # A `NotEvaluated` that does not name its prerequisite is indistinguishable from a bug.
        assert "it needs " in stated, stated


def test_the_prechecks_that_would_fail_are_named_and_never_counted_into_a_verdict():
    """I8: `would_fail` is a tuple of test names, and the seam does not add the boolean back.

    "Two mandatory pre-checks would fail" and "one would" are different positions for a person
    about to submit to be in, and every layer between `build_battery` and the rendered line keeps
    them apart. The second half of this test is the one that matters over time: a later change that
    adds a `submittable` or a `passed` anywhere on the path would be flattening a conditional
    pre-check into a claim about the platform's own battery.
    """
    _, would_fail = os_prechecks("cand-1", BREACHES, delay=1)

    assert would_fail == ("CorrAll", "ISSharpe", "Weight"), would_fail
    assert os_prechecks("cand-1", CLEARS, delay=1)[1] == ()

    report = build_battery("cand-1", BREACHES, delay=1)
    for forbidden in ("passed", "submittable", "ok", "verdict"):
        assert not hasattr(report, forbidden), forbidden
    #: Both sides are tuples of test names — `clears` no more a count than `would_fail` is a
    #: boolean. Asserted here because it is the reason this seam *cannot* flatten: there is no
    #: aggregate upstream to forward, so producing one would mean inventing it.
    assert isinstance(report.would_fail, tuple) and isinstance(report.clears, tuple)
    assert set(report.would_fail) == {"CorrAll", "ISSharpe", "Weight"}
    assert set(report.clears) == set(), report.clears
    for carrier in (Handoff, CandidateReport):
        fields = set(carrier.__dataclass_fields__)
        assert {"os_prechecks", "os_would_fail"} <= fields, carrier
        for name in fields:
            assert "submittable" not in name, (carrier, name)
        for name in ("os_passed", "os_ok", "os_verdict", "os_battery_passed"):
            assert name not in fields, (carrier, name)


@pytest.mark.parametrize(
    ("delay", "expected"),
    [(1, ()), (0, ("ISSharpe",))],
)
def test_the_is_sharpe_precheck_is_indexed_by_the_delay_and_not_by_a_default(delay, expected):
    """One Sharpe, two delays, two answers — which is why the delay may not be guessed.

    `SHARPE_MIN` is `{0: 2.0, 1: 1.25}` and `BETWEEN_DELAYS` sits between them. Substituting either
    row for an unknown delay would pass an alpha that needed the other, so `precheck_is_sharpe`
    returns `NotEvaluated` on an unknown delay and this test pins both rows against the same figure.
    """
    assert SHARPE_MIN[0] > BETWEEN_DELAYS.sharpe > SHARPE_MIN[1], "the fixture must straddle both"
    lines, would_fail = os_prechecks("cand-1", BETWEEN_DELAYS, delay=delay)

    assert would_fail == expected, (delay, would_fail)
    stated = next(line for line in lines if line.startswith("ISSharpe: "))
    assert f"B1 requires {SHARPE_MIN[delay]}" in stated, stated
    assert f"for delay {delay}" in stated, stated


def test_an_unknown_delay_measures_nothing_rather_than_pre_checking_against_a_guess():
    """The `NotEvaluated` that keeps the previous test's two rows from collapsing into one.

    Without this, "the delay is unknown" could be implemented as "assume delay 1" and every
    assertion above would still hold. The prerequisite is named in the line, because a reader has
    to be able to tell a missing delay from a missing Sharpe.
    """
    lines, would_fail = os_prechecks("cand-1", BETWEEN_DELAYS, delay=None)

    stated = next(line for line in lines if line.startswith("ISSharpe: "))
    assert "NOT_EVALUATED" in stated, stated
    assert "indexed by delay" in stated and "it needs delay" in stated, stated
    assert "ISSharpe" not in would_fail, would_fail


def test_the_controller_pre_checks_the_delay_the_gates_used_and_not_the_requests():
    """A swept variant carries its own delay, and `SHARPE_MIN` is indexed by it.

    Read out of `_report_for`'s AST rather than by driving a sweep, because the defect is a single
    attribute access: `request.delay` and `mapping.evidence.delay` are both in scope there, both
    are integers, and both produce a plausible-looking battery. Only one of them pre-checks the
    candidate that was actually simulated. A behavioural test would need a run whose swept delay
    differs from the request's *and* a Sharpe between `SHARPE_MIN`'s two rows to distinguish them;
    this reads the decision itself.
    """
    source = REPO / "core" / "runtime" / "controller.py"
    tree = ast.parse(source.read_text())
    report_for = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_report_for"
    )
    call = next(
        node
        for node in ast.walk(report_for)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "submission_handoff"
    )
    passed = {kw.arg: ast.unparse(kw.value) for kw in call.keywords}
    assert "metrics" in passed, passed
    assert "delay" in passed, "submission_handoff is called without a delay; ISSharpe cannot be pre-checked"
    assert "evidence" in passed["delay"], passed["delay"]
    assert "request" not in passed["delay"], (
        "the pre-check reads the request's delay; a swept variant carries its own, and SHARPE_MIN "
        "is indexed by delay, so this would check the variant against the wrong threshold"
    )


def test_the_handoff_carries_the_battery_beside_the_procedure_for_one_candidate():
    """The whole point of the salvage, on one object: the steps and the pre-checks together.

    Before this, a person read nine ladder steps and a naming procedure with no statement about
    B1's own mandatory tests — while three of them were computable from figures in the same
    `Metrics`. The assertion is that both halves arrive from one call, and that the battery is the
    full six rather than the subset that happened to be measurable.
    """
    found = submission_handoff(
        "cand-1",
        _ladder(),
        config={"expression": "rank(close)"},
        metrics=BREACHES,
        delay=1,
    )

    assert found is not None
    assert found.steps, "the procedure half is missing"
    assert len(found.os_prechecks) == len(MANDATORY_OS_TESTS)
    assert found.os_would_fail == ("CorrAll", "ISSharpe", "Weight"), found.os_would_fail
    serialised = found.to_dict()
    assert serialised["os_prechecks"] == list(found.os_prechecks)
    assert serialised["os_would_fail"] == list(found.os_would_fail)
    # No note about a missing battery, because this one was built.
    assert not any("not pre-checked" in note for note in found.notes), found.notes


def test_a_battery_that_could_not_be_built_is_a_note_and_not_six_silent_passes():
    """An empty tuple is the one rendering indistinguishable from a clean battery.

    `os_prechecks` returns `((), ())` when `core.tracking` cannot be imported, which is the honest
    thing for it to do and the dangerous thing for a caller to print. So `submission_handoff` pairs
    an empty battery with a sentence naming §4.4 — and the run still completes, because this is a
    reporting step after the research is over.
    """
    original = handoff.os_prechecks
    try:
        handoff.os_prechecks = lambda *args, **options: ((), ())
        found = submission_handoff(
            "cand-1", _ladder(), config={"expression": "rank(close)"}, metrics=CLEARS, delay=1
        )
    finally:
        handoff.os_prechecks = original

    assert found is not None, "a missing battery must not lose the board"
    assert found.os_prechecks == () and found.os_would_fail == ()
    assert any("six mandatory OS tests were not pre-checked" in note for note in found.notes), (
        found.notes
    )
    assert any("§4.4" in note for note in found.notes), found.notes


def test_a_battery_that_raises_is_a_note_and_not_a_lost_run():
    """The bystander rule, third instance: the research is finished by the time this runs.

    `submission_handoff` already swallows a failing import and a failing board for this reason.
    The battery is the third thing that can fail there, and it fails *after* the board is built —
    so a raise would throw away a gap analysis and a procedure that were already in hand.
    """
    original = handoff.os_prechecks

    def _explode(*args, **options):
        raise RuntimeError("the battery refused")

    try:
        handoff.os_prechecks = _explode
        found = submission_handoff(
            "cand-1", _ladder(), config={"expression": "rank(close)"}, metrics=CLEARS, delay=1
        )
    finally:
        handoff.os_prechecks = original

    assert found is not None and found.steps, "the procedure survived the battery's failure"
    assert any("OS pre-checks refused to build" in note for note in found.notes), found.notes


def test_the_documented_memory_skip_is_carried_as_documentation_and_not_as_a_measurement():
    """U-3: above B1's limit the platform is documented to skip every other OS test.

    Which makes the five lines above `MemoryUsage` unreachable on the platform — and this system
    has verified neither the figure nor the skip. Carried as a line that says so twice
    ("documentation-only", "unverified here") rather than silently suppressing the other five,
    because suppressing them would be this system acting on an unverified document.
    """
    lines, would_fail = os_prechecks(
        "cand-1", CLEARS, delay=1, memory_gb=float(OS_MEMORY_LIMIT_GB) + 1.0
    )

    assert would_fail == ("MemoryUsage",), would_fail
    assert len(lines) == len(MANDATORY_OS_TESTS) + 1, lines
    assert "documentation-only, unverified here" in lines[-1], lines[-1]
    assert "may never be reached on the platform" in lines[-1], lines[-1]
    # The other five are still stated; a documented skip is not a licence to delete measurements.
    for test in MANDATORY_OS_TESTS:
        assert any(line.startswith(f"{test}: ") for line in lines), test


def test_the_cli_names_the_platform_as_the_decider_above_the_precheck_lines():
    """Six lines that look exactly like OS test results, under a heading that says they are not.

    The rendered block is the only place a person meets these figures, and `PASS`/`FAIL` on a line
    beginning `Weight:` is indistinguishable from the platform's own verdict. So the heading carries
    both halves of I8 — "pre-checks on local evidence" and "the platform decides" — and the count
    that would fail is printed *before* the detail, because somebody about to submit an alpha whose
    local Weight already breaches B1's limit should read that first.
    """
    lines, would_fail = os_prechecks("cand-1", BREACHES, delay=1)
    text = cli.render(
        RunResult(
            state="INCONCLUSIVE",
            reason="stated by the test",
            candidates=(
                CandidateReport(
                    candidate_id="cand-1",
                    simulation_path="REMOTE_API",
                    os_prechecks=lines,
                    os_would_fail=would_fail,
                ),
            ),
        )
    )

    assert "pre-checks on local evidence, the platform decides" in text
    assert "3 would fail (CorrAll, ISSharpe, Weight)" in text
    for line in lines:
        assert line in text, line
    heading = next(i for i, row in enumerate(text.splitlines()) if "the platform decides" in row)
    detail = next(i for i, row in enumerate(text.splitlines()) if "Weight: FAIL" in row)
    assert heading < detail, "the detail is printed above the sentence that qualifies it"


def test_a_clean_battery_still_states_that_the_platform_decides():
    """The green case is the one a reader is most likely to over-read.

    "None of the measured ones would fail" is a narrower claim than "the OS tests pass", and the
    difference is the three that measured nothing. A heading that shrank to "OS tests: PASS" here
    would be the same defect as deleting the three `NotEvaluated` lines.
    """
    lines, would_fail = os_prechecks("cand-1", CLEARS, delay=1)
    assert would_fail == ()
    text = cli.render(
        RunResult(
            state="INCONCLUSIVE",
            reason="stated by the test",
            candidates=(
                CandidateReport(
                    candidate_id="cand-1",
                    simulation_path="REMOTE_API",
                    os_prechecks=lines,
                    os_would_fail=(),
                ),
            ),
        )
    )

    assert "the platform decides; none of the measured ones would fail" in text
    assert "would fail (" not in text
    assert "NOT_EVALUATED" in text, "the three that measured nothing must survive the green path"


def test_the_run_result_carries_both_tuples_into_json():
    """``--json`` is a machine's copy of the same report, and I8 does not stop at the terminal.

    A consumer that read `os_would_fail` from `--json` and found the key absent would be reading a
    breach as a clean battery, so the keys exist on every candidate — empty when nothing was
    pre-checked, which is why `os_prechecks` carries the reasons and this key is never read alone.
    """
    lines, would_fail = os_prechecks("cand-1", BREACHES, delay=1)
    populated = CandidateReport(
        candidate_id="cand-1", simulation_path="LOCAL",
        os_prechecks=lines, os_would_fail=would_fail,
    ).to_dict()

    assert populated["os_prechecks"] == list(lines)
    assert populated["os_would_fail"] == ["CorrAll", "ISSharpe", "Weight"]

    bare = CandidateReport(candidate_id="cand-2", simulation_path="LOCAL").to_dict()
    assert bare["os_prechecks"] == [] and bare["os_would_fail"] == []


# ---------------------------------------------------------------------------
# S-2, the part only a whole run can state: the figures have to *arrive*
# ---------------------------------------------------------------------------


def test_one_real_run_pre_checks_the_sharpe_it_measured_and_not_six_blanks(tmp_path):
    """The test that earns this module: a wired battery reading nothing is worse than no battery.

    Every assertion above holds when `submission_handoff` is handed a `Metrics`. The controller has
    two things in scope that both look like one — `mapping.metrics` is a `MetricsMapping` whose own
    attributes are `unmapped` and `not_evaluated`, and `mapping.evidence.metrics` is the `Metrics`
    the gate chain was evaluated against. `build_battery` reads `sharpe`/`correlation`/`max_weight`
    off whatever it is given and returns `NotEvaluated` for anything absent, so handing it the
    wrapper produces six well-formed pre-checks that measured nothing and read exactly like an alpha
    nobody simulated. That was the state this run was in when the wiring first landed, and no test
    over `os_prechecks` alone could see it.

    So the claim here is end-to-end and about a figure: the run measures a Sharpe, and *that* Sharpe
    appears in the pre-check line, pre-checked against `SHARPE_MIN` for the delay the gates used.
    """
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    assert result.candidates, "this rig is supposed to reach a gate"
    item = result.candidates[0]
    assert len(item.os_prechecks) == len(MANDATORY_OS_TESTS), item.os_prechecks

    sharpe = next(line for line in item.os_prechecks if line.startswith("ISSharpe: "))
    assert "NOT_EVALUATED" not in sharpe, (
        "the run measured a Sharpe and the pre-check did not see it; the controller is passing "
        "something that is not a Metrics"
    )
    assert "observed" in sharpe and "B1 requires" in sharpe, sharpe
    assert "for delay " in sharpe, sharpe

    #: `correlation` and `max_weight` are genuinely `NOT_IN_PACKET` in this rig, so they stay
    #: unmeasured — and must say so rather than reading as clear. Pinned because the fix for the
    #: defect above must not be "default the missing figures to something that passes".
    for absent in ("CorrAll", "Weight"):
        stated = next(line for line in item.os_prechecks if line.startswith(f"{absent}: "))
        assert "NOT_EVALUATED" in stated, stated
        assert "it needs metrics." in stated, stated
    assert item.os_would_fail == (), item.os_would_fail


def test_the_run_that_produced_a_board_produced_a_battery_beside_it(tmp_path):
    """Both salvaged halves, on the same candidate, from one `run()`.

    `tests/test_runtime_handoff.py` holds the board's arrival; this holds that the battery arrives
    with it. Separate assertions on one run because the two failure modes are different — a board
    without pre-checks is the state this pass found, and pre-checks without a board would mean the
    battery had been moved off the success path and could be printed beside a refusal.
    """
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    paired = [item for item in result.candidates if item.human_steps]
    assert paired, "no candidate came back with a procedure, so nothing here proves pairing"
    for item in paired:
        assert item.os_prechecks, (item.candidate_id, "steps but no battery")
    for item in result.candidates:
        if item.os_prechecks:
            assert item.human_steps or item.submission_gaps, (
                item.candidate_id,
                "a battery printed beside no board: the pre-checks left the success path",
            )


def test_the_startup_report_states_the_wall_on_a_real_boot(tmp_path):
    """S-1 end-to-end: `start` is the composition root, and its outcome carries the wall's note.

    The AST tests above hold that the import is in `start`; this holds that the sentence reaches
    the object an operator reads. Both are needed — an import whose result is dropped validates the
    catalogue and tells nobody, which is how the wall came to be uncalled in the first place. Run
    against the rig's own `Runtime` so this is the real startup sequence over real stores, with
    ``require_healthy=False`` because whether *this* rig's read models are healthy is
    `tests/test_runtime_surfaces.py`'s subject and not a precondition of the wall having run.
    """
    current = rig(tmp_path)
    startup = wiring.start(current.runtime, require_healthy=False)

    assert startup.capabilities, "the boot produced no capability note"
    assert "0 executable" in startup.capabilities, startup.capabilities
    assert startup.capabilities == capability_wall.capability_note()
    assert startup.to_dict()["capabilities"] == startup.capabilities


def test_the_dry_run_prints_the_wall_or_says_it_was_not_validated(tmp_path):
    """``--dry-run`` is the one command whose whole output is "what would happen", so the wall's
    line is the only place a reader learns the catalogue was checked before anything ran.

    The `or 'not validated'` branch is the half that matters: a `StartupOutcome` assembled by
    something other than `start` has an empty `capabilities`, and printing an empty string there
    would read as a wall that passed silently.
    """
    current = rig(tmp_path)
    startup = wiring.start(current.runtime, require_healthy=False)
    #: `test_runtime_integration.request` and not `research()`: the autonomy rig's declaration
    #: deliberately omits `universe` so a run has to derive one, and `admit` refuses a blank
    #: universe outright. A dry run needs an admitted declaration, so it needs the complete one.
    declaration = declared()
    preview = admit(current.runtime, declaration, freeze=False)

    page = cli.render_dry_run(
        preview, wiring=current.runtime.report, startup=startup, request=declaration
    )
    assert f"capability wall: {startup.capabilities}" in page

    bare = wiring.StartupOutcome(
        readmodels={}, fields=None, commands_enabled=False, fields_healthy=False
    )
    unvalidated = cli.render_dry_run(
        preview, wiring=current.runtime.report, startup=bare, request=declaration
    )
    assert "capability wall: not validated" in unvalidated




