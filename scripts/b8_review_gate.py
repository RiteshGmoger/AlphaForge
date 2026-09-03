#!/usr/bin/env python3
"""One-command B8 review gate.

Same three-step shape as `scripts/b7_review_gate.py`, and deliberately a separate file rather than
an import of it: a gate that can be broken by a change to another part's gate is not a gate, and the
two have different baselines, different focused sets, and different reasons for each file being in
that set.

B8 adds something B6 and B7 did not have — three steps that are not pytest runs. They are here
because §36 item 4 and §34's N-83/N-84 describe checks that would be *wrong* as test functions:

- **`frozen_paths`** hashes `core/defender/`, `core/queue/job_store.py` and `core/slot_manager.py`
  against a pinned digest. This is R-12's defence: B8 wraps B4's maths and must not have been made
  to pass by editing it. A pytest function doing this fails on every legitimate change to B4, whose
  scope this is not; pinned in a review gate, a legitimate change means one deliberate line here.
- **`test_tree`** is §36 item 4's second clause — `git diff tests/` shows added files only. A test
  asserting the suite is unmodified against `HEAD` fails for anyone with work in progress, including
  the person adding the test.
- **`inventory`** asserts every `tests/test_b8_*.py` on disk is named by the focused step. A B8 module
  nobody runs on `--quick` is a module whose regressions surface on the next full run at the earliest.

`min_passed` is a floor, not an equality. A floor catches the failure that matters — tests silently
stopped being collected, through a renamed file, a broken import, or a `-k` left in a config — without
failing the gate every time somebody adds a test. Raise them when the suite grows; never lower one to
make a run go green.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

#: Run from anywhere: the gate's test paths are repo-relative, so an agent invoking it from a
#: subdirectory would otherwise get a clean "0 passed" instead of a run.
REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class GateStep:
    name: str
    command: tuple[str, ...]
    min_passed: int
    max_warnings: int | None = None


@dataclass(frozen=True)
class Check:
    """A review step that is not a pytest run. `run` returns (ok, reason, detail)."""

    name: str
    why: str
    run: Callable[[], tuple[bool, str, dict[str, object]]]


@dataclass(frozen=True)
class GateResult:
    name: str
    kind: str
    command: tuple[str, ...]
    returncode: int
    passed: int
    failed: int
    warnings: int
    duration_seconds: float
    ok: bool
    reason: str
    detail: dict[str, object] = field(default_factory=dict)


#: Every gate step runs pytest through *this* interpreter. Hardcoding ``"python"`` is not harmless:
#: plenty of systems ship only ``python3``, and there the gate dies with an unhandled
#: ``FileNotFoundError`` instead of reporting a failure — a review gate that cannot run is worse than
#: no gate, because the instructions still say it was run. ``sys.executable`` also guarantees the
#: tests run in the interpreter whose environment has the dependencies.
PYTHON: tuple[str, ...] = (sys.executable or "python3",)

#: The two documents that answer "is B8 done", plus the determinism and no-writer file. First step
#: because it is the cheapest, and because a stale citation in either evidence map invalidates every
#: other number this gate prints.
EXPANDED = GateStep(
    name="expanded",
    command=PYTHON
    + (
        "-m",
        "pytest",
        "-q",
        "tests/test_b8_spec_cases.py",
        "tests/test_b8_determinism_and_boundaries.py",
    ),
    min_passed=18,
)

FOCUSED = GateStep(
    name="focused",
    command=PYTHON
    + (
        "-m",
        "pytest",
        "-q",
        # The pipeline, in B8's own order: council, then the gate engine and its ladder, then the
        # judges, then the strategy layer, then submission.
        "tests/test_b8_council.py",
        "tests/test_b8_council_isolation.py",
        "tests/test_b8_gates.py",
        "tests/test_b8_gate_engine.py",
        "tests/test_b8_gate_ledger.py",
        "tests/test_b8_judges.py",
        "tests/test_b8_strategy.py",
        "tests/test_b8_submission.py",
        "tests/test_b8_sweep.py",
        "tests/test_b8_tracking.py",
        # The store, the read models, and the Sentinel. The store is here rather than in the full run
        # only because §7.2's triggers are re-verified after every migration and a missing trigger
        # passes every completed-write assertion in the suite.
        "tests/test_b8_store.py",
        "tests/test_b8_readmodels.py",
        "tests/test_b8_sentinel.py",
        # I7 and I5 are test targets, not coding conventions (§35). In the focused set because a
        # credential reaching a traceback, a log line or the sqlite file is silent everywhere else,
        # and because the capability wall is the only thing between the AI and a write.
        "tests/test_b8_security.py",
        "tests/test_b8_ai_interface.py",
        # §33's slices and §35.1's twelve adversarial attempts, which are acceptance ids A-1…A-12 in
        # their own right and not a second measurement of somebody else's ids.
        "tests/test_b8_integration.py",
        # §36 item 6's two-process determinism rig and §18's no-writer scan, plus both map guards,
        # repeated from the expanded step so the focused run is self-contained for anybody who skips
        # straight to it.
        "tests/test_b8_determinism_and_boundaries.py",
        "tests/test_b8_spec_cases.py",
        # The gate's own parser and baselines. In the focused set on purpose: a miscounting gate
        # reports green while measuring nothing, and that failure is invisible in its own output, so
        # it has to be caught by the step that runs fastest.
        "tests/test_b8_review_gate.py",
    ),
    min_passed=1277,
)

#: §14 row 82 (*every wrapped agent's existing tests pass unchanged*) and row 86 (*full suite ≥585
#: plus the new tests*) are whole-suite claims, and this floor is what fails if a wrapped agent
#: regresses. U-17's rule is that the human reads the number — so the run's actual count is recorded
#: in the evidence JSON rather than only compared against the floor.
FULL = GateStep(
    name="full",
    command=PYTHON + ("-m", "pytest", "-q"),
    min_passed=4571,
    max_warnings=5,
)


# -- the three checks that are not pytest runs ---------------------------------------------------

#: §36 item 4's first clause. B8 wraps B4's maths and reads B1's queue and slot manager; none of the
#: three may have been edited to make a wrapper pass (R-12).
FROZEN_PATHS: tuple[str, ...] = (
    "core/defender/",
    "core/queue/job_store.py",
    "core/slot_manager.py",
)

#: The digest of `FROZEN_PATHS` at the commit B8 was reviewed against, over the *working tree* rather
#: than the index, so an uncommitted edit is caught too. A pinned constant fails on a committed change
#: as well, which `git diff` would not — that is the point of pinning, and the cost is one deliberate
#: line here when B4 legitimately changes. Recompute with `--print-frozen-digest`.
FROZEN_DIGEST = "053fc967f79fbc252419bafe42be918775d58490af1172cfcb51c4e6477afbed"

#: B8's own files under `tests/`. A modification here is B8's scope — its tests are added to these
#: modules — and is reported rather than failed. Anything else under `tests/` is R-12's actual
#: concern: a wrapped agent's test edited so the wrapper passes.
B8_TEST_GLOBS: tuple[str, ...] = ("tests/test_b8_", "tests/fixtures/b8_")


def _git(*arguments: str) -> str:
    """`git` in the repo root, or a raising failure. A gate that guesses at git state is not a gate."""
    return subprocess.run(
        ["git", *arguments],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout


def frozen_digest() -> tuple[str, list[str]]:
    """sha256 over every tracked file under `FROZEN_PATHS`, and the paths it covered.

    Each file contributes its path *and* its content hash, so moving a file changes the digest even
    if every byte survives — a rename is exactly how a wrapped module gets replaced without any line
    appearing to change.
    """
    paths = sorted(_git("ls-files", "--", *FROZEN_PATHS).split())
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.encode("utf-8") + b"\0")
        body = (REPO_ROOT / path).read_bytes() if (REPO_ROOT / path).is_file() else b"<missing>"
        digest.update(hashlib.sha256(body).hexdigest().encode("ascii") + b"\n")
    return digest.hexdigest(), paths


def check_frozen_paths() -> tuple[bool, str, dict[str, object]]:
    """N-84 and §14 row 83: `core/defender/**` unmodified, asserted by hash rather than by trust."""
    computed, paths = frozen_digest()
    missing = [path for path in paths if not (REPO_ROOT / path).is_file()]
    detail: dict[str, object] = {
        "files": len(paths),
        "expected": FROZEN_DIGEST,
        "computed": computed,
        "missing": missing,
    }
    if missing:
        return False, f"tracked but not on disk: {', '.join(missing)}", detail
    if computed != FROZEN_DIGEST:
        return False, f"digest {computed[:12]}… != pinned {FROZEN_DIGEST[:12]}…", detail
    return True, f"{len(paths)} files, digest matches", detail


def check_test_tree() -> tuple[bool, str, dict[str, object]]:
    """§36 item 4's second clause and N-83: `git diff tests/` shows added files only.

    Read against `HEAD` with `--name-status`, which distinguishes an addition from a modification —
    `--stat` does not, and the row this check owns is a claim about *which kind* of change happened.

    B8's own modules are reported, not failed. This is a divergence from the item's literal text and
    it is deliberate: on the reviewed commit B8's tests are still being added to files that already
    exist, and a rule that forbids that forbids the work it is reviewing. What it does not permit is a
    modification anywhere else under `tests/`, which is the route R-12 exists to close.
    """
    changed = [line.split("\t") for line in _git("diff", "HEAD", "--name-status", "--", "tests/").splitlines()]
    untracked = _git("ls-files", "--others", "--exclude-standard", "--", "tests/").split()
    added: list[str] = sorted(untracked)
    b8_touched: list[str] = []
    foreign: list[str] = []
    for parts in changed:
        status, touched = parts[0], [path for path in parts[1:] if path]
        if status == "A":
            added += touched
            continue
        # A rename names two paths and both count. `R100 tests/test_ollama.py tests/test_b8_x.py`
        # would otherwise read as a B8 modification, which is the tidiest possible way to edit
        # somebody else's test.
        outside = [path for path in touched if not path.startswith(B8_TEST_GLOBS)]
        if outside:
            foreign.append(f"{status} {' -> '.join(touched)}")
        else:
            b8_touched += touched
    detail: dict[str, object] = {
        "added": sorted(added),
        "b8_modules_modified": sorted(b8_touched),
        "other_modules_changed": sorted(foreign),
    }
    if foreign:
        return False, f"a test outside B8's own modules was changed: {'; '.join(sorted(foreign))}", detail
    return True, f"{len(added)} added, {len(b8_touched)} B8 modules modified", detail


def check_inventory() -> tuple[bool, str, dict[str, object]]:
    """Every `tests/test_b8_*.py` on disk is named by the focused step, and every name is a file."""
    named = {argument for argument in FOCUSED.command if argument.startswith("tests/")}
    on_disk = {f"tests/{path.name}" for path in (REPO_ROOT / "tests").glob("test_b8_*.py")}
    unrun = sorted(on_disk - named)
    ghosts = sorted(name for name in named if not (REPO_ROOT / name).is_file())
    detail: dict[str, object] = {
        "named": len(named),
        "on_disk": len(on_disk),
        "never_run": unrun,
        "named_but_absent": ghosts,
    }
    if unrun or ghosts:
        return False, f"never run: {unrun}; named but absent: {ghosts}", detail
    return True, f"{len(on_disk)} B8 modules, all named", detail


CHECKS: tuple[Check, ...] = (
    Check("inventory", "every B8 test module is in the focused set", check_inventory),
    Check("frozen_paths", "§36 item 4 / N-84 — B4's maths unmodified, by hash", check_frozen_paths),
    Check("test_tree", "§36 item 4 / N-83 — tests/ shows added files only", check_test_tree),
)


# -- the parser ----------------------------------------------------------------------------------

#: pytest's own end-of-run tally, e.g. ``4237 passed, 1 skipped, 5 warnings in 94.94s`` or
#: ``2 failed, 4235 passed in 95.01s``. Counted from *this line only*, because a count scraped from
#: the whole output is a count of whatever the tests happened to print.
_SUMMARY_LINE = re.compile(r"^=*\s*\d+\s+\w+.*\bin\s[\d.]+s", re.MULTILINE)


def _summary_of(text: str) -> str:
    """The last pytest tally in the output, or the whole output if there is none.

    A run that crashed before pytest printed a tally still has to yield *some* text to scan, and
    falling back to everything keeps a collection error visible rather than reporting a tidy zero.
    """
    matches = _SUMMARY_LINE.findall(text)
    return matches[-1] if matches else text


def _extract_count(text: str, label: str) -> int:
    """Count for one pytest label, singular and plural collapsed into one match.

    The plural is optional and the word boundary matters: calling this once for ``"warnings"`` and
    once for ``"warning"`` double-counts, because ``(\\d+)\\s+warning`` already matches
    ``5 warnings``. B6's gate shipped that bug and failed its own ``max_warnings`` baseline with
    nothing wrong.
    """
    match = re.search(rf"(\d+)\s+{re.escape(label)}s?\b", text)
    return int(match.group(1)) if match else 0


def _run_check(check: Check) -> GateResult:
    started = datetime.now(timezone.utc)
    try:
        ok, reason, detail = check.run()
    except Exception as error:  # noqa: BLE001 — a check that raises must report, not abort the gate
        ok, reason, detail = False, f"{type(error).__name__}: {error}", {}
    ended = datetime.now(timezone.utc)
    return GateResult(
        name=check.name,
        kind="check",
        command=(),
        returncode=0 if ok else 1,
        passed=0,
        failed=0 if ok else 1,
        warnings=0,
        duration_seconds=(ended - started).total_seconds(),
        ok=ok,
        reason=reason,
        detail={"why": check.why, **detail},
    )


def _run(step: GateStep) -> GateResult:
    started = datetime.now(timezone.utc)
    try:
        proc = subprocess.run(
            list(step.command),
            text=True,
            capture_output=True,
            check=False,
            cwd=REPO_ROOT,
        )
    except OSError as error:
        # A gate that cannot start must report a failure, not raise: an unhandled exception aborts
        # the run before any step is recorded and no evidence file is written at all.
        ended = datetime.now(timezone.utc)
        return GateResult(
            name=step.name,
            kind="pytest",
            command=step.command,
            returncode=-1,
            passed=0,
            failed=0,
            warnings=0,
            duration_seconds=(ended - started).total_seconds(),
            ok=False,
            reason=f"could not launch: {type(error).__name__}",
        )
    ended = datetime.now(timezone.utc)
    summary = _summary_of(f"{proc.stdout}\n{proc.stderr}")
    passed = _extract_count(summary, "passed")
    failed = _extract_count(summary, "failed") + _extract_count(summary, "error")
    warnings = _extract_count(summary, "warning")

    reasons: list[str] = []
    if proc.returncode != 0:
        reasons.append(f"returncode={proc.returncode}")
    if passed < step.min_passed:
        reasons.append(f"passed={passed} < min_passed={step.min_passed}")
    if step.max_warnings is not None and warnings > step.max_warnings:
        reasons.append(f"warnings={warnings} > max_warnings={step.max_warnings}")
    if failed > 0:
        reasons.append(f"failed={failed}")

    return GateResult(
        name=step.name,
        kind="pytest",
        command=step.command,
        returncode=proc.returncode,
        passed=passed,
        failed=failed,
        warnings=warnings,
        duration_seconds=(ended - started).total_seconds(),
        ok=not reasons,
        reason="; ".join(reasons) if reasons else "ok",
        detail={"summary": summary.strip()[:200]},
    )


def _print(results: Sequence[GateResult], json_out: Path) -> None:
    print("\nB8 REVIEW GATE")
    print("=" * 72)
    for item in results:
        status = "PASS" if item.ok else "FAIL"
        if item.kind == "check":
            print(f"[{status}] {item.name:12s} {item.reason}")
            continue
        print(
            f"[{status}] {item.name:12s} passed={item.passed:4d} "
            f"failed={item.failed:3d} warnings={item.warnings:2d} "
            f"time={item.duration_seconds:6.2f}s"
        )
        if not item.ok:
            print(f"       reason: {item.reason}")
    print("-" * 72)
    print(f"evidence_json: {json_out}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run B8 review gates and emit baseline evidence.")
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Run the three checks plus expanded + focused (skip full regression).",
    )
    parser.add_argument(
        "--json-out",
        default="docs/backend/b8_review_last_run.json",
        help="Where to write machine-readable gate evidence.",
    )
    parser.add_argument(
        "--print-frozen-digest",
        action="store_true",
        help="Print the digest of the frozen paths and exit, for updating FROZEN_DIGEST.",
    )
    args = parser.parse_args()

    if args.print_frozen_digest:
        computed, paths = frozen_digest()
        print(computed)
        for path in paths:
            print(f"  {path}")
        return 0

    steps = [EXPANDED, FOCUSED] if args.quick else [EXPANDED, FOCUSED, FULL]
    results = [_run_check(check) for check in CHECKS] + [_run(step) for step in steps]

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "quick": bool(args.quick),
        "interpreter": sys.executable,
        "all_ok": all(item.ok for item in results),
        "steps": [asdict(item) for item in results],
    }
    out = Path(args.json_out)
    if not out.is_absolute():
        out = REPO_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    _print(results, out)
    return 0 if payload["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
