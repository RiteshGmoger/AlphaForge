"""B8's gate and ladder data models (§6.3), and the vocabulary they are built from.

Every type choice in here prevents one specific misreading, and the misreadings are the
same three each time: that a missing measurement is a failure, that a bypassed condition
is a pass, and that a two-band comparison can express a three-band answer.

The platform's numbers are **read, never restated**. `IS_STATUS_LADDER`,
`IS_LADDER_GRADES`, `SHARPE_MIN`, `FITNESS_MIN` and the two weight limits all live in
B0/B1 with a `file:line` citation each, and this module imports them. A copied constant is
a second source of truth, and the copy is the one that will still say ``0.10`` after the
platform changes its mind.

Pure: no clock, no network, no provider, no randomness, no model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from ..contracts.dtos import WeightVerdict, weight_verdict
from ..worldquant.capability_profile import IS_STATUS_LADDER
from ..worldquant.thresholds import (
    FITNESS_MIN,
    IS_LADDER_GRADES,
    SHARPE_MIN,
    WEIGHT_LIMIT_IS_SUBMISSION,
    WEIGHT_LIMIT_OS_MANDATORY,
)
from .errors import LadderStepUnknown
from .not_evaluated import NotEvaluated, is_not_evaluated

__all__ = [
    "Evidence",
    "GateChainResult",
    "GateEval",
    "GateName",
    "GateVerdict",
    "LADDER_GRADE_LABELS",
    "LADDER_NAMES",
    "LADDER_REMEDIES",
    "LadderFailure",
    "LadderReport",
    "LadderStep",
    "LadderVerdict",
    "Metrics",
    "Remedy",
    "SubUniverseAgreement",
    "SubUniverseResult",
    "RobustnessCheck",
    "RobustnessReport",
    "WeightVerdict",
    "band_for",
    "grade_label",
    "ladder_condition",
    "ladder_name",
    "ladder_remedy",
]


# =============================================================================
# B1's table, indexed — not copied
# =============================================================================

#: ``{index: name}`` for the nine platform steps, derived from B1's tuple so the order
#: here cannot drift from the order B1 cites to ``2.md:3308-3335``.
LADDER_NAMES: Mapping[int, str] = {
    int(index): str(name) for index, name, _condition, _remedy in IS_STATUS_LADDER
}

#: ``{index: verbatim remedy}``. Byte-exact by construction: the strings are never
#: retyped in B8, so §32 test 129 compares a report against B1's table and the only way
#: to make it fail is to change B1 — which is the correct way for it to change (E-21).
LADDER_REMEDIES: Mapping[int, str] = {
    int(index): str(remedy) for index, _name, _condition, remedy in IS_STATUS_LADDER
}

#: ``{index: condition mapping or None}``. ``None`` means the step is unconditional, and
#: E-17 requires that to be distinguishable from "conditional and currently inactive".
LADDER_CONDITIONS: Mapping[int, Mapping[str, Any] | None] = {
    int(index): (dict(condition) if condition else None)
    for index, _name, condition, _remedy in IS_STATUS_LADDER
}

#: The three grades as the labels §6.3 stores, paired with B0's multipliers. Rendering
#: ``1.00`` as ``"1.00"`` and not ``"1.0"`` matters only because §6.3 spells it that way
#: and a stored literal that disagrees with the spec is a lookup that fails at 3 a.m.
LADDER_GRADE_LABELS: Mapping[float, str] = {
    float(grade): f"{grade:.2f}" for grade in IS_LADDER_GRADES
}


def ladder_name(index: int) -> str:
    """B1's name for step ``index``, or `LadderStepUnknown` (N-19)."""
    try:
        return LADDER_NAMES[int(index)]
    except (KeyError, TypeError, ValueError) as exc:
        raise LadderStepUnknown("no such ladder step", step_index=index) from exc


def ladder_remedy(index: int) -> str:
    """B1's verbatim remedy for step ``index``. Never composed, never reflowed (E-20)."""
    try:
        return LADDER_REMEDIES[int(index)]
    except (KeyError, TypeError, ValueError) as exc:
        raise LadderStepUnknown("no such ladder step", step_index=index) from exc


