"""What a seat may say and what a council may conclude, as types that refuse the wrong shapes.

Three refusals are built into the dataclasses here rather than checked by callers, because each
one is a state that reads as approval if it survives construction:

- **A completed seat with no verdict.** §6.1: an outcome cannot be simultaneously complete and
  empty. Left legal, a seat whose parsing failed halfway would be stored as `COMPLETED` with a
  `NULL` verdict, and a reader counting objections would count it as not objecting.
- **A binding seat that names an answering model.** Invariant I1, in the type system. The store
  has the same `CHECK`, and both exist on purpose: the type stops it being *constructed*, the
  `CHECK` stops it being *written* by anything that bypassed the type.
- **A council with any number of seats other than nine.** §6.2's `len(outcomes) == 9`. A missing
  seat is a `SeatOutcome` with `status="FAILED"`, never an absence — an omitted seat becomes an
  implicit "no objection", and an implicit no-objection is how a provider outage becomes an
  approval.

There is no `score`, no `confidence` and no `approved` field on `CouncilResult`. The council does
not approve; the gates do. A confidence number would be read as one, and the only honest number
here is the one the statistics produce two modules away.

Pure: no clock, no provider, no network, no randomness. Every timestamp and every hash arrives as
a parameter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Protocol, runtime_checkable

from ..b8_hash import digest
from .errors import CouncilContractViolation

__all__ = [
    "ADVERSARIAL_SEATS",
    "BINDING_SEATS",
    "CouncilResult",
    "CouncilState",
    "FrozenPacket",
    "POSITIONS",
    "Position",
    "QuorumVerdict",
    "SEATS",
    "SEAT_NAMES",
    "SEAT_ORDINALS",
    "Seat",
    "SeatOutcome",
    "SeatStatus",
    "SeatTier",
    "SeatVerdict",
    "council_result_hash",
    "seat_for",
]


class SeatTier(str, Enum):
    """The four tiers §6.1 allows, and the store's `CHECK` mirrors.

    Several seats in `B8.md` §2.2 are listed with two tiers — "D + S narration", "S + local". The
    stored tier is the one that *decides*: for a binding seat that is its deterministic tier, and
    the strong model attached to it produces prose, not a verdict. Tier is what I1 is checked
    against, so recording the narration tier would make a deterministic seat look like a model one.
    """

    C = "C"
    D = "D"
    S = "S"
    LOCAL = "LOCAL"


class SeatStatus(str, Enum):
    """§6.1's four. `FAILED` and `TIMEOUT` are outcomes with rows, not omissions."""

    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    SKIPPED_DISABLED = "SKIPPED_DISABLED"


class SeatVerdict(str, Enum):
    """What a seat that completed is allowed to have concluded.

    `UNDECIDED` is the load-bearing member. It means "I read the packet and it does not settle the
    question" — which is a different fact from `FAILED` ("I could not read it") and from `CONCERN`
    ("I read it and I am worried"). Without it, a seat with nothing conclusive to say has to pick
    one of the other three, and the one it picks becomes evidence it never had.

    There is deliberately no `APPROVE`. The strongest thing a seat can say is `SUPPORT`, because
    approval is a human act (I4) and a vocabulary that contained the word would eventually have
    something read it as one.
    """

    SUPPORT = "SUPPORT"
    CONCERN = "CONCERN"
    OBJECT = "OBJECT"
    UNDECIDED = "UNDECIDED"


class Position(str, Enum):
    """Which way a verdict leans, for disagreement detection only.

    Separate from `SeatVerdict` so that "is this disagreement" is answered by a lookup table a
    test can read in one line, rather than by a chain of comparisons that each look reasonable.
    """

    FOR = "FOR"
    AGAINST = "AGAINST"
    NEITHER = "NEITHER"


#: `CONCERN` is `NEITHER` and not `AGAINST`. A concern is a thing to look at, and treating it as
#: opposition would make almost every council a `DISAGREEMENT` — at which point the flag stops
#: meaning anything and the escalation it triggers gets switched off by whoever is on call.
POSITIONS: Mapping[SeatVerdict, Position] = {
    SeatVerdict.SUPPORT: Position.FOR,
    SeatVerdict.CONCERN: Position.NEITHER,
    SeatVerdict.OBJECT: Position.AGAINST,
    SeatVerdict.UNDECIDED: Position.NEITHER,
}


class CouncilState(str, Enum):
    """§8.1's four states, matching the store's `COUNCIL_STATES`."""

    DISPATCHED = "DISPATCHED"
    COLLECTED = "COLLECTED"
    ASSEMBLED = "ASSEMBLED"
    ABORTED = "ABORTED"


