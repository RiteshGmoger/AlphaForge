"""Tests for the B8 review gate itself (`scripts/b8_review_gate.py`).

The gate is the thing `CLAUDE.md` tells an agent to trust before claiming B8 complete, so its own
defects are the expensive kind: a gate that cannot start, or that miscounts, produces a verdict
nobody re-checks. B6's gate shipped three such defects and each is asserted against here, because
B8's gate is the same shape and would have inherited all three:

1. the commands were hardcoded to ``"python"``, which does not exist on hosts that ship only
   ``python3`` — the gate died with ``FileNotFoundError`` before recording anything;
2. the test paths are repo-relative, so invoking the gate from a subdirectory ran pytest against
   nothing and reported a clean "0 passed";
3. ``warnings`` and ``warning`` were counted separately and summed, so every run doubled its warning
   count and the full gate failed its own ``max_warnings`` baseline.

None of these are visible from reading the gate's output, which is exactly why they lasted.

B8's gate has three steps that are not pytest runs, and they need their own tests for a different
reason. `docs/backend/B8_EXPANDED_COVERAGE_MAP.md` names this script as the *owner* of N-83 and N-84
— it is the only thing asserting that B4's maths was not edited to make a B8 wrapper pass. An owner
that silently stops checking is worse than an unowned row, because the map still reads as covered. So
each check is exercised here against a known input, including the input it must reject.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GATE_PATH = REPO_ROOT / "scripts" / "b8_review_gate.py"


def _load_gate():
    """Import the gate by path: `scripts/` is not a package and must not become one.

    The module is registered in ``sys.modules`` *before* it executes because ``@dataclass`` resolves
    its annotations through ``sys.modules[cls.__module__]``; without that the gate's own ``GateStep``
    raises ``AttributeError`` on a ``None`` module during import.
    """
    spec = importlib.util.spec_from_file_location("_b8_review_gate", GATE_PATH)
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


# -- the three inherited defects -----------------------------------------------------------------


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


@pytest.mark.parametrize(
    ("summary", "label", "expected"),
    [
        ("4237 passed, 1 skipped, 5 warnings in 94.94s", "warning", 5),
        ("4237 passed, 1 warning in 94.94s", "warning", 1),
        ("4237 passed in 94.94s", "warning", 0),
        ("2 failed, 4235 passed, 5 warnings in 95.01s", "failed", 2),
        ("2 failed, 4235 passed, 5 warnings in 95.01s", "passed", 4235),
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
    ``PytestReturnNotNoneWarning``s, from `tests/test_ollama.py` and `tests/test_simulation_fix.py`,
    neither of which is B8's. A sixth means something new.
    """
    summary = gate._summary_of("....\n\n4237 passed, 1 skipped, 5 warnings in 94.94s\n")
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
        "4237 passed, 1 skipped, 5 warnings in 94.94s\n"
    )
    assert gate._extract_count(gate._summary_of(noisy), "passed") == 4237


def test_output_with_no_tally_at_all_does_not_read_as_a_clean_run(gate):
    """A crash before pytest's tally must not parse as zero failures and zero warnings."""
    broken = "Traceback (most recent call last):\nImportError: no module named core\n"
    assert gate._summary_of(broken) == broken
    assert gate._extract_count(gate._summary_of(broken), "passed") == 0


def test_a_gate_that_cannot_launch_reports_a_failure_instead_of_raising(gate):
    """Defect 1's consequence: an unhandled ``OSError`` wrote no evidence file at all."""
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


# -- B8's own set --------------------------------------------------------------------------------


def test_the_focused_set_covers_every_b8_test_module(gate):
    """The reason this file is in the focused set, asserted from the suite as well as the gate.

    A B8 module that nobody runs on ``--quick`` is a module whose regressions are found on the next
    full run at the earliest, and B8's failure modes — a `NOT_EVALUATED` converted to a pass, a
    conditional UPDATE that never checked `rowcount`, a denied tool that stopped being audited — are
    exactly the ones a reviewer will not spot by reading a diff.

    The gate performs this check itself, as `inventory`, so that a missing module is legible in its
    own output. It is asserted here too because the gate's copy runs *before* pytest: if the check
    were ever softened, this is the assertion that fails.
    """
    named = {argument for argument in gate.FOCUSED.command if argument.startswith("tests/")}
    on_disk = {f"tests/{path.name}" for path in sorted((REPO_ROOT / "tests").glob("test_b8_*.py"))}
    missing = sorted(on_disk - named)
    assert missing == [], f"B8 test modules the focused gate never runs: {missing}"
    assert "tests/test_b8_review_gate.py" in named, "the gate must measure its own parser"
    ok, _reason, detail = gate.check_inventory()
    assert ok, detail
    assert detail["on_disk"] == len(on_disk)


