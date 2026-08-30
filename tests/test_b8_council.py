"""§23.1 boundary 1 and §5.1–§5.2: nine seats in, one advisory verdict out, nothing bound.

The council is the part of B8 most likely to look correct while being wrong, because almost every
way it fails produces a plausible result. Eight opinions read as nine. A timed-out Skeptic reads as
a Skeptic with no objection. Two seats agreeing reads as evidence. A percentage in a summary reads
as a confidence. None of those raise on their own, so each one has a test here whose only job is to
notice it.

Three things are asserted structurally rather than behaviourally, because behaviour can be restored
by a refactor while structure cannot be restored by accident:

- `quorum.py` contains no division and no call into the statistics vocabulary (§34's N-30).
- `core.council`'s public surface has no writer, no `approve`, no `submit` and no `score`.
- `orchestrator.py` contains no `cancel()` call (§2.1's third correction).

The store-facing family drives the **real** `B8Store`, for the reason `tests/test_b8_gate_ledger.py`
gives: a ledger that maps the wrong field to the wrong column passes every test that only sees one
side of the seam.
"""

from __future__ import annotations

import ast
import inspect
import json
import pathlib
import threading
from dataclasses import dataclass
from enum import Enum

import pytest

from core.b8_errors import StoreRefused
from core.b8_store import B8Store
from core.council import (
    ADVERSARIAL_SEATS,
    BINDING_SEATS,
    DEVILS_ADVOCATE_FINDINGS,
    MINIMUM_MODEL_OPINIONS,
    PRE_SIMULATION,
    PROSECUTOR_SMELLS,
    SEAT_NAMES,
    SEAT_ORDINALS,
    SEATS,
    CouncilContractViolation,
    CouncilPlan,
    CouncilResult,
    CouncilState,
    NoveltyFacts,
    NoveltyFinding,
    PacketHashMismatch,
    Position,
    ProsecutionFacts,
    QuorumVerdict,
    SeatCannotBeSkipped,
    SeatOpinion,
    SeatOutcome,
    SeatStatus,
    SeatTier,
    SeatVerdict,
    aborted_council,
    attack_novelty,
    check_quorum,
    council_input_hash,
    devils_advocate_opinion,
    disabled_outcome,
    prosecute,
    prosecutor_opinion,
    quorum_report,
    run_council,
    run_seat,
    seat_for,
)
from core.council import quorum as quorum_module
from core.council import orchestrator as orchestrator_module
from core.council.council_ledger import (
    council_row,
    council_summary,
    record_council,
    seat_rows,
    stored_council,
)
from core.worldquant.thresholds import (
    SELF_CORR_MAX,
    WEIGHT_LIMIT_IS_SUBMISSION,
    WEIGHT_LIMIT_OS_MANDATORY,
)

PACKET = "sha256:" + "c" * 64
CREATED_AT = "2026-08-30T14:00:00Z"

@dataclass(frozen=True)
class Packet:
    """The narrowest thing satisfying `FrozenPacket`: an object that knows its own hash.

    A stand-in for B7's `EvidencePacket` and a demonstration of the `Protocol`'s point — the council
    reads a hash and passes the object along, so anything that carries a hash is enough. B7's real
    packet satisfies the same protocol; this one keeps the test out of the simulation import chain.
    """

    packet_hash: str = PACKET


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


