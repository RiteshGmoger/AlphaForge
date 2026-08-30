"""§4.4's OS pre-checks over B1's mandatory battery. Pre-checks — the platform decides.

§3.1's must-not row for this file is: `core/tracking/os_battery.py` | pre-checks | **claim an OS
test *result*; it pre-checks, the platform decides**. That is invariant I8 — local evidence may
never promote — at the point where it is easiest to violate, because a local `Weight` number and
the platform's mandatory `Weight` test look identical on a screen.

How the file keeps that line:

- **Every name is conditional.** `OSPreCheck.would_fail`, not `failed`. `OSBatteryReport` has no
  `passed`, no aggregate verdict and no `submittable`. `refuse_an_os_result` exists to be called
  by anything tempted to add one.
- **Two of the six mandatory tests are always `NotEvaluated`.** `Bias` compares an alpha against
  the platform's own submission history and `Checkpoint` is a platform re-run at a later date; no
  local simulation produces either. A `PASS` there would be the strongest possible claim made
  from no evidence at all, so they carry a `NotEvaluated` naming what they would need.
- **The four that are pre-checkable use B1's numbers, read.** `WEIGHT_LIMIT_OS_MANDATORY`,
  `SHARPE_MIN` indexed by delay, `PROD_CORR_MAX` and `OS_MEMORY_LIMIT_GB` all come from B1. Not
  one limit is a literal here, so none of them can keep saying an old value.
- **U-3 is carried as a documentation note, never as a measurement.** ">6 GB memory fails the OS
  Memory test and skips all other OS tests" is from `9.md` and both halves are unverified. When
  the memory figure is over the limit, `skips_remaining` is `True` *and* every sentence about it
  says the skip behaviour is documentation-only.
- **An absent input is `NotEvaluated`, never a default.** A `None` Sharpe produces a pre-check
  that did not run. §5.4's third state: not a pass, not a failure.

The seven optional OS tests are not pre-checked here. Three of them have local analogues that
B2 already computes — `core.gates.robustness` for `RankSharpe` and `SuperUniv`,
`core.gates.subuniverse` for `SubUniverse` — and a second implementation would eventually
disagree with the one the ladder renders. `OPTIONAL_OS_TESTS` is listed in the report's reasons so
a reader knows the battery is the mandatory six and where the other seven live.

Pure: no clock, no store, no provider, no randomness, no file I/O.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..gates.contracts import LadderVerdict
from ..gates.not_evaluated import NotEvaluated
from ..worldquant.capability_profile import (
    OS_MEMORY_LIMIT_GB,
    PROD_CORR_MAX,
    SHARPE_MIN,
    WEIGHT_LIMIT_OS_MANDATORY,
)
from .contracts import (
    MANDATORY_OS_TESTS,
    OPTIONAL_OS_TESTS,
    OS_BATTERY_CITATION,
    UNOBSERVABLE_OS_TESTS,
    OSBatteryReport,
    OSPreCheck,
)
from .errors import OSResultNotLocal

__all__ = [
    "build_battery",
    "precheck_correlation",
    "precheck_is_sharpe",
    "precheck_memory",
    "precheck_unobservable",
    "precheck_weight",
    "refuse_an_os_result",
]

def refuse_an_os_result(test: str, *, claimed_by: str | None = None) -> None:
    """I8 as a callable: nothing local produces an OS test result. Always raises.

    Deliberately unconditional. This is not a validator with a passing branch — it is the answer
    to "can we just record what the OS test would say", and the answer is no from every call site.
    §3.1: the battery pre-checks, the platform decides.

    Named and exported so a future module that wants an OS result has to either call this and get
    a refusal, or delete it and leave the deletion in a diff a reviewer can see (§7.2's reason for
    duplicating checks: the removable half exists so that removing it is visible).
    """
    raise OSResultNotLocal(
        f"{test} is a WorldQuant OS test and only WorldQuant runs it; this package pre-checks "
        "against local evidence and a pre-check is not a result (§3.1, I8). What can be said is "
        "'this would fail if the platform measures what the local simulation measured'",
        reason_code="OS_RESULT_NOT_LOCAL",
        test=str(test),
        claimed_by=str(claimed_by or "(unnamed caller)"),
    )


def precheck_weight(max_weight: float | None) -> OSPreCheck:
    """§4.2's mandatory-OS limit as a pre-check. `NotEvaluated` when the weight was not measured.

    The comparison is against `WEIGHT_LIMIT_OS_MANDATORY`, which is the *lower* of §4.2's two
    limits — the one B0's G1 correction is about. An alpha at 0.091 clears the submission gate and
    fails this pre-check, and both halves of that sentence are true at once (§30.4, U-4).
    """
    if max_weight is None:
        return OSPreCheck(
            test="Weight",
            mandatory=True,
            verdict=NotEvaluated(
                reason="max weight was not measured", prerequisite="metrics.max_weight"
            ),
            required=WEIGHT_LIMIT_OS_MANDATORY,
        )
    observed = float(max_weight)
    fails = observed >= WEIGHT_LIMIT_OS_MANDATORY
    return OSPreCheck(
        test="Weight",
        mandatory=True,
        verdict=LadderVerdict.FAIL if fails else LadderVerdict.PASS,
        observed=observed,
        required=WEIGHT_LIMIT_OS_MANDATORY,
        note=(
            f"max weight {observed} is at or above §4.2's mandatory-OS limit of "
            f"{WEIGHT_LIMIT_OS_MANDATORY}, so the platform's mandatory Weight test would fail on "
            "this evidence; the submission gate uses the higher limit and may still pass"
            if fails
            else f"max weight {observed} is below {WEIGHT_LIMIT_OS_MANDATORY}, which clears both "
            "of §4.2's limits on this evidence"
        ),
    )


def precheck_memory(memory_gb: float | None) -> OSPreCheck:
    """U-3's memory limit as a pre-check, with the skip behaviour stated as documentation.

    B1 records `OS_MEMORY_LIMIT_GB = 6` and U-3 records that exceeding it "fails the OS Memory
    test and **skips all other OS tests**". Both the figure and the skip come from `9.md` and
    neither is verified here, so the note says so — a board that presented the skip as observed
    platform behaviour would have turned a documentation line into a measurement.
    """
    if memory_gb is None:
        return OSPreCheck(
            test="MemoryUsage",
            mandatory=True,
            verdict=NotEvaluated(
                reason="no memory figure was supplied", prerequisite="memory_gb"
            ),
            required=float(OS_MEMORY_LIMIT_GB),
            note=(
                "memory usage is not one of B2's `Metrics` fields, so it arrives separately or "
                "not at all; absent, this pre-check did not run"
            ),
        )
    observed = float(memory_gb)
    fails = observed > float(OS_MEMORY_LIMIT_GB)
    return OSPreCheck(
        test="MemoryUsage",
        mandatory=True,
        verdict=LadderVerdict.FAIL if fails else LadderVerdict.PASS,
        observed=observed,
        required=float(OS_MEMORY_LIMIT_GB),
        note=(
            f"{observed} GB is above B1's OS_MEMORY_LIMIT_GB of {OS_MEMORY_LIMIT_GB}. U-3 records "
            "that this fails the OS Memory test and skips all other OS tests — the figure and "
            "the skip are both from documentation and unverified here"
            if fails
            else f"{observed} GB is at or below B1's limit of {OS_MEMORY_LIMIT_GB} GB"
        ),
    )


def precheck_is_sharpe(sharpe: float | None, delay: int | None) -> OSPreCheck:
    """B1's `ISSharpe` OS test pre-checked against `SHARPE_MIN` for the delay.

    The requirement is indexed by delay, so an unknown delay makes this `NotEvaluated` rather
    than defaulting to either row. Substituting delay 1's 1.25 for an unknown delay would pass an
    alpha that needed 2.0.
    """
    required = SHARPE_MIN.get(int(delay)) if delay is not None else None
    if sharpe is None or required is None:
        missing = "metrics.sharpe" if sharpe is None else "delay"
        return OSPreCheck(
            test="ISSharpe",
            mandatory=True,
            verdict=NotEvaluated(
                reason=(
                    "the IS Sharpe was not measured"
                    if sharpe is None
                    else "B0's SHARPE_MIN is indexed by delay and the delay is unknown"
                ),
                prerequisite=missing,
            ),
            observed=None if sharpe is None else float(sharpe),
            required=required,
        )
    observed = float(sharpe)
    fails = observed < float(required)
    return OSPreCheck(
        test="ISSharpe",
        mandatory=True,
        verdict=LadderVerdict.FAIL if fails else LadderVerdict.PASS,
        observed=observed,
        required=float(required),
        note=(
            f"IS Sharpe {observed} against B0's minimum of {required} for delay {delay}"
        ),
    )


def precheck_correlation(correlation: float | None) -> OSPreCheck:
    """B1's `CorrAll` OS test pre-checked against `PROD_CORR_MAX`.

    The local number is the maximum correlation against the account's existing alphas, which is
    what B2's `Metrics.correlation` carries. The platform's `CorrAll` is computed on its own side
    against everything, so this is a pre-check in the strongest sense: a local `PASS` here says
    only that the correlations this system can see are under the limit.
    """
    if correlation is None:
        return OSPreCheck(
            test="CorrAll",
            mandatory=True,
            verdict=NotEvaluated(
                reason="no correlation was measured against the existing fleet",
                prerequisite="metrics.correlation",
            ),
            required=PROD_CORR_MAX,
        )
    observed = float(correlation)
    fails = observed > PROD_CORR_MAX
    return OSPreCheck(
        test="CorrAll",
        mandatory=True,
        verdict=LadderVerdict.FAIL if fails else LadderVerdict.PASS,
        observed=observed,
        required=PROD_CORR_MAX,
        note=(
            f"max correlation {observed} against B1's PROD_CORR_MAX of {PROD_CORR_MAX}; the "
            "platform computes CorrAll against its own full set, so a local pass covers only the "
            "correlations this system can see"
        ),
    )


def precheck_unobservable(test: str) -> OSPreCheck:
    """`Bias` and `Checkpoint`: mandatory, and impossible to pre-check locally.

    Returned as a `NotEvaluated` naming what the test actually needs. This is the honest output
    and it is also the useful one — a board showing `Bias: not pre-checkable` tells a human that
    two of the six mandatory tests are decided entirely on the platform's side, which is worth
    knowing before spending a submission.
    """
    needs = {
        "Bias": "the platform's own record of this account's submission history",
        "Checkpoint": "a platform re-run of this alpha at a later date",
    }
    return OSPreCheck(
        test=str(test),
        mandatory=str(test) in MANDATORY_OS_TESTS,
        verdict=NotEvaluated(
            reason=(
                f"{test} has no local analogue; nothing a local simulation produces measures it"
            ),
            prerequisite=needs.get(str(test), "a platform-side measurement"),
        ),
        note=(
            f"{test} is decided entirely on the platform's side (§3.1, I8). A local PASS here "
            "would be the strongest possible claim made from no evidence"
        ),
    )


def build_battery(
    candidate_id: str,
    metrics: Any = None,
    *,
    delay: int | None = None,
    memory_gb: float | None = None,
    max_weight: float | None = None,
    sharpe: float | None = None,
    correlation: float | None = None,
) -> OSBatteryReport:
    """§4.4's pre-checks over B1's six mandatory OS tests, in B1's order.

    ``metrics`` may be a B2 `Metrics`, a mapping, or absent; the four explicit keyword arguments
    override whatever it carries, which is what lets a caller pre-check a memory figure that
    `Metrics` has no field for. Every value it cannot read stays `None` and produces a
    `NotEvaluated` pre-check.

    The report has no aggregate verdict, and `would_fail` is a tuple of test names rather than a
    boolean, because "two mandatory pre-checks would fail" and "one would" are different
    positions to be in and a boolean flattens them (§3.1, I8).
    """
    weight = max_weight if max_weight is not None else _read(metrics, "max_weight")
    is_sharpe = sharpe if sharpe is not None else _read(metrics, "sharpe")
    corr = correlation if correlation is not None else _read(metrics, "correlation")
    which_delay = delay if delay is not None else _read(metrics, "delay")

    built: dict[str, OSPreCheck] = {
        "Weight": precheck_weight(weight),
        "MemoryUsage": precheck_memory(memory_gb),
        "ISSharpe": precheck_is_sharpe(is_sharpe, which_delay),
        "CorrAll": precheck_correlation(corr),
    }
    for name in UNOBSERVABLE_OS_TESTS:
        built[name] = precheck_unobservable(name)
    checks = tuple(
        built[name] for name in MANDATORY_OS_TESTS if name in built
    ) + tuple(check for name, check in built.items() if name not in MANDATORY_OS_TESTS)

    memory = built["MemoryUsage"]
    skips = memory.would_fail
    reasons: list[str] = [
        "these are pre-checks against local evidence, not OS test results; the platform runs "
        + ", ".join(MANDATORY_OS_TESTS)
        + " and only the platform reports them (§3.1, I8)",
    ]
    if skips:
        reasons.append(
            f"U-3: memory above B1's {OS_MEMORY_LIMIT_GB} GB is documented to fail the OS Memory "
            "test and skip all other OS tests, so the other five pre-checks below may never be "
            "reached — the figure and the skip behaviour are both documentation-only and "
            "unverified here"
        )
    not_measurable = tuple(check.test for check in checks if not check.measurable)
    if not_measurable:
        reasons.append(
            f"{len(not_measurable)} of {len(checks)} mandatory tests could not be pre-checked ("
            + ", ".join(not_measurable)
            + "); each is a NotEvaluated with its prerequisite named, and none of them is a pass"
        )
    reasons.append(
        "the seven optional OS tests are not pre-checked here ("
        + ", ".join(OPTIONAL_OS_TESTS)
        + "); RankSharpe and SuperUniv are core.gates.robustness's and SubUniverse is "
        "core.gates.subuniverse's, and a second implementation would disagree with the ladder"
    )
    return OSBatteryReport(
        candidate_id=str(candidate_id),
        checks=checks,
        skips_remaining=skips,
        reasons=tuple(reasons),
        citation=OS_BATTERY_CITATION,
    )


def _read(source: Any, name: str) -> Any:
    """One value off a `Metrics`, a mapping or `None`. Absent means unmeasured, never zero."""
    if source is None:
        return None
    if isinstance(source, Mapping):
        return source.get(name)
    return getattr(source, name, None)




