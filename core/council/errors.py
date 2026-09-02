"""What the council refuses, as types.

The council's job is to gather nine opinions and hand them to a human. Almost every way that job
can go wrong looks, from the outside, like it went right — nine seats where one silently returned
nothing, a quorum computed from six opinions instead of nine, a review of a packet that is not the
packet the caller thinks it reviewed. None of those raise on their own. Each one needs a function
that refuses.

- `PacketHashMismatch` — §5.1 rule 1. The council is handed a packet *and* a hash and checks that
  they agree; it never recomputes the hash from the packet, because a recomputation always agrees
  with itself and would turn the check into a no-op. The failure it prevents is a council whose
  verdicts are filed against evidence nobody reviewed.
- `CouncilContractViolation` — the shape refusals in `contracts.py`: a completed seat with no
  verdict, a binding seat naming a model (I1), a council with eight outcomes. Raised at
  construction so an ill-formed result cannot reach a reader that would summarise it.
- `QuorumUndecidable` — raised by the reducer when asked to resolve something policy does not
  cover. §2.4's "agreement is not truth" means the reducer's answer is always one of three named
  verdicts; a fourth case must stop, not be folded into the nearest one.
- `SeatCannotBeSkipped` — the four binding seats are deterministic and always run. A caller asking
  to skip one is asking for a council that cannot reach `ADVISORY_CLEAR`, and the honest answer is
  a refusal at the ask rather than an `INCOMPLETE_EVIDENCE` an hour later.
- `CouncilNotAssembled` — a caller reading a quorum off a council that aborted. `ABORTED` and
  `INCOMPLETE_EVIDENCE` are different facts (§8.1) and the type system is where the difference is
  kept.
- `PacketDisagreement` — the nine seats did not all read the same packet (§31 E-4). Derived from
  `PacketHashMismatch` because it is the same fault discovered later and at greater cost.
- `SeatObservationRefused` and `SeatIsolationViolated` — `seat_isolation.py`'s two halves: one seat
  caught reaching for another's result, and a plan whose seats share state before either of them
  reaches for anything.

All derive from `B8Error`, so a seam catching B8's refusals catches these and every one scrubs its
message and details in the constructor (I7). A provider's error text is exactly the sort of string
that carries a key fragment, and a failed seat's `reason` is assembled from it.
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "CouncilContractViolation",
    "CouncilError",
    "CouncilNotAssembled",
    "PacketDisagreement",
    "PacketHashMismatch",
    "QuorumUndecidable",
    "SeatCannotBeSkipped",
    "SeatIsolationViolated",
    "SeatObservationRefused",
]


class CouncilError(B8Error):
    """Base for everything the council refuses.

    Separate from `GateError` and `JudgeError` even though all three are `B8Error`s: an operator
    reading "the council could not assemble" and "a gate could not be evaluated" is looking at two
    different incidents, and a single `except` that reported both under one heading would hide
    whichever is rarer.
    """

    code = "COUNCIL_ERROR"


class PacketHashMismatch(CouncilError):
    """§5.1 rule 1: the packet handed in is not the packet the caller claims to have frozen.

    Carries both hashes, because "hash mismatch" is unactionable and the pair tells a reader
    immediately whether they passed the wrong packet or the wrong hash — which are different
    mistakes with different fixes.

    Checked by comparison and never by recomputation. B7 computes `packet_hash` inside the packet
    and verifies it there; a council that hashed the packet again would be asserting that its own
    hashing agrees with itself, which it always does, including when the packet is the wrong one.
    """

    code = "PACKET_HASH_MISMATCH"


class PacketDisagreement(PacketHashMismatch):
    """Nine seats, more than one packet hash between them (§31 E-4).

    A subclass of `PacketHashMismatch` rather than a sibling, because E-4 asks for a
    "`PacketHashMismatch`-class refusal" and a caller already handling that family should not need a
    second `except` clause to catch the worse version of the same fault. It is worse: a mismatch
    between the packet and the claimed hash is caught before any seat runs, while this one is only
    visible *after* nine opinions have been paid for and assembled into something that looks like a
    council.

    Carries the packet-to-seats mapping, not just the count. "The seats disagreed" tells an operator
    to go read nine rows; "the Explainer read a different packet" tells them which adapter to look
    at.
    """

    code = "SEATS_SAW_DIFFERENT_PACKETS"


class SeatObservationRefused(CouncilError):
    """A seat reached for something outside its own packet — another seat, or the council.

    §2.2's independence is worth nothing if it is only a convention. `SeatWorker`'s signature is
    the first line of defence and it is a weak one: a worker is handed an object, and an object with
    an attribute named `outcomes` is one attribute access away from nine seats becoming one seat
    with nine names. This is the refusal that makes the reach fail loudly instead of returning
    something plausible.
    """

    code = "SEAT_OBSERVATION_REFUSED"


class SeatIsolationViolated(CouncilError):
    """Two seats in one plan share mutable state, or the collection barrier did not hold.

    Distinct from `SeatObservationRefused`, which is one seat caught in the act. This is the
    structural version — a shared dictionary in two closures, a cache keyed on the candidate, a
    quorum computed from fewer than nine outcomes — and it is raised by an inspection rather than by
    an access, because the whole failure mode is that nothing raises at the moment it matters.
    """

    code = "SEAT_ISOLATION_VIOLATED"


class CouncilContractViolation(CouncilError):
    """A `Seat`, `SeatOutcome` or `CouncilResult` was constructed in a shape §6 forbids.

    Raised in `__post_init__` rather than validated by whoever consumes the object. There are many
    consumers — the ledger, the quorum reducer, the judges, the read models — and the first one to
    forget the check is the one that publishes the malformed result.
    """

    code = "COUNCIL_CONTRACT_VIOLATION"


class QuorumUndecidable(CouncilError):
    """The reducer was handed a case §5.2's table does not cover.

    A deliberate stop rather than a default. The natural default is the optimistic one — an
    unrecognised combination looks fine, so it reads as `ADVISORY_CLEAR` — and that is the one
    reading that can end with a human submitting on evidence the council never actually cleared.
    """

    code = "QUORUM_UNDECIDABLE"


class SeatCannotBeSkipped(CouncilError):
    """A binding, deterministic seat was asked to sit out.

    §2.2's four binding seats are the deterministic ones, which means "skipping" one is not a cost
    saving — there is no provider call to save. It is a request to drop evidence that is already
    computed, and the only reason to make it is to get past a seat that keeps objecting.
    """

    code = "SEAT_CANNOT_BE_SKIPPED"


class CouncilNotAssembled(CouncilError):
    """A quorum was read from a council that aborted before producing one.

    §8.1 stores `ABORTED` with `quorum IS NULL`, and this is the read-side half of that: the caller
    asking for a verdict that does not exist gets a refusal rather than `None`, because `None`
    flows one function further and becomes `INCOMPLETE_EVIDENCE` in a summary somewhere.
    """

    code = "COUNCIL_NOT_ASSEMBLED"