def says(verdict: SeatVerdict, *, model_link: str | None = None, reason: str = "because"):
    """A seat worker that answers with one verdict and nothing else.

    Built as a closure rather than a class so a plan can be assembled inline. Every test that cares
    about *which* seat said what overrides one entry of the default plan, which keeps the interesting
    part of each test one line long.
    """

    def worker(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        return SeatOpinion(verdict=verdict, reason=reason, model_link=model_link)

    return worker


def plan(**overrides) -> CouncilPlan:
    """All nine seats supporting, then whatever the test changes.

    `SUPPORT` everywhere is the only default that makes every §5.2 row reachable by changing one
    seat. Starting from a failing council would mean every test had to repair the council before
    breaking it in the way it cared about.
    """
    workers = {seat.name: says(SeatVerdict.SUPPORT) for seat in SEATS}
    disabled = overrides.pop("disabled", {})
    timeout = overrides.pop("timeout_seconds", 5.0)
    workers.update(overrides)
    return CouncilPlan(workers=workers, disabled=disabled, timeout_seconds=timeout)


def council(**overrides) -> CouncilResult:
    """Run a council over a fixed packet with a clock that never advances.

    The clock is pinned rather than fast: a real `monotonic` would make the timeout family flaky in
    both directions, and a council that reads no clock of its own is the property §23.2 asks for.
    """
    clock = overrides.pop("monotonic", lambda: 0.0)
    version = overrides.pop("hypothesis_version_id", None)
    return run_council(
        "cand-1",
        Packet(),
        PACKET,
        plan(**overrides),
        monotonic=clock,
        hypothesis_version_id=version,
    )


def outcome(seat_name: str, **overrides) -> SeatOutcome:
    """One `SeatOutcome` for the seat's real tier and binding flag.

    Derived from `seat_for` rather than passed in, because a test that could set `binding=False` on
    the Defender would be testing a council that cannot exist.
    """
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


def result(**overrides) -> CouncilResult:
    """A `CouncilResult` assembled from nine supporting outcomes, minus whatever a test replaces.

    Takes `seat_name=SeatOutcome` overrides so a quorum test can express "the Skeptic timed out" as
    one keyword argument instead of rebuilding all nine.
    """
    quorum = overrides.pop("quorum", QuorumVerdict.ADVISORY_CLEAR)
    state = overrides.pop("state", CouncilState.ASSEMBLED)
    outcomes = {name: outcome(name) for name in SEAT_NAMES}
    outcomes.update(overrides)
    return CouncilResult(
        candidate_id="cand-1",
        packet_hash=PACKET,
        input_hash="sha256:" + "1" * 64,
        outcomes=tuple(outcomes[name] for name in SEAT_NAMES),
        quorum=quorum,
        state=state,
    )


# =============================================================================
# §2.2 and §6.1: the shapes a council may take
# =============================================================================

def test_the_council_is_nine_seats_four_binding_and_every_binding_one_deterministic() -> None:
    """§2.2's closing line, which is invariant I1 stated as a property of the line-up.

    Asserted over the table rather than by listing the four names, so adding a tenth seat or making
    a model seat binding fails here — at the definition — rather than in whatever downstream check
    happens to notice first.
    """
    assert len(SEATS) == 9
    assert len(BINDING_SEATS) == 4
    assert all(seat_for(name).deterministic for name in BINDING_SEATS)
    assert all(not seat_for(name).binding for name in ADVERSARIAL_SEATS)


def test_seat_ordinals_are_derived_from_the_canonical_order_and_not_assigned() -> None:
    """§5.1 rule 4 needs a stable order; the store's `UNIQUE(result_id, seat_ordinal)` needs one too.

    Alphabetical and not by importance. An order encoding importance changes the day someone
    re-ranks the seats, and every historical `result_hash` stops reproducing — which is the one
    thing a hash exists to prevent.
    """
    assert SEAT_NAMES == tuple(sorted(SEAT_NAMES))
    assert SEAT_ORDINALS == {name: index for index, name in enumerate(SEAT_NAMES, 1)}
    assert set(SEAT_ORDINALS.values()) == set(range(1, 10))


def test_a_binding_seat_may_not_name_the_model_that_answered() -> None:
    """Invariant I1 in the type system, one layer above the store's identical `CHECK`.

    Both exist deliberately: the type stops the outcome being constructed, the `CHECK` stops it
    being written by anything that bypassed the type. A binding seat that names a model is a
    deterministic verdict with a model's fingerprints on it, which is precisely the veto I1 denies.
    """
    with pytest.raises(CouncilContractViolation) as raised:
        outcome("defender", model_link="openrouter/claude-opus-5")
    assert raised.value.reason_code == "BINDING_SEAT_NAMED_A_MODEL"
    assert outcome("explainer", model_link="openrouter/claude-opus-5").model_link


def test_a_completed_seat_without_a_verdict_is_refused() -> None:
    """§6.1: an outcome cannot be both complete and empty.

    Left legal, a seat whose response failed to parse halfway would store as `COMPLETED` with a
    `NULL` verdict, and a reader counting objections would count it as not objecting — the
    implicit no-objection that §5.1 rule 3 exists to make impossible.
    """
    with pytest.raises(CouncilContractViolation) as raised:
        outcome("critic", verdict=None)
    assert raised.value.reason_code == "COMPLETED_WITHOUT_VERDICT"


def test_a_seat_that_did_not_complete_carries_no_verdict_and_must_say_why() -> None:
    """The other direction, and the silence rule.

    A `TIMEOUT` with a verdict is a verdict nobody produced. A `FAILED` with no reason is a row that
    tells an operator nothing and reads, in a summary, exactly like a seat that had no objection.
    """
    with pytest.raises(CouncilContractViolation) as verdict_raised:
        outcome("critic", status=SeatStatus.TIMEOUT, reason="late", verdict=SeatVerdict.SUPPORT)
    assert verdict_raised.value.reason_code == "VERDICT_WITHOUT_COMPLETION"
    with pytest.raises(CouncilContractViolation) as silent_raised:
        outcome("critic", status=SeatStatus.FAILED, verdict=None, reason="  ")
    assert silent_raised.value.reason_code == "SILENT_FAILURE"


def test_a_council_with_eight_seats_does_not_exist() -> None:
    """§6.2's `len(outcomes) == 9`, refused at construction.

    A missing seat is a `SeatOutcome` with `status="FAILED"`, never an absence. Eight outcomes would
    read as eight opinions and nothing in the object would say the ninth had ever been asked.
    """
    full = result()
    with pytest.raises(CouncilContractViolation) as raised:
        CouncilResult(
            candidate_id="cand-1",
            packet_hash=PACKET,
            input_hash=full.input_hash,
            outcomes=full.outcomes[:8],
            quorum=QuorumVerdict.ADVISORY_CLEAR,
        )
    assert raised.value.reason_code == "SEAT_COUNT_WRONG"


def test_a_council_must_hold_the_nine_seats_and_not_nine_of_anything() -> None:
    """Nine outcomes for eight seats plus a duplicate is still not a council.

    The count alone is not the invariant. Two Critics and no Explainer passes a length check and
    produces a quorum computed from a line-up that does not exist.
    """
    outcomes = list(result().outcomes)
    outcomes[SEAT_ORDINALS["explainer"] - 1] = outcome("critic")
    with pytest.raises(CouncilContractViolation) as raised:
        CouncilResult(
            candidate_id="cand-1",
            packet_hash=PACKET,
            input_hash="sha256:" + "1" * 64,
            outcomes=tuple(sorted(outcomes, key=lambda item: item.seat_name)),
            quorum=QuorumVerdict.ADVISORY_CLEAR,
        )
    assert raised.value.reason_code == "SEAT_SET_WRONG"


def test_an_assembled_council_has_a_quorum_and_an_aborted_one_has_none() -> None:
    """§8.1's `CHECK`, enforced in the type as well as in the column.

    The two states answer different questions: `ABORTED` is "we never asked", `INCOMPLETE_EVIDENCE`
    is "we asked and could not tell". A reader allowed to infer the second from a missing quorum
    would report an outage as an inconclusive review, and only one of those is fixed by retrying.
    """
    with pytest.raises(CouncilContractViolation) as assembled:
        result(quorum=None, state=CouncilState.ASSEMBLED)
    assert assembled.value.reason_code == "STATE_QUORUM_MISMATCH"
    with pytest.raises(CouncilContractViolation) as aborted:
        result(quorum=QuorumVerdict.ADVISORY_CLEAR, state=CouncilState.ABORTED)
    assert aborted.value.reason_code == "STATE_QUORUM_MISMATCH"


def test_a_council_result_has_no_score_no_confidence_and_no_approval() -> None:
    """§6.2 lists the fields, and the three it omits are the ones that would be misread.

    A number on this object is read as a confidence by everyone who sees it, and an `approved` field
    is read as an approval — which is a human's act (I4) and not something nine model calls can
    produce.
    """
    fields = set(CouncilResult.__dataclass_fields__)
    assert not fields & {"score", "confidence", "approved", "verdict", "weight"}
    assert not any(
        "approv" in name.lower() or "submit" in name.lower() for name in dir(CouncilResult)
    )


def test_the_result_hash_covers_every_seat_and_not_only_the_quorum() -> None:
    """Two councils that both cleared with different seats failing are different events.

    A hash over the quorum alone would call them the same run — which hides exactly the question a
    reviewer asks, "did the Skeptic actually answer this time".
    """
    clear = result()
    same_quorum = result(
        second_opinion=outcome(
            "second_opinion", status=SeatStatus.TIMEOUT, verdict=None, reason="late"
        ),
        quorum=QuorumVerdict.ADVISORY_CLEAR,
    )
    assert clear.quorum == same_quorum.quorum
    assert clear.result_hash != same_quorum.result_hash


def test_the_result_hash_moves_when_the_answering_model_changes() -> None:
    """The same packet reviewed by two chain links is two reviews.

    `model_link` is the chain link that answered, not the gateway that was asked. A hash ignoring it
    would make swapping the model invisible in the record, and "we changed the Explainer's model" is
    the first thing anyone checks when the verdicts start moving.
    """
    first = result(explainer=outcome("explainer", model_link="openrouter/claude-opus-5"))
    second = result(explainer=outcome("explainer", model_link="openrouter/claude-sonnet-5"))
    assert first.result_hash != second.result_hash


def test_a_result_id_defaults_to_the_result_hash() -> None:
    """Idempotent by content, so a retried commit after a crash collapses onto one row.

    Left to callers, two callers invent two id schemes and the same council gets stored twice under
    names that cannot be compared.
    """
    assembled = result()
    assert assembled.result_id == assembled.result_hash
    named = CouncilResult(
        candidate_id="cand-1",
        packet_hash=PACKET,
        input_hash=assembled.input_hash,
        outcomes=assembled.outcomes,
        quorum=QuorumVerdict.ADVISORY_CLEAR,
        result_id="b7-packet-9",
    )
    assert named.result_id == "b7-packet-9"
    assert named.result_hash == assembled.result_hash


def test_outcomes_must_arrive_in_canonical_order() -> None:
    """Order is what makes `result_hash` reproducible, so an unordered council is refused.

    Sorting silently inside `__post_init__` was the alternative. It would have hidden a caller that
    built its outcomes in dispatch order — and dispatch order is exactly the thing §5.1's barrier
    exists to keep out of the result.
    """
    assembled = result()
    with pytest.raises(CouncilContractViolation) as raised:
        CouncilResult(
            candidate_id="cand-1",
            packet_hash=PACKET,
            input_hash=assembled.input_hash,
            outcomes=tuple(reversed(assembled.outcomes)),
            quorum=QuorumVerdict.ADVISORY_CLEAR,
        )
    assert raised.value.reason_code == "SEATS_UNORDERED"


# =============================================================================
# §5.1 rule 3: a seat always produces a row
# =============================================================================

def test_a_seat_that_raises_becomes_a_failed_outcome_and_not_an_exception() -> None:
    """One seat's provider blowing up must not cost the eight seats that answered.

    `except Exception` in `run_seat` is broad on purpose. A list of provider exception types is
    correct the day it is written and quietly incomplete after the next SDK upgrade, and the symptom
    of incompleteness is a council with no result at all.
    """

    def explodes(packet, packet_hash):  # noqa: ANN001
        raise RuntimeError("gateway said no")

    settled = run_seat(seat_for("critic"), explodes, packet=Packet(), packet_hash=PACKET)
    assert settled.status is SeatStatus.FAILED
    assert settled.verdict is None
    assert "RuntimeError" in (settled.reason or "")


def test_a_keyboard_interrupt_is_not_swallowed_into_a_failed_seat() -> None:
    """`BaseException` is deliberately not caught: that is the operator stopping the process.

    Filed as a `FAILED` seat, the council would carry on making provider calls after being told to
    stop — and the researcher would find a completed council they had cancelled.
    """

    def interrupted(packet, packet_hash):  # noqa: ANN001
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_seat(seat_for("critic"), interrupted, packet=Packet(), packet_hash=PACKET)


def test_a_seat_that_returns_nothing_is_undecided_and_never_supportive() -> None:
    """A worker returning `None` did not decide, and the only safe reading of a non-answer is that.

    `SUPPORT` is what a permissive default would produce, and it is the one reading that turns a
    broken seat into evidence in the candidate's favour.
    """
    settled = run_seat(
        seat_for("critic"), lambda packet, packet_hash: None, packet=Packet(), packet_hash=PACKET
    )
    assert settled.status is SeatStatus.COMPLETED
    assert settled.verdict is SeatVerdict.UNDECIDED


def test_a_seats_reason_is_scrubbed_before_it_reaches_anything(monkeypatch) -> None:
    """I7: a provider's error text is the likeliest place in the backend for a key to appear.

    Scrubbed in `run_seat` rather than trusted to the store, because the reason also reaches the
    GUI, the journal and the council summary — three surfaces that never see a SQL statement.
    """

    def leaks(packet, packet_hash):  # noqa: ANN001
        raise RuntimeError("401 for key sk-or-v1-deadbeefcafebabe0123456789abcdef")

    settled = run_seat(seat_for("critic"), leaks, packet=Packet(), packet_hash=PACKET)
    assert "sk-or-v1-deadbeefcafebabe0123456789abcdef" not in (settled.reason or "")


def test_a_binding_seats_worker_returning_a_model_link_is_a_defect_not_an_outcome() -> None:
    """I1 violations are loud. §20's asymmetry: a refusal is recorded, a defect is fixed.

    Swallowed into a `FAILED` seat, the council would keep going and the I1 violation would live in
    a seat implementation nobody re-reads.
    """
    with pytest.raises(CouncilContractViolation) as raised:
        run_seat(
            seat_for("defender"),
            says(SeatVerdict.SUPPORT, model_link="openrouter/claude-opus-5"),
            packet=Packet(),
            packet_hash=PACKET,
        )
    assert raised.value.reason_code == "BINDING_SEAT_NAMED_A_MODEL"


def test_a_binding_seat_cannot_be_switched_off() -> None:
    """The four binding seats are the deterministic ones, so skipping saves no provider call.

    "Skip the Skeptic" is a request to drop evidence that is already computed, and the only reason
    anyone makes it is that the Skeptic keeps objecting.
    """
    with pytest.raises(SeatCannotBeSkipped):
        disabled_outcome(seat_for("skeptic"), packet_hash=PACKET, reason="saving cost")
    assert disabled_outcome(
        seat_for("second_opinion"), packet_hash=PACKET, reason="key pool empty"
    ).status is SeatStatus.SKIPPED_DISABLED


# =============================================================================
# §5.2: the quorum table, row by row
# =============================================================================

def test_a_clean_council_is_advisory_clear_and_never_approved() -> None:
    """§5.2's last row, and the vocabulary check that goes with it.

    `ADVISORY_CLEAR` is the most positive thing a council can produce. There is no `APPROVED`
    member, because §2.4's "agreement is not truth" has to be visible in the type a caller switches
    on — two models sharing a pretraining bias agree fluently and wrongly.
    """
    report = quorum_report(result())
    assert report.verdict is QuorumVerdict.ADVISORY_CLEAR
    assert report.consensus is Position.FOR
    assert report.advises_proceed and not report.escalates
    assert "APPROVED" not in {member.value for member in QuorumVerdict}


@pytest.mark.parametrize(
    "status", [SeatStatus.FAILED, SeatStatus.TIMEOUT]
)
def test_a_binding_seat_that_did_not_answer_is_incomplete_evidence(status) -> None:
    """§5.2 rows 1–2: a provider failure is incomplete evidence, never approval.

    Named in `missing_deterministic` rather than left as a bare verdict, because the operator's next
    move differs: a named Skeptic is a retry, and the same verdict with no name is a hunt.
    """
    report = quorum_report(
        result(skeptic=outcome("skeptic", status=status, verdict=None, reason="gateway down"))
    )
    assert report.verdict is QuorumVerdict.INCOMPLETE_EVIDENCE
    assert report.missing_deterministic == ("skeptic",)
    assert not report.advises_proceed


def test_a_binding_seat_that_answered_undecided_is_also_incomplete_evidence() -> None:
    """The row §5.2 does not name: a deterministic seat that ran and settled nothing.

    Row 1 covers the seat that did not run. This is the seat that ran and came back empty, which
    reads identically from a distance and is the same fact — the deterministic evidence is absent.
    """
    report = quorum_report(
        result(family_historian=outcome("family_historian", verdict=SeatVerdict.UNDECIDED))
    )
    assert report.verdict is QuorumVerdict.INCOMPLETE_EVIDENCE
    assert report.missing_deterministic == ("family_historian",)


def test_fewer_than_two_model_opinions_is_incomplete_evidence() -> None:
    """§5.2 row 3, and §2.4's "≥2 independent model opinions".

    One opinion is a single model's habit. The Second Opinion seat exists so that agreement can be
    agreement *between providers*, and a floor of one would let a council clear a candidate on the
    strength of whichever seat happened to answer first.
    """
    report = quorum_report(
        result(
            critic=outcome("critic", status=SeatStatus.FAILED, verdict=None, reason="no key"),
            explainer=outcome("explainer", verdict=SeatVerdict.UNDECIDED),
        )
    )
    assert report.verdict is QuorumVerdict.INCOMPLETE_EVIDENCE
    assert report.opinions_counted == 1
    assert MINIMUM_MODEL_OPINIONS == 2


def test_opposing_positions_are_a_disagreement_and_a_disagreement_escalates() -> None:
    """§5.2 row 4. Disagreement is signal, not noise — it is the flag for human review.

    The council has no mechanism for resolving one, and inventing a tie-break, a majority or a tier
    ranking is how a model acquires the veto I1 denies it.
    """
    report = quorum_report(result(explainer=outcome("explainer", verdict=SeatVerdict.OBJECT)))
    assert report.verdict is QuorumVerdict.DISAGREEMENT
    assert report.escalates and not report.advises_proceed
    assert "explainer=AGAINST" in report.disagreement
    assert "critic=FOR" in report.disagreement


@pytest.mark.parametrize("seat_name", list(ADVERSARIAL_SEATS))
def test_an_adversarial_seat_objecting_is_not_a_disagreement(seat_name: str) -> None:
    """The Prosecutor and the Devil's Advocate are supposed to object; that is their function.

    Counted as dissent, every council would come back `DISAGREEMENT` — and a flag that fires every
    time is one an operator switches off, which is how the real disagreements stop being escalated
    too. Their output still reaches the human: it is in `objections`.
    """
    report = quorum_report(result(**{seat_name: outcome(seat_name, verdict=SeatVerdict.OBJECT)}))
    assert report.verdict is QuorumVerdict.ADVISORY_CLEAR
    assert seat_name in report.objections
    assert report.disagreement == ()


def test_a_concern_is_not_opposition() -> None:
    """`CONCERN` is `NEITHER`, so a worried seat does not by itself trigger an escalation.

    Treated as opposition, almost every council would disagree — a concern is a thing to look at,
    not a vote against. It still counts for nothing toward the opinion floor, which is why two clean
    opinions are needed alongside it.
    """
    report = quorum_report(result(explainer=outcome("explainer", verdict=SeatVerdict.CONCERN)))
    assert report.verdict is QuorumVerdict.ADVISORY_CLEAR
    assert report.opinions_counted == 2


def test_a_unanimous_rejection_is_settled_but_does_not_advise_proceeding() -> None:
    """`ADVISORY_CLEAR` says the council settled, not that it settled favourably.

    The three verdicts describe *whether* the council reached a position; the direction is
    `consensus`. A caller that switches on the verdict alone and reads `ADVISORY_CLEAR` as good has
    written the bug `advises_proceed` exists to prevent, which is why the property is the only
    supported way to ask "did they settle in favour".
    """
    against = {name: outcome(name, verdict=SeatVerdict.OBJECT) for name in SEAT_NAMES}
    report = quorum_report(result(**against))
    assert report.verdict is QuorumVerdict.ADVISORY_CLEAR
    assert report.consensus is Position.AGAINST
    assert not report.advises_proceed


def test_incomplete_evidence_outranks_a_disagreement() -> None:
    """§5.2's rows are evaluated in order, and the order is load-bearing.

    A council with a failed binding seat *and* a split among the seats that answered is
    `INCOMPLETE_EVIDENCE`. The split may well be resolved by the evidence the failed seat was going
    to supply, and escalating now spends a human's attention on a question still being asked.
    """
    report = quorum_report(
        result(
            skeptic=outcome("skeptic", status=SeatStatus.TIMEOUT, verdict=None, reason="slow"),
            explainer=outcome("explainer", verdict=SeatVerdict.OBJECT),
        )
    )
    assert report.verdict is QuorumVerdict.INCOMPLETE_EVIDENCE
    assert report.disagreement == ()


def test_check_quorum_is_the_reducer_and_not_a_second_implementation() -> None:
    """§9.1's signature, kept as a thin wrapper so the table exists once.

    Two implementations — a "quick" one and a "detailed" one — agree until the table changes, and
    the quick one is the one every caller reaches for.
    """
    for case in (result(), result(explainer=outcome("explainer", verdict=SeatVerdict.OBJECT))):
        assert check_quorum(case) is quorum_report(case).verdict


def test_the_quorum_reducer_contains_no_arithmetic_at_all() -> None:
    """§34's N-30: `UNRESOLVED` is a verdict, not a missing number to interpolate.

    Walked as a syntax tree rather than grepped, so a docstring that happens to use the word does
    not fail and a `functools.reduce` that hides the division does. Nine seats do not have a
    numerical opinion, and any reduction producing one would be read as a confidence — which is what
    makes it dangerous, because nobody double-checks a verdict that arrived with a decimal point.
    """
    tree = ast.parse(pathlib.Path(inspect.getfile(quorum_module)).read_text())
    forbidden = {"mean", "fmean", "median", "average", "sum", "reduce", "std", "var"}
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv)):
            pytest.fail("the quorum reducer divides something")
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            assert name not in forbidden, f"the quorum reducer calls {name}()"
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            assert "statistics" not in ast.dump(node)


