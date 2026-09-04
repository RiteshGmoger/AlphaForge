#!/usr/bin/env python3
"""One-command B6 review gate.

Runs the standard B6 review commands, validates expected baselines, and emits
machine-readable evidence JSON for handoff/signoff.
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
#: subdirectory used to get a clean "0 passed" instead of a run.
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


#: Every gate step runs pytest through *this* interpreter. Hardcoding ``"python"`` looked
#: harmless and was not: plenty of systems ship only ``python3``, and there the gate died with
#: an unhandled ``FileNotFoundError`` traceback instead of reporting a failure — a review gate
#: that cannot run is worse than no gate, because the instructions still say it was run.
#: ``sys.executable`` also guarantees the tests run in the interpreter whose environment has
#: the dependencies, rather than in whatever ``python`` happens to resolve to on the PATH.
PYTHON: tuple[str, ...] = (sys.executable or "python3",)

EXPANDED = GateStep(
    name="expanded",
    command=PYTHON + ("-m", "pytest", "-q", "tests/test_b6_expanded_contracts.py"),
    min_passed=62,
)

FOCUSED = GateStep(
    name="focused",
    command=PYTHON
    + (
        "-m",
        "pytest",
        "-q",
        "tests/test_b6_core.py",
        "tests/test_field_catalogue.py",
        "tests/test_field_funnel.py",
        "tests/test_semantic_screener.py",
        "tests/test_rule_lawyer.py",
        "tests/test_provenance_auditor.py",
        "tests/test_vector_validator.py",
        "tests/test_coverage_auditor.py",
        "tests/test_crowding_reader.py",
        "tests/test_dataset_usage_monitor.py",
        "tests/test_b6_expanded_contracts.py",
        # The gate's own parser and baselines. In the focused set on purpose: a miscounting
        # gate reports green while measuring nothing, and that failure is invisible in its
        # output, so it has to be caught by the step that runs fastest.
        "tests/test_b6_review_gate.py",
        # §35.1's ten-attempt adversarial pass. In the focused set because it is the only
        # suite that asserts the *absence* of a leak — a credential reaching a traceback, a
        # write verb reaching the platform, a row appended to a closed snapshot. Those
        # regressions are silent everywhere else in the suite, so they have to be measured on
        # every review, not only on the full run.
        "tests/test_b6_adversarial_pass.py",
        # §32's 78 numbered spec cases (52–129), plus the test that parses
        # `docs/backend/B6_SPEC_CASE_MAP.md` and refuses a citation that resolves to no real
        # test. In the focused set because that map is the evidence for §36 acceptance item 1,
        # and a map full of stale node ids reads as proof while proving nothing.
        "tests/test_b6_spec_cases.py",
    ),
    min_passed=344,
)

FULL = GateStep(
    name="full",
    command=PYTHON + ("-m", "pytest", "-q"),
    min_passed=5005,
    max_warnings=5,
)


#: pytest's own end-of-run tally, e.g. ``1240 passed, 5 warnings in 57.66s`` or
#: ``2 failed, 1238 passed in 58.01s``. Counted from *this line only*, because a count
#: scraped from the whole output is a count of whatever the tests happened to print.
_SUMMARY_LINE = re.compile(r"^=*\s*\d+\s+\w+.*\bin\s[\d.]+s", re.MULTILINE)


def _summary_of(text: str) -> str:
    """The last pytest tally in the output, or the whole output if there is none.

    A run that crashed before pytest printed a tally still has to yield *some* text to scan,
    and falling back to everything keeps a collection error visible rather than reporting a
    tidy zero.
    """
    matches = _SUMMARY_LINE.findall(text)
    return matches[-1] if matches else text


def _extract_count(text: str, label: str) -> int:
    """Count for one pytest label, singular and plural collapsed into one match.

    The previous version called this once for ``"warnings"`` and once for ``"warning"`` and
    added the results. ``(\\d+)\\s+warning`` also matches ``5 warnings``, so every run
    double-counted: a suite with 5 warnings was reported as 10 and the full gate failed its
    own ``max_warnings=5`` baseline with nothing wrong. The plural is optional here and the
    word boundary stops ``error`` from also matching ``errors``.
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
        # A gate that cannot start must report a failure, not raise. The previous version let
        # the exception out, so a missing interpreter aborted the run before any step was
        # recorded and no evidence file was written at all.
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
    print("\nB6 REVIEW GATE")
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
    parser = argparse.ArgumentParser(description="Run B6 review gates and emit baseline evidence.")
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Run expanded + focused gates only (skip full regression).",
    )
    parser.add_argument(
        "--json-out",
        default="docs/backend/b6_review_last_run.json",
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