class QuorumVerdict(str, Enum):
    """§6.2's three. `ADVISORY_CLEAR` is the most positive thing a council can produce.

    It is not `APPROVED` and not `PASS`, because §2.4's "agreement is not truth" has to be visible
    in the type a caller switches on. Two models sharing a training bias agree confidently and
    wrongly; the binding gate is always the statistics.
    """

    INCOMPLETE_EVIDENCE = "INCOMPLETE_EVIDENCE"
    DISAGREEMENT = "DISAGREEMENT"
    ADVISORY_CLEAR = "ADVISORY_CLEAR"


@runtime_checkable
class FrozenPacket(Protocol):
    """What the council needs from an evidence packet: its identity and its hash.

    A `Protocol` and not an import of B7's `EvidencePacket`, for two reasons. Structurally, the
    council reads a hash and hands the object to seats — nothing else — so a narrower type says
    more about the coupling than a wide one would. Practically, B7's packet type lives in a module
    that pulls the simulation chain, and §16.2 checks B8's council by its import graph.

    B7's real `EvidencePacket` satisfies this, which is the point: the narrow type is not a
    parallel type, it is the part of the real one this package is allowed to touch.
    """

    packet_hash: str


@dataclass(frozen=True)
class Seat:
    """One seat's fixed properties — who it is, not what it said.

    ``adversarial`` is the field that is not in `B8.md` §2.2's table and has to exist anyway. The
    Prosecutor's function is to argue the strongest case for rejection and the Devil's Advocate's
    is to attack novelty; both are *supposed* to object. Counting their objection as disagreement
    would make every council disagree, and a flag that is always on is a flag nobody reads. Their
    output is evidence for the humans and the other seats, not a vote against them.

    ``deterministic`` and ``binding`` move together by rule, not by coincidence: §2.2's "nine
    seats, four binding, and every binding one is deterministic" is invariant I1, and
    `__post_init__` refuses the combination that would break it.
    """

    name: str
    display_name: str
    tier: SeatTier
    binding: bool
    deterministic: bool
    adversarial: bool = False
    purpose: str = ""

    def __post_init__(self) -> None:
        if self.binding and not self.deterministic:
            raise CouncilContractViolation(
                "a binding seat must be deterministic (I1)",
                reason_code="BINDING_SEAT_NOT_DETERMINISTIC",
                seat=self.name,
            )
        if self.adversarial and self.binding:
            raise CouncilContractViolation(
                "an adversarial seat argues a case and may not also decide",
                reason_code="ADVERSARIAL_SEAT_BINDING",
                seat=self.name,
            )


#: The nine seats of `B8.md` §2.2, in canonical (alphabetical by `name`) order.
#:
#: Ordered alphabetically and not by importance, because the order is what `seat_ordinal` is
#: derived from and what makes `result_hash` stable across runs (§5.1 rule 4). An order that
#: encoded importance would change the day someone re-ranked the seats, and every historical
#: `result_hash` would stop reproducing.
SEATS: tuple[Seat, ...] = (
    Seat(
        name="critic",
        display_name="Critic",
        tier=SeatTier.C,
        binding=False,
        deterministic=False,
        purpose="cheap pre-simulation screen",
    ),
    Seat(
        name="defender",
        display_name="Defender",
        tier=SeatTier.D,
        binding=True,
        deterministic=True,
        purpose="the numerical case for the candidate; binding at G2",
    ),
    Seat(
        name="devils_advocate",
        display_name="Devil's Advocate",
        tier=SeatTier.S,
        binding=False,
        deterministic=False,
        adversarial=True,
        purpose="pre-simulation novelty and crowding attack",
    ),
    Seat(
        name="experiment_statistician",
        display_name="Experiment Statistician",
        tier=SeatTier.D,
        binding=True,
        deterministic=True,
        purpose="interpretability of the experiment as run (B5)",
    ),
    Seat(
        name="explainer",
        display_name="Explainer",
        tier=SeatTier.S,
        binding=False,
        deterministic=False,
        purpose="economic mechanism, grounded in retrieved evidence",
    ),
    Seat(
        name="family_historian",
        display_name="Family Historian",
        tier=SeatTier.D,
        binding=True,
        deterministic=True,
        purpose="selection adjustment across the family (B5)",
    ),
    Seat(
        name="prosecutor",
        display_name="Prosecutor",
        tier=SeatTier.S,
        binding=False,
        deterministic=False,
        adversarial=True,
        purpose="the strongest case for rejection from the same evidence",
    ),
    Seat(
        name="second_opinion",
        display_name="Second Opinion",
        tier=SeatTier.S,
        binding=False,
        deterministic=False,
        purpose="independent providers, so agreement is not one model twice",
    ),
    Seat(
        name="skeptic",
        display_name="Skeptic",
        tier=SeatTier.D,
        binding=True,
        deterministic=True,
        purpose="perturbation evidence; binding when the edge collapses",
    ),
)