# =============================================================================
# §5.1: freeze, dispatch, collect all, assemble
# =============================================================================

def test_a_packet_whose_hash_does_not_match_the_claim_is_refused_before_dispatch() -> None:
    """§5.1 rule 1. Nine model calls are not spent on evidence nobody can identify.

    Both hashes are on the error, because "hash mismatch" is unactionable and the pair says
    immediately whether the wrong packet or the wrong hash was passed — different mistakes with
    different fixes.
    """
    with pytest.raises(PacketHashMismatch) as raised:
        run_council("cand-1", Packet("sha256:" + "d" * 64), PACKET, plan(), monotonic=lambda: 0.0)
    assert raised.value.details["claimed"] == PACKET
    with pytest.raises(PacketHashMismatch):
        run_council("cand-1", Packet(), "", plan(), monotonic=lambda: 0.0)


def test_the_packet_hash_is_compared_and_never_recomputed() -> None:
    """The check has to be able to fail, which a recomputation cannot.

    A council that hashed the packet again would be asserting that its own hashing agrees with
    itself — always true, including when the packet is the wrong one. So a packet carrying a hash
    B8 would never produce is accepted, as long as the caller claims the same one: identity is B7's
    to compute (§5.1) and B8's to check.
    """
    invented = "not-even-a-digest"
    assembled = run_council(
        "cand-1", Packet(invented), invented, plan(), monotonic=lambda: 0.0
    )
    assert assembled.packet_hash == invented


