#!/usr/bin/env python3
"""One-command B7 review gate.

Runs the standard B7 review commands, validates expected baselines, and emits machine-readable
evidence JSON for handoff/signoff. Same three-step shape as `scripts/b6_review_gate.py`, and
deliberately a separate file rather than an import of it: a gate that can be broken by a change
to another part's gate is not a gate, and the two have different baselines, different focused
sets, and different reasons for each file being in that set.

The one thing worth knowing before editing the baselines below: `min_passed` is a floor, not an
equality. A floor catches the failure that matters (tests silently stopped being collected —
a renamed file, a broken import, a `-k` left in a config) without failing the gate every time
somebody adds a test. Raise them when the suite grows; never lower one to make a run go green.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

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
class GateResult:
    name: str
    command: tuple[str, ...]
    returncode: int
    passed: int
    failed: int
    warnings: int
    duration_seconds: float
    ok: bool
    reason: str


#: Every gate step runs pytest through *this* interpreter. Hardcoding ``"python"`` is not
#: harmless: plenty of systems ship only ``python3``, and there the gate dies with an unhandled
#: ``FileNotFoundError`` instead of reporting a failure — a review gate that cannot run is worse
#: than no gate, because the instructions still say it was run. ``sys.executable`` also
#: guarantees the tests run in the interpreter whose environment has the dependencies.
PYTHON: tuple[str, ...] = (sys.executable or "python3",)

#: The two files that answer "is B7 done" — §35.2's shape test, the cross-process determinism
#: rig, and both evidence-map guards. First step because it is the cheapest, and because a stale
#: citation in either map invalidates every other number this gate prints.
EXPANDED = GateStep(
    name="expanded",
    command=PYTHON
    + (
        "-m",
        "pytest",
        "-q",
        "tests/test_b7_expanded_contracts.py",
        "tests/test_b7_spec_cases.py",
    ),
    min_passed=52,
)

FOCUSED = GateStep(
    name="focused",
    command=PYTHON
    + (
        "-m",
        "pytest",
        "-q",
        # The behavioural files, in B7's own pipeline order: pack, submit, poll, fan out,
        # fetch, build, screen, reconcile.
        "tests/test_batch_packer.py",
        "tests/test_multisim_client.py",
        "tests/test_resource_shrink.py",
        "tests/test_parent_poller.py",
        "tests/test_child_fanout.py",
        "tests/test_record_sets.py",
        "tests/test_packet_builder.py",
        "tests/test_brainlabs_screen.py",
        "tests/test_reconciler.py",
        "tests/test_simulation_jobs.py",
        "tests/test_b7_integration.py",
        "tests/test_b7_read_models.py",
        "tests/test_b7_fixtures.py",
        # The store and its write discipline. §23.1's atomicity file is here rather than in the
        # full run only because a half-applied write leaves a database that passes every
        # completed-write assertion in the suite, so it has to be measured on every review.
        "tests/test_b7_sim_store.py",
        "tests/test_b7_atomicity.py",
        "tests/test_b7_write_discipline.py",
        # I7 is a test target, not a coding convention (§35). In the focused set because a
        # credential reaching a traceback, a log line, or the sqlite file is silent everywhere
        # else in the suite.
        "tests/test_b7_security.py",
        # §35.1's ten adversarial attempts, which are acceptance ids A-1…A-10 in their own
        # right, not a second measurement of somebody else's ids.
        "tests/test_b7_adversarial_pass.py",
        # §32's numbered cases plus both map guards, repeated from the expanded step so the
        # focused run is self-contained for anybody who skips straight to it.
        "tests/test_b7_expanded_contracts.py",
        "tests/test_b7_spec_cases.py",
        # The gate's own parser and baselines. In the focused set on purpose: a miscounting
        # gate reports green while measuring nothing, and that failure is invisible in its own
        # output, so it has to be caught by the step that runs fastest.
        "tests/test_b7_review_gate.py",
    ),
    min_passed=1591,
)

FULL = GateStep(
    name="full",
    command=PYTHON + ("-m", "pytest", "-q"),
    min_passed=5022,
    max_warnings=5,
)


#: pytest's own end-of-run tally, e.g. ``2900 passed, 1 skipped, 5 warnings in 94.94s`` or
#: ``2 failed, 2898 passed in 95.01s``. Counted from *this line only*, because a count scraped
#: from the whole output is a count of whatever the tests happened to print.
_SUMMARY_LINE = re.compile(r"^=*\s*\d+\s+\w+.*\bin\s[\d.]+s", re.MULTILINE)


def _summary_of(text: str) -> str:
    """The last pytest tally in the output, or the whole output if there is none.

    A run that crashed before pytest printed a tally still has to yield *some* text to scan, and
    falling back to everything keeps a collection error visible rather than reporting a tidy
    zero.
    """
    matches = _SUMMARY_LINE.findall(text)
    return matches[-1] if matches else text


def _extract_count(text: str, label: str) -> int:
    """Count for one pytest label, singular and plural collapsed into one match.

    The plural is optional and the word boundary matters: calling this once for ``"warnings"``
    and once for ``"warning"`` double-counts, because ``(\\d+)\\s+warning`` already matches
    ``5 warnings``. B6's gate shipped that bug and failed its own ``max_warnings`` baseline with
    nothing wrong.
    """
    match = re.search(rf"(\d+)\s+{re.escape(label)}s?\b", text)
    return int(match.group(1)) if match else 0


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
        # A gate that cannot start must report a failure, not raise: an unhandled exception
        # aborts the run before any step is recorded and no evidence file is written at all.
        ended = datetime.now(timezone.utc)
        return GateResult(
            name=step.name,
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
        command=step.command,
        returncode=proc.returncode,
        passed=passed,
        failed=failed,
        warnings=warnings,
        duration_seconds=(ended - started).total_seconds(),
        ok=not reasons,
        reason="; ".join(reasons) if reasons else "ok",
    )


def _print(results: Sequence[GateResult], json_out: Path) -> None:
    print("\nB7 REVIEW GATE")
    print("=" * 72)
    for item in results:
        status = "PASS" if item.ok else "FAIL"
        print(
            f"[{status}] {item.name:8s} passed={item.passed:4d} "
            f"failed={item.failed:3d} warnings={item.warnings:2d} "
            f"time={item.duration_seconds:6.2f}s"
        )
        if not item.ok:
            print(f"       reason: {item.reason}")
    print("-" * 72)
    print(f"evidence_json: {json_out}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run B7 review gates and emit baseline evidence.")
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Run expanded + focused gates only (skip full regression).",
    )
    parser.add_argument(
        "--json-out",
        default="docs/backend/b7_review_last_run.json",
        help="Where to write machine-readable gate evidence.",
    )
    args = parser.parse_args()

    steps = [EXPANDED, FOCUSED] if args.quick else [EXPANDED, FOCUSED, FULL]
    results = [_run(step) for step in steps]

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
