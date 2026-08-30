"""§32's cases 147–154 and §5.2/§5.3/§5.7: what the judges decide, and what they cannot do.

A judge is the easiest module in B8 to make plausibly wrong, because every wrong version still
returns a verdict. A `REJECT` sourced from nine models agreeing looks like a decision. An
`UNRESOLVED` averaged into a 0.67 looks like a measurement. A `CONTINUE` past a failed gate looks
like judgement. None of those raise on their own, so each has a test here whose only job is to
notice it.

Four things are asserted structurally rather than behaviourally, because behaviour can be restored
by a refactor while structure cannot be restored by accident:

- no queue, slot or scheduler writer is reachable from `core/judges` (§32 case 148);
- no module in the package reads a clock;
- `core.judges`' public surface exports no writer and does not re-export `decision_journal`;
- `CannotOverrideDeterministic` is raised in a frame *inside* `judge_hypothesis` (case 150), which
  is checked by reading the traceback rather than by trusting the call site.

The journal family drives the **real** `B8Store` for the reason `tests/test_b8_gate_ledger.py`
gives: a writer that maps the wrong field to the wrong column passes every test that only ever sees
one side of the seam. Case 151's ordering is asserted by a control plane that reads the journal
while it is being called, which is the only way to prove the row was there *first*.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import pathlib
import sqlite3
import traceback
from dataclasses import FrozenInstanceError, dataclass

import pytest

from core.b8_errors import ImmutableRow, LostCompareAndSwap, StoreRefused
from core.b8_hash import HASH_PREFIX
from core.b8_store import B8Store
from core.council import (
    SEAT_NAMES,
    SEATS,
    CouncilPlan,
    CouncilResult,
    CouncilState,
    QuorumVerdict,
    SeatOpinion,
    SeatOutcome,
    SeatStatus,
    SeatVerdict,
    run_council,
    seat_for,
)
from core.gates.contracts import GATE_ORDER, GateChainResult, GateEval, GateName, GateVerdict
from core.gates.not_evaluated import NotEvaluated
from core.judges import (
    ACTIONS,
    ARBITRATION_STATUSES,
    CANDIDATES_PER_VERSION,
    CONSERVATISM,
    MINIMUM_TRIALS_FOR_CONFIRMATION,
    ROUNDS_WITHOUT_REAUTHORISATION,
    TRIAL_VERDICTS,
    CannotOverrideDeterministic,
    Decision,
    DecisionUnjournalled,
    HypothesisAction,
    HypothesisDecision,
    HypothesisHistory,
    Severity,
    TrialJudgement,
    TrialVerdict,
    VerdictNotAveraged,
    arbitration_verdict,
    classify_severity,
    combine_verdicts,
    decision_id,
    hypothesis_decision,
    judge_hypothesis,
    judge_trial,
    more_conservative,
    trial_decision,
    trial_verdict,
)
from core.judges import contracts as contracts_module
from core.judges import decision_journal as journal_module
from core.judges import hypothesis_judge as hypothesis_module
from core.judges import trial_judge as trial_module
from core.judges.decision_journal import (
    IDEMPOTENT_ACTIONS,
    INTENDED_ACTIONS,
    NON_IDEMPOTENT_ACTIONS,
    PendingDecisions,
    act,
    carry_out,
    decide,
    is_idempotent,
    journal_history,
    pending_decisions,
    supersede,
)

PACKET = "sha256:" + "d" * 64
INPUT_HASH = "sha256:" + "e" * 64
DECIDED_AT = "2026-08-30T15:00:00Z"
ACTED_AT = "2026-08-30T15:00:04Z"
LATER = "2026-08-30T15:30:00Z"

JUDGES_DIR = pathlib.Path(__file__).resolve().parents[1] / "core" / "judges"


# =============================================================================
# Helpers
# =============================================================================

@dataclass(frozen=True)
class Packet:
    """The narrowest thing satisfying `FrozenPacket`: an object that knows its own hash."""

    packet_hash: str = PACKET


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


def says(verdict: SeatVerdict, *, reason: str = "because"):
    def worker(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        return SeatOpinion(verdict=verdict, reason=reason)

    return worker


def plan(**overrides) -> CouncilPlan:
    """Nine supporting seats, then whatever the test changes."""
    workers = {seat.name: says(SeatVerdict.SUPPORT) for seat in SEATS}
    disabled = overrides.pop("disabled", {})
    timeout = overrides.pop("timeout_seconds", 5.0)
    workers.update(overrides)
    return CouncilPlan(workers=workers, disabled=disabled, timeout_seconds=timeout)


def council(**overrides) -> CouncilResult:
    """A real council over a fixed packet, with a clock that never advances."""
    return run_council(
        "cand-1", Packet(), PACKET, plan(**overrides), monotonic=lambda: 0.0
    )


def outcome(seat_name: str, **overrides) -> SeatOutcome:
    seat = seat_for(seat_name)
    base = {
        "seat_name": seat.name,
        "tier": seat.tier,
        "binding": seat.binding,
        "status": SeatStatus.COMPLETED,
        "packet_hash": PACKET,
        "verdict": SeatVerdict.SUPPORT,
    }
    base.update(overrides)
    return SeatOutcome(**base)  # type: ignore[arg-type]


def assembled(quorum: QuorumVerdict = QuorumVerdict.ADVISORY_CLEAR, **overrides) -> CouncilResult:
    """A `CouncilResult` built by hand, for the quorum rows a plan cannot reach in one line."""
    outcomes = {name: outcome(name) for name in SEAT_NAMES}
    outcomes.update(overrides)
    return CouncilResult(
        candidate_id="cand-1",
        packet_hash=PACKET,
        input_hash=INPUT_HASH,
        outcomes=tuple(outcomes[name] for name in SEAT_NAMES),
        quorum=quorum,
        state=CouncilState.ASSEMBLED,
    )


def chain(candidate_id: str = "cand-1", **verdicts) -> GateChainResult:
    """G0..G4, all `PASS` unless a test names one — `chain(g2=GateVerdict.FAIL)`.

    Always five entries, in order, because that is what `GateChainResult` requires and what §5.3
    requires of the engine: a chain that omitted the gates it skipped would be indistinguishable
    from one nobody asked to run them.
    """
    blocked: GateName | None = None
    evaluations: list[GateEval] = []
    for gate in GATE_ORDER:
        verdict = verdicts.pop(gate.value.lower(), GateVerdict.PASS)
        if verdict is GateVerdict.FAIL and blocked is None:
            blocked = gate
        evaluations.append(
            GateEval(
                gate=gate,
                candidate_id=candidate_id,
                verdict=verdict,
                reasons=(f"{gate.value} said {getattr(verdict, 'value', 'NOT_EVALUATED')}",),
                trial_count=3,
                packet_hash=PACKET,
                input_hash=INPUT_HASH,
            )
        )
    assert not verdicts, f"unknown gate keyword: {sorted(verdicts)}"
    return GateChainResult(
        candidate_id=candidate_id,
        evaluations=tuple(evaluations),
        blocked_at=blocked,
        input_hash=INPUT_HASH,
    )


def a_decision(**overrides) -> Decision:
    fields = {
        "target_kind": "candidate",
        "target_id": "cand-1",
        "decision": "KEEP",
        "severity": Severity.CLEAR,
        "inputs_hash": INPUT_HASH,
    }
    fields.update(overrides)
    return Decision(**fields)  # type: ignore[arg-type]


def _judges_sources() -> list[tuple[str, str]]:
    """Every module in the package, as `(name, source)`. Read from disk, not from `__doc__`."""
    return [
        (path.name, path.read_text(encoding="utf-8"))
        for path in sorted(JUDGES_DIR.glob("*.py"))
    ]


# =============================================================================
# §5.2's vocabulary, and the arithmetic it refuses (case 149, N-30)
# =============================================================================

def test_there_are_three_trial_verdicts_and_no_fourth() -> None:
    """`KEEP`, `REJECT`, `UNRESOLVED`. A fourth word would need a place in `CONSERVATISM`."""
    assert TRIAL_VERDICTS == ("KEEP", "REJECT", "UNRESOLVED")
    assert set(CONSERVATISM) == set(TrialVerdict)


def test_unresolved_is_a_member_and_not_a_missing_value() -> None:
    """The verdict a caller must be able to *see*.

    Spelled as a member rather than as `None` because `None` is falsy, and `if verdict:` is how
    "arbitration could not tell" silently becomes "arbitration said no".
    """
    assert TrialVerdict.UNRESOLVED.value == "UNRESOLVED"
    assert TrialVerdict("UNRESOLVED") is TrialVerdict.UNRESOLVED


def test_the_verdict_vocabulary_contains_no_word_that_reads_as_approval() -> None:
    """I4 owns the click. A verdict named `APPROVE` is a verdict something eventually acts on."""
    words = {verdict.value for verdict in TrialVerdict}
    assert not (words & {"APPROVE", "APPROVED", "SUBMIT", "PROMOTE", "GO_LIVE"})


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (TrialVerdict.KEEP, TrialVerdict.KEEP, TrialVerdict.KEEP),
        (TrialVerdict.KEEP, TrialVerdict.UNRESOLVED, TrialVerdict.UNRESOLVED),
        (TrialVerdict.KEEP, TrialVerdict.REJECT, TrialVerdict.REJECT),
        (TrialVerdict.UNRESOLVED, TrialVerdict.KEEP, TrialVerdict.UNRESOLVED),
        (TrialVerdict.UNRESOLVED, TrialVerdict.UNRESOLVED, TrialVerdict.UNRESOLVED),
        (TrialVerdict.UNRESOLVED, TrialVerdict.REJECT, TrialVerdict.REJECT),
        (TrialVerdict.REJECT, TrialVerdict.KEEP, TrialVerdict.REJECT),
        (TrialVerdict.REJECT, TrialVerdict.UNRESOLVED, TrialVerdict.REJECT),
        (TrialVerdict.REJECT, TrialVerdict.REJECT, TrialVerdict.REJECT),
    ],
)
def test_more_conservative_is_the_whole_table(left, right, expected) -> None:
    """All nine pairs, asserted whole. A rank table is only trustworthy if every cell is read."""
    assert more_conservative(left, right) is expected


def test_more_conservative_is_symmetric() -> None:
    """Order of arguments cannot change the answer, or two callers disagree about one pair."""
    for left in TrialVerdict:
        for right in TrialVerdict:
            assert more_conservative(left, right) is more_conservative(right, left)


def test_combine_verdicts_folds_many_conservatively() -> None:
    assert combine_verdicts("KEEP", "KEEP", "KEEP") is TrialVerdict.KEEP
    assert combine_verdicts("KEEP", "UNRESOLVED", "KEEP") is TrialVerdict.UNRESOLVED
    assert combine_verdicts("KEEP", "UNRESOLVED", "REJECT") is TrialVerdict.REJECT


def test_combine_verdicts_is_order_independent() -> None:
    """A reduction whose answer depended on the order would depend on dispatch timing."""
    assert combine_verdicts("REJECT", "KEEP") is combine_verdicts("KEEP", "REJECT")


def test_a_single_verdict_reduces_to_itself() -> None:
    assert combine_verdicts(TrialVerdict.UNRESOLVED) is TrialVerdict.UNRESOLVED


def test_an_empty_reduction_is_refused_rather_than_invented() -> None:
    """Nothing in, nothing out. A default here would be a verdict nobody reached."""
    with pytest.raises(VerdictNotAveraged):
        combine_verdicts()


@pytest.mark.parametrize("number", [0, 1, 0.5, 2, -1, True, False])
def test_unresolved_goes_to_human_never_averaged(number) -> None:
    """§32 case 149 / N-30: a number reaching the reducer raises at the moment of the reach.

    Every one of these is a plausible way to ask for a confidence — a count, a mean, a boolean
    "did it pass" — and each would return something that reads like a measurement.
    """
    with pytest.raises(VerdictNotAveraged) as caught:
        combine_verdicts(TrialVerdict.KEEP, number)
    assert caught.value.details["offered"] == type(number).__name__


def test_a_word_the_policy_does_not_know_does_not_reduce() -> None:
    with pytest.raises(VerdictNotAveraged) as caught:
        combine_verdicts("KEEP", "MAYBE")
    assert caught.value.details["offered"] == "MAYBE"


def test_the_reducer_refuses_a_number_even_when_it_is_the_only_argument() -> None:
    """The one-argument case is the shape "average these" arrives in after a refactor."""
    with pytest.raises(VerdictNotAveraged):
        combine_verdicts(0.67)


# =============================================================================
# §5.3's six actions, and the seventh that must not exist
# =============================================================================

def test_the_six_hypothesis_actions_and_no_submit() -> None:
    """§5.3's list exactly. `CONFIRM` is the ceiling (I4): it means "put this in front of a human"."""
    assert ACTIONS == ("CONTINUE", "NARROW", "SWEEP", "CONFIRM", "PAUSE", "KILL")
    assert not ({"SUBMIT", "PROMOTE_TO_LIVE", "APPROVE"} & set(ACTIONS))


