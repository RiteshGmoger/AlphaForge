"""Tests for the B7 review gate itself (`scripts/b7_review_gate.py`).

The gate is the thing `CLAUDE.md` tells an agent to trust before claiming B7 complete, so its
own defects are the expensive kind: a gate that cannot start, or that miscounts, produces a
verdict nobody re-checks. B6's gate shipped three such defects and each is asserted against
here, because the B7 gate is the same shape and would have inherited all three:

1. the commands were hardcoded to ``"python"``, which does not exist on hosts that ship only
   ``python3`` — the gate died with ``FileNotFoundError`` before recording anything;
2. the test paths are repo-relative, so invoking the gate from a subdirectory ran pytest
   against nothing and reported a clean "0 passed";
3. ``warnings`` and ``warning`` were counted separately and summed, so every run doubled its
   warning count and the full gate failed its own ``max_warnings`` baseline.

None of these are visible from reading the gate's output, which is exactly why they lasted.

One assertion here is B7's own rather than inherited: every path the focused step names must be
a file that exists. B7's focused set names twenty test files, and a renamed module turns its
entry into a silent no-op that lowers the count without failing anything — which the
``min_passed`` floor would then be quietly adjusted to accommodate.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GATE_PATH = REPO_ROOT / "scripts" / "b7_review_gate.py"


def _load_gate():
    """Import the gate by path: `scripts/` is not a package and must not become one.

    The module is registered in ``sys.modules`` *before* it executes because ``@dataclass``
    resolves its annotations through ``sys.modules[cls.__module__]``; without that the gate's
    own ``GateStep`` raises ``AttributeError`` on a ``None`` module during import.
    """
    spec = importlib.util.spec_from_file_location("_b7_review_gate", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


@pytest.fixture(scope="module")
def gate():
    assert GATE_PATH.is_file(), f"the gate script is missing: {GATE_PATH}"
    return _load_gate()


def test_the_gate_runs_pytest_through_this_interpreter_not_a_bare_python(gate):
    """Defect 1. ``sys.executable`` also guarantees the venv that has the dependencies."""
    assert gate.PYTHON == (sys.executable or "python3",)
    for step in (gate.EXPANDED, gate.FOCUSED, gate.FULL):
        assert step.command[0] == (sys.executable or "python3")
        assert step.command[1:3] == ("-m", "pytest")
        assert "python" not in step.command[1:], f"{step.name} still names a bare interpreter"


def test_the_gate_resolves_its_paths_from_the_repo_not_the_cwd(gate):
    """Defect 2. Repo-relative test paths plus an arbitrary cwd is a silent zero-test pass."""
    assert gate.REPO_ROOT == REPO_ROOT
    for step in (gate.EXPANDED, gate.FOCUSED):
        for argument in step.command:
            if argument.startswith("tests/"):
                assert (gate.REPO_ROOT / argument).is_file(), f"{step.name} names {argument}"


def test_the_focused_set_covers_every_b7_test_module(gate):
    """B7's own assertion, and the reason this file is in the focused set.

    A B7 test module that nobody runs on ``--quick`` is a module whose regressions are found on
    the next full run at the earliest, and B7's failure modes — a reservation released on
    inconclusive evidence, a local row that became promotable — are exactly the ones a reviewer
    will not spot by reading a diff.

    ``tests/test_quartermaster_reconciler.py`` is deliberately absent: it exercises B3's
    reconciler, not B7's, and pulling another part's suite into this gate makes B7's verdict
    depend on B3's baseline.
    """
    named = {argument for argument in gate.FOCUSED.command if argument.startswith("tests/")}
    on_disk = {
        f"tests/{path.name}"
        for path in sorted((REPO_ROOT / "tests").glob("test_b7_*.py"))
    }
    missing = sorted(on_disk - named - {"tests/test_b7_review_gate.py"})
    assert missing == [], f"B7 test modules the focused gate never runs: {missing}"
    assert "tests/test_b7_review_gate.py" in named, "the gate must measure its own parser"


@pytest.mark.parametrize(
    ("summary", "label", "expected"),
    [
        ("2900 passed, 1 skipped, 5 warnings in 94.94s", "warning", 5),
        ("2900 passed, 1 warning in 94.94s", "warning", 1),
        ("2900 passed in 94.94s", "warning", 0),
        ("2 failed, 2898 passed, 5 warnings in 95.01s", "failed", 2),
        ("2 failed, 2898 passed, 5 warnings in 95.01s", "passed", 2898),
        ("1 error in 0.11s", "error", 1),
        ("3 errors in 0.20s", "error", 3),
        ("1 error in 0.11s", "failed", 0),
    ],
)
def test_counts_collapse_singular_and_plural_into_one_match(gate, summary, label, expected):
    """Defect 3, as arithmetic: the plural must be matched once, not once per spelling."""
    assert gate._extract_count(summary, label) == expected


def test_a_five_warning_run_is_reported_as_five_not_ten(gate):
    """The regression itself. 5 + 5 = 10 was the bug; the baseline is ``max_warnings=5``.

    Five is not an arbitrary ceiling: the suite carries exactly five pre-existing
    ``PytestReturnNotNoneWarning``s, from `tests/test_ollama.py` and
    `tests/test_simulation_fix.py`, neither of which is B7's. A sixth means something new.
    """
    summary = gate._summary_of("....\n\n2900 passed, 1 skipped, 5 warnings in 94.94s\n")
    assert gate._extract_count(summary, "warning") == 5
    assert gate.FULL.max_warnings is not None
    assert gate._extract_count(summary, "warning") <= gate.FULL.max_warnings


def test_the_tally_is_read_from_pytests_last_summary_line(gate):
    """A count scraped from all output is a count of whatever the tests printed.

    The captured stdout here contains ``99 passed in 1.00s`` inside a test's own output, which a
    whole-text scan would return instead of the run's real total.
    """
    noisy = (
        "captured stdout: pretending to report 99 passed in 1.00s\n"
        "some other line\n"
        "2900 passed, 1 skipped, 5 warnings in 94.94s\n"
    )
    assert gate._extract_count(gate._summary_of(noisy), "passed") == 2900


def test_output_with_no_tally_at_all_does_not_read_as_a_clean_run(gate):
    """A crash before pytest's tally must not parse as zero failures and zero warnings.

    ``_summary_of`` falls back to the whole text so a collection error stays visible, and the
    step still fails on ``returncode`` regardless — but a fallback that returned ``""`` would
    make a broken run indistinguishable from a quiet one in the evidence JSON.
    """
    broken = "Traceback (most recent call last):\nImportError: no module named core\n"
    assert gate._summary_of(broken) == broken
    assert gate._extract_count(gate._summary_of(broken), "passed") == 0


def test_a_gate_that_cannot_launch_reports_a_failure_instead_of_raising(gate):
    """Defect 1's consequence: an unhandled ``OSError`` wrote no evidence file at all.

    A review gate that crashes is worse than no gate, because the instructions still record that
    it was run. So the missing interpreter has to arrive as a FAIL row.
    """
    step = gate.GateStep(
        name="broken",
        command=("/nonexistent/interpreter-that-cannot-exist", "-m", "pytest"),
        min_passed=1,
    )
    result = gate._run(step)
    assert result.ok is False
    assert result.returncode == -1
    assert result.passed == 0
    assert "could not launch" in result.reason


def test_every_failure_mode_is_named_in_the_reason(gate):
    """The evidence JSON is the handoff artefact, so ``ok=False`` must say *why*."""
    step = gate.GateStep(name="s", command=gate.PYTHON + ("-c", "pass"), min_passed=99)
    result = gate._run(step)
    assert result.ok is False
    assert "min_passed=99" in result.reason


def test_the_baselines_are_ordered_and_non_trivial(gate):
    """Baselines that drifted below the real counts would pass a gutted suite.

    Ordering is a contract, not a coincidence: the expanded pair is a subset of the focused set,
    which is a subset of the full run, so a focused baseline at or below the expanded one means
    one of the three stopped measuring what it claims to.
    """
    assert gate.EXPANDED.min_passed < gate.FOCUSED.min_passed < gate.FULL.min_passed
    assert gate.EXPANDED.min_passed >= 52
    assert gate.FOCUSED.min_passed >= 1591
    assert gate.FULL.min_passed >= 2900
    assert gate.FULL.max_warnings == 5
    # `--quick` must skip only the full regression, never a B7-specific step.
    assert gate.FULL.name == "full"
    # §35.1's ten adversarial attempts are acceptance ids A-1…A-10, so they belong on the step
    # agents actually run mid-task rather than on a full regression only.
    assert "tests/test_b7_adversarial_pass.py" in gate.FOCUSED.command
    # Both evidence-map guards, for the same reason plus one of their own: they are what makes
    # §36.1's "every case, every identifier" checkable, and a citation gone stale behind a
    # rename has to fail on `--quick`.
    assert "tests/test_b7_spec_cases.py" in gate.FOCUSED.command
    assert "tests/test_b7_expanded_contracts.py" in gate.FOCUSED.command
    assert "tests/test_b7_spec_cases.py" in gate.EXPANDED.command
    assert "tests/test_b7_expanded_contracts.py" in gate.EXPANDED.command