def test_the_baselines_are_ordered_and_non_trivial(gate):
    """Baselines that drifted below the real counts would pass a gutted suite.

    Ordering is a contract, not a coincidence: the expanded pair is a subset of the focused set, which
    is a subset of the full run, so a focused baseline at or below the expanded one means one of the
    three stopped measuring what it claims to.

    The full floor is also §14 row 86's floor. U-17 fixes the pre-B8 suite at ≥585 and the row reads
    *585 plus the new tests*; the number this gate must not fall below is therefore the whole suite's,
    which is why row 86 names this script as its owner and why the count is recorded in the evidence
    JSON rather than only compared.
    """
    assert gate.EXPANDED.min_passed < gate.FOCUSED.min_passed < gate.FULL.min_passed
    assert gate.EXPANDED.min_passed >= 18
    assert gate.FOCUSED.min_passed >= 1277
    assert gate.FULL.min_passed >= 4237
    assert gate.FULL.max_warnings == 5
    # `--quick` must skip only the full regression, never a B8-specific step or a check.
    assert gate.FULL.name == "full"
    assert [check.name for check in gate.CHECKS] == ["inventory", "frozen_paths", "test_tree"]
    # Both evidence maps are guarded by one file, and it is on the cheapest step.
    assert "tests/test_b8_spec_cases.py" in gate.EXPANDED.command


# -- the two rows this script owns ----------------------------------------------------------------


def test_the_frozen_digest_is_pinned_to_what_is_on_disk(gate):
    """N-84 and §14 row 83. The owner of a row must actually be checking it.

    A pinned digest that no longer matches the tree is the one failure mode this check has: it fails
    every run until someone updates the constant, and the tempting fix is to update the constant
    without reading the diff. That cannot be prevented from here — what can be asserted is that the
    pin is live, covers all three paths, and is not a placeholder.
    """
    computed, paths = gate.frozen_digest()
    assert computed == gate.FROZEN_DIGEST, (
        f"the pin is stale: {computed} is on disk, {gate.FROZEN_DIGEST} is pinned. If the change to "
        "B4 was deliberate, update FROZEN_DIGEST in the same commit that made it."
    )
    assert len(computed) == 64 and int(computed, 16) >= 0
    assert paths, "the frozen paths matched no tracked file, which is a passing check that checks nothing"
    assert any(path.startswith("core/defender/") for path in paths)
    assert "core/queue/job_store.py" in paths
    assert "core/slot_manager.py" in paths
    ok, reason, detail = gate.check_frozen_paths()
    assert ok, reason
    assert detail["files"] == len(paths)


def test_a_single_changed_byte_under_core_defender_fails_the_frozen_check(gate, monkeypatch):
    """The check's own positive control: it must be able to fail.

    Asserted by rebinding the pin rather than by editing `core/defender/`, because a test that writes
    to another part's package to prove a point is a test that can leave it modified — which is the
    exact thing this check exists to detect.
    """
    monkeypatch.setattr(gate, "FROZEN_DIGEST", "0" * 64)
    ok, reason, detail = gate.check_frozen_paths()
    assert ok is False
    assert "!=" in reason
    assert detail["computed"] != detail["expected"]


def test_the_digest_covers_the_path_and_not_only_the_bytes(gate):
    """A rename is how a wrapped module is replaced with nothing appearing to change.

    So the digest folds in each path as well as its content hash. Recomputed here the way the gate
    does it, then again with two paths swapped: the same bytes under different names must not produce
    the same digest.
    """
    bodies = [b"alpha", b"beta"]
    names = ["core/defender/one.py", "core/defender/two.py"]

    def digest_of(order: list[str]) -> str:
        out = hashlib.sha256()
        for path, body in zip(order, bodies):
            out.update(path.encode("utf-8") + b"\0")
            out.update(hashlib.sha256(body).hexdigest().encode("ascii") + b"\n")
        return out.hexdigest()

    assert digest_of(names) != digest_of(list(reversed(names)))