def test_forward_actions_are_the_three_that_claim_the_line_may_keep_going() -> None:
    """The set §9.3's refusal tests membership in. `CONFIRM` belongs because it *asserts* a pass."""
    assert {action.value for action in contracts_module.FORWARD_ACTIONS} == {
        "CONTINUE", "SWEEP", "CONFIRM"
    }


@pytest.mark.parametrize(
    ("action", "spends"),
    [
        (HypothesisAction.CONTINUE, True),
        (HypothesisAction.SWEEP, True),
        (HypothesisAction.NARROW, False),
        (HypothesisAction.CONFIRM, False),
        (HypothesisAction.PAUSE, False),
        (HypothesisAction.KILL, False),
    ],
)
def test_only_continue_and_sweep_spend_more_quota(action, spends) -> None:
    """A budget owner reads one property, so the `in`-clause exists once."""
    decision = HypothesisDecision(version_id="hv-1", action=action, severity=Severity.ROUTINE)
    assert decision.spends_more_quota is spends


# =============================================================================
# `Decision`: a record with nothing to act with (§5.1)
# =============================================================================

@pytest.mark.parametrize("verb", ["apply", "execute", "run", "cancel", "submit", "enqueue", "act"])
def test_a_decision_carries_no_verb_the_control_plane_could_call(verb) -> None:
    """§5.1: the Judge emits a decision, it never cancels jobs itself.

    That separation is real only if the object the judge produces is inert. A `Decision` with an
    `apply()` would put the control plane one attribute away from every judge in the package.
    """
    assert not hasattr(a_decision(), verb)


def test_a_decision_is_frozen() -> None:
    """A judgement that could be edited after the fact is a judgement nobody can audit."""
    decision = a_decision()
    with pytest.raises(FrozenInstanceError):
        decision.decision = "REJECT"  # type: ignore[misc]


def test_the_journal_id_is_derived_from_what_was_decided() -> None:
    """§22: a retried write after a crash must land on the row it already wrote."""
    assert a_decision().journal_id == a_decision().journal_id
    assert a_decision().journal_id.startswith(HASH_PREFIX)


@pytest.mark.parametrize(
    "change",
    [
        {"decision": "REJECT"},
        {"severity": Severity.SEVERE},
        {"target_id": "cand-2"},
        {"target_kind": "hypothesis_version"},
        {"inputs_hash": "sha256:" + "f" * 64},
    ],
)
def test_a_different_decision_is_a_different_row(change) -> None:
    """Two *different* decisions about one target are two ids, and both rows survive (§8.3)."""
    assert a_decision(**change).journal_id != a_decision().journal_id


def test_the_reasons_do_not_change_the_journal_id() -> None:
    """Prose is not evidence. Rewording a reason must not fork the row a replay lands on."""
    assert a_decision(reasons=("one",)).journal_id == a_decision(reasons=("two",)).journal_id


def test_a_caller_may_supply_its_own_journal_id() -> None:
    """The replay path: a stored row is rebuilt with the id it already has."""
    assert a_decision(journal_id="sha256:" + "a" * 64).journal_id == "sha256:" + "a" * 64


def test_a_decision_needs_a_word() -> None:
    with pytest.raises(ValueError):
        a_decision(decision="   ")


def test_a_decision_needs_a_target() -> None:
    """§8.3 supersedes by target, so a blank target is a row nothing can ever replace."""
    with pytest.raises(ValueError):
        a_decision(target_id="")


def test_as_row_is_exactly_the_stores_keywords() -> None:
    """The seam a ledger test exists for: the row's keys and the writer's parameters, compared.

    A row with a key the store does not accept raises at the call; a row *missing* one the store
    requires raises too — but a row whose keys merely *overlap* would write a partial decision and
    look fine. So the assertion is equality in both directions.
    """
    accepted = set(inspect.signature(B8Store.record_decision).parameters) - {"self", "decided_at"}
    assert set(a_decision().as_row()) == accepted


def test_as_row_renders_the_severity_as_a_string() -> None:
    """A stored enum member is a stored repr, and §8.1's `CHECK` compares strings."""
    row = a_decision(severity=Severity.FATAL).as_row()
    assert row["severity"] == "FATAL"
    assert not isinstance(row["severity"], Severity) or isinstance(row["severity"], str)


def test_decision_id_is_a_pure_function_of_its_five_arguments() -> None:
    keys = set(inspect.signature(decision_id).parameters)
    assert keys == {"target_kind", "target_id", "decision", "severity", "inputs_hash"}


# =============================================================================
# §5.2's order: the gates decide first (case 148's behavioural half)
# =============================================================================

def test_a_failed_gate_rejects_whatever_the_council_said() -> None:
    """Step 1. Returned before the council is read at all, so no arrangement of seats reaches it."""
    judgement = judge_trial(council(), chain(g2=GateVerdict.FAIL))
    assert judgement.verdict is TrialVerdict.REJECT
    assert judgement.severity is Severity.SEVERE
    assert judgement.blocked_at == "G2"