SEAT_NAMES: tuple[str, ...] = tuple(seat.name for seat in SEATS)

#: `seat_ordinal` is 1-based and derived, never passed in. The store's
#: `UNIQUE(result_id, seat_ordinal)` then makes two seats claiming one position impossible, and
#: a caller cannot renumber the council by accident.
SEAT_ORDINALS: Mapping[str, int] = {seat.name: index for index, seat in enumerate(SEATS, 1)}

BINDING_SEATS: tuple[str, ...] = tuple(seat.name for seat in SEATS if seat.binding)

ADVERSARIAL_SEATS: tuple[str, ...] = tuple(seat.name for seat in SEATS if seat.adversarial)


def seat_for(name: str) -> Seat:
    """The seat with this name, or a refusal naming what is available.

    A `KeyError` would be caught by something generic and logged as a glitch. An unknown seat name
    means a caller has invented a tenth seat, and §6.2's nine is a property of the council, so it
    is worth a typed refusal that says so.
    """
    for seat in SEATS:
        if seat.name == name:
            return seat
    raise CouncilContractViolation(
        "no such seat",
        reason_code="SEAT_UNKNOWN",
        seat=str(name),
        known=", ".join(SEAT_NAMES),
    )


@dataclass(frozen=True)
class SeatOutcome:
    """§6.1: what one seat produced, including when it produced nothing.

    ``model_link`` is the chain link that actually answered, not the gateway that was asked
    (`FOUNDATION.md` 8.4). Reproducibility needs the former — "openrouter" does not identify what
    wrote the words — and the latter is routing noise that changes with load.
    """

    seat_name: str
    tier: SeatTier
    binding: bool
    status: SeatStatus
    packet_hash: str
    verdict: SeatVerdict | None = None
    model_link: str | None = None
    reason: str | None = None
    findings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        completed = self.status is SeatStatus.COMPLETED
        if completed and self.verdict is None:
            raise CouncilContractViolation(
                "a completed seat has a verdict; an outcome cannot be complete and empty",
                reason_code="COMPLETED_WITHOUT_VERDICT",
                seat=self.seat_name,
            )
        if not completed and self.verdict is not None:
            raise CouncilContractViolation(
                "a seat that did not complete has no verdict to report",
                reason_code="VERDICT_WITHOUT_COMPLETION",
                seat=self.seat_name,
                status=self.status.value,
            )
        if not completed and not str(self.reason or "").strip():
            raise CouncilContractViolation(
                "a seat that did not complete must say why, or its silence reads as agreement",
                reason_code="SILENT_FAILURE",
                seat=self.seat_name,
                status=self.status.value,
            )
        if self.binding and self.model_link is not None:
            raise CouncilContractViolation(
                "a binding seat may not name an answering model (I1)",
                reason_code="BINDING_SEAT_NAMED_A_MODEL",
                seat=self.seat_name,
            )

    @property
    def ordinal(self) -> int:
        return SEAT_ORDINALS[self.seat_name]

    @property
    def position(self) -> Position:
        """Which way this outcome leans. `NEITHER` when it never reached a verdict.

        A seat that failed leans no way at all — that is what `INCOMPLETE_EVIDENCE` is for, and
        letting a failure lean `FOR` by default is precisely the implicit no-objection §5.1 rule 3
        exists to prevent.
        """
        if self.verdict is None:
            return Position.NEITHER
        return POSITIONS[self.verdict]

    def as_row(self) -> dict[str, Any]:
        """The store's seat mapping. Enum members become their values here, once.

        Rendered here rather than at the call site because `str()` on an enum member gives
        `"SeatTier.D"`, which satisfies a `TEXT` column and fails every `CHECK` that lists the
        real spellings — and it fails at write time, in a transaction, far from the mistake.
        """
        return {
            "seat_name": self.seat_name,
            "seat_ordinal": self.ordinal,
            "tier": self.tier.value,
            "binding": bool(self.binding),
            "status": self.status.value,
            "verdict": None if self.verdict is None else self.verdict.value,
            "packet_hash": self.packet_hash,
            "model_link": self.model_link,
            "reason": self.reason,
        }