def test_every_seat_is_dispatched_even_after_one_of_them_objects() -> None:
    """§5.1 rule 4: no result is read before every seat settles.

    The tempting shape is to check the binding seats and skip the rest once one objects. It makes the
    outcome set depend on which seat answered first and throws away work the others already paid
    for — §2.1's second and third corrections in one.
    """
    called: list[str] = []

    def recording(name: str, verdict: SeatVerdict):
        def worker(packet, packet_hash):  # noqa: ANN001
            called.append(name)
            return SeatOpinion(verdict=verdict, reason="recorded")

        return worker

    workers = {
        seat.name: recording(
            seat.name, SeatVerdict.OBJECT if seat.name == "defender" else SeatVerdict.SUPPORT
        )
        for seat in SEATS
    }
    assembled = run_council(
        "cand-1", Packet(), PACKET, CouncilPlan(workers=workers), monotonic=lambda: 0.0
    )
    assert sorted(called) == sorted(SEAT_NAMES)
    assert len(assembled.completed) == 9


def test_the_outcomes_are_in_canonical_order_whatever_order_they_arrived_in() -> None:
    """Dispatch order must not survive into the result, because `result_hash` covers the order.

    The collection loop walks `SEATS` rather than `as_completed`, which is what makes this true. An
    `as_completed` loop is the natural way to write it and produces a different hash every run.
    """
    assembled = council()
    assert [item.seat_name for item in assembled.outcomes] == list(SEAT_NAMES)
    assert [item.ordinal for item in assembled.outcomes] == list(range(1, 10))


def test_a_seat_that_misses_the_shared_deadline_is_a_timeout_row() -> None:
    """One deadline for the whole council, so the outcome set does not depend on dispatch order.

    Per-seat timeouts make the ninth seat inherit whatever the first eight consumed, and the same
    council run twice produces different `TIMEOUT` sets for no research reason. The blocked seat's
    thread is left to finish on its own — see the cancellation test for why.
    """
    release = threading.Event()

    def blocks(packet, packet_hash):  # noqa: ANN001
        release.wait(10)
        return SeatOpinion(verdict=SeatVerdict.SUPPORT, reason="eventually")

    try:
        assembled = run_council(
            "cand-1", Packet(), PACKET, plan(explainer=blocks, timeout_seconds=0.05)
        )
    finally:
        release.set()
    assert assembled.outcome("explainer").status is SeatStatus.TIMEOUT
    assert len(assembled.completed) == 8
    assert assembled.quorum is QuorumVerdict.ADVISORY_CLEAR, "two opinions remain"