def test_a_failed_gate_rejects_even_when_every_seat_supported_and_arbitration_agreed() -> None:
    """§3.1: a model may not overturn a measurement, however many models are asked."""
    judgement = judge_trial(
        council(),
        chain(g0=GateVerdict.FAIL),
        arbitration={"final_verdict": "KEEP", "status": "RESOLVED", "reasoning": "looks fine"},
    )
    assert judgement.verdict is TrialVerdict.REJECT


def test_the_first_failed_gate_is_the_one_named() -> None:
    """G1 and G3 both fail; the chain stopped at G1 and the researcher's work starts there."""
    judgement = judge_trial(council(), chain(g1=GateVerdict.FAIL, g3=GateVerdict.FAIL))
    assert judgement.blocked_at == "G1"


def test_a_rejection_carries_every_gates_own_reasons() -> None:
    """The platform's wording is the part a researcher acts on, so it is not summarised away."""
    judgement = judge_trial(council(), chain(g2=GateVerdict.FAIL))
    assert any("G2 FAILed" in reason for reason in judgement.reasons)
    assert any(reason.startswith("G0: ") for reason in judgement.reasons)


def test_a_check_that_never_ran_is_not_a_pass() -> None:
    """Step 2, and §5.3's most dangerous line. `NOT_EVALUATED` → `UNRESOLVED`, never `KEEP`."""
    judgement = judge_trial(
        council(), chain(g3=NotEvaluated(reason="NO_BASELINE", prerequisite="a peer set"))
    )
    assert judgement.verdict is TrialVerdict.UNRESOLVED
    assert judgement.severity is Severity.ELEVATED
    assert judgement.not_evaluated == ("G3",)


def test_an_unevaluated_gate_explains_itself() -> None:
    """"G3 is unresolved" is not actionable; "G3 needed a peer set" is."""
    judgement = judge_trial(
        council(), chain(g3=NotEvaluated(reason="NO_BASELINE", prerequisite="a peer set"))
    )
    assert any("a peer set" in reason for reason in judgement.reasons)


def test_an_unevaluated_gate_escalates() -> None:
    """§5.2 routes `UNRESOLVED` to a human, and `escalate` is derived so it cannot disagree."""
    judgement = judge_trial(council(), chain(g4=NotEvaluated(reason="NO_OS_DATA")))
    assert judgement.escalate is True


def test_a_failed_gate_outranks_an_unevaluated_one() -> None:
    """A `FAIL` is an answer; the gates after it never ran. The answer wins."""
    judgement = judge_trial(
        council(), chain(g1=GateVerdict.FAIL, g4=NotEvaluated(reason="CHAIN_STOPPED"))
    )
    assert judgement.verdict is TrialVerdict.REJECT
    assert judgement.blocked_at == "G1"


def test_a_sweep_verdict_is_not_a_fail_and_does_not_reject() -> None:
    """G1's third answer. §3 rejects only on a *clear* failure; thin evidence routes to a sweep."""
    judgement = judge_trial(council(), chain(g1=GateVerdict.SWEEP))
    assert judgement.verdict is not TrialVerdict.REJECT
    assert judgement.blocked_at is None


def test_a_sweep_verdict_is_not_a_pass_either() -> None:
    """§8.2: `THIN_EVIDENCE` produces more work, not a verdict — so it cannot reach `KEEP`.

    The dangerous version of this branch is the one that treats "ran and did not fail" as "passed",
    because a supporting council would then convert a gate asking for another round into a keep.
    """
    judgement = judge_trial(council(), chain(g1=GateVerdict.SWEEP))
    assert judgement.verdict is TrialVerdict.UNRESOLVED
    assert judgement.severity is Severity.ROUTINE
    assert any("neither a pass nor a rejection" in reason for reason in judgement.reasons)


def test_a_sweeping_gate_is_read_before_the_council() -> None:
    """A unanimous council cannot substitute for the evidence the sweep has not produced yet."""
    assert judge_trial(council(), chain(g1=GateVerdict.SWEEP)).quorum is None


# =============================================================================
# §5.2 steps 4–5: the council advises, and cannot reject
# =============================================================================

def test_a_clean_chain_and_a_settled_council_in_favour_is_the_one_path_to_keep() -> None:
    judgement = judge_trial(council(), chain())
    assert judgement.verdict is TrialVerdict.KEEP
    assert judgement.severity is Severity.CLEAR
    assert judgement.quorum == "ADVISORY_CLEAR"
    assert judgement.consensus == "FOR"


def test_a_clean_chain_with_no_council_is_unresolved_not_keep() -> None:
    """§5.2: a provider failure means incomplete evidence, and "nobody asked" is its strongest form."""
    judgement = judge_trial(None, chain())
    assert judgement.verdict is TrialVerdict.UNRESOLVED
    assert judgement.severity is Severity.ELEVATED
    assert any("no council was assembled" in reason for reason in judgement.reasons)


def test_a_binding_seat_that_never_completed_is_unresolved() -> None:
    """§5.2 row 1. The gates passed, but the deterministic evidence is not all in."""
    judgement = judge_trial(
        council(skeptic=lambda packet, packet_hash: (_ for _ in ()).throw(RuntimeError("down"))),
        chain(),
    )
    assert judgement.verdict is TrialVerdict.UNRESOLVED
    assert judgement.quorum == "INCOMPLETE_EVIDENCE"


def test_seats_that_disagree_go_to_a_human() -> None:
    """§5.2 row 4. `FOR` and `AGAINST` both present is a disagreement, and it is never tie-broken."""
    judgement = judge_trial(council(critic=says(SeatVerdict.OBJECT)), chain())
    assert judgement.verdict is TrialVerdict.UNRESOLVED
    assert judgement.quorum == "DISAGREEMENT"
    assert any("critic" in reason for reason in judgement.reasons)


def test_a_unanimous_council_against_a_candidate_the_numbers_cleared_is_unresolved() -> None:
    """I1's least intuitive direction: agreement cannot reject what the measurements cleared.

    Nine models objecting is not a measurement. Turning it into a `REJECT` would hand the council a
    veto in the only direction it is easy to defend — and a veto is a veto whichever way it points.
    """
    against = {seat.name: says(SeatVerdict.OBJECT) for seat in SEATS}
    judgement = judge_trial(council(**against), chain())
    assert judgement.verdict is TrialVerdict.UNRESOLVED
    assert judgement.verdict is not TrialVerdict.REJECT
    assert any("may not reject what the measurements cleared" in r for r in judgement.reasons)


def test_a_unanimous_council_against_names_the_objecting_seats() -> None:
    against = {seat.name: says(SeatVerdict.OBJECT) for seat in SEATS}
    judgement = judge_trial(council(**against), chain())
    named = {reason.removeprefix("objection: ") for reason in judgement.reasons
             if reason.startswith("objection: ")}
    assert named == set(SEAT_NAMES)


def test_seats_that_all_answered_undecided_are_not_a_pass() -> None:
    """§5.2 row 3: fewer than two opinions is incomplete evidence, not consent by silence."""
    undecided = {seat.name: says(SeatVerdict.UNDECIDED) for seat in SEATS}
    judgement = judge_trial(council(**undecided), chain())
    assert judgement.verdict is TrialVerdict.UNRESOLVED
    assert judgement.quorum == "INCOMPLETE_EVIDENCE"


def test_the_judgement_records_the_two_things_it_read() -> None:
    """A verdict whose evidence cannot be located again is an opinion with a timestamp."""
    result = council()
    judgement = judge_trial(result, chain())
    assert judgement.council_result_id == result.result_id
    assert judgement.gates_input_hash == INPUT_HASH
    assert judgement.candidate_id == "cand-1"


def test_the_inputs_hash_covers_the_evidence_and_not_the_verdict() -> None:
    """§22: a re-read of the same evidence is one row. A hash over the conclusion would make two.

    The two judgements below disagree about everything a judge decides and agree about everything a
    judge *reads*, so an `inputs_hash` that included the verdict would split them.
    """
    evidence = {
        "candidate_id": "cand-1",
        "council_result_id": "council-1",
        "gates_input_hash": INPUT_HASH,
        "quorum": "ADVISORY_CLEAR",
        "consensus": "FOR",
    }
    kept = TrialJudgement(verdict=TrialVerdict.KEEP, severity=Severity.CLEAR, **evidence)
    unresolved = TrialJudgement(
        verdict=TrialVerdict.UNRESOLVED,
        severity=Severity.ELEVATED,
        reasons=("a later reading of the same rows",),
        **evidence,
    )
    assert kept.inputs_hash == unresolved.inputs_hash


# =============================================================================
# Arbitration: `core/judge/judge_ai.py` wrapped, in one direction only
# =============================================================================

def test_arbitration_may_withhold_a_keep() -> None:
    judgement = judge_trial(
        council(), chain(), arbitration={"final_verdict": "REJECT", "status": "RESOLVED"}
    )
    assert judgement.verdict is TrialVerdict.REJECT


def test_arbitration_may_never_grant_a_keep() -> None:
    """The asymmetry that makes wrapping the older module safe: it cannot manufacture a pass."""
    judgement = judge_trial(
        None, chain(), arbitration={"final_verdict": "KEEP", "status": "RESOLVED"}
    )
    assert judgement.verdict is TrialVerdict.UNRESOLVED