def council_result_hash(
    *,
    candidate_id: str,
    packet_hash: str,
    input_hash: str,
    outcomes: tuple[SeatOutcome, ...],
    quorum: QuorumVerdict | None,
    disagreement: tuple[str, ...],
) -> str:
    """§6.2's `result_hash`, over the canonically ordered outcomes.

    Covers every seat's status and verdict, not just the quorum. Two councils that reached
    `ADVISORY_CLEAR` with different seats failing are different events, and a hash over the quorum
    alone would call them the same run — which is exactly the difference a reviewer asking "did the
    Skeptic actually run this time" needs to see.

    ``model_link`` is included. The same packet reviewed by two different chain links is two
    reviews; a hash that ignored the link would make swapping the model invisible in the record.
    """
    return digest(
        {
            "candidate_id": candidate_id,
            "packet_hash": packet_hash,
            "input_hash": input_hash,
            "quorum": None if quorum is None else quorum.value,
            "disagreement": list(disagreement),
            "outcomes": [
                {
                    "seat_name": outcome.seat_name,
                    "seat_ordinal": outcome.ordinal,
                    "tier": outcome.tier.value,
                    "binding": bool(outcome.binding),
                    "status": outcome.status.value,
                    "verdict": None if outcome.verdict is None else outcome.verdict.value,
                    "model_link": outcome.model_link,
                    "reason": outcome.reason,
                    "findings": list(outcome.findings),
                }
                for outcome in outcomes
            ],
        }
    )


@dataclass(frozen=True)
class CouncilResult:
    """§6.2: nine outcomes, a quorum, and the hash that identifies the run.

    ``state`` is `ASSEMBLED` for a council that produced a quorum and `ABORTED` for one that did
    not. The store enforces `(state = 'ASSEMBLED') = (quorum IS NOT NULL)` and this class enforces
    the same equivalence, so a reader can never infer `INCOMPLETE_EVIDENCE` from a missing quorum —
    that inference is the one §8.1 forbids, because "no quorum recorded" and "the evidence was
    incomplete" call for different responses.
    """

    candidate_id: str
    packet_hash: str
    input_hash: str
    outcomes: tuple[SeatOutcome, ...]
    quorum: QuorumVerdict | None = None
    disagreement: tuple[str, ...] = ()
    state: CouncilState = CouncilState.ASSEMBLED
    result_id: str = ""
    hypothesis_version_id: str | None = None
    metadata: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.outcomes) != len(SEATS):
            raise CouncilContractViolation(
                f"a council is {len(SEATS)} seats; a missing seat is an outcome, not an absence",
                reason_code="SEAT_COUNT_WRONG",
                seats=str(len(self.outcomes)),
            )
        names = [outcome.seat_name for outcome in self.outcomes]
        if names != sorted(names):
            raise CouncilContractViolation(
                "outcomes must be canonically ordered by seat name, or result_hash is unstable",
                reason_code="SEATS_UNORDERED",
                seats=", ".join(names),
            )
        if set(names) != set(SEAT_NAMES):
            raise CouncilContractViolation(
                "the nine seats are fixed; this council has a different set",
                reason_code="SEAT_SET_WRONG",
                seats=", ".join(names),
            )
        if (self.state is CouncilState.ASSEMBLED) != (self.quorum is not None):
            raise CouncilContractViolation(
                "an assembled council has a quorum and an aborted one has none",
                reason_code="STATE_QUORUM_MISMATCH",
                state=self.state.value,
            )
        if not self.result_id:
            object.__setattr__(self, "result_id", self.result_hash)

    @property
    def result_hash(self) -> str:
        return council_result_hash(
            candidate_id=self.candidate_id,
            packet_hash=self.packet_hash,
            input_hash=self.input_hash,
            outcomes=self.outcomes,
            quorum=self.quorum,
            disagreement=tuple(self.disagreement),
        )

    def outcome(self, seat_name: str) -> SeatOutcome:
        for outcome in self.outcomes:
            if outcome.seat_name == seat_name:
                return outcome
        raise CouncilContractViolation(
            "no outcome for that seat", reason_code="SEAT_UNKNOWN", seat=str(seat_name)
        )

    @property
    def completed(self) -> tuple[SeatOutcome, ...]:
        return tuple(
            outcome for outcome in self.outcomes if outcome.status is SeatStatus.COMPLETED
        )

    @property
    def binding_outcomes(self) -> tuple[SeatOutcome, ...]:
        return tuple(outcome for outcome in self.outcomes if outcome.binding)

    @property
    def failed(self) -> tuple[SeatOutcome, ...]:
        """Every seat that did not complete, for any reason including being disabled.

        `SKIPPED_DISABLED` is in here with `FAILED` and `TIMEOUT` deliberately. A seat that was
        switched off contributed no evidence, and the quorum rules care about evidence rather than
        about whose fault the absence was.
        """
        return tuple(
            outcome for outcome in self.outcomes if outcome.status is not SeatStatus.COMPLETED
        )
