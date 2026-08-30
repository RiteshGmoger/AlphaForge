"""§5.3 — the gate chain: G0→G4, in order, with the third state propagating.

Five gates, one direction, and three rules that between them account for most of what can
go wrong in this file:

**Order carries meaning.** A later gate's inputs are an earlier gate's outputs, and G2's
strictness is only sound *after* a sweep has produced trials to deflate against. Evaluating
out of order, or twice in one chain, raises `GateOrderViolation` rather than producing a
verdict that looks ordinary.

**A failure masks, it does not delete.** After the first `FAIL` the remaining gates are
`NOT_EVALUATED` and are still present in the result. Five entries always, because a chain
that omitted the gates it skipped would be indistinguishable from a chain nobody asked to
run them.

**G2 with fewer than N trials returns `NOT_EVALUATED`, not `PASS`.** §5.3 calls this "the
most dangerous single wrong line in B8", and the reason is precise: a Deflated Sharpe
corrects for trial count, so on one trial there is nothing to deflate, and returning `PASS`
converts "we have not checked" into "we have checked and it is fine".

**Within a gate, a definite failure beats a gap, and a gap beats a pass.** Each gate is a
handful of sub-checks; the reduction is `FAIL` → `NOT_EVALUATED` → `PASS`, never `all()`
over a list that might contain the third state. `all()` calls `bool()`, and `bool()` on a
`NotEvaluated` raises — correctly, but in the wrong place.

Pure: no clock, no network, no provider, no randomness, no model. The store-backed half is
`core/gates/gate_ledger.py`; this module returns a value and writes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..b8_hash import digest
from ..worldquant.thresholds import PROD_CORR_MAX
from .contracts import (
    GATE_ORDER,
    Evidence,
    GateChainResult,
    GateEval,
    GateName,
    GateVerdict,
    LadderReport,
    LadderVerdict,
    RobustnessReport,
    SubUniverseResult,
    WeightVerdict,
)
from .errors import GateOrderViolation, PreregRequired
from .is_ladder import evaluate_ladder
from .not_evaluated import NotEvaluated, insufficient_trials, is_not_evaluated, not_evaluated
from .robustness import evaluate_robustness
from .subuniverse import compute_subuniverse

__all__ = [
    "MINIMUM_TRIALS_FOR_DEFLATION",
    "PBO_REJECT_ABOVE",
    "GateChain",
    "evaluate_gates",
    "gate_input_hash",
]

#: N. Read off B5's own arithmetic — `ExperimentStatistician.evaluate` computes
#: ``dsr = total >= 2 and pnl_observation_count >= 3``
#: (`core/governance/experiment_statistician.py:55`) — rather than chosen here. B8 does not
#: get to pick the number of trials a Deflated Sharpe needs; the statistic does.
MINIMUM_TRIALS_FOR_DEFLATION = 2

#: PBO above one half means the backtest-selected strategy loses more often than it wins
#: out of sample. E-9 is explicit that **exactly** ``0.5`` is not the trigger, so the
#: comparison is strict and both sides of the boundary are tested.
PBO_REJECT_ABOVE = 0.5


@dataclass(frozen=True)
class _SubCheck:
    """One question inside a gate, and what it answered.

    A named record rather than a bare tuple because the reasons it carries end up in a
    stored row and in front of a researcher, and "G2 failed" without the sub-check that
    failed is a verdict nobody can act on.
    """

    name: str
    verdict: GateVerdict | NotEvaluated
    reason: str = ""


def _reduce(checks: list[_SubCheck]) -> tuple[GateVerdict | NotEvaluated, tuple[str, ...]]:
    """`FAIL` → `NOT_EVALUATED` → `SWEEP` → `PASS`, with every check's reason kept.

    The precedence is the whole point. A definite failure outranks a gap because the
    failure is knowledge; a gap outranks a pass because a pass claims knowledge the gap
    says we do not have. `SWEEP` sits between them as G1's "not a rejection, not a
    clearance" answer.
    """
    reasons = tuple(check.reason for check in checks if check.reason)
    for check in checks:
        if check.verdict is GateVerdict.FAIL:
            return GateVerdict.FAIL, reasons
    for check in checks:
        if is_not_evaluated(check.verdict):
            return check.verdict, reasons
    for check in checks:
        if check.verdict is GateVerdict.SWEEP:
            return GateVerdict.SWEEP, reasons
    return GateVerdict.PASS, reasons


def gate_input_hash(evidence: Evidence, trial_count: int) -> str:
    """§7.1's ``input_hash``: the digest of everything the chain was allowed to read.

    Includes ``trial_count``, because the same evidence at one trial and at twelve entitles
    the chain to different verdicts, and a hash that ignored it would make those two
    evaluations look like a contradiction rather than like progress.
    """
    return digest({"evidence": evidence, "trial_count": int(trial_count)})


# =============================================================================
# The gates
# =============================================================================

def _g0(evidence: Evidence, trial_count: int) -> tuple[GateVerdict | NotEvaluated, tuple[str, ...]]:
    """Pre-simulation: syntax, hard rules, VECTOR reduction. A hard block.

    An unchecked property is `NOT_EVALUATED` and not a pass. G0 is the gate that decides
    whether anything downstream is allowed to run at all, so "we did not look" must not
    open it.
    """
    checks: list[_SubCheck] = []
    if evidence.hard_rule_violations:
        checks.append(
            _SubCheck(
                "hard_rules",
                GateVerdict.FAIL,
                "hard rule violations: " + ", ".join(evidence.hard_rule_violations),
            )
        )
    else:
        checks.append(_SubCheck("hard_rules", GateVerdict.PASS))

    if evidence.syntax_valid is None:
        checks.append(
            _SubCheck(
                "syntax",
                not_evaluated("expression was never syntax-checked", "syntax_valid"),
            )
        )
    elif evidence.syntax_valid is False:
        checks.append(_SubCheck("syntax", GateVerdict.FAIL, "expression does not compile"))
    else:
        checks.append(_SubCheck("syntax", GateVerdict.PASS))

    if evidence.vector_reduction_present is None:
        checks.append(
            _SubCheck(
                "vector_reduction",
                not_evaluated("VECTOR reduction not validated", "vector_reduction_present"),
            )
        )
    elif evidence.vector_reduction_present is False:
        checks.append(
            _SubCheck(
                "vector_reduction",
                GateVerdict.FAIL,
                "a VECTOR field is used without a reduction operator",
            )
        )
    else:
        checks.append(_SubCheck("vector_reduction", GateVerdict.PASS))

    return _reduce(checks)


def _g1(evidence: Evidence, trial_count: int) -> tuple[GateVerdict | NotEvaluated, tuple[str, ...]]:
    """First result: reject only on a **clear** failure; thin evidence goes to a sweep.

    "Clear" is doing real work here. A negative Sharpe is a clear failure — the alpha loses
    money in sample. A mediocre Sharpe on one trial is not a failure at all; it is one
    sample, and `SWEEP` is the answer that says so without pretending to a verdict.
    """
    metrics = evidence.metrics
    checks: list[_SubCheck] = []
    if metrics.sharpe is None:
        checks.append(
            _SubCheck("first_result", not_evaluated("no simulation result yet", "metrics.sharpe"))
        )
        return _reduce(checks)

    if metrics.sharpe <= 0.0:
        checks.append(
            _SubCheck("sharpe_sign", GateVerdict.FAIL, "in-sample Sharpe is not positive")
        )
    else:
        checks.append(_SubCheck("sharpe_sign", GateVerdict.PASS))

    if metrics.fitness is not None and metrics.fitness <= 0.0:
        checks.append(_SubCheck("fitness_sign", GateVerdict.FAIL, "fitness is not positive"))

    if int(trial_count) < MINIMUM_TRIALS_FOR_DEFLATION:
        # Not a rejection. One result cannot support the statistics G2 will apply, so the
        # honest next step is more evidence, and G1's third answer says exactly that.
        checks.append(
            _SubCheck(
                "evidence_depth",
                GateVerdict.SWEEP,
                f"one trial is not enough to deflate; sweep to at least "
                f"{MINIMUM_TRIALS_FOR_DEFLATION}",
            )
        )
    return _reduce(checks)


def _g2(evidence: Evidence, trial_count: int) -> tuple[GateVerdict | NotEvaluated, tuple[str, ...]]:
    """After the sweep: DSR, PBO/CSCV, cross-region. Now strict — and only now.

    The first line is the one §5.3 warns about. Below N trials this gate returns
    `NOT_EVALUATED` and stops; it does not fall through to the checks below, because a
    Deflated Sharpe computed on one trial is not a lenient measurement, it is not a
    measurement.
    """
    count = int(trial_count)
    if count < MINIMUM_TRIALS_FOR_DEFLATION:
        return insufficient_trials(count, MINIMUM_TRIALS_FOR_DEFLATION), (
            f"DSR and PBO are undefined on {count} trial(s)",
        )

    checks: list[_SubCheck] = []
    if evidence.deflated_sharpe is None:
        checks.append(
            _SubCheck("dsr", not_evaluated("DSR not computable", "deflated_sharpe"))
        )
    elif evidence.deflated_sharpe <= 0.0:
        # E-8: exactly zero counts. A DSR of zero says the edge does not survive its own
        # trial count, which is a failure and not a boundary to be given the benefit of.
        checks.append(
            _SubCheck("dsr", GateVerdict.FAIL, "deflated Sharpe is not positive")
        )
    else:
        checks.append(_SubCheck("dsr", GateVerdict.PASS))

    pbo = evidence.probability_of_backtest_overfitting
    if pbo is None:
        checks.append(_SubCheck("pbo", not_evaluated("PBO not computable", "pbo")))
    elif pbo > PBO_REJECT_ABOVE:
        checks.append(_SubCheck("pbo", GateVerdict.FAIL, f"PBO {pbo} exceeds {PBO_REJECT_ABOVE}"))
    else:
        # E-9: exactly 0.5 passes here. The trigger is strictly above one half, and a
        # `>=` would reject a boundary candidate the statistic does not condemn.
        checks.append(_SubCheck("pbo", GateVerdict.PASS))

    if evidence.cross_region_consistent is None:
        checks.append(
            _SubCheck(
                "cross_region",
                not_evaluated("cross-region consistency not measured", "cross_region_consistent"),
            )
        )
    elif evidence.cross_region_consistent is False:
        checks.append(
            _SubCheck("cross_region", GateVerdict.FAIL, "performance does not hold across regions")
        )
    else:
        checks.append(_SubCheck("cross_region", GateVerdict.PASS))

    return _reduce(checks)


def _g3(evidence: Evidence, trial_count: int) -> tuple[GateVerdict | NotEvaluated, tuple[str, ...]]:
    """Survivors: fleet correlation and crowding.

    Crowding never fails this gate. B6 publishes `alphaCount`, but nobody has measured the
    count at which a signal stops working, so a crowding *threshold* would be `UNMEASURED`
    policy dressed as a limit. It is reported as a reason and left to a human (U-16).
    """
    checks: list[_SubCheck] = []
    if evidence.fleet_correlation is None:
        checks.append(
            _SubCheck(
                "fleet_correlation",
                not_evaluated("fleet correlation not measured", "fleet_correlation"),
            )
        )
    elif evidence.fleet_correlation > PROD_CORR_MAX:
        checks.append(
            _SubCheck(
                "fleet_correlation",
                GateVerdict.FAIL,
                f"correlation {evidence.fleet_correlation} exceeds the production limit "
                f"{PROD_CORR_MAX}",
            )
        )
    else:
        checks.append(_SubCheck("fleet_correlation", GateVerdict.PASS))

    if evidence.crowding is not None:
        checks.append(
            _SubCheck(
                "crowding",
                GateVerdict.PASS,
                f"published crowding figure {evidence.crowding} [UNMEASURED threshold]",
            )
        )
    if evidence.coverage_unknown:
        checks.append(
            _SubCheck(
                "coverage",
                not_evaluated("B6 reports coverage as UNKNOWN", "field coverage"),
            )
        )
    return _reduce(checks)


def _g4(
    evidence: Evidence,
    trial_count: int,
    ladder: LadderReport,
    robustness: RobustnessReport,
) -> tuple[GateVerdict | NotEvaluated, tuple[str, ...]]:
    """Final: the platform's own order, plus the weight band and I8.

    `WARN_OS` does not fail this gate and does not disappear into a pass either — it is a
    reason on a `PASS`, and §4.2's warning about "the band that would silently waste a
    submission" is why the reason is mandatory rather than cosmetic.
    """
    checks: list[_SubCheck] = []

    if evidence.local_only:
        # I8. BrainLabs evidence may never promote, and the gate that would promote it is
        # this one. `NOT_EVALUATED` rather than `FAIL`: the alpha is not condemned, the
        # evidence is simply not of a kind that can clear a submission gate.
        checks.append(
            _SubCheck(
                "evidence_origin",
                not_evaluated(
                    "local (BrainLabs) evidence cannot clear a submission gate",
                    "platform-run simulation evidence",
                ),
            )
        )

    if ladder.first_failure is not None:
        step = ladder.step(ladder.first_failure)
        checks.append(
            _SubCheck(
                "is_ladder",
                GateVerdict.FAIL,
                f"ladder step {step.index} ({step.name}) failed: {step.remedy}",
            )
        )
    elif ladder.clears_at is None:
        checks.append(
            _SubCheck(
                "is_ladder",
                not_evaluated("the ladder cleared no grade it could measure", "ladder metrics"),
            )
        )
    else:
        checks.append(
            _SubCheck("is_ladder", GateVerdict.PASS, f"clears the {ladder.clears_at}× grade")
        )

    if ladder.weight_band is WeightVerdict.FAIL_IS:
        checks.append(
            _SubCheck("weight_band", GateVerdict.FAIL, "max instrument weight is at or above 10%")
        )
    elif ladder.weight_band is WeightVerdict.WARN_OS:
        checks.append(
            _SubCheck(
                "weight_band",
                GateVerdict.PASS,
                "WARN_OS: weight is in the 8–10% band and the mandatory OS weight test "
                "would flag it",
            )
        )
    elif ladder.weight_band is WeightVerdict.UNKNOWN:
        checks.append(
            _SubCheck("weight_band", not_evaluated("max weight not measured", "metrics.max_weight"))
        )
    else:
        checks.append(_SubCheck("weight_band", GateVerdict.PASS))

    for check in robustness.checks:
        if is_not_evaluated(check.verdict):
            checks.append(
                _SubCheck(
                    f"robustness_{check.name}",
                    not_evaluated(check.verdict.reason, check.verdict.prerequisite),
                )
            )
        elif check.verdict is LadderVerdict.FAIL:
            checks.append(
                _SubCheck(f"robustness_{check.name}", GateVerdict.FAIL, check.detail or check.rule)
            )
        else:
            checks.append(_SubCheck(f"robustness_{check.name}", GateVerdict.PASS))

    return _reduce(checks)


# =============================================================================
# The chain
# =============================================================================

@dataclass
class GateChain:
    """The chain as an object, so order can be enforced rather than trusted.

    `evaluate_gates` is the ordinary entry point and runs all five. This class exists for
    the callers that evaluate gates one at a time — the vertical slice enables commands one
    at a time (§24), and a partially-run chain has to be a first-class thing rather than a
    list somebody is appending to in the right order by habit.
    """

    candidate_id: str
    evidence: Evidence
    trial_count: int
    _done: list[GateEval] = field(default_factory=list)
    ladder: LadderReport | None = None
    subuniverse: SubUniverseResult | None = None
    robustness: RobustnessReport | None = None
    input_hash: str = ""

    def __post_init__(self) -> None:
        if not self.evidence.preregistration_id or not self.evidence.preregistration_frozen:
            # N-16, §9.2. Not a `NOT_EVALUATED`: the third state describes a check that
            # could have run and did not. With no frozen preregistration there is no
            # recorded hypothesis for a verdict to be a verdict *about*.
            raise PreregRequired(
                "a frozen preregistration is required before any gate may be evaluated",
                candidate_id=self.candidate_id,
                preregistration_id=self.evidence.preregistration_id,
            )
        self.input_hash = gate_input_hash(self.evidence, self.trial_count)

    @property
    def evaluated(self) -> tuple[GateName, ...]:
        return tuple(item.gate for item in self._done)

    @property
    def blocked_at(self) -> GateName | None:
        for item in self._done:
            if item.blocking:
                return item.gate
        return None

    def evaluate(self, gate: GateName) -> GateEval:
        """Evaluate one gate, refusing anything out of order or repeated (N-16)."""
        gate = GateName(gate)
        expected = GATE_ORDER[len(self._done)] if len(self._done) < len(GATE_ORDER) else None
        if gate in self.evaluated:
            raise GateOrderViolation(
                "this gate has already been evaluated in this chain",
                gate=gate.value, candidate_id=self.candidate_id,
            )
        if gate is not expected:
            raise GateOrderViolation(
                "gates run G0 through G4 in order",
                gate=gate.value,
                expected=expected.value if expected else "none",
                candidate_id=self.candidate_id,
            )

        blocked = self.blocked_at
        if blocked is not None:
            verdict: GateVerdict | NotEvaluated = not_evaluated(
                "masked by an earlier gate failure", f"{blocked.value} passes"
            )
            reasons: tuple[str, ...] = ()
        else:
            verdict, reasons = self._run(gate)

        row = GateEval(
            gate=gate,
            candidate_id=self.candidate_id,
            verdict=verdict,
            reasons=reasons,
            trial_count=int(self.trial_count),
            packet_hash=self.evidence.packet_hash,
            input_hash=self.input_hash,
        )
        self._done.append(row)
        return row

    def _run(self, gate: GateName) -> tuple[GateVerdict | NotEvaluated, tuple[str, ...]]:
        if gate is GateName.G4:
            self._prepare_final()
            assert self.ladder is not None and self.robustness is not None
            return _g4(self.evidence, self.trial_count, self.ladder, self.robustness)
        runner: Callable[[Evidence, int], tuple[GateVerdict | NotEvaluated, tuple[str, ...]]] = {
            GateName.G0: _g0,
            GateName.G1: _g1,
            GateName.G2: _g2,
            GateName.G3: _g3,
        }[gate]
        return runner(self.evidence, self.trial_count)

    def _prepare_final(self) -> None:
        """Compute the ladder, the sub-universe result and the robustness report once.

        Done lazily, at G4, because three of the four inputs only exist after a sweep and
        computing them at G0 would produce a report full of `NOT_EVALUATED` rows that a
        later, better-informed run would have to replace.
        """
        if self.subuniverse is None:
            self.subuniverse = compute_subuniverse(
                self.evidence.region,
                self.evidence.universe,
                self.evidence.delay,
                metrics=self.evidence.metrics,
            )
        if self.ladder is None:
            self.ladder = evaluate_ladder(
                self.evidence.metrics,
                self.evidence.region,
                self.evidence.delay,
                candidate_id=self.candidate_id,
                universe=self.evidence.universe,
                subuniverse=self.subuniverse,
            )
        if self.robustness is None:
            self.robustness = evaluate_robustness(self.evidence.metrics)

    def result(self) -> GateChainResult:
        """The five rows as a `GateChainResult`, filling in anything not reached.

        A chain abandoned after G1 still produces five rows. The unreached gates are
        `NOT_EVALUATED` with the reason "not reached", which is a different absence from
        "masked by an earlier failure" and is spelled differently on purpose.
        """
        rows = {item.gate: item for item in self._done}
        evaluations = []
        for gate in GATE_ORDER:
            if gate in rows:
                evaluations.append(rows[gate])
                continue
            evaluations.append(
                GateEval(
                    gate=gate,
                    candidate_id=self.candidate_id,
                    verdict=not_evaluated("gate not reached", "an earlier gate's verdict"),
                    trial_count=int(self.trial_count),
                    packet_hash=self.evidence.packet_hash,
                    input_hash=self.input_hash,
                )
            )
        return GateChainResult(
            candidate_id=self.candidate_id,
            evaluations=tuple(evaluations),
            blocked_at=self.blocked_at,
            ladder=self.ladder,
            subuniverse=self.subuniverse,
            robustness=self.robustness,
            input_hash=self.input_hash,
        )


def evaluate_gates(candidate_id: str, evidence: Evidence, trial_count: int) -> GateChainResult:
    """§9.2's entry point: G0→G4 on one candidate. Raises `PreregRequired` (N-16).

    Runs every gate even after a failure, because the failure has to be *recorded* as
    masking the rest — the alternative is a short result that reads like a shorter chain.
    """
    chain = GateChain(candidate_id=str(candidate_id), evidence=evidence, trial_count=int(trial_count))
    for gate in GATE_ORDER:
        chain.evaluate(gate)
    return chain.result()