def test_nothing_in_the_orchestrator_cancels_a_future() -> None:
    """§2.1's third correction, asserted as an absence because that is the only way to assert it.

    A future cancelled after its provider call returned is completed work thrown away, and a seat
    whose answer was discarded is indistinguishable in the record from a seat that never answered.
    The `TimeoutError` branch is where the `cancel()` would go, so this is checked structurally.
    """
    tree = ast.parse(pathlib.Path(inspect.getfile(orchestrator_module)).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", None)
            assert name not in {"cancel", "cancel_futures"}, "the orchestrator cancels a future"
    source = pathlib.Path(inspect.getfile(orchestrator_module)).read_text()
    assert "cancel_futures" not in source


def test_a_seat_with_no_registered_worker_fails_rather_than_vanishing() -> None:
    """§6.2's nine hold whatever went wrong, including a wiring mistake.

    "The deployment forgot the Explainer" otherwise shows up as a council that quietly had eight
    opinions, and nothing in the row set says the ninth was ever asked for.
    """
    workers = {seat.name: says(SeatVerdict.SUPPORT) for seat in SEATS if seat.name != "explainer"}
    assembled = run_council(
        "cand-1", Packet(), PACKET, CouncilPlan(workers=workers), monotonic=lambda: 0.0
    )
    failed = assembled.outcome("explainer")
    assert failed.status is SeatStatus.FAILED
    assert "no worker is registered" in (failed.reason or "")


def test_a_disabled_model_seat_says_it_was_disabled_and_why() -> None:
    """`SKIPPED_DISABLED` is its own status because "switched off" and "broke" call for different fixes.

    The reason is required by `SeatOutcome`: a blank one leaves a row that reads, in a summary,
    exactly like a seat that had no objection.
    """
    assembled = council(disabled={"second_opinion": "the key pool is empty"})
    skipped = assembled.outcome("second_opinion")
    assert skipped.status is SeatStatus.SKIPPED_DISABLED
    assert "key pool" in (skipped.reason or "")
    assert skipped.verdict is None


def test_the_input_hash_covers_who_sat_out_and_how_long_they_had() -> None:
    """§5.1 rule 2: two councils run under different plans are different runs.

    Without the disabled set in the hash, a thinner council replays onto a fuller one's row — the
    fuller one's `result_id` with the thinner one's evidence behind it.
    """
    base = dict(candidate_id="cand-1", packet_hash=PACKET, seat_names=SEAT_NAMES)
    plain = council_input_hash(**base)
    assert plain != council_input_hash(**base, disabled=("second_opinion",))
    assert plain != council_input_hash(**base, timeout_seconds=1.0)
    assert plain == council_input_hash(**base, extra={})


def test_the_council_reads_only_the_clock_it_was_given() -> None:
    """§23.2: every timestamp is a parameter, which is why the deadline family can be pinned.

    A council that read `time.monotonic()` directly could not be tested at a boundary, and the
    boundary is where the ordering bugs are.
    """
    reads: list[int] = []

    def clock() -> float:
        reads.append(1)
        return 0.0

    assembled = run_council("cand-1", Packet(), PACKET, plan(), monotonic=clock)
    assert reads, "the injected clock was the one used"
    assert assembled.quorum is QuorumVerdict.ADVISORY_CLEAR


def test_an_aborted_council_is_nine_failures_and_no_quorum() -> None:
    """§8.1: "we never asked" is a different row from "we asked and could not tell".

    An aborted council has no quorum at all; `INCOMPLETE_EVIDENCE` is a quorum that was computed and
    came out inconclusive. Collapsed into one, an outage and a genuinely inconclusive review would
    look identical, and only the first is fixed by retrying.
    """
    aborted = aborted_council(
        candidate_id="cand-1",
        packet_hash=PACKET,
        input_hash="sha256:" + "2" * 64,
        reason="the credential pool was empty for every gateway",
    )
    assert aborted.state is CouncilState.ABORTED
    assert aborted.quorum is None
    assert len(aborted.failed) == 9
    assert all(item.status is SeatStatus.FAILED for item in aborted.outcomes)


# =============================================================================
# §2.3: the Prosecutor, and the heuristic that was backwards
# =============================================================================

@pytest.mark.parametrize("lookback", [20, 252, 5, 10, 60, 120])
def test_the_prosecutor_does_not_flag_round_parameters(lookback: int) -> None:
    """§2.3's correction, and the place it would be re-inverted.

    `2.md:3481` tells researchers to use 5, 20, 60, 120, 252 rather than 37 or 14. The original
    heuristic read roundness as a sign of hand-tuning, which penalised compliance and rewarded the
    actual smell. A refactor that "restores the roundness check" fails here.
    """
    assert prosecute(ProsecutionFacts(lookbacks=(lookback,))) == ()


@pytest.mark.parametrize("lookback", [37, 14, 41, 123])
def test_the_prosecutor_flags_unusual_parameters(lookback: int) -> None:
    """The same check, pointed the right way. Case 101: 37 and 14 are smells; 20 and 252 are not."""
    smells = prosecute(ProsecutionFacts(lookbacks=(lookback,)))
    assert [smell.kind for smell in smells] == ["UNUSUAL_LOOKBACK"]
    assert smells[0].citation == "2.md:3481"
    assert not smells[0].blocking, "an unusual lookback needs justification, not rejection"


def test_the_prosecutor_flags_the_eight_to_ten_percent_weight_band() -> None:
    """R-5: the band that passes submission and fails a mandatory OS test weeks later.

    The failure mode is what makes it blocking — by the time the OS result lands the researcher has
    moved on, and it reads as bad luck rather than as a limit that was knowable in advance.
    """
    inside = prosecute(ProsecutionFacts(max_weight=0.09))
    assert [smell.kind for smell in inside] == ["WEIGHT_IN_OS_MANDATORY_BAND"]
    assert inside[0].blocking
    assert prosecute(ProsecutionFacts(max_weight=WEIGHT_LIMIT_OS_MANDATORY - 0.001)) == ()
    assert prosecute(ProsecutionFacts(max_weight=WEIGHT_LIMIT_IS_SUBMISSION)) == ()


def test_more_than_two_dataset_categories_earns_zero_pyramid_credit() -> None:
    """`2.md`: not reduced credit — none. Blocking, because the diversification becomes invisible.

    Duplicates are collapsed first: three fields from two categories is two categories, and counting
    the fields instead would flag every multi-field alpha.
    """
    assert prosecute(ProsecutionFacts(dataset_categories=("fundamental", "price_volume"))) == ()
    smells = prosecute(
        ProsecutionFacts(dataset_categories=("fundamental", "price_volume", "news", "news"))
    )
    assert [smell.kind for smell in smells] == ["DATASET_CATEGORY_COUNT"]
    assert smells[0].blocking


def test_a_single_dataset_supplying_every_field_is_a_decommissioning_risk() -> None:
    """`8.md:200`: one decommissioning event ends the pyramid contribution.

    A concern rather than an objection — it is a real risk and not a rule, and an alpha built on one
    well-supported dataset is a legitimate thing to submit with your eyes open.
    """
    smells = prosecute(ProsecutionFacts(dataset_ids=("fnd6", "fnd6", "fnd6")))
    assert [smell.kind for smell in smells] == ["SINGLE_DATASET_CONCENTRATION"]
    assert not smells[0].blocking
    assert prosecute(ProsecutionFacts(dataset_ids=("fnd6", "pv1"))) == ()


@pytest.mark.parametrize("turnover", [0.11, 0.12, 0.31, 0.32])
def test_turnover_just_above_a_conditional_band_is_a_smell(turnover: float) -> None:
    """`2.md:3308`: 0.11 is not a violation, it is a value one bad month above a switch.

    The researcher who chose it usually did not know the threshold was there, which is the whole
    reason a seat says so out loud.
    """
    assert [smell.kind for smell in prosecute(ProsecutionFacts(turnover=turnover))] == [
        "TURNOVER_IN_CONDITIONAL_BAND"
    ]


@pytest.mark.parametrize("turnover", [0.05, 0.10, 0.20, 0.30, 0.45])
def test_turnover_comfortably_inside_a_band_is_not_a_smell(turnover: float) -> None:
    """The margin has to have an outside, or the smell is "you have turnover"."""
    assert prosecute(ProsecutionFacts(turnover=turnover)) == ()


def test_local_only_evidence_can_never_promote_however_good_it_looks() -> None:
    """Invariant I8, argued by the seat whose job is to argue.

    Both spellings route to the same smell: an explicit local-only flag and B7's
    `promotion_eligible=False`. Two spellings because two upstreams produce them, and a seat that
    only knew one would stay silent for the other.
    """
    for facts in (
        ProsecutionFacts(local_only_evidence=True),
        ProsecutionFacts(promotion_eligible=False),
    ):
        smells = prosecute(facts)
        assert [smell.kind for smell in smells] == ["LOCAL_ONLY_EVIDENCE"]
        assert smells[0].blocking
    assert prosecute(ProsecutionFacts(promotion_eligible=True)) == ()


def test_best_of_n_without_a_family_discount_is_a_selection_artifact() -> None:
    """B5's adjustment, and the reason `family_discount_applied` is checked with `is not True`.

    `None` means nobody said, and "nobody said whether the selection was adjusted for" is not the
    same as "it was" — the permissive reading of an unset flag is how best-of-twelve gets reported
    as a single result.
    """
    smells = prosecute(ProsecutionFacts(selected_from=12))
    assert [smell.kind for smell in smells] == ["BEST_OF_N_WITHOUT_FAMILY_DISCOUNT"]
    assert smells[0].blocking
    assert prosecute(ProsecutionFacts(selected_from=12, family_discount_applied=True)) == ()
    assert prosecute(ProsecutionFacts(selected_from=1)) == ()


def test_a_platform_warning_on_a_successful_result_reaches_the_prosecutor() -> None:
    """`B8_EXPANDED.md` E-6: a terminal *success* that came with a complaint.

    It reaches this seat because a warning that only lands on the board is a warning that gets
    scrolled past — and the seat whose job is to build the case against is the one that will use it.
    """
    smells = prosecute(ProsecutionFacts(platform_warnings=("LOW_COVERAGE in 2019",)))
    assert [smell.kind for smell in smells] == ["PLATFORM_WARNING"]
    assert "LOW_COVERAGE" in smells[0].detail


def test_every_prosecutor_smell_is_declared_and_none_is_invented() -> None:
    """The published list is the list, so a UI can enumerate it and a reviewer can audit it.

    Asserted as equality rather than containment: a smell that exists in the code and not in
    `PROSECUTOR_SMELLS` is one nobody can look up, and a name in the tuple with no code behind it is
    a promise the seat does not keep.
    """
    everything = prosecute(
        ProsecutionFacts(
            dataset_categories=("a", "b", "c"),
            dataset_ids=("one", "one"),
            turnover=0.11,
            lookbacks=(37,),
            max_weight=0.09,
            local_only_evidence=True,
            selected_from=6,
            platform_warnings=("careful",),
        )
    )
    assert {smell.kind for smell in everything} == set(PROSECUTOR_SMELLS)


def test_the_prosecutor_can_object_can_worry_and_can_rest_but_cannot_support() -> None:
    """A one-sided seat's endorsement would be read as a two-sided reviewer's clearance.

    "I have no case to make" is `UNDECIDED`, which is exactly what happened. `SUPPORT` from the
    Prosecutor would appear in the quorum as a model opinion in favour — an opinion it never held.
    """
    assert prosecutor_opinion(ProsecutionFacts(max_weight=0.09)).verdict is SeatVerdict.OBJECT
    assert prosecutor_opinion(ProsecutionFacts(lookbacks=(37,))).verdict is SeatVerdict.CONCERN
    rested = prosecutor_opinion(ProsecutionFacts(lookbacks=(20,)))
    assert rested.verdict is SeatVerdict.UNDECIDED
    assert rested.verdict is not SeatVerdict.SUPPORT


def test_a_prosecutor_smell_always_cites_the_document_that_makes_it_one() -> None:
    """A smell with no citation is a preference, and a preference in an adversarial seat is a way to
    reject whatever the seat's author happened to dislike.
    """
    everything = prosecute(
        ProsecutionFacts(
            dataset_categories=("a", "b", "c"),
            dataset_ids=("one", "one"),
            turnover=0.31,
            lookbacks=(14,),
            max_weight=0.085,
            promotion_eligible=False,
            selected_from=4,
            platform_warnings=("hm",),
        )
    )
    assert everything
    assert all(smell.citation.strip() for smell in everything)


# =============================================================================
# The Devil's Advocate: novelty, before the compute is spent
# =============================================================================

def test_the_devils_advocate_refuses_to_run_after_simulation() -> None:
    """§2.2 says pre-simulation, and the value of the seat is entirely in the timing.

    Afterwards its objection is a post-mortem the researcher is free to ignore, and a seat that will
    run at either point ends up running at the cheap one.
    """
    with pytest.raises(CouncilContractViolation) as raised:
        devils_advocate_opinion(NoveltyFacts(stage="POST_SIMULATION"))
    assert raised.value.reason_code == "DEVILS_ADVOCATE_AFTER_SIMULATION"
    assert devils_advocate_opinion(NoveltyFacts(stage=PRE_SIMULATION)).verdict


def test_crowding_is_reported_and_never_weighed() -> None:
    """U-16: nobody has measured the alpha count at which a signal stops working.

    G3 handles this by reporting the published figure and never failing on it; this seat holds the
    same line. An objection at, say, 500 alphas would be a guess dressed as a limit, and everything
    downstream would then cite it as though someone had checked.
    """
    findings = attack_novelty(
        NoveltyFacts(crowding=4200.0, distinct_dimensions=("decay",), economic_rationale="flow")
    )
    assert [finding.kind for finding in findings] == ["CROWDING_REPORTED"]
    assert not findings[0].measured and not findings[0].blocking
    assert devils_advocate_opinion(
        NoveltyFacts(crowding=4200.0, distinct_dimensions=("decay",), economic_rationale="flow")
    ).verdict is SeatVerdict.UNDECIDED


def test_an_unmeasured_finding_cannot_be_made_to_block() -> None:
    """The structural half of the crowding rule, so it cannot come back as a hard objection.

    `blocking` without `measured` is refused at construction. Only a platform-published number
    compared against a platform-published limit earns an objection; everything else is an argument.
    """
    with pytest.raises(CouncilContractViolation) as raised:
        NoveltyFinding(
            kind="CROWDING_REPORTED", detail="too crowded", citation="a feeling", blocking=True
        )
    assert raised.value.reason_code == "UNMEASURED_FINDING_CANNOT_BLOCK"


def test_self_correlation_above_the_platform_limit_is_a_measured_objection() -> None:
    """The one novelty attack that rests on a number the platform publishes and enforces.

    Measured and blocking, and the contrast with crowding is the point: this seat objects where
    there is a limit and argues where there is not.
    """
    findings = attack_novelty(
        NoveltyFacts(
            self_correlation=SELF_CORR_MAX + 0.05,
            distinct_dimensions=("decay",),
            economic_rationale="flow",
        )
    )
    assert [finding.kind for finding in findings] == ["SELF_CORRELATION_EXCEEDS_LIMIT"]
    assert findings[0].measured and findings[0].blocking


def test_a_hypothesis_that_was_already_rejected_is_not_novel() -> None:
    """I3's other use: every attempt counted, including the losers, so the losers can be cited.

    Without the record, the same idea is re-proposed indefinitely — each time looking new, because
    the thing that made it fail was never written down anywhere a seat could read.
    """
    opinion = devils_advocate_opinion(
        NoveltyFacts(
            prior_rejections=("hyp-7 rejected 2026-06-01",),
            distinct_dimensions=("decay",),
            economic_rationale="flow",
        )
    )
    assert opinion.verdict is SeatVerdict.OBJECT


def test_a_proposal_with_no_named_dimension_and_no_mechanism_is_arguable_not_rejected() -> None:
    """Two unmeasured arguments produce `CONCERN`, which is the honest weight for an argument.

    A sweep with no named dimension is a re-run (§7.4) and an unstated mechanism means the novelty
    claim rests on the code being different rather than the idea. Both are worth saying and neither
    is a rule.
    """
    opinion = devils_advocate_opinion(NoveltyFacts())
    assert opinion.verdict is SeatVerdict.CONCERN
    assert {"NO_DISTINCT_DIMENSION", "MECHANISM_UNSTATED"} <= {
        finding.split(":")[0].split()[-1] for finding in opinion.findings
    }


def test_a_saturated_pyramid_bucket_is_a_concern_and_not_a_refusal() -> None:
    """§7.2: three alphas complete a pyramid and credit diminishes past that — it does not vanish.

    A fourth alpha in a full bucket is a choice with a known cost, so the seat states the cost.
    """
    findings = attack_novelty(
        NoveltyFacts(bucket_submitted=4, distinct_dimensions=("decay",), economic_rationale="flow")
    )
    assert [finding.kind for finding in findings] == ["PYRAMID_BUCKET_SATURATED"]
    assert not findings[0].blocking


def test_every_devils_advocate_finding_is_declared() -> None:
    """Same audit as the Prosecutor's: the published list is the list."""
    findings = attack_novelty(
        NoveltyFacts(
            self_correlation=SELF_CORR_MAX + 0.1,
            crowding=100.0,
            prior_rejections=("hyp-1",),
            bucket_submitted=5,
        )
    )
    assert {finding.kind for finding in findings} == set(DEVILS_ADVOCATE_FINDINGS)


# =============================================================================
# §23.1 boundary 1: the seam where a council becomes rows
# =============================================================================

def test_a_council_stores_its_result_and_all_nine_seats_or_neither(store: B8Store) -> None:
    """§23.1's boundary 1 is the whole run, unlike the gate ledger's per-gate boundary.

    A gate chain stored up to its fourth gate is a legible partial state — `missing` names the rest.
    A council with six seat rows is not: §6.2 says nine outcomes or nothing exists, so six rows would
    read as a council that had six opinions with nothing to contradict it.
    """
    assembled = council()
    receipt = record_council(store, assembled, created_at=CREATED_AT)
    assert receipt.written and receipt.seats == 9
    assert receipt.result_id == assembled.result_hash
    view = stored_council(store, receipt.result_id)
    assert view["missing"] == []
    assert set(view["seats"]) == set(SEAT_NAMES)
    assert view["council"]["quorum"] == "ADVISORY_CLEAR"


def test_the_stored_seats_keep_their_derived_ordinals(store: B8Store) -> None:
    """The store's `UNIQUE(result_id, seat_ordinal)` needs the ordinals to be derived, not passed.

    A caller that could number the seats itself could renumber the council by accident, and §8.1's
    disagreement record cites seats by position.
    """
    receipt = record_council(store, council(), created_at=CREATED_AT)
    rows = stored_council(store, receipt.result_id)["rows"]
    assert [row["seat_ordinal"] for row in rows] == list(range(1, 10))
    assert [row["seat_name"] for row in rows] == list(SEAT_NAMES)


def test_the_same_council_stored_twice_collapses_onto_one_row_set(store: B8Store) -> None:
    """§22: idempotent at the *write*, non-idempotent at the deliberation.

    Running the council again is a new run with a new `result_id`, because disagreement across time
    is data about the models. What must not double-count is a retried commit after a crash, and the
    `result_hash` over all nine outcomes is what collapses that.
    """
    assembled = council()
    first = record_council(store, assembled, created_at=CREATED_AT)
    second = record_council(store, assembled, created_at="2026-08-31T09:00:00Z")
    assert first.written and not second.written
    assert first.result_id == second.result_id
    assert len(stored_council(store, first.result_id)["rows"]) == 9


def test_a_second_deliberation_over_the_same_packet_is_a_second_council(store: B8Store) -> None:
    """Two councils, two rows, both kept. The disagreement between them is the finding.

    Collapsed onto one row, a model that answered differently the second time would be invisible —
    and "the same evidence produced a different verdict" is the single most useful thing the record
    can tell a researcher about a provider.
    """
    record_council(store, council(), created_at=CREATED_AT)
    dissenting = record_council(
        store,
        council(explainer=says(SeatVerdict.OBJECT)),
        created_at="2026-08-31T09:00:00Z",
    )
    assert dissenting.written
    assert dissenting.quorum == "DISAGREEMENT"
    assert len(store.councils_for("cand-1")) == 2


def test_the_store_refuses_a_binding_seat_that_names_a_model_even_from_a_hand_built_row(
    store: B8Store,
) -> None:
    """I1 twice: once in the type, once in the column, and this is the column.

    The type stops the outcome being constructed and the `CHECK` stops it being written by anything
    that bypassed the type — a hand-assembled row, a migration, a repair script. Defence in depth is
    warranted here because I1 is the invariant that makes every other advisory claim true.
    """
    row = council_row(council(), created_at=CREATED_AT)
    for seat in row["seats"]:
        if seat["seat_name"] == "defender":
            seat["model_link"] = "openrouter/claude-opus-5"
    with pytest.raises(StoreRefused):
        store.record_council(**row)
    assert store.councils_for("cand-1") == []


def test_an_aborted_council_is_stored_with_no_quorum_at_all(store: B8Store) -> None:
    """§8.1's `CHECK`: `(state = 'ASSEMBLED') = (quorum IS NOT NULL)`.

    The row has to be able to say "this never deliberated", because a council recorded with
    `INCOMPLETE_EVIDENCE` claims a quorum was computed — and the operator reading it goes looking for
    the seat that was inconclusive rather than for the outage.
    """
    aborted = aborted_council(
        candidate_id="cand-1",
        packet_hash=PACKET,
        input_hash="sha256:" + "3" * 64,
        reason="every gateway was cooling",
    )
    receipt = record_council(store, aborted, created_at=CREATED_AT)
    assert receipt.quorum is None
    view = stored_council(store, receipt.result_id)
    assert view["council"]["state"] == "ABORTED"
    assert view["council"]["quorum"] is None
    assert view["failures"] == list(SEAT_NAMES)
    assert view["binding_failures"] == sorted(BINDING_SEATS)


def test_storing_a_council_emits_exactly_one_event_naming_its_state(store: B8Store) -> None:
    """`COUNCIL_ASSEMBLED` or `COUNCIL_ABORTED`, one per run, inside the same transaction.

    Emitted inside the boundary on purpose: an event written after the commit is an event that can
    be missing for a council that exists, and a projection built from the stream would then hold a
    candidate whose deliberation is invisible.
    """
    record_council(store, council(), created_at=CREATED_AT)
    kinds = [row["event_type"] for row in store.events(aggregate_id="cand-1")]
    assert kinds.count("COUNCIL_ASSEMBLED") == 1
    assert "COUNCIL_ABORTED" not in kinds


def test_an_aborted_councils_event_says_aborted_and_carries_no_quorum(store: B8Store) -> None:
    """The stream has to distinguish "never asked" from "asked and could not tell" too.

    A reader of the event stream alone — a projection, an operator dashboard — must reach the same
    conclusion as a reader of the row. One event type per state is what makes that true without the
    reader joining back to `cn_council_result`.
    """
    record_council(
        store,
        aborted_council(
            candidate_id="cand-1",
            packet_hash=PACKET,
            input_hash="sha256:" + "4" * 64,
            reason="the provider pool was empty",
        ),
        created_at=CREATED_AT,
    )
    events = [
        row for row in store.events(aggregate_id="cand-1")
        if row["event_type"] == "COUNCIL_ABORTED"
    ]
    assert len(events) == 1
    payload = json.loads(events[0]["payload_json"])
    assert payload["state"] == "ABORTED"
    assert payload["quorum"] is None


def test_a_council_row_carries_its_hypothesis_version(store: B8Store) -> None:
    """The join back to the hypothesis the packet was frozen for.

    B7 pins a packet to one hypothesis version; a council row that could not name it would be a
    deliberation about a moving target, and the version is what makes "these nine seats read *that*
    hypothesis" checkable a year later.
    """
    receipt = record_council(
        store, council(hypothesis_version_id="hv-7"), created_at=CREATED_AT
    )
    header = stored_council(store, receipt.result_id)["council"]
    assert header["hypothesis_version_id"] == "hv-7"


# ---------------------------------------------------------------------------
# The ledger's row shapes, asserted without a database.
# ---------------------------------------------------------------------------

def test_the_council_row_is_exactly_the_stores_keywords() -> None:
    """The mapping is separated from the write so this test needs no database.

    A row shape checked only through a real insert is a row shape checked by a `sqlite3` error
    message, and the failure arrives naming a column rather than the field that produced it.
    """
    row = council_row(council(), created_at=CREATED_AT)
    accepted = set(inspect.signature(B8Store.record_council).parameters) - {"self"}
    assert set(row) <= accepted
    assert accepted - set(row) == set()


def test_every_stored_seat_field_is_a_plain_value_never_an_enum() -> None:
    """`str()` on an enum member gives `"SeatTier.D"` — a string every `CHECK` rejects.

    `as_row` renders the values once, in one place. The alternative is each writer remembering
    `.value`, and the one that forgets produces a row the database refuses inside a transaction far
    from the mistake.
    """
    for row in seat_rows(council()):
        for field_name, value in row.items():
            assert not isinstance(value, Enum), f"{field_name} is still an enum"
            assert isinstance(value, (str, int, type(None))), field_name


def test_a_council_built_without_its_constructor_cannot_be_stored(store: B8Store) -> None:
    """A blank `result_id` is refused before the store is touched.

    `CouncilResult.__post_init__` derives the id from the result hash, so a blank one here means
    something bypassed `__init__` — and an empty id satisfies the `TEXT` column while colliding with
    every other council stored the same way.
    """
    broken = council()
    object.__setattr__(broken, "result_id", "")
    with pytest.raises(ValueError, match="result id"):
        record_council(store, broken, created_at=CREATED_AT)
    assert store.councils_for("cand-1") == []


def test_the_summary_carries_no_number_that_could_be_read_as_a_confidence() -> None:
    """§2.4: agreement is not truth, and a summary is where that is easiest to violate.

    No score, no ratio, no seat count over nine. "67% of seats agreed" in a UI is read as a
    confidence by everyone who sees it, and the number would then be cited by people who never saw
    the seats.
    """
    summary = council_summary(council())
    numeric = {
        key: value for key, value in summary.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }
    assert numeric == {}
    assert set(summary) >= {"quorum", "consensus", "advises_proceed", "objections"}


# ---------------------------------------------------------------------------
# §16.1 and §16.2: what the package must not contain. Structural, because behaviour can be
# restored by a refactor and structure cannot be restored by accident.
# ---------------------------------------------------------------------------

COUNCIL_DIR = pathlib.Path(__file__).resolve().parents[1] / "core" / "council"


def _council_sources() -> dict[str, str]:
    return {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(COUNCIL_DIR.glob("*.py"))
    }


def test_the_packages_public_surface_reaches_no_writer() -> None:
    """`from core.council import *` cannot reach a database.

    Naming `council_ledger` in an import line is the point: a reviewer reading the diff sees the one
    line that can persist a council. The alternative — a `record()` method on `CouncilResult` — puts
    a write one attribute away from every read.
    """
    import core.council as package

    assert "council_ledger" not in package.__all__
    assert not hasattr(package, "record_council")
    assert not any("ledger" in name.lower() for name in package.__all__)


@pytest.mark.parametrize("forbidden", ["approve", "submit", "score"])
def test_the_council_exports_no_verb_that_would_bind_anything(forbidden: str) -> None:
    """§16.1: the council decides nothing. Three words say otherwise, so none of them appear.

    `approve` is I4's word and belongs to a human. `submit` is I2's and belongs to the Quartermaster.
    `score` is the one that would turn nine opinions into a number somebody sorts on.
    """
    import core.council as package

    assert not any(forbidden in name.lower() for name in package.__all__)
    for name, source in _council_sources().items():
        if name == "__init__.py":
            continue
        tree = ast.parse(source)
        defined = [
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        assert not [n for n in defined if forbidden in n.lower()], f"{name} defines a {forbidden}"


def test_no_module_in_the_package_reads_a_clock_of_its_own() -> None:
    """§23.2: the deadline arrives as a parameter and `monotonic` is injected.

    A module that read `time.time()` would make the barrier untestable, and the barrier is where the
    ordering bugs live. `orchestrator.py` imports `monotonic` as a *default argument* — that is the
    single allowed reference, and it is allowed because a caller can replace it.

    Asserted over the syntax tree rather than the text, so the module docstrings may go on
    explaining the injected clock without tripping the check that enforces it.
    """
    for name, source in _council_sources().items():
        tree = ast.parse(source)
        called = {
            ast.unparse(node.func)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute))
        }
        wall_clock = {
            "time.time", "time.monotonic", "time.perf_counter", "time.time_ns",
            "datetime.now", "datetime.utcnow", "datetime.datetime.now",
            "datetime.datetime.utcnow", "utcnow", "now",
        }
        assert not (called & wall_clock), name
        clocks = {"time", "datetime", "monotonic", "perf_counter", "time_ns", "clock_gettime"}
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
                imported |= {alias.name for alias in node.names}
        if name == "orchestrator.py":
            assert "monotonic" in imported  # the injectable default, and only there
        else:
            assert not (imported & clocks), name