@pytest.mark.parametrize(
    ("name_status", "ok", "expected"),
    [
        ("A\ttests/test_b8_new.py", True, "added"),
        ("M\ttests/fixtures/b8_ladder.py", True, "b8_modules_modified"),
        ("M\ttests/test_b8_sentinel.py", True, "b8_modules_modified"),
        ("M\ttests/test_ollama.py", False, "other_modules_changed"),
        ("D\ttests/test_simulation_fix.py", False, "other_modules_changed"),
        ("M\ttests/test_quartermaster_reconciler.py", False, "other_modules_changed"),
        # A rename out of somebody else's test file and into a B8 name. Classified by the source as
        # well as the destination, or this is the tidiest available way to edit a wrapped test.
        ("R100\ttests/test_ollama.py\ttests/test_b8_x.py", False, "other_modules_changed"),
        ("R100\ttests/test_b8_a.py\ttests/test_b8_b.py", True, "b8_modules_modified"),
    ],
)
def test_the_test_tree_check_fails_only_for_a_test_outside_b8s_own_modules(
    gate, monkeypatch, name_status, ok, expected
):
    """N-83 and §36 item 4's second clause, one classification at a time.

    Driven through a fake `git` rather than the real tree, because the real tree's answer changes with
    every commit and the thing under test is the rule, not today's diff.

    The rule diverges from item 4's literal *added files only*: a modification to `tests/test_b8_*.py`
    or `tests/fixtures/b8_*.py` is reported and permitted. On the reviewed commit B8's own tests are
    still being added to modules that already exist, and a rule forbidding that forbids the work it is
    reviewing. A modification anywhere else under `tests/` is R-12's actual concern and fails.
    """
    def fake_git(*arguments: str) -> str:
        return name_status + "\n" if "diff" in arguments else ""

    monkeypatch.setattr(gate, "_git", fake_git)
    result_ok, reason, detail = gate.check_test_tree()
    assert result_ok is ok, reason
    assert detail[expected], f"{name_status!r} was not recorded under {expected}"
    if not ok:
        assert "outside B8's own modules" in reason


def test_a_check_that_raises_is_reported_as_a_failure_not_an_abort(gate, monkeypatch):
    """The same rule as defect 1, for the steps that are not pytest runs.

    A gate that dies partway writes no evidence JSON at all, and `CLAUDE.md` still records that it was
    run — so a check whose `git` invocation fails has to arrive as a FAIL row with the reason in it.
    """
    def explode() -> tuple[bool, str, dict[str, object]]:
        raise RuntimeError("git is not installed")

    check = gate.Check("boom", "a check that cannot run", explode)
    result = gate._run_check(check)
    assert result.ok is False
    assert result.kind == "check"
    assert "RuntimeError: git is not installed" in result.reason
    assert result.failed == 1


def test_quick_skips_the_full_run_and_nothing_else(gate):
    """§36 item 4 and N-83/N-84 must be measured on a `--quick` review too.

    They are the cheapest steps in the gate and the only ones with no other owner. Putting them behind
    the full regression would mean the two rows the coverage map exempts are checked exactly as often
    as somebody runs a two-minute suite — which, on the evidence of B6's map, is not often enough.
    """
    assert gate.CHECKS, "the checks are the whole reason this gate is not b7's"
    source = GATE_PATH.read_text(encoding="utf-8")
    assert "steps = [EXPANDED, FOCUSED] if args.quick else [EXPANDED, FOCUSED, FULL]" in source
    assert "[_run_check(check) for check in CHECKS] + [_run(step) for step in steps]" in source


def test_the_evidence_json_records_every_step_including_the_checks(gate, tmp_path, monkeypatch):
    """The JSON is the handoff artefact; a step missing from it is a step nobody can review.

    Run with `--quick` and with the two pytest steps stubbed to a no-op command, because the point
    here is the shape of the record, not the suite — and a gate test that runs the suite inside the
    suite is a gate test nobody will keep.
    """
    stub = gate.GateStep(name="stub", command=gate.PYTHON + ("-c", "pass"), min_passed=0)
    monkeypatch.setattr(gate, "EXPANDED", stub)
    monkeypatch.setattr(gate, "FOCUSED", stub)
    out = tmp_path / "evidence.json"
    monkeypatch.setattr(sys, "argv", ["b8_review_gate.py", "--quick", "--json-out", str(out)])

    code = gate.main()
    payload = json.loads(out.read_text(encoding="utf-8"))
    names = [step["name"] for step in payload["steps"]]
    assert names == ["inventory", "frozen_paths", "test_tree", "stub", "stub"]
    assert payload["quick"] is True
    assert payload["interpreter"] == sys.executable
    assert code == (0 if payload["all_ok"] else 1)
    for step in payload["steps"]:
        assert step["reason"], f"{step['name']} recorded no reason at all"
        assert step["kind"] in {"check", "pytest"}
    frozen = next(step for step in payload["steps"] if step["name"] == "frozen_paths")
    assert frozen["detail"]["computed"] == gate.FROZEN_DIGEST
    assert frozen["detail"]["why"], "a check's row must say which spec item it answers"
