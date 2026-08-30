"""§5.2's quorum table, as a pure reduction over nine outcomes.

Three refusals live here, and each one is a thing this module deliberately cannot do:

**No arithmetic.** There is no count divided by a total, no score, no weighted vote. Nine seats do
not have a numerical opinion, and any reduction that produced one would be read as a confidence.
`tests/test_b8_council.py` walks this module's syntax tree and fails on a division or a call to
anything in the statistics vocabulary, because the check has to survive someone adding "just a
ratio for the dashboard" six months from now.

**No agreement-as-proof.** §2.4: two strong models sharing a pretraining bias agree, fluently and
wrongly. `ADVISORY_CLEAR` is therefore named for what it is — the council settled — and the word
`APPROVED` appears nowhere, because the binding evidence is the deterministic gate chain and the
approval is a human's (I4).

**No optimism on failure.** A provider outage, a timeout, a disabled key: every one of those routes
to `INCOMPLETE_EVIDENCE`. The failure mode this prevents is the one that costs money — nine seats
where four never answered, read as "nobody objected".

`ADVISORY_CLEAR` says the council reached one position, not that the position was favourable. The
direction is `QuorumReport.consensus`, and `advises_proceed` is the only property that answers "did
they settle *in favour*". A caller that switches on the verdict alone and treats `ADVISORY_CLEAR`
as good has written the bug this docstring exists to name: a council unanimously rejecting a
candidate is every bit as settled as one unanimously supporting it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .contracts import (
    ADVERSARIAL_SEATS,
    CouncilResult,
    CouncilState,
    Position,
    QuorumVerdict,
    SeatOutcome,
    SeatStatus,
    SeatVerdict,
)
from .errors import CouncilNotAssembled, QuorumUndecidable

__all__ = [
    "MINIMUM_MODEL_OPINIONS",
    "QuorumReport",
    "check_quorum",
    "quorum_report",
    "stored_quorum",
    "took_a_side",
]

#: §5.2 row 3. Two, because one opinion is a single model's habit and the Second Opinion seat exists
#: precisely so that agreement can be agreement *between providers*. A floor of one would let a
#: council clear a candidate on the strength of the seat that happened to answer first.
MINIMUM_MODEL_OPINIONS = 2


def took_a_side(outcome: SeatOutcome) -> bool:
    """Whether this outcome expresses a position rather than an absence of one.

    `UNDECIDED` and `CONCERN` are both `NEITHER`, so neither one counts toward the opinion floor.
    That is the point of having the third verdict at all: a seat that read the packet and found it
    inconclusive has said something true and useful, and counting it as support would convert
    "I cannot tell" into "I am satisfied" — which is the specific laundering §2.4 warns about.
    """
    return outcome.status is SeatStatus.COMPLETED and outcome.position is not Position.NEITHER


@dataclass(frozen=True)
class QuorumReport:
    """The verdict plus everything a human needs to see why it came out that way.

    `check_quorum` returns the bare verdict because §9.1 specifies that signature, and this exists
    because the bare verdict is not enough to act on. `INCOMPLETE_EVIDENCE` with
    `missing_deterministic == ("skeptic",)` is a retry; the same verdict with
    `opinions_counted == 1` is a provider problem. Collapsing both into one enum member would make
    the operator open the seat rows every time, and the summary they actually read is this one.
    """

    verdict: QuorumVerdict
    consensus: Position = Position.NEITHER
    disagreement: tuple[str, ...] = ()
    objections: tuple[str, ...] = ()
    opinions_counted: int = 0
    missing_deterministic: tuple[str, ...] = ()
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def advises_proceed(self) -> bool:
        """The council settled, and it settled in favour.

        Still advisory, still not approval. This property exists so that no caller has to write
        `verdict is ADVISORY_CLEAR` and be wrong about it in the unanimous-rejection case.
        """
        return self.verdict is QuorumVerdict.ADVISORY_CLEAR and self.consensus is Position.FOR

    @property
    def escalates(self) -> bool:
        """§5.2 row 4: a disagreement goes to a human, always.

        Not "may go" and not "goes if the researcher has time". The council has no mechanism for
        resolving a disagreement between seats, and inventing one — a tie-break, a majority, a
        tier ranking — is how a model acquires the veto invariant I1 denies it.
        """
        return self.verdict is QuorumVerdict.DISAGREEMENT


def quorum_report(result: CouncilResult) -> QuorumReport:
    """§5.2's table, evaluated top to bottom. The first row that matches wins.

    The order is the table's order and it is load-bearing. A council with a failed binding seat
    *and* a disagreement among the seats that did answer is `INCOMPLETE_EVIDENCE`, not
    `DISAGREEMENT`: the disagreement might well be resolved by the evidence the failed seat was
    going to supply, and escalating it now spends a human's attention on a question that has not
    finished being asked.

    ``all_deterministic_present`` from §5.2 row 1 is derived here rather than passed in, because a
    deterministic seat cannot complete without its inputs — B5's selection adjustment either
    computed or it did not. Deriving it keeps the signature pure (§9.1) and removes the parameter a
    caller could pass `True` to in order to get past a missing input.
    """
    reasons: list[str] = []

    absent_deterministic = tuple(
        outcome.seat_name
        for outcome in result.binding_outcomes
        if outcome.status is not SeatStatus.COMPLETED
    )
    objections = tuple(
        outcome.seat_name
        for outcome in result.outcomes
        if outcome.verdict is SeatVerdict.OBJECT
    )

    if absent_deterministic:
        reasons.append(
            "deterministic evidence is missing from: " + ", ".join(absent_deterministic)
        )
        return QuorumReport(
            verdict=QuorumVerdict.INCOMPLETE_EVIDENCE,
            objections=objections,
            missing_deterministic=absent_deterministic,
            reasons=tuple(reasons),
        )

    undecided_binding = tuple(
        outcome.seat_name for outcome in result.binding_outcomes if not took_a_side(outcome)
    )
    if undecided_binding:
        # A binding seat that completed and reached no position is not a neutral vote — it is
        # deterministic evidence that failed to settle. §5.2 row 1 covers the seat that did not
        # run; this covers the one that ran and came back empty, which the table does not name and
        # which reads identically from a distance.
        reasons.append(
            "a binding seat reached no position: " + ", ".join(undecided_binding)
        )
        return QuorumReport(
            verdict=QuorumVerdict.INCOMPLETE_EVIDENCE,
            objections=objections,
            missing_deterministic=undecided_binding,
            reasons=tuple(reasons),
        )

    opinions = tuple(
        outcome
        for outcome in result.outcomes
        if took_a_side(outcome) and not outcome.binding and not _is_adversarial(outcome)
    )
    opinion_count = len(opinions)
    if opinion_count < MINIMUM_MODEL_OPINIONS:
        reasons.append(
            f"{opinion_count} model opinion(s); §5.2 requires {MINIMUM_MODEL_OPINIONS}"
        )
        return QuorumReport(
            verdict=QuorumVerdict.INCOMPLETE_EVIDENCE,
            objections=objections,
            opinions_counted=opinion_count,
            reasons=tuple(reasons),
        )

    counted = tuple(
        outcome
        for outcome in result.outcomes
        if took_a_side(outcome) and not _is_adversarial(outcome)
    )
    positions = {outcome.position for outcome in counted}
    if Position.FOR in positions and Position.AGAINST in positions:
        disagreement = tuple(
            f"{outcome.seat_name}={outcome.position.value}" for outcome in counted
        )
        reasons.append("seats took opposing positions")
        return QuorumReport(
            verdict=QuorumVerdict.DISAGREEMENT,
            disagreement=disagreement,
            objections=objections,
            opinions_counted=opinion_count,
            reasons=tuple(reasons),
        )

    if positions == {Position.FOR}:
        consensus = Position.FOR
    elif positions == {Position.AGAINST}:
        consensus = Position.AGAINST
    else:
        # Unreachable by construction: `counted` only holds seats that took a side, so `positions`
        # is a non-empty subset of {FOR, AGAINST} and the two mixed and pure cases above are
        # exhaustive. Raised rather than defaulted anyway, because the default a hurried edit would
        # reach for is `Position.FOR`, and that turns a shape nobody anticipated into an
        # endorsement.
        raise QuorumUndecidable(
            "the seat positions do not resolve to a consensus",
            reason_code="QUORUM_UNDECIDABLE",
            candidate_id=result.candidate_id,
            positions=", ".join(sorted(item.value for item in positions)),
        )

    reasons.append(
        "every non-adversarial seat that took a position agrees: " + consensus.value
    )
    return QuorumReport(
        verdict=QuorumVerdict.ADVISORY_CLEAR,
        consensus=consensus,
        objections=objections,
        opinions_counted=opinion_count,
        reasons=tuple(reasons),
    )


def check_quorum(result: CouncilResult) -> QuorumVerdict:
    """§9.1's signature: one `CouncilResult` in, one of three verdicts out, no side effects.

    Kept as a thin wrapper over `quorum_report` so there is exactly one implementation of the
    table. Two implementations — one "quick" and one "detailed" — would agree until the day the
    table changed, and the quick one is the one every caller uses.
    """
    return quorum_report(result).verdict


def stored_quorum(result: CouncilResult) -> str | None:
    """The value the store's `quorum` column takes for this council.

    `None` for an aborted council, because §8.1's `CHECK` is
    `(state = 'ASSEMBLED') = (quorum IS NOT NULL)` and an aborted run that carried a quorum anyway
    would be asserting a conclusion it never reached.
    """
    if result.state is not CouncilState.ASSEMBLED:
        return None
    if result.quorum is None:
        raise CouncilNotAssembled(
            "an assembled council with no quorum cannot be stored",
            reason_code="COUNCIL_NOT_ASSEMBLED",
            candidate_id=result.candidate_id,
        )
    return result.quorum.value


def _is_adversarial(outcome: SeatOutcome) -> bool:
    """Whether this seat's objection is its job rather than its finding.

    The Prosecutor is instructed to build the strongest available case for rejection and the
    Devil's Advocate to attack the novelty claim. Both are supposed to come back `OBJECT`. Counting
    that as a dissenting position would make `DISAGREEMENT` the verdict of nearly every council,
    and a flag that fires every time is one an operator switches off — at which point the real
    disagreements stop being escalated too.

    Their output is not discarded: `objections` carries it, the ledger stores their findings, and
    the human reads them. What they do not get is a vote.
    """
    return outcome.seat_name in ADVERSARIAL_SEATS