def test_arbitration_reads_a_dataclass_and_a_mapping_identically() -> None:
    """§4.1 says wrap `judge_ai.py`, and B8 must not import it (A-6) — so the read is structural."""

    @dataclass(frozen=True)
    class TheirResult:
        final_verdict: str = "REJECT"
        status: str = "RESOLVED"
        reasoning: str = "the defender's evidence is stale"
        uncertainty: tuple[str, ...] = ()

    theirs = TheirResult()
    as_mapping = {
        "final_verdict": theirs.final_verdict,
        "status": theirs.status,
        "reasoning": theirs.reasoning,
        "uncertainty": theirs.uncertainty,
    }
    assert arbitration_verdict(theirs) == arbitration_verdict(as_mapping)


def test_an_unrecognised_arbitration_verdict_is_unresolved_and_never_keep() -> None:
    """The older module is allowed to grow a fourth word; a `KEEP` inferred from one is invented."""
    verdict, _status, reasons = arbitration_verdict({"final_verdict": "PROBABLY", "status": "OK"})
    assert verdict is TrialVerdict.UNRESOLVED
    assert any("unrecognised verdict" in reason for reason in reasons)


def test_a_blank_arbitration_verdict_is_unresolved() -> None:
    verdict, _status, reasons = arbitration_verdict({})
    assert verdict is TrialVerdict.UNRESOLVED
    assert any("(blank)" in reason for reason in reasons)


@pytest.mark.parametrize("status", ["INSUFFICIENT_EVIDENCE", "INVALID_MODEL_RESPONSE"])
def test_an_arbitration_that_did_not_run_cleanly_raises_the_severity(status) -> None:
    """`INVALID_MODEL_RESPONSE` must never read as a clean run; a garbled answer is a signal."""
    judgement = judge_trial(
        council(critic=says(SeatVerdict.OBJECT)),
        chain(),
        arbitration={"final_verdict": "UNRESOLVED", "status": status},
    )
    assert judgement.severity is Severity.ELEVATED
    assert judgement.arbitration_status == status


def test_the_arbitration_status_is_recorded_even_when_it_changed_nothing() -> None:
    judgement = judge_trial(
        council(), chain(), arbitration={"final_verdict": "KEEP", "status": "RESOLVED"}
    )
    assert judgement.arbitration_status == "RESOLVED"
    assert judgement.verdict is TrialVerdict.KEEP


def test_arbitration_reasoning_and_uncertainty_are_carried_with_their_source_named() -> None:
    """A reason with no provenance is a reason a reader attributes to the wrong component."""
    judgement = judge_trial(
        council(),
        chain(),
        arbitration={
            "final_verdict": "UNRESOLVED",
            "status": "RESOLVED",
            "reasoning": "the sample overlaps the crisis",
            "uncertainty": ("regional coverage",),
        },
    )
    assert "arbitration: the sample overlaps the crisis" in judgement.reasons
    assert "arbitration uncertainty: regional coverage" in judgement.reasons


def test_a_missing_status_reads_as_resolved_rather_than_as_a_failure() -> None:
    """An older result with no `status` field ran fine; inventing a failure would hide real ones."""
    _verdict, status, _reasons = arbitration_verdict({"final_verdict": "KEEP"})
    assert status == "RESOLVED"


def test_the_three_arbitration_statuses_are_named() -> None:
    assert ARBITRATION_STATUSES == (
        "RESOLVED", "INSUFFICIENT_EVIDENCE", "INVALID_MODEL_RESPONSE"
    )


def test_trial_verdict_is_the_published_signature_and_agrees_with_the_richer_one() -> None:
    """§9.3 publishes `judge_trial(result, gates) -> TrialVerdict`; two policies would be one too many."""
    result, gates = council(), chain()
    assert trial_verdict(result, gates) is judge_trial(result, gates).verdict


# =============================================================================
# §32 case 150: `judge_hypothesis` cannot be talked past a deterministic failure
# =============================================================================

@pytest.mark.parametrize(
    "requested", [HypothesisAction.CONTINUE, HypothesisAction.SWEEP, HypothesisAction.CONFIRM]
)
def test_hypothesis_judge_cannot_override_gates(requested) -> None:
    """§9.3: a research line may not be continued past a deterministic G0–G4 failure.

    `CONFIRM` is in this list because it is the most dangerous of the three: it spends no quota, so
    it looks harmless, and what it actually does is put a candidate the gates failed in front of a
    human with a judge's endorsement attached.
    """
    history = HypothesisHistory(version_id="hv-1", gates=chain(g2=GateVerdict.FAIL))
    with pytest.raises(CannotOverrideDeterministic) as caught:
        judge_hypothesis(history, requested=requested)
    assert caught.value.details["gate"] == "G2"
    assert caught.value.details["requested"] == requested.value
    assert caught.value.details["version_id"] == "hv-1"


@pytest.mark.parametrize(
    "requested", [HypothesisAction.NARROW, HypothesisAction.PAUSE, HypothesisAction.KILL]
)
def test_the_three_actions_that_admit_the_failure_are_permitted(requested) -> None:
    """`NARROW`, `PAUSE` and `KILL` all concede the gate failed, so none of them is an override."""
    history = HypothesisHistory(version_id="hv-1", gates=chain(g2=GateVerdict.FAIL))
    assert judge_hypothesis(history, requested=requested).action in set(HypothesisAction)


def test_the_refusal_is_raised_inside_the_function_not_by_its_caller() -> None:
    """§9.3 places the check *below* the call, where a model's persuasion does not reach.

    Asserted from the traceback rather than from the call site, because a caller-side check is
    exactly what this is meant to rule out and a caller-side check passes any test that only looks
    at whether something raised.
    """
    history = HypothesisHistory(version_id="hv-1", gates=chain(g0=GateVerdict.FAIL))
    with pytest.raises(CannotOverrideDeterministic) as caught:
        judge_hypothesis(history, requested="CONTINUE")
    frames = [frame.name for frame in traceback.extract_tb(caught.tb)]
    assert "judge_hypothesis" in frames
    assert frames[-1] == "_refuse_override"


def test_a_permitted_request_does_not_become_the_answer() -> None:
    """`requested` is checked, never weighed. A request that could select the outcome is a vote."""
    history = HypothesisHistory(version_id="hv-1", gates=chain(), trials=4, keeps=1)
    assert judge_hypothesis(history, requested=HypothesisAction.KILL).action is (
        HypothesisAction.CONFIRM
    )


def test_a_request_is_recorded_on_the_decision_it_did_not_decide() -> None:
    """The audit needs both: what was asked for, and what the policy answered."""
    history = HypothesisHistory(version_id="hv-1", gates=chain(), trials=4, keeps=1)
    decision = judge_hypothesis(history, requested="PAUSE")
    assert decision.requested is HypothesisAction.PAUSE
    assert decision.action is HypothesisAction.CONFIRM


def test_no_request_at_all_still_decides() -> None:
    """§9.3's signature takes only the history. The model's proposal is optional, never required."""
    assert judge_hypothesis(HypothesisHistory(version_id="hv-1")).requested is None


def test_the_history_has_no_field_for_a_models_opinion() -> None:
    """A `confidence` field would make a model's view *input to* the policy rather than subject to it."""
    fields = set(HypothesisHistory.__dataclass_fields__)
    assert not (fields & {"model_recommendation", "confidence", "score", "recommendation"})


# =============================================================================
# §9.3's policy, top to bottom, first match wins
# =============================================================================

def test_confirmed_leakage_kills_the_line_however_clean_everything_else_looks() -> None:
    """I6: every number on a leaking line describes information the alpha should not have had."""
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1", gates=chain(), trials=9, keeps=4, leakage_confirmed=True
        )
    )
    assert decision.action is HypothesisAction.KILL
    assert decision.severity is Severity.FATAL


def test_determinism_drift_kills_the_line() -> None:
    """The platform's own Bias and Checkpoint tests would fail, so nothing downstream reproduces."""
    decision = judge_hypothesis(
        HypothesisHistory(version_id="hv-1", gates=chain(), determinism_drift=True)
    )
    assert decision.action is HypothesisAction.KILL
    assert decision.severity is Severity.FATAL


def test_a_human_asking_for_a_hold_beats_every_cap_and_every_conclusion() -> None:
    """I4: no policy overrides a person asking for the line to stop."""
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1", gates=chain(), trials=9, keeps=4, human_pause_requested=True
        )
    )
    assert decision.action is HypothesisAction.PAUSE


def test_leakage_outranks_a_human_pause() -> None:
    """Both stop the line; only one of them says why every stored number is worthless."""
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1",
            gates=chain(),
            leakage_confirmed=True,
            human_pause_requested=True,
        )
    )
    assert decision.action is HypothesisAction.KILL


def test_a_failed_gate_with_a_dimension_left_narrows() -> None:
    """§7.4: a line with a named dimension left has somewhere to go."""
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1",
            gates=chain(g3=GateVerdict.FAIL),
            distinct_dimensions=("universe", "decay"),
        )
    )
    assert decision.action is HypothesisAction.NARROW
    assert decision.severity is Severity.SEVERE
    assert decision.blocking_gate == "G3"
    assert any("universe, decay" in reason for reason in decision.reasons)


