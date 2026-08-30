"""§5.3's Hypothesis Judge: whether a research line continues, and the one thing it cannot do.

Six words — continue · narrow · sweep · confirm · pause · kill — and a refusal that has to live
*inside* the function. §9.3 is explicit about the placement, and the reason is worth stating plainly:
a strong model arguing for continuation past a PBO of 0.61 is not a bug in the caller that believed
it. It is a model doing what a model does. So the check cannot sit in the caller, where persuasion
reaches; it sits below the call, where it does not.

That is why `judge_hypothesis` takes a ``requested`` action. Without it there is nothing to refuse —
a function that only computes its own answer can be *routed around* by a caller that computes a
different one, and the refusal would never fire. With it, the model's proposal enters the function as
data and comes back as `CannotOverrideDeterministic` when it asks to spend more compute on a line the
gates have already failed.

What decides, in order, and why the order is this one:

1. **A `FATAL` fact kills the line.** Confirmed leakage and determinism drift, both of which mean
   every number downstream describes a run nobody can reproduce (I6).
2. **A deterministic gate failure bars forward motion.** `NARROW` if a named dimension is left to
   narrow into, `KILL` if not. Not `PAUSE`: pausing a line the gates have failed leaves it in the
   queue of things a human has to come back to, and the honest answer is already known.
3. **A cap reached is `PAUSE`, never a truncation.** §5.8's caps are platform overfitting
   prohibitions and re-authorisation is a recorded act, so the judge stops and asks.
4. **Thin evidence is `SWEEP`, one round.** §5.1's `ROUTINE` row.
5. **A clean chain with a kept candidate is `CONFIRM`** — which means "put it in front of a human",
   because `CONFIRM` is the ceiling (I4).

No store, no queue, no clock, no provider. The decision is returned; the journal records it and the
control plane carries it out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ..b8_hash import digest
from ..gates.contracts import GateChainResult
from ..sweep.limits import CANDIDATES_PER_VERSION, ROUNDS_WITHOUT_REAUTH
from .contracts import (
    FORWARD_ACTIONS,
    Decision,
    HypothesisAction,
    HypothesisDecision,
)
from .errors import CannotOverrideDeterministic
from .severity import Severity

__all__ = [
    "CANDIDATES_PER_VERSION",
    "MINIMUM_TRIALS_FOR_CONFIRMATION",
    "ROUNDS_WITHOUT_REAUTHORISATION",
    "HypothesisHistory",
    "hypothesis_decision",
    "judge_hypothesis",
]

#: §5.8's caps, **read** from the module that owns them rather than restated.
#:
#: `core/sweep/limits.py` is the single source and `core/sweep/authorisation.py` is enforcement; the
#: judge needs the same two numbers to know when to stop asking for more, because a judge that
#: recommended a fourth round the sweep engine would refuse produces a decision nobody can carry
#: out. Two copies would drift, and the drift would surface as exactly that decision.
#:
#: `ROUNDS_WITHOUT_REAUTHORISATION` keeps the judges' spelling and aliases the limits module's
#: `ROUNDS_WITHOUT_REAUTH`. An alias rather than a rename because the name is in this module's
#: `__all__`, so renaming it is a breaking change to a published surface for a stylistic gain — and
#: the value is now provably the same number either way.
#:
#: `core.sweep.limits` imports nothing at all, so this does not weaken §3.2's purity claim: the
#: judges remain importable with the model chain poisoned out of `sys.modules`.
ROUNDS_WITHOUT_REAUTHORISATION = ROUNDS_WITHOUT_REAUTH

#: Below this many completed trials, the evidence is thin enough that the answer is "sweep once more"
#: rather than any conclusion. Three, because §7.2's pyramid bucket completes at three and a line
#: with fewer has not yet produced a comparison — not because three is a statistical threshold. It is
#: policy, and it is named so a reader can see it is policy.
MINIMUM_TRIALS_FOR_CONFIRMATION = 3


@dataclass(frozen=True)
class HypothesisHistory:
    """Everything the judge reads about a research line. Facts, never opinions.

    There is no `model_recommendation` field and no `confidence`. A model's view arrives as the
    ``requested`` argument to `judge_hypothesis`, where it is checked rather than weighed — the
    difference being that a field here would be *input to* the policy while an argument there is
    *subject to* it.

    ``distinct_dimensions`` is what separates `NARROW` from `KILL`. A line with a named dimension
    left has somewhere to go; one without is being re-run, and §7.4's rule about families with named
    dimensions is the whole reason the field exists.
    """

    version_id: str
    gates: GateChainResult | None = None
    trials: int = 0
    keeps: int = 0
    rejects: int = 0
    unresolved: int = 0
    rounds_used: int = 0
    candidates_used: int = 0
    distinct_dimensions: tuple[str, ...] = ()
    leakage_confirmed: bool = False
    determinism_drift: bool = False
    human_pause_requested: bool = False
    reauthorised_rounds: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def rounds_remaining(self) -> int:
        """How many rounds are left before re-authorisation, never below zero.

        Clamped rather than allowed negative: a negative remainder would read as a deficit somebody
        could subtract from, and the only correct response to an exceeded cap is to stop.
        """
        allowance = ROUNDS_WITHOUT_REAUTHORISATION + max(0, int(self.reauthorised_rounds))
        return max(0, allowance - int(self.rounds_used))

    @property
    def candidates_remaining(self) -> int:
        return max(0, CANDIDATES_PER_VERSION - int(self.candidates_used))

    @property
    def blocking_gate(self) -> str | None:
        """The first gate that FAILed, or `None`. Reads the chain; never re-evaluates it."""
        if self.gates is None:
            return None
        blocking = next((item for item in self.gates.evaluations if item.blocking), None)
        return None if blocking is None else blocking.gate.value

    @property
    def gates_passed(self) -> bool:
        """Every gate ran and passed. A `NotEvaluated` anywhere is not a pass."""
        return self.gates is not None and self.gates.passed

    @property
    def inputs_hash(self) -> str:
        return digest(
            {
                "version_id": self.version_id,
                "gates_input_hash": None if self.gates is None else self.gates.input_hash,
                "blocking_gate": self.blocking_gate,
                "trials": int(self.trials),
                "keeps": int(self.keeps),
                "rejects": int(self.rejects),
                "unresolved": int(self.unresolved),
                "rounds_used": int(self.rounds_used),
                "candidates_used": int(self.candidates_used),
                "dimensions": sorted(str(item) for item in self.distinct_dimensions),
                "leakage_confirmed": bool(self.leakage_confirmed),
                "determinism_drift": bool(self.determinism_drift),
            }
        )


def _refuse_override(history: HypothesisHistory, requested: HypothesisAction) -> None:
    """§9.3's refusal, inside the function a model's caller reaches.

    Raised for `CONTINUE`, `SWEEP` and `CONFIRM` alike. `CONFIRM` is in the set because it is the
    most dangerous of the three: it does not spend quota, so it looks harmless, and what it actually
    does is put a candidate the gates failed in front of a human with a judge's endorsement attached.

    `NARROW`, `PAUSE` and `KILL` are permitted after a failure, because none of them claims the
    failure did not happen.
    """
    gate = history.blocking_gate
    if gate is None or requested not in FORWARD_ACTIONS:
        return
    raise CannotOverrideDeterministic(
        f"{gate} FAILed; a research line may not be continued past a deterministic gate (§9.3)",
        reason_code="CANNOT_OVERRIDE_DETERMINISTIC",
        gate=gate,
        requested=requested.value,
        version_id=history.version_id,
    )


def judge_hypothesis(
    history: HypothesisHistory, *, requested: HypothesisAction | str | None = None
) -> HypothesisDecision:
    """§9.3: the six actions, with the deterministic refusal checked before anything else.

    ``requested`` is the action a model (or a caller acting on one's advice) is asking for. It is
    checked, never weighed: a permitted request does not become the answer, it merely fails to be
    refused. That is deliberate — a request that could *select* the outcome would make the model the
    judge, and §3.1 gives it no such power.
    """
    asked = None if requested is None else HypothesisAction(requested)
    if asked is not None:
        _refuse_override(history, asked)

    action, severity, reasons = _decide(history)
    return HypothesisDecision(
        version_id=history.version_id,
        action=action,
        severity=severity,
        reasons=reasons,
        blocking_gate=history.blocking_gate,
        requested=asked,
        gates_input_hash=None if history.gates is None else history.gates.input_hash,
        rounds_used=int(history.rounds_used),
        candidates_used=int(history.candidates_used),
    )


def _decide(
    history: HypothesisHistory,
) -> tuple[HypothesisAction, Severity, tuple[str, ...]]:
    """The policy, top to bottom, first match wins.

    Written as an ordered sequence of returns rather than as a score, because a score over these
    conditions would need weights, and there is no measurement anywhere that says how a sweep cap
    trades off against a confirmed leak. The order *is* the policy, and it is readable.
    """
    if history.leakage_confirmed:
        return (
            HypothesisAction.KILL,
            Severity.FATAL,
            ("leakage is confirmed; every result on this line describes information it should not "
             "have had",),
        )
    if history.determinism_drift:
        return (
            HypothesisAction.KILL,
            Severity.FATAL,
            ("determinism drifted, so the platform's own Bias and Checkpoint tests would fail and "
             "no downstream number is reproducible (I6)",),
        )
    if history.human_pause_requested:
        return (
            HypothesisAction.PAUSE,
            Severity.ROUTINE,
            ("a human asked for this line to be held; no policy overrides that (I4)",),
        )

    gate = history.blocking_gate
    if gate is not None:
        if history.distinct_dimensions:
            return (
                HypothesisAction.NARROW,
                Severity.SEVERE,
                (
                    f"{gate} FAILed; the line narrows into "
                    + ", ".join(history.distinct_dimensions),
                ),
            )
        return (
            HypothesisAction.KILL,
            Severity.SEVERE,
            (
                f"{gate} FAILed and no distinct dimension is left to narrow into; continuing would "
                "be a re-run (§7.4)",
            ),
        )

    if history.gates is None or not history.gates_passed:
        unevaluated = () if history.gates is None else history.gates.not_evaluated
        return (
            HypothesisAction.SWEEP,
            Severity.ROUTINE,
            (
                "no complete gate chain yet: "
                + (", ".join(gate.value for gate in unevaluated) or "none has been evaluated"),
            ),
        )

    if history.candidates_remaining == 0:
        return (
            HypothesisAction.PAUSE,
            Severity.ROUTINE,
            (
                f"{history.candidates_used} candidates on this version reaches §5.8's cap of "
                f"{CANDIDATES_PER_VERSION}; a further round is a recorded re-authorisation, not a "
                "counter reset",
            ),
        )
    if history.rounds_remaining == 0:
        return (
            HypothesisAction.PAUSE,
            Severity.ROUTINE,
            (
                f"{history.rounds_used} rounds without re-authorisation reaches §5.8's cap of "
                f"{ROUNDS_WITHOUT_REAUTHORISATION}",
            ),
        )

    if history.unresolved and not history.keeps:
        return (
            HypothesisAction.PAUSE,
            Severity.ELEVATED,
            (
                f"{history.unresolved} candidates are UNRESOLVED and none was kept; §5.2 routes "
                "those to a human before more compute is spent",
            ),
        )
    if history.trials < MINIMUM_TRIALS_FOR_CONFIRMATION:
        return (
            HypothesisAction.SWEEP,
            Severity.ROUTINE,
            (
                f"{history.trials} trials is thin; one more round before any conclusion "
                f"(policy, {MINIMUM_TRIALS_FOR_CONFIRMATION})",
            ),
        )
    if history.keeps:
        return (
            HypothesisAction.CONFIRM,
            Severity.CLEAR,
            (
                f"every gate passed and {history.keeps} candidates were kept; this goes in front of "
                "a human, who authors the submission (I4)",
            ),
        )
    return (
        HypothesisAction.CONTINUE,
        Severity.ROUTINE,
        ("the gates pass and nothing has been kept yet; the line continues within its caps",),
    )


def hypothesis_decision(decision: HypothesisDecision) -> Decision:
    """The decision as the journal's row. Free function, for `trial_decision`'s reason."""
    return decision.as_decision()