def test_the_council_imports_no_worldquant_client_and_no_submission_path() -> None:
    """§16.2 checks the council by its import graph, so the import graph is what this asserts.

    I2 says nothing reaches WorldQuant except through the Quartermaster. A council that could import
    a client is a council one edit away from asking the platform a question mid-deliberation — and
    the answer would land inside a frozen packet's evidence.

    An allow-list rather than a deny-list, because a deny-list only forbids the module somebody
    already thought of. Everything here is a constant table or a pure function; not one of the five
    can perform I/O, which is the property that makes the list safe to grow.
    """
    allowed_upward = {
        "..b8_hash",                  # canonical JSON and the tagged digest
        "..worldquant.thresholds",    # published platform limits, as constants
        "..compliance.policy_gate",   # `CANONICAL_LOOKBACKS`, so §2.3's roundness has one source
        "..security.redaction",       # I7's door, on the way out of a seat
        "..b8_errors",                # the base refusal
        "..b8_store",                 # `TYPE_CHECKING` only, in the ledger
    }
    for name, source in _council_sources().items():
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.ImportFrom) or not node.level:
                continue
            module = "." * node.level + (node.module or "")
            if module.startswith(".") and not module.startswith(".."):
                continue  # inside the package
            assert module in allowed_upward, f"{name} imports {module}"


def test_every_seat_has_a_purpose_recorded_in_the_table() -> None:
    """§2.2's table is the source, and a seat with no stated purpose is a seat nobody can retire.

    The purposes are prose, so nothing asserts their content — only that each of the nine has one.
    A seat whose reason for existing was never written down survives every review by default.
    """
    assert all(seat.purpose.strip() for seat in SEATS)
    assert len({seat.purpose for seat in SEATS}) == 9


def test_the_adversarial_seats_are_the_two_named_in_the_spec_and_neither_binds() -> None:
    """§2.2: the Prosecutor and the Devil's Advocate argue one side, so neither may bind.

    `Seat.__post_init__` refuses `adversarial and binding`, and this pins the membership as well —
    a third seat quietly marked adversarial would drop out of the opinion count, and the quorum
    would get thinner without any row saying so.
    """
    assert ADVERSARIAL_SEATS == ("devils_advocate", "prosecutor")
    assert not any(seat_for(name).binding for name in ADVERSARIAL_SEATS)
    assert set(ADVERSARIAL_SEATS).isdisjoint(BINDING_SEATS)