def test_a_failed_gate_with_nothing_left_to_narrow_into_is_killed_not_paused() -> None:
    """Pausing would leave a line in a human's queue when the honest answer is already known."""
    decision = judge_hypothesis(
        HypothesisHistory(version_id="hv-1", gates=chain(g3=GateVerdict.FAIL))
    )
    assert decision.action is HypothesisAction.KILL
    assert decision.severity is Severity.SEVERE
    assert any("re-run" in reason for reason in decision.reasons)


def test_a_line_with_no_gate_chain_at_all_sweeps() -> None:
    """Nothing has been measured yet, so there is nothing to conclude and one round to run."""
    decision = judge_hypothesis(HypothesisHistory(version_id="hv-1"))
    assert decision.action is HypothesisAction.SWEEP
    assert decision.severity is Severity.ROUTINE
    assert any("none has been evaluated" in reason for reason in decision.reasons)


def test_an_incomplete_chain_names_the_gates_that_did_not_run() -> None:
    """"Sweep again" without saying what is missing sends the researcher back to read the chain."""
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1", gates=chain(g4=NotEvaluated(reason="NO_OS_DATA")), trials=9, keeps=2
        )
    )
    assert decision.action is HypothesisAction.SWEEP
    assert any("G4" in reason for reason in decision.reasons)


def test_the_candidate_cap_pauses_rather_than_truncating() -> None:
    """§5.8's caps are platform overfitting prohibitions; a further round is a *recorded* act."""
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1", gates=chain(), trials=9, keeps=1,
            candidates_used=CANDIDATES_PER_VERSION,
        )
    )
    assert decision.action is HypothesisAction.PAUSE
    assert any("re-authorisation, not a counter reset" in r for r in decision.reasons)


def test_the_round_cap_pauses() -> None:
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1", gates=chain(), trials=9, keeps=1,
            rounds_used=ROUNDS_WITHOUT_REAUTHORISATION,
        )
    )
    assert decision.action is HypothesisAction.PAUSE
    assert decision.rounds_used == ROUNDS_WITHOUT_REAUTHORISATION


def test_a_recorded_reauthorisation_extends_the_round_allowance() -> None:
    """The cap is not a wall; it is a place a human has to sign. One signature, one more round."""
    history = HypothesisHistory(
        version_id="hv-1", gates=chain(), trials=9, keeps=1,
        rounds_used=ROUNDS_WITHOUT_REAUTHORISATION, reauthorised_rounds=1,
    )
    assert history.rounds_remaining == 1
    assert judge_hypothesis(history).action is HypothesisAction.CONFIRM


@pytest.mark.parametrize("used", [ROUNDS_WITHOUT_REAUTHORISATION, 99])
def test_a_remaining_count_is_never_negative(used) -> None:
    """A negative remainder reads as a deficit somebody can subtract from; the answer is "stop"."""
    history = HypothesisHistory(version_id="hv-1", rounds_used=used, candidates_used=used * 100)
    assert history.rounds_remaining == 0
    assert history.candidates_remaining == 0


def test_unresolved_candidates_with_nothing_kept_pause_for_a_human() -> None:
    """§5.2 routes `UNRESOLVED` to a person before more compute is spent on the same question."""
    decision = judge_hypothesis(
        HypothesisHistory(version_id="hv-1", gates=chain(), trials=9, unresolved=3)
    )
    assert decision.action is HypothesisAction.PAUSE
    assert decision.severity is Severity.ELEVATED


def test_thin_evidence_sweeps_once_more() -> None:
    """§5.1's `ROUTINE` row. Three is policy, and it is named so a reader can see it is policy."""
    decision = judge_hypothesis(
        HypothesisHistory(
            version_id="hv-1", gates=chain(), trials=MINIMUM_TRIALS_FOR_CONFIRMATION - 1
        )
    )
    assert decision.action is HypothesisAction.SWEEP
    assert str(MINIMUM_TRIALS_FOR_CONFIRMATION) in " ".join(decision.reasons)


def test_a_clean_chain_with_a_kept_candidate_confirms() -> None:
    """`CONFIRM` is the ceiling: it means a human now looks, and the human authors the submission."""
    decision = judge_hypothesis(
        HypothesisHistory(version_id="hv-1", gates=chain(), trials=6, keeps=2)
    )
    assert decision.action is HypothesisAction.CONFIRM
    assert decision.severity is Severity.CLEAR
    assert any("a human, who authors the submission" in r for r in decision.reasons)


def test_a_clean_chain_with_nothing_kept_yet_continues() -> None:
    decision = judge_hypothesis(
        HypothesisHistory(version_id="hv-1", gates=chain(), trials=6, rejects=6)
    )
    assert decision.action is HypothesisAction.CONTINUE
    assert decision.severity is Severity.ROUTINE


def test_confirm_spends_no_quota_and_continue_does() -> None:
    """The two decisions a budget owner must tell apart, from the same clean chain."""
    confirmed = judge_hypothesis(
        HypothesisHistory(version_id="hv-1", gates=chain(), trials=6, keeps=1)
    )
    kept_going = judge_hypothesis(
        HypothesisHistory(version_id="hv-1", gates=chain(), trials=6)
    )
    assert confirmed.spends_more_quota is False
    assert kept_going.spends_more_quota is True


# =============================================================================
# §32 case 147: every severity is reachable
# =============================================================================

def test_all_five_severities_reachable() -> None:
    """§6.5's five, each produced by a real judgement rather than asserted from the enum.

    A severity nothing can reach is a row in §5.1's table the control plane will never execute, and
    the way that happens is not by deleting a member — it is by a policy that never returns one.
    """
    reached = {
        judge_hypothesis(
            HypothesisHistory(version_id="hv-1", gates=chain(), leakage_confirmed=True)
        ).severity,
        judge_trial(council(), chain(g2=GateVerdict.FAIL)).severity,
        judge_trial(None, chain()).severity,
        judge_hypothesis(HypothesisHistory(version_id="hv-1")).severity,
        judge_trial(council(), chain()).severity,
    }
    assert reached == set(Severity)


def test_each_severity_comes_from_the_judgement_a_reader_would_expect() -> None:
    """The mapping stated one by one, so a reshuffle inside `_decide` cannot pass case 147."""
    assert judge_trial(council(), chain()).severity is Severity.CLEAR
    assert judge_hypothesis(HypothesisHistory(version_id="hv-1")).severity is Severity.ROUTINE
    assert judge_trial(None, chain()).severity is Severity.ELEVATED
    assert judge_trial(council(), chain(g0=GateVerdict.FAIL)).severity is Severity.SEVERE
    assert judge_hypothesis(
        HypothesisHistory(version_id="hv-1", determinism_drift=True)
    ).severity is Severity.FATAL


def test_a_judgement_severity_survives_the_trip_into_a_decision() -> None:
    """§8.1's `CHECK` compares strings, so the enum has to render before it reaches the store."""
    judgement = judge_trial(council(), chain(g1=GateVerdict.FAIL))
    assert trial_decision(judgement).as_row()["severity"] == "SEVERE"


def test_a_hypothesis_decision_targets_its_version_and_a_trial_decision_its_candidate() -> None:
    """§8.3 supersedes by target, so the two judges must not write into each other's history."""
    trial = trial_decision(judge_trial(council(), chain()))
    hypothesis = hypothesis_decision(
        judge_hypothesis(HypothesisHistory(version_id="hv-1", gates=chain(), trials=6, keeps=1))
    )
    assert (trial.target_kind, trial.target_id) == ("candidate", "cand-1")
    assert (hypothesis.target_kind, hypothesis.target_id) == ("hypothesis_version", "hv-1")


# =============================================================================
# §32 case 151: journalled first, acted second
# =============================================================================

def test_decision_journalled_before_action(store: B8Store) -> None:
    """§5.7's ordering, asserted from inside the control plane while it is being called.

    The fake reads the journal *at the moment it acts*. A row it can find there is a row that was
    committed before the action, which is the property; a test that only checked the final state
    would pass just as happily if both writes happened after the action.
    """
    seen: list[tuple[str, str | None]] = []
    decision = a_decision(decision="CONFIRM", severity=Severity.CLEAR)

    def control_plane(handed: Decision) -> str:
        entry = store.journal_entry(handed.journal_id)
        assert entry is not None, "the control plane was called before the decision was journalled"
        seen.append((str(entry["state"]), entry["action_taken"]))
        return "PRESENT_TO_HUMAN"

    receipt = carry_out(
        store, decision, control_plane, decided_at=DECIDED_AT, acted_at=ACTED_AT
    )
    assert seen == [("DECIDED", None)]
    assert receipt.acted is True
    assert receipt.action_taken == "PRESENT_TO_HUMAN"
    assert store.journal_entry(decision.journal_id)["state"] == "ACTED"