def ladder_condition(index: int) -> Mapping[str, Any] | None:
    """B1's condition mapping for step ``index``, or ``None`` if it is unconditional."""
    try:
        return LADDER_CONDITIONS[int(index)]
    except (KeyError, TypeError, ValueError) as exc:
        raise LadderStepUnknown("no such ladder step", step_index=index) from exc


def grade_label(grade: float) -> str:
    """``0.85`` → ``"0.85"``, from B0's tuple rather than a literal."""
    try:
        return LADDER_GRADE_LABELS[float(grade)]
    except (KeyError, TypeError, ValueError) as exc:
        raise LadderStepUnknown("no such ladder grade", grade=grade) from exc


def band_for(observed: float | None) -> WeightVerdict:
    """The weight band, from B2's function (§4.2, U-4).

    Delegated rather than reimplemented for a reason worth stating: B2 already derives
    three bands from **two** limits, and N-25 asks that the band be unreachable from a
    single comparison. The way to guarantee that is to have exactly one place where the
    two limits meet, and B2 got there first.
    """
    return weight_verdict(observed)


# =============================================================================
# Vocabulary
# =============================================================================

class GateName(str, Enum):
    """§3's five gates. Order is the declaration order and is load-bearing."""

    G0 = "G0"
    G1 = "G1"
    G2 = "G2"
    G3 = "G3"
    G4 = "G4"


#: The chain's order, once, so `engine` and its tests read the same tuple (N-16).
GATE_ORDER: tuple[GateName, ...] = (
    GateName.G0, GateName.G1, GateName.G2, GateName.G3, GateName.G4,
)


class GateVerdict(str, Enum):
    """What a gate can conclude when it *did* run.

    `NOT_EVALUATED` is deliberately **not** a member. Making it one would put it inside a
    `str`-valued enum, where it would be truthy, orderable and comparable to `PASS` — the
    three properties `core/gates/not_evaluated.py` exists to refuse.

    `SWEEP` is G1's third answer and not a softer `FAIL`: §3 says G1 rejects only on a
    *clear* failure and routes thin evidence to a sweep, so a candidate that arrives with
    one result and no contradiction has not failed anything yet.
    """

    PASS = "PASS"
    FAIL = "FAIL"
    SWEEP = "SWEEP"


class LadderVerdict(str, Enum):
    """§6.3's three ladder outcomes. The fourth possibility is a `NotEvaluated`.

    `CONDITION_INACTIVE` is its own member because §5.4 is explicit: bypassing a
    condition is not satisfying it. A low-turnover alpha that never activates step 4 has
    not proved anything about step 4, and if its turnover later rises the difference is
    the whole story.
    """

    PASS = "PASS"
    FAIL = "FAIL"
    CONDITION_INACTIVE = "CONDITION_INACTIVE"


class SubUniverseAgreement(str, Enum):
    """§5.6. `CONFLICT` is a result, not an error to be resolved by choosing."""

    AGREE = "AGREE"
    CONFLICT = "CONFLICT"
    UNKNOWN = "UNKNOWN"


# =============================================================================
# Inputs
# =============================================================================

@dataclass(frozen=True)
class Metrics:
    """What the ladder can be told about a candidate. Every field may be ``None``.

    ``None`` means "this evidence cannot measure it" and produces a `NotEvaluated` step
    (E-15/§6.3), never a substituted default. That is why there is not a single default
    numeric value in this class: a default is a fabricated measurement wearing a type
    annotation, and §0.2 rates that worse than a gap.

    ``universe_illiquid`` and ``delay`` are configuration rather than measurement, and
    they are here because two of B1's nine steps have conditions that read them.
    """

    sharpe: float | None = None
    fitness: float | None = None
    turnover: float | None = None
    #: Maximum correlation against the account's existing alphas (B1 step 2/5).
    correlation: float | None = None
    #: Largest single-instrument weight, the input to §4.2's three bands.
    max_weight: float | None = None
    #: True when weight is concentrated in too few instruments — B1 step 1's second half.
    weight_concentrated: bool | None = None
    #: Sharpe measured on the region's sub-universe (B1 step 8).
    subuniverse_sharpe: float | None = None
    #: Sharpe the platform reports for delay 1 (B1 step 7, delay-0 alphas only).
    delay1_sharpe: float | None = None
    #: Sharpe after cost in the top illiquid quantile (B1 step 9).
    illiquid_after_cost_sharpe: float | None = None
    #: Two-year rank Sharpe, for `robustness.RANKSHARPE_RULE`.
    rank_sharpe_2y: float | None = None
    #: Sharpe on the next larger universe, for `SUPERUNIVERSE_RULE`.
    superuniverse_sharpe: float | None = None
    universe_illiquid: bool = False

    def sharpe_minimum(self, delay: int) -> float | None:
        """B0's `SHARPE_MIN` for ``delay``, or ``None`` when the delay is unknown.

        Returned rather than raised so a candidate with an out-of-range delay produces a
        `NotEvaluated` ladder instead of an exception that loses the other eight steps.
        """
        return SHARPE_MIN.get(int(delay)) if delay is not None else None

    def fitness_minimum(self, delay: int) -> float | None:
        return FITNESS_MIN.get(int(delay)) if delay is not None else None


