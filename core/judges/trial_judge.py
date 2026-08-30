"""§5.2's Trial Judge: the gates decide first, the council advises, and neither is averaged.

`core/judge/judge_ai.py` already implements evidence-hierarchy arbitration over Critic / Defender /
Skeptic, and §4.1 says wrap it rather than rewrite it. This module is that wrapper plus the one
thing the older module has no way to know: what the deterministic gate chain said.

The order is not negotiable and it is the whole design:

1. **A gate that FAILed ends it.** `REJECT`, and no council result and no arbitration can move it.
   §3.1 forbids a model overriding a deterministic verdict, and the only structural way to honour
   that is for the deterministic branch to return before anything else is consulted.
2. **A gate that never ran is not a pass.** `NOT_EVALUATED` anywhere → `UNRESOLVED`. This is the
   branch most likely to be "fixed" by someone who reads a clean-looking chain and wonders why it
   did not `KEEP`.
3. **A gate that answered `SWEEP` is not a pass either.** §8.2: G1's `THIN_EVIDENCE` routes to more
   work, and it is the one place in B8 where "we don't know" produces a round rather than a stop.
   `UNRESOLVED` at `ROUTINE`, because §5.1's `ROUTINE` row *is* "one more round" — and never `KEEP`,
   which would claim the thin evidence settled something.
4. **Then, and only for a chain that fully passed, the council's quorum is read.** `ADVISORY_CLEAR`
   with the seats `FOR` is the one path to `KEEP`.
5. **A unanimous council against a candidate the numbers cleared is `UNRESOLVED`, not `REJECT`.**
   This is I1 in its least intuitive direction. Nine models agreeing is not a measurement, and a
   `REJECT` sourced from opinion is a veto however politely it is worded — so the honest output is
   the one that costs a human five minutes.
6. **Arbitration may withhold a `KEEP`; it may never grant one.** `more_conservative` is applied,
   never a blend, and never in the permissive direction.

There is no `cancel`, no queue import and no store import in this module (§34's case 148). It
returns a `TrialJudgement`; the journal writes it and the control plane acts on it.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from ..gates.contracts import GateChainResult, GateVerdict
from .contracts import Decision, TrialJudgement, TrialVerdict, more_conservative
from .errors import VerdictNotAveraged
from .severity import Severity

__all__ = [
    "ARBITRATION_STATUSES",
    "Arbitration",
    "arbitration_verdict",
    "combine_verdicts",
    "judge_trial",
    "trial_decision",
    "trial_verdict",
]

#: What `JudgeAI.arbitrate` can report. Listed so an unrecognised status is a refusal rather than a
#: silently ignored field — `INVALID_MODEL_RESPONSE` in particular must never read as a clean run.
ARBITRATION_STATUSES: tuple[str, ...] = (
    "RESOLVED",
    "INSUFFICIENT_EVIDENCE",
    "INVALID_MODEL_RESPONSE",
)

#: The arbitrator's shape, structurally. A `Mapping` or anything with the four attributes
#: `JudgeResult` has, so `core/judge/judge_ai.py` satisfies it without B8 importing it — and without
#: B8's judge acquiring that module's `memory_bank` and provider dependencies at import time (A-6).
Arbitration = Any

ArbitratorFn = Callable[[], Arbitration]


def _field(source: Arbitration, name: str) -> Any:
    """One field off an arbitration result, whether it is a mapping or a dataclass."""
    if isinstance(source, Mapping):
        return source.get(name)
    return getattr(source, name, None)


def arbitration_verdict(source: Arbitration) -> tuple[TrialVerdict, str, tuple[str, ...]]:
    """`JudgeAI`'s answer, translated into B8's three verdicts.

    An unrecognised verdict word becomes `UNRESOLVED` rather than raising. The older module is
    allowed to grow a fourth word, and the safe reading of a word this one does not know is "a human
    should look", not "the pipeline stops" — but it is *never* `KEEP`, because a `KEEP` inferred from
    an unrecognised string is a pass nobody granted.
    """
    raw = str(_field(source, "final_verdict") or "").strip().upper()
    status = str(_field(source, "status") or "").strip().upper() or "RESOLVED"
    reasoning = _field(source, "reasoning")
    uncertainty = tuple(str(item) for item in (_field(source, "uncertainty") or ()))
    reasons: list[str] = []
    if reasoning:
        reasons.append(f"arbitration: {reasoning}")
    reasons.extend(f"arbitration uncertainty: {item}" for item in uncertainty)
    if raw not in {verdict.value for verdict in TrialVerdict}:
        return (
            TrialVerdict.UNRESOLVED,
            status,
            tuple(reasons) + (f"arbitration returned an unrecognised verdict {raw or '(blank)'}",),
        )
    return TrialVerdict(raw), status, tuple(reasons)


def combine_verdicts(*verdicts: Any) -> TrialVerdict:
    """The most conservative of several verdicts. Raises on anything numeric (§34's N-30).

    The refusal is the point. Somebody will eventually want a confidence out of three verdicts, and
    the shape that request arrives in is a float or a count — so a number reaching this function
    raises `VerdictNotAveraged` at the moment of the reach, instead of returning a mean that reads
    like a measurement.
    """
    if not verdicts:
        raise VerdictNotAveraged(
            "there is no verdict to reduce; an empty reduction would have to invent one",
            reason_code="VERDICT_NOT_AVERAGED",
        )
    resolved: list[TrialVerdict] = []
    for item in verdicts:
        if isinstance(item, bool) or isinstance(item, (int, float)):
            raise VerdictNotAveraged(
                "verdicts do not reduce to a number; UNRESOLVED goes to a human (§5.2)",
                reason_code="VERDICT_NOT_AVERAGED",
                offered=type(item).__name__,
            )
        try:
            resolved.append(TrialVerdict(item))
        except ValueError as failure:
            raise VerdictNotAveraged(
                "only KEEP, REJECT and UNRESOLVED reduce; anything else is a different question",
                reason_code="VERDICT_NOT_AVERAGED",
                offered=str(item),
            ) from failure
    reduced = resolved[0]
    for candidate in resolved[1:]:
        reduced = more_conservative(reduced, candidate)
    return reduced


def _gate_reasons(gates: GateChainResult) -> tuple[str, ...]:
    """Every gate's own reasons, prefixed with the gate that gave them.

    Flattened here rather than at the UI because a judgement that named only its blocking gate would
    send the researcher back to the chain to find out why — and the reason strings are the part the
    platform's own wording is preserved in.
    """
    reasons: list[str] = []
    for item in gates.evaluations:
        for reason in item.reasons:
            reasons.append(f"{item.gate.value}: {reason}")
    return tuple(reasons)


def judge_trial(
    result: Any | None,
    gates: GateChainResult,
    *,
    arbitration: Arbitration | None = None,
) -> TrialJudgement:
    """§9.3's judgement over one candidate: the gates first, the council second, no averaging.

    Returns a `TrialJudgement` rather than a bare `TrialVerdict` — §9.3's signature returns the
    verdict, and `trial_verdict` below is that signature exactly. The richer return exists because a
    verdict with no record of what produced it cannot be journalled: `Decision.inputs_hash` needs
    the council id and the chain's `input_hash`, and recomputing them at the call site is how two
    callers end up hashing different things.

    ``arbitration`` is `core/judge/judge_ai.py`'s result, or anything with the same four fields, or
    `None`. Passed in rather than constructed here: that module reaches a memory bank and a provider
    stack, and a judge that imported it would make §3.2's "importable with the model chain poisoned
    out of `sys.modules`" false for this package.
    """
    council_id = None if result is None else getattr(result, "result_id", None)
    judgement_fields: dict[str, Any] = {
        "candidate_id": gates.candidate_id,
        "council_result_id": council_id,
        "gates_input_hash": gates.input_hash,
        "not_evaluated": tuple(gate.value for gate in gates.not_evaluated),
    }

    # 1. A deterministic FAIL ends it. Returned before the council is read at all, so no arrangement
    #    of seat opinions can reach this candidate's verdict (§3.1).
    blocking = next((item for item in gates.evaluations if item.blocking), None)
    if blocking is not None:
        return TrialJudgement(
            verdict=TrialVerdict.REJECT,
            severity=Severity.SEVERE,
            blocked_at=blocking.gate.value,
            reasons=(f"{blocking.gate.value} FAILed; a model may not overturn a measurement (§3.1)",)
            + _gate_reasons(gates),
            **judgement_fields,
        )

    # 2. A check that never ran is not a pass. §5.3's most dangerous line, in the judge.
    unevaluated = tuple(item for item in gates.evaluations if not item.evaluated)
    if unevaluated:
        return TrialJudgement(
            verdict=TrialVerdict.UNRESOLVED,
            severity=Severity.ELEVATED,
            reasons=tuple(
                f"{item.gate.value} was not evaluated: {item.prerequisite or 'no prerequisite named'}"
                for item in unevaluated
            ),
            **judgement_fields,
        )

    # 3. A gate that ran and answered something other than PASS is not a pass. In practice that is
    #    G1's `SWEEP` (§8.2's `THIN_EVIDENCE`), which asks for another round rather than settling
    #    anything — so the candidate is `UNRESOLVED` and the severity is §5.1's `ROUTINE`, the row
    #    whose action *is* one more round. Reaching the council here would let agreement stand in
    #    for the evidence the sweep is about to produce.
    sweeping = tuple(
        item for item in gates.evaluations if item.verdict is not GateVerdict.PASS
    )
    if sweeping:
        return TrialJudgement(
            verdict=TrialVerdict.UNRESOLVED,
            severity=Severity.ROUTINE,
            reasons=tuple(
                f"{item.gate.value} answered {item.verdict.value}, which is neither a pass nor a "
                "rejection (§8.2); the evidence is thin and a sweep round is what resolves it"
                for item in sweeping
            )
            + _gate_reasons(gates),
            **judgement_fields,
        )

    verdict, severity, reasons, quorum, consensus = _read_the_council(result)
    verdict, status, arbitration_reasons = _apply_arbitration(verdict, arbitration)
    if status in {"INSUFFICIENT_EVIDENCE", "INVALID_MODEL_RESPONSE"}:
        severity = Severity.ELEVATED
    return TrialJudgement(
        verdict=verdict,
        severity=Severity.CLEAR if verdict is TrialVerdict.KEEP else severity,
        reasons=reasons + arbitration_reasons,
        quorum=quorum,
        consensus=consensus,
        arbitration_status=status,
        **judgement_fields,
    )


def _read_the_council(
    result: Any | None,
) -> tuple[TrialVerdict, Severity, tuple[str, ...], str | None, str | None]:
    """The council's contribution, for a chain that already passed every gate.

    A missing council is `UNRESOLVED`, not `KEEP`. §5.2's rule is that a provider failure means
    incomplete evidence and never approval, and "nobody assembled a council" is the strongest form
    of a provider failure.
    """
    from ..council.contracts import QuorumVerdict
    from ..council.quorum import quorum_report

    if result is None:
        return (
            TrialVerdict.UNRESOLVED,
            Severity.ELEVATED,
            ("the gates passed but no council was assembled; agreement was never sought",),
            None,
            None,
        )

    report = quorum_report(result)
    quorum = report.verdict.value
    consensus = report.consensus.value

    if report.verdict is QuorumVerdict.INCOMPLETE_EVIDENCE:
        return (
            TrialVerdict.UNRESOLVED,
            Severity.ELEVATED,
            ("the council reached no quorum: " + "; ".join(report.reasons),),
            quorum,
            consensus,
        )
    if report.verdict is QuorumVerdict.DISAGREEMENT:
        return (
            TrialVerdict.UNRESOLVED,
            Severity.ELEVATED,
            ("the seats disagree, which §5.2 routes to a human: " + ", ".join(report.disagreement),),
            quorum,
            consensus,
        )
    if report.advises_proceed:
        return (
            TrialVerdict.KEEP,
            Severity.CLEAR,
            ("every gate passed and the council settled in favour, advisorily (§16.1)",),
            quorum,
            consensus,
        )
    # `ADVISORY_CLEAR` with the seats against. The counter-intuitive branch, and the one I1 is
    # actually about: nine models agreeing is not a measurement, so their agreement cannot reject a
    # candidate the numbers cleared. It buys a human's attention, which is all advice can buy.
    return (
        TrialVerdict.UNRESOLVED,
        Severity.ELEVATED,
        (
            "the gates passed and the council is unanimously against; a model may not reject what "
            "the measurements cleared (I1), so this goes to a human",
        )
        + tuple(f"objection: {name}" for name in report.objections),
        quorum,
        consensus,
    )


def _apply_arbitration(
    verdict: TrialVerdict, arbitration: Arbitration | None
) -> tuple[TrialVerdict, str | None, tuple[str, ...]]:
    """Fold `judge_ai.py`'s answer in, in the conservative direction only.

    An arbitration that says `KEEP` over a `UNRESOLVED` changes nothing — that is `more_conservative`
    doing its job. The asymmetry is what makes wrapping the older module safe: it can withhold a
    pass, it cannot grant one, and so no amount of prose in its `reasoning` field turns an
    unresolved candidate into a kept one.
    """
    if arbitration is None:
        return verdict, None, ()
    theirs, status, reasons = arbitration_verdict(arbitration)
    return more_conservative(verdict, theirs), status, reasons


def trial_verdict(
    result: Any | None, gates: GateChainResult, *, arbitration: Arbitration | None = None
) -> TrialVerdict:
    """§9.3's signature exactly: `judge_trial(result, gates) -> TrialVerdict`.

    One line over `judge_trial`, because two implementations of the same policy is one too many. The
    richer function is the real one; this is the spelling §9.3 publishes, kept so a caller that only
    wants the word does not reach into a dataclass and start depending on its other fields.
    """
    return judge_trial(result, gates, arbitration=arbitration).verdict


def trial_decision(judgement: TrialJudgement) -> Decision:
    """The judgement as the journal's row. A function, not a method, for the same reason
    `council_ledger` is a module: keeping the conversion out of the dataclass keeps the dataclass
    unable to write itself anywhere.
    """
    return judgement.as_decision()