def test_the_journal_and_the_action_are_two_transactions_in_a_fixed_order(store: B8Store) -> None:
    """The events, in the order a projection replays them. `JUDGE_DECIDED` cannot arrive second."""
    decision = a_decision()
    carry_out(store, decision, lambda _d: "PRESENT_TO_HUMAN",
              decided_at=DECIDED_AT, acted_at=ACTED_AT)
    kinds = [event["event_type"] for event in store.events()
             if event["event_type"].startswith("JUDGE_")]
    assert kinds == ["JUDGE_DECIDED", "JUDGE_ACTED"]


def test_the_actor_demands_the_receipt(store: B8Store) -> None:
    """Case 151's other half: an action with no `DECIDED` row behind it is refused.

    Without this refusal §5.7's ordering is a convention, and a convention is what the next caller
    in a hurry does not follow.
    """
    with pytest.raises(DecisionUnjournalled) as caught:
        act(store, "sha256:" + "9" * 64, action_taken="CANCEL_JOBS", acted_at=ACTED_AT)
    assert caught.value.details["action_taken"] == "CANCEL_JOBS"
    assert store.pending_actions() == []


def test_a_control_plane_that_will_not_name_what_it_did_is_refused(store: B8Store) -> None:
    """§5.7's second `CHECK` would reject the write *after* the action happened, so this is earlier."""
    decision = a_decision()
    with pytest.raises(ValueError):
        carry_out(store, decision, lambda _d: "  ", decided_at=DECIDED_AT, acted_at=ACTED_AT)
    entry = store.journal_entry(decision.journal_id)
    assert entry["state"] == "DECIDED"
    assert entry["action_taken"] is None


def test_the_unacted_decision_of_a_failed_carry_out_is_left_for_recovery(store: B8Store) -> None:
    """The row survives the failure, which is the whole point: a crash leaves work to reconcile."""
    decision = a_decision(decision="PAUSE", severity=Severity.ROUTINE)
    with pytest.raises(RuntimeError):
        carry_out(
            store,
            decision,
            lambda _d: (_ for _ in ()).throw(RuntimeError("the slot manager was unreachable")),
            decided_at=DECIDED_AT,
            acted_at=ACTED_AT,
        )
    assert [row["journal_id"] for row in store.pending_actions()] == [decision.journal_id]


def test_journalling_the_same_decision_twice_is_one_row(store: B8Store) -> None:
    """A retried commit after a crash must land on the row it already wrote (§22)."""
    decision = a_decision()
    first = decide(store, decision, decided_at=DECIDED_AT)
    second = decide(store, decision, decided_at=LATER)
    assert (first.written, second.written) == (True, False)
    assert len(journal_history(store, target_kind="candidate", target_id="cand-1")) == 1


def test_the_second_transaction_replays_without_acting_twice(store: B8Store) -> None:
    """`written=False` on the replay, and the recorded action is still the first one."""
    decision = a_decision()
    decide(store, decision, decided_at=DECIDED_AT)
    first = act(store, decision.journal_id, action_taken="RECORD_ONLY", acted_at=ACTED_AT)
    second = act(store, decision.journal_id, action_taken="RECORD_ONLY", acted_at=LATER)
    assert (first.written, second.written) == (True, False)
    assert store.journal_entry(decision.journal_id)["acted_at"] == ACTED_AT


def test_a_second_different_action_on_one_decision_is_refused(store: B8Store) -> None:
    """Two processes both believing they acted is the divergence §23.3 makes `rowcount` catch."""
    decision = a_decision()
    decide(store, decision, decided_at=DECIDED_AT)
    act(store, decision.journal_id, action_taken="RECORD_ONLY", acted_at=ACTED_AT)
    with pytest.raises(LostCompareAndSwap):
        act(store, decision.journal_id, action_taken="MARK_FOR_REVIEW", acted_at=LATER)


def test_the_receipt_reports_what_was_stored_rather_than_what_was_asked(store: B8Store) -> None:
    """`act` reads the row it is completing, so the receipt cannot describe a decision nobody made."""
    decision = a_decision(decision="KILL", severity=Severity.FATAL)
    decide(store, decision, decided_at=DECIDED_AT)
    receipt = act(store, decision.journal_id, action_taken="FREEZE_BUDGET", acted_at=ACTED_AT)
    assert (receipt.decision, receipt.severity, receipt.state) == ("KILL", "FATAL", "ACTED")


def test_the_allow_list_decides_idempotence_unless_a_caller_proves_otherwise(
    store: B8Store,
) -> None:
    """An override is allowed — a bespoke action can be proven safe — and it is visible at the call."""
    decision = a_decision()
    decide(store, decision, decided_at=DECIDED_AT)
    act(store, decision.journal_id, action_taken="RELEASE_SLOT", acted_at=ACTED_AT,
        idempotent=True)
    assert store.journal_entry(decision.journal_id)["action_idempotent"] == 1


def test_an_unlisted_action_is_stored_as_not_idempotent(store: B8Store) -> None:
    """The default is the safe one: an unknown side effect is assumed to have happened already."""
    decision = a_decision()
    decide(store, decision, decided_at=DECIDED_AT)
    act(store, decision.journal_id, action_taken="POKE_THE_QUEUE", acted_at=ACTED_AT)
    assert store.journal_entry(decision.journal_id)["action_idempotent"] == 0


# =============================================================================
# §32 case 152: a restart re-presents; it does not re-execute
# =============================================================================

@pytest.mark.parametrize("action", sorted(IDEMPOTENT_ACTIONS))
def test_every_listed_idempotent_action_is_idempotent(action) -> None:
    assert is_idempotent(action) is True


@pytest.mark.parametrize("action", sorted(NON_IDEMPOTENT_ACTIONS))
def test_no_named_unsafe_action_is_idempotent(action) -> None:
    """Named rather than merely absent, so "known unsafe" and "never heard of it" are different."""
    assert is_idempotent(action) is False


@pytest.mark.parametrize("action", ["", "cancel_jobs", "PAUSE_HYPOTHESES", "SOMETHING_NEW", None])
def test_an_unrecognised_action_is_not_idempotent(action) -> None:
    """The recovery path that assumes an unknown action is safe to repeat cancels a batch twice."""
    assert is_idempotent(action) is False


def test_the_two_action_sets_do_not_overlap() -> None:
    assert not (IDEMPOTENT_ACTIONS & NON_IDEMPOTENT_ACTIONS)


def test_decided_not_acted_re_presented_not_re_executed(store: B8Store) -> None:
    """§32 case 152, §24 step 5: a fake control plane sees zero non-idempotent calls on restart.

    Four decisions are journalled and none is acted on — the crash. On restart the recovery routine
    may replay only what `IDEMPOTENT_ACTIONS` names; everything else is handed to a person. The
    assertion that matters is the second one: not "few" non-idempotent calls, none.
    """
    words = ("KILL", "PAUSE", "REJECT", "SOMETHING_NOBODY_MAPPED")
    for index, word in enumerate(words):
        decide(
            store,
            a_decision(target_id=f"cand-{index}", decision=word, severity=Severity.ROUTINE),
            decided_at=DECIDED_AT,
        )

    performed: list[str] = []
    pending = pending_decisions(store)
    for row in pending.replayable:
        performed.append(INTENDED_ACTIONS[str(row["decision"])])

    assert len(pending.rows) == 4
    assert [action for action in performed if action in NON_IDEMPOTENT_ACTIONS] == []
    assert all(is_idempotent(action) for action in performed)
    assert pending.needs_a_human is True
    assert [row["decision"] for row in pending.for_human] == ["SOMETHING_NOBODY_MAPPED"]


def test_a_decision_word_with_no_intended_action_goes_to_a_human(store: B8Store) -> None:
    """No fallback into `replayable`. An unrecognised decision is the correct failure direction."""
    decide(store, a_decision(decision="DO_THE_THING"), decided_at=DECIDED_AT)
    pending = pending_decisions(store)
    assert pending.replayable == ()
    assert pending.count == 1


def test_a_deployment_may_prove_its_own_action_idempotent(store: B8Store) -> None:
    """§5.7 allows exactly that, and requiring it at the call site keeps the proof next to the claim."""
    decide(store, a_decision(decision="DO_THE_THING"), decided_at=DECIDED_AT)
    pending = pending_decisions(store, proven_idempotent=("DO_THE_THING",))
    assert len(pending.replayable) == 1
    assert pending.needs_a_human is False


def test_an_acted_decision_is_not_pending(store: B8Store) -> None:
    decision = a_decision()
    carry_out(store, decision, lambda _d: "PRESENT_TO_HUMAN",
              decided_at=DECIDED_AT, acted_at=ACTED_AT)
    assert pending_decisions(store).rows == ()


def test_the_pending_split_is_two_lists_rather_than_one_with_a_flag() -> None:
    """A single list with a boolean is a single list somebody iterates without checking it."""
    fields = set(PendingDecisions.__dataclass_fields__)
    assert fields == {"rows", "replayable", "for_human"}


def test_the_pending_lists_partition_the_rows(store: B8Store) -> None:
    """Every row is in exactly one of the two, so recovery cannot skip or double-handle one."""
    for index, word in enumerate(("KILL", "MYSTERY", "CONFIRM")):
        decide(store, a_decision(target_id=f"cand-{index}", decision=word), decided_at=DECIDED_AT)
    pending = pending_decisions(store)
    ids = lambda rows: {row["journal_id"] for row in rows}  # noqa: E731 - local, one line
    assert ids(pending.replayable) | ids(pending.for_human) == ids(pending.rows)
    assert not (ids(pending.replayable) & ids(pending.for_human))