@dataclass(frozen=True)
class Evidence:
    """What the gate chain reads. Deliberately not an `EvidencePacket`.

    The chain needs five facts and a packet hash, and taking a whole packet here would
    make every gate test build one — which is how a gate ends up depending on a packet
    field nobody meant it to read. B7's packet is the *source* of these fields; the
    adapter that narrows it lives at the call site.

    ``available_record_sets`` drives test 122: a gate whose record set is missing is
    `NOT_EVALUATED`, never `PASS`. ``coverage_unknown`` is B6's `COVERAGE_UNKNOWN`, kept
    distinct from low coverage for the same reason (§11).
    """

    candidate_id: str
    packet_hash: str
    preregistration_id: str | None = None
    preregistration_frozen: bool = False
    metrics: Metrics = field(default_factory=Metrics)
    region: str | None = None
    delay: int | None = None
    universe: str | None = None
    #: Platform record sets present in the packet, by B2's `RECORD_SET_NAMES` spelling.
    available_record_sets: tuple[str, ...] = ()
    #: Names of hard-rule violations found before simulation. Non-empty fails G0.
    hard_rule_violations: tuple[str, ...] = ()
    syntax_valid: bool | None = None
    vector_reduction_present: bool | None = None
    #: B5's Deflated Sharpe and PBO, both ``None`` when uncomputable.
    deflated_sharpe: float | None = None
    probability_of_backtest_overfitting: float | None = None
    cross_region_consistent: bool | None = None
    #: B6's published `alphaCount` crowding figure and the fleet correlation for G3.
    fleet_correlation: float | None = None
    crowding: float | None = None
    coverage_unknown: bool = False
    local_only: bool = False
    warnings: tuple[str, ...] = ()

    def has_record_set(self, name: str) -> bool:
        return str(name) in set(self.available_record_sets)


# =============================================================================
# The ladder
# =============================================================================

@dataclass(frozen=True)
class LadderStep:
    """§6.3, field for field.

    ``margin`` is present on a pass as well as a failure (§5.4): "clears 1.0× with margin
    0.4" is the number that tells a researcher whether to keep tuning, and a report that
    only quantifies failures answers the less useful half of the question.
    """

    index: int
    name: str
    condition_active: bool | None
    observed: float | None
    required_075: float | None
    required_085: float | None
    required_100: float | None
    verdict: LadderVerdict | NotEvaluated
    remedy: str | None
    margin: float | None = None
    #: Which grade this step's verdict was decided at, when it was decided at one.
    decided_at: str | None = None
    #: The condition as B1 states it, echoed so a report explains its own activation.
    condition: Mapping[str, Any] | None = None
    #: Present when ``verdict`` is a `NotEvaluated`; duplicated out of the verdict so a
    #: stored row can be read without reconstructing the type.
    not_evaluated_reason: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= int(self.index) <= 9:
            raise LadderStepUnknown("ladder steps are 1..9", step_index=self.index)
        if is_not_evaluated(self.verdict) and self.not_evaluated_reason is None:
            object.__setattr__(self, "not_evaluated_reason", self.verdict.reason)

    @property
    def evaluated(self) -> bool:
        """``True`` when a real verdict was reached. Never spelled ``if step.verdict``."""
        return not is_not_evaluated(self.verdict)