def test_every_action_the_recovery_may_replay_is_a_state_assertion() -> None:
    """§21: pausing something already paused is a no-op, and so is freezing a frozen budget.

    That property — assertion rather than transition — is what makes replay safe, and it is why the
    list is short. `CANCEL_JOBS` cannot be on it however convenient that would be.
    """
    assert set(INTENDED_ACTIONS.values()) <= IDEMPOTENT_ACTIONS


def test_the_intended_action_table_covers_every_word_both_judges_can_produce() -> None:
    """A word a judge emits and the table does not know is a row that always goes to a human."""
    words = {verdict.value for verdict in TrialVerdict} | set(ACTIONS)
    assert words <= set(INTENDED_ACTIONS)


def test_keep_and_confirm_authorise_nothing_but_a_humans_attention() -> None:
    """I4: the strongest word either judge has means "someone looks", not "someone sends"."""
    assert INTENDED_ACTIONS["KEEP"] == "PRESENT_TO_HUMAN"
    assert INTENDED_ACTIONS["CONFIRM"] == "PRESENT_TO_HUMAN"


def test_no_decision_word_maps_to_anything_that_touches_a_queue() -> None:
    """§34 case 148, at the table rather than at the call: there is no word that cancels a job."""
    assert not (set(INTENDED_ACTIONS.values()) & NON_IDEMPOTENT_ACTIONS)
    assert "CANCEL_JOBS" not in INTENDED_ACTIONS.values()


# =============================================================================
# §32 case 153: the journal is immutable where it matters
# =============================================================================

@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("decision", "KEEP"),
        ("severity", "CLEAR"),
        ("target_id", "cand-2"),
        ("target_kind", "hypothesis_version"),
        ("inputs_hash", "sha256:" + "b" * 64),
        ("decided_at", LATER),
    ],
)
def test_decision_immutable_by_trigger(store: B8Store, column, value) -> None:
    """§8.3: `DECIDED → ACTED` and `DECIDED → SUPERSEDED` are the only edges. Nothing else changes.

    Driven with raw SQL on purpose. The store's own writers cannot express these updates, so a test
    that went through them would prove only that the API is narrow — not that the *database* refuses
    an edit made by the next module that reaches for a connection.

    The expected exception is `sqlite3.IntegrityError` and not `ImmutableRow`, for the reason
    `tests/test_b8_store.py` gives: typing the refusal is `_refusal_for`'s job and a raw `UPDATE`
    never passes through it. The marker prefix is asserted instead, because that prefix is what the
    translation layer reads.
    """
    decision = a_decision(decision="REJECT", severity=Severity.SEVERE)
    decide(store, decision, decided_at=DECIDED_AT)
    with pytest.raises(sqlite3.IntegrityError) as caught:
        with store._writing() as connection:  # noqa: SLF001 - the trigger is the subject
            connection.execute(
                f"UPDATE jd_decision_journal SET {column} = ? WHERE journal_id = ?",
                (value, decision.journal_id),
            )
    assert str(caught.value).startswith("IMMUTABLE:")
    assert store.journal_entry(decision.journal_id)["decision"] == "REJECT"


def test_a_journalled_decision_cannot_be_deleted(store: B8Store) -> None:
    """Append-only: supersede, never delete. An erased decision is an unanswerable "why"."""
    decision = a_decision()
    decide(store, decision, decided_at=DECIDED_AT)
    with pytest.raises(sqlite3.IntegrityError) as caught:
        with store._writing() as connection:  # noqa: SLF001
            connection.execute(
                "DELETE FROM jd_decision_journal WHERE journal_id = ?", (decision.journal_id,)
            )
    assert "append-only" in str(caught.value)
    assert store.journal_entry(decision.journal_id) is not None


def test_the_store_refuses_a_severity_it_does_not_recognise(store: B8Store) -> None:
    """The typed-refusal half of §7.2: `_refusal_for` maps a bare `CHECK` to `StoreRefused`.

    Reached through the writer rather than through raw SQL, because the claim here is about the
    translation layer — a caller must get a category it can branch on, not SQLite's prose.
    """
    with pytest.raises(StoreRefused) as caught:
        store.record_decision(
            **{**a_decision().as_row(), "severity": "PROBABLY_FINE"}, decided_at=DECIDED_AT
        )
    assert caught.value.reason_code == "CONSTRAINT_REFUSED"


def test_a_journal_id_that_lies_about_its_decision_is_read_as_a_replay(store: B8Store) -> None:
    """Why the id is derived rather than supplied, stated as the failure it prevents.

    A hand-written `journal_id` reused for a different decision collides on the primary key, and a
    primary-key collision is indistinguishable from the retried commit §22 needs to collapse — so
    the store reports a replay and the second decision is silently not written. Nothing here can
    detect that, which is exactly why `Decision.__post_init__` derives the id from the decision and
    a caller supplying one is visible in the diff.
    """
    id_that_lies = a_decision().journal_id
    assert decide(store, a_decision(), decided_at=DECIDED_AT).written is True
    liar = a_decision(decision="REJECT", severity=Severity.SEVERE, journal_id=id_that_lies)
    assert decide(store, liar, decided_at=LATER).written is False
    assert store.journal_entry(id_that_lies)["decision"] == "KEEP"
    assert a_decision(decision="REJECT", severity=Severity.SEVERE).journal_id != id_that_lies




def test_the_legal_edge_is_still_allowed(store: B8Store) -> None:
    """A trigger that refused everything would pass every test above and break the pipeline."""
    decision = a_decision()
    decide(store, decision, decided_at=DECIDED_AT)
    assert act(store, decision.journal_id, action_taken="RECORD_ONLY", acted_at=ACTED_AT).acted


# =============================================================================
# §32 case 154: superseding keeps both rows
# =============================================================================

def _two_decisions(store: B8Store) -> tuple[Decision, Decision]:
    """An earlier decision about a target and the later one that replaces it.

    Both are journalled before the supersession, because `superseded_by` is a foreign key into this
    same table — a supersession pointing at a row that does not exist is refused, which is the
    schema saying that "replaced by" needs something to name.
    """
    first = a_decision(decision="CONTINUE", severity=Severity.ROUTINE,
                       target_kind="hypothesis_version", target_id="hv-1")
    second = a_decision(decision="PAUSE", severity=Severity.ELEVATED,
                        target_kind="hypothesis_version", target_id="hv-1",
                        inputs_hash="sha256:" + "7" * 64)
    decide(store, first, decided_at=DECIDED_AT)
    decide(store, second, decided_at=LATER)
    return first, second


def test_superseded_keeps_both_rows(store: B8Store) -> None:
    """§8.3: a decision is replaced, never deleted. The history of decisions is the audit trail."""
    first, second = _two_decisions(store)
    assert supersede(store, journal_id=first.journal_id,
                     superseded_by=second.journal_id, superseded_at=LATER) is True
    rows = journal_history(store, target_kind="hypothesis_version", target_id="hv-1")
    assert [row["journal_id"] for row in rows] == [first.journal_id, second.journal_id]
    assert rows[0]["state"] == "SUPERSEDED"
    assert rows[0]["superseded_by"] == second.journal_id
    assert rows[1]["state"] == "DECIDED"


def test_a_superseded_decision_still_says_what_it_decided(store: B8Store) -> None:
    """"Why did this run twice" is answerable only from the version that was later replaced."""
    first, second = _two_decisions(store)
    supersede(store, journal_id=first.journal_id,
              superseded_by=second.journal_id, superseded_at=LATER)
    assert store.journal_entry(first.journal_id)["decision"] == "CONTINUE"


def test_a_superseded_decision_is_no_longer_pending(store: B8Store) -> None:
    """Recovery reconciles what is still open; a replaced decision is not open."""
    first, second = _two_decisions(store)
    supersede(store, journal_id=first.journal_id,
              superseded_by=second.journal_id, superseded_at=LATER)
    assert [row["journal_id"] for row in pending_decisions(store).rows] == [second.journal_id]


def test_superseding_twice_is_a_replay(store: B8Store) -> None:
    first, second = _two_decisions(store)
    assert supersede(store, journal_id=first.journal_id,
                     superseded_by=second.journal_id, superseded_at=LATER) is True
    assert supersede(store, journal_id=first.journal_id,
                     superseded_by=second.journal_id, superseded_at=LATER) is False


def test_an_acted_decision_cannot_be_superseded(store: B8Store) -> None:
    """It describes something that already happened. What needs recording is a *new* decision.

    Superseding it would claim the action was reconsidered, when the thing to reconsider is the
    consequence — and that is a decision of its own, with its own row.
    """
    first, second = _two_decisions(store)
    act(store, first.journal_id, action_taken="RECORD_ONLY", acted_at=ACTED_AT)
    with pytest.raises(LostCompareAndSwap):
        supersede(store, journal_id=first.journal_id,
                  superseded_by=second.journal_id, superseded_at=LATER)
    assert store.journal_entry(first.journal_id)["state"] == "ACTED"