@dataclass(frozen=True)
class LadderReport:
    """§6.3's report: nine steps, a grade, a first failure and a weight band.

    ``clears_at=None`` and ``clears_at="0.75"`` are different facts (E-19) and are stored
    as different values rather than as a falsy pair, because a UI that renders both as
    "—" has thrown away the distinction between "clears the lowest grade" and "clears
    nothing".
    """

    candidate_id: str
    region: str | None
    delay: int | None
    steps: tuple[LadderStep, ...]
    clears_at: str | None
    first_failure: int | None
    weight_band: WeightVerdict
    #: `SHARPE_MIN[delay]`, echoed so the report explains its own required values.
    sharpe_base: float | None = None
    weight_limit_is_submission: float = WEIGHT_LIMIT_IS_SUBMISSION
    weight_limit_os_mandatory: float = WEIGHT_LIMIT_OS_MANDATORY

    def __post_init__(self) -> None:
        if len(self.steps) != 9:
            raise LadderStepUnknown(
                "a ladder report has exactly nine steps", step_count=len(self.steps)
            )
        indexes = tuple(step.index for step in self.steps)
        if indexes != tuple(range(1, 10)):
            raise LadderStepUnknown("ladder steps out of platform order", order=str(indexes))

    def step(self, index: int) -> LadderStep:
        return self.steps[int(index) - 1]

    @property
    def failures(self) -> tuple[LadderStep, ...]:
        return tuple(
            step for step in self.steps
            if step.evaluated and step.verdict is LadderVerdict.FAIL
        )


@dataclass(frozen=True)
class LadderFailure:
    """The input to `remedy_router.route` (§5.5, §9.2).

    A step index and a name, not a free-text description. The router is a lookup over
    B1's table, and a lookup keyed on prose is a lookup that will one day be keyed on a
    model's paraphrase (A-3).
    """

    step_index: int
    step_name: str
    grade: str | None = None
    observed: float | None = None
    required: float | None = None

    def __post_init__(self) -> None:
        expected = ladder_name(self.step_index)
        if str(self.step_name) != expected:
            raise LadderStepUnknown(
                "step name does not match B1's table for that index",
                step_index=self.step_index, given=self.step_name, expected=expected,
            )


@dataclass(frozen=True)
class Remedy:
    """A remedy, with the citation that makes it quotable.

    ``text`` is B1's string, unmodified. ``citation`` is B1's ``file:line``. ``source``
    exists so the UI can state where the sentence came from — "the platform says" is a
    strong claim and it should be traceable in one click.
    """

    step_index: int
    step_name: str
    text: str
    citation: str
    source: str = "core.worldquant.capability_profile.IS_STATUS_LADDER"


# =============================================================================
# Sub-universe and robustness
# =============================================================================

@dataclass(frozen=True)
class SubUniverseResult:
    """§5.6: both formulas, always, plus the agreement verdict.

    ``form_a_value`` and ``form_b_value`` are ``None`` together with
    ``agreement=UNKNOWN`` when inputs are missing (E-22). There is no field for "the
    value we decided to use", because that field is where a conflict would go to die.
    """

    region: str | None
    universe: str | None
    delay: int | None
    form_a_expression: str
    form_b_expression: Mapping[str, Any]
    form_a_value: float | None
    form_b_value: float | None
    agreement: SubUniverseAgreement
    #: The transcribed ratio used, when the universe has one (U-5).
    fixed_ratio: float | None = None
    ratio_source: str | None = None
    tolerance: float = 0.0
    missing_inputs: tuple[str, ...] = ()
    #: `SUBUNIVERSE_CONFLICT` from B1: the platform's own documentation disagrees with
    #: itself, and that fact is carried rather than resolved.
    documented_conflict: bool = True
    verdict: LadderVerdict | NotEvaluated | None = None

    def __post_init__(self) -> None:
        if self.agreement is SubUniverseAgreement.UNKNOWN and not self.missing_inputs:
            raise ValueError("an UNKNOWN sub-universe result must name what was missing")
        both_present = self.form_a_value is not None and self.form_b_value is not None
        if self.agreement is not SubUniverseAgreement.UNKNOWN and not both_present:
            raise ValueError("AGREE/CONFLICT requires both formulas to have values")


@dataclass(frozen=True)
class RobustnessCheck:
    """One of B1's two robustness rules, with the rule text it was evaluated from."""

    name: str
    rule: str
    citation: str
    verdict: LadderVerdict | NotEvaluated
    observed: float | None = None
    required: float | None = None
    detail: str | None = None


@dataclass(frozen=True)
class RobustnessReport:
    """RankSharpe and SuperUniverse together (§3.1's `robustness.py`).

    An absent SuperUniverse result is `NOT_EVALUATED`, never a pass (test 146). The
    platform runs SuperUniv as an *optional* OS test, so "we did not see a result" is the
    normal case and treating the normal case as a pass would make the check decorative.
    """

    rank_sharpe: RobustnessCheck
    superuniverse: RobustnessCheck

    @property
    def checks(self) -> tuple[RobustnessCheck, ...]:
        return (self.rank_sharpe, self.superuniverse)


# =============================================================================
# The chain
# =============================================================================

@dataclass(frozen=True)
class GateEval:
    """One gate's evaluation, with the hashes of what it saw (§5.3, §7.1).

    ``input_hash`` is what makes test 120's dedupe and "why did this pass in March"
    answerable at once: the same gate, on the same inputs, is the same evaluation, and a
    row that records the verdict without recording the inputs records an opinion.

    ``trial_count`` is stored on **every** row, not only G2's (test 121). A gate that
    recorded no trial count cannot be re-read later to check whether it was entitled to
    the verdict it gave.
    """

    gate: GateName
    candidate_id: str
    verdict: GateVerdict | NotEvaluated
    reasons: tuple[str, ...] = ()
    trial_count: int | None = None
    packet_hash: str | None = None
    input_hash: str | None = None
    #: Set when the verdict is a `NotEvaluated`, so a stored row explains itself.
    prerequisite: str | None = None

    def __post_init__(self) -> None:
        if is_not_evaluated(self.verdict) and self.prerequisite is None:
            object.__setattr__(self, "prerequisite", self.verdict.prerequisite or self.verdict.reason)

    @property
    def evaluated(self) -> bool:
        return not is_not_evaluated(self.verdict)

    @property
    def blocking(self) -> bool:
        """Did this gate stop the chain? A `NotEvaluated` never does — it *is* the stop."""
        return self.evaluated and self.verdict is GateVerdict.FAIL


@dataclass(frozen=True)
class GateChainResult:
    """All five gates, in order, always present (§5.3).

    Five entries even when G0 failed and the rest never ran, for the same reason the
    council keeps nine outcomes: an absence is not a record. A chain that omitted the
    gates it skipped would be indistinguishable from a chain that was never asked to run
    them.
    """

    candidate_id: str
    evaluations: tuple[GateEval, ...]
    #: The first gate that returned `FAIL`, or ``None``.
    blocked_at: GateName | None = None
    ladder: LadderReport | None = None
    subuniverse: SubUniverseResult | None = None
    robustness: RobustnessReport | None = None
    input_hash: str | None = None

    def __post_init__(self) -> None:
        order = tuple(item.gate for item in self.evaluations)
        if order != GATE_ORDER:
            raise ValueError(f"the gate chain is G0..G4 in order, saw {order}")

    def __getitem__(self, gate: GateName) -> GateEval:
        return self.evaluations[GATE_ORDER.index(gate)]

    def verdict(self, gate: GateName) -> GateVerdict | NotEvaluated:
        return self[gate].verdict

    @property
    def passed(self) -> bool:
        """Every gate ran and every gate passed. A `NotEvaluated` anywhere is not a pass.

        Spelled as an explicit membership test rather than ``all(...)`` over verdicts,
        because ``all()`` calls ``bool()`` on each item and a `NotEvaluated` would raise
        — correctly, but with a `TypeError` where the caller wanted an answer.
        """
        return all(
            item.evaluated and item.verdict is GateVerdict.PASS for item in self.evaluations
        )

    @property
    def not_evaluated(self) -> tuple[GateName, ...]:
        return tuple(item.gate for item in self.evaluations if not item.evaluated)