def test_a_superseded_decision_cannot_then_be_acted_on(store: B8Store) -> None:
    """The reverse edge, refused for the same reason: the row is no longer the current answer."""
    first, second = _two_decisions(store)
    supersede(store, journal_id=first.journal_id,
              superseded_by=second.journal_id, superseded_at=LATER)
    with pytest.raises(LostCompareAndSwap):
        act(store, first.journal_id, action_taken="RECORD_ONLY", acted_at=ACTED_AT)


def test_a_decision_cannot_supersede_itself(store: B8Store) -> None:
    """§8.1's `CHECK`. A row that replaced itself would make the history a cycle."""
    first, _second = _two_decisions(store)
    with pytest.raises(StoreRefused):
        supersede(store, journal_id=first.journal_id,
                  superseded_by=first.journal_id, superseded_at=LATER)


def test_a_targets_history_is_oldest_first_and_holds_only_that_target(store: B8Store) -> None:
    """Two versions, two histories. §8.3 supersedes by target, so the read is by target too."""
    _two_decisions(store)
    decide(store, a_decision(target_kind="hypothesis_version", target_id="hv-2"),
           decided_at=DECIDED_AT)
    rows = journal_history(store, target_kind="hypothesis_version", target_id="hv-1")
    assert {row["target_id"] for row in rows} == {"hv-1"}
    assert [row["decided_at"] for row in rows] == [DECIDED_AT, LATER]


# =============================================================================
# §32 case 148: no queue writer is reachable from a judge
# =============================================================================

#: Things a judge must never be able to do, spelled as the names the code would have to contain.
#: §5.1 gives the Judge one power — to decide — and the control plane the power to act, and a
#: boundary that is only a comment is a boundary the next hurried diff crosses.
FORBIDDEN_NAMES = (
    "cancel", "cancel_jobs", "release_slot", "requeue", "pause_queue",
    "submit", "approve", "enqueue", "dequeue", "kill_job", "shutdown",
)


def test_judge_never_cancels_a_job() -> None:
    """No call in the package names a queue, slot or scheduler operation.

    An AST scan rather than a substring search: `is_idempotent` and `NON_IDEMPOTENT_ACTIONS`
    legitimately contain the *word* `CANCEL_JOBS` — a judge has to be able to say which actions are
    unsafe without acquiring the ability to perform one. What must not exist is a *call*.
    """
    offences: list[str] = []
    for name, source in _judges_sources():
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(
                node.func, "id", ""
            )
            if str(called).lower() in FORBIDDEN_NAMES:
                offences.append(f"{name}: {called}()")
    assert offences == []


@pytest.mark.parametrize("forbidden", FORBIDDEN_NAMES)
def test_no_module_in_the_package_defines_one_of_those_verbs(forbidden) -> None:
    """A judge that *defines* `cancel` has acquired the power whether or not it calls it yet."""
    for name, source in _judges_sources():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name.lower() != forbidden, f"{name} defines {node.name}"


def test_no_judge_imports_the_queue_the_slot_manager_or_the_scheduler() -> None:
    """§34 case 148 at the import graph: unreachable, not merely uncalled."""
    forbidden_modules = {"queue", "scheduling", "quartermaster", "slot_manager", "orchestration"}
    for name, source in _judges_sources():
        for node in ast.walk(ast.parse(source)):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                targets = [(node.module or "")] + [alias.name for alias in node.names]
            parts = {part for target in targets for part in str(target).split(".") if part}
            assert not (parts & forbidden_modules), f"{name} imports {parts & forbidden_modules}"


# =============================================================================
# §3.2 purity: no clock, no provider, no store outside the journal
# =============================================================================

#: Clock calls, as exact names. Exact-match rather than substring because `timed_out_outcome` and
#: `decided_at` both contain a time word and neither reads a clock — a substring scan here fails on
#: honest code, and a failing purity test that everybody learns to ignore is worse than none.
CLOCK_NAMES = {"now", "utcnow", "today", "time", "monotonic", "perf_counter", "time_ns"}


def test_no_judge_reads_a_clock() -> None:
    """Every timestamp arrives as an argument. §5.7's `decided_at`/`acted_at` are the proof.

    A judge that stamped its own decision would produce a different `journal_id` on a retried
    commit, and §22's replay collapse depends on the same judgement hashing the same way twice.
    """
    for name, source in _judges_sources():
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(
                node.func, "id", ""
            )
            assert str(called) not in CLOCK_NAMES, f"{name} calls {called}()"


def test_no_judge_imports_a_clock_or_a_random_source() -> None:
    """`datetime`, `time`, `random` and `uuid` are all absent, and the absence is the design.

    Determinism is a platform gate (I6), so the same inputs must produce the same decision id — and
    a `uuid4()` anywhere in this package would make two identical judgements two rows.
    """
    for name, source in _judges_sources():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [(node.module or "").split(".")[0]]
            else:
                continue
            assert not ({"datetime", "time", "random", "uuid", "secrets"} & set(names)), name


def test_only_the_journal_names_a_store_and_only_under_type_checking() -> None:
    """The four pure modules never mention `B8Store`; the journal mentions it in a type position.

    §3.2's purity claim is that the judges import with the model chain poisoned out of
    `sys.modules`, and a runtime store import would drag sqlite and the whole schema in behind it.
    """
    for name, source in _judges_sources():
        if name == "decision_journal.py":
            assert "TYPE_CHECKING" in source
            runtime = [
                node
                for node in ast.walk(ast.parse(source))
                if isinstance(node, ast.ImportFrom) and "b8_store" in (node.module or "")
            ]
            for node in runtime:
                assert node.col_offset > 0, "the store import must sit under TYPE_CHECKING"
            continue
        assert "b8_store" not in source, f"{name} reaches a store"


def test_the_judges_import_with_the_model_chain_poisoned_out_of_sys_modules() -> None:
    """§3.2, executed. Every judges module re-imports with the provider stack unimportable."""
    import sys

    poisoned = {
        "openai": None,
        "anthropic": None,
        "google": None,
        "litellm": None,
        "core.judge.judge_ai": None,
    }
    saved = {name: sys.modules.get(name) for name in poisoned}
    names = [f"core.judges.{path.stem}" for path in sorted(JUDGES_DIR.glob("*.py"))]
    dropped = {name: sys.modules.pop(name, None) for name in names}
    try:
        sys.modules.update(poisoned)
        for name in names:
            importlib.import_module(name)
    finally:
        for name, module in {**poisoned, **dropped}.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        for name in names:
            importlib.import_module(name)


# =============================================================================
# The package surface: what an autocomplete can reach
# =============================================================================

def test_every_name_the_package_promises_exists() -> None:
    """`set(__all__) - set(dir())` empty, for the package and for the journal module.

    Cheap, and it catches the one failure mode a docstring cannot: an `__all__` entry written for a
    function somebody then renamed, which imports fine and raises on the first `from ... import`.
    """
    import core.judges as package

    assert set(package.__all__) - set(dir(package)) == set()
    assert set(journal_module.__all__) - set(dir(journal_module)) == set()
    assert set(trial_module.__all__) - set(dir(trial_module)) == set()
    assert set(hypothesis_module.__all__) - set(dir(hypothesis_module)) == set()
    assert set(contracts_module.__all__) - set(dir(contracts_module)) == set()


def test_the_package_does_not_re_export_the_journal() -> None:
    """`from core.judges import decide` must fail. The `council_ledger` precedent, deliberately.

    The journal is the only module here that writes, and a writer reachable from the package root is
    a writer somebody imports by accident. Naming it costs one import line and buys a reviewer the
    chance to notice that this call site persists something.
    """
    import core.judges as package

    for name in journal_module.__all__:
        assert name not in package.__all__, f"{name} leaked into the package surface"
    assert not hasattr(package, "decide")
    assert not hasattr(package, "carry_out")
    with pytest.raises(ImportError):
        exec("from core.judges import decide")


def test_the_exported_surface_holds_no_writer() -> None:
    """No exported *callable* reads as something that changes state outside its return value.

    Restricted to callables because the constants legitimately name actions — `ACTIONS` is the six
    words a hypothesis decision can carry, and a vocabulary of side effects is not a side effect.
    """
    import core.judges as package

    for name in package.__all__:
        value = getattr(package, name)
        if not callable(value) or isinstance(value, type):
            continue
        lowered = name.lower()
        for verb in ("record", "write", "persist", "save", "store", "commit", "mark", "act"):
            assert not lowered.startswith(verb), f"{name} reads as a writer"


def test_severity_is_importable_on_its_own() -> None:
    """§3.2's purity list names `severity.py` specifically; it must not need its siblings.

    The severity hierarchy is what the control plane reads to know whether to freeze a budget, and a
    module that could only be imported alongside a judge would make that read a judge import.
    """
    source = (JUDGES_DIR / "severity.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            assert "judge" not in (node.module or ""), "severity must not import a judge"
            assert (node.module or "") not in {
                ".contracts",
                ".trial_judge",
                ".hypothesis_judge",
                ".decision_journal",
            }
