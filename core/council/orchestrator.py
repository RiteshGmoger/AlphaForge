"""Assembling a council: dispatch nine, wait for all nine, then read.

Four decisions here, each one the opposite of what the code wants to do naturally.

**Nine dispatched, then a barrier.** No result is examined until every seat has settled (§5.1
rule 4). The tempting shape is to check the binding seats first and skip the rest when one objects,
and it is wrong twice over: it makes the outcome set depend on which seat answered first, and it
throws away work the other seats have already paid for.

**One shared deadline, not a timeout per seat.** Per-seat timeouts make the total wait depend on
dispatch order — the ninth seat inherits whatever the first eight consumed — so the same council
run twice produces different `TIMEOUT` sets for no research reason. A single wall-clock deadline
computed once gives every seat the same instant to beat.

**Nothing is ever cancelled.** There is no `cancel()` call in this module and a test asserts its
absence. §2.1's correction: racing models selects for the least-loaded gateway, makes results
non-reproducible, and discards completed work. A future that is cancelled after its provider call
returned is exactly that third failure, and a seat whose answer was thrown away is indistinguishable
in the record from a seat that never answered.

**A failure is an outcome.** `run_seat` guarantees it, so the collection loop below has no
error-handling branch that produces a shorter list. The one exception it lets through is an I1
violation — a binding seat that named an answering model — because that is a defect in a seat
implementation and §20's asymmetry says a defect gets fixed, not filed as a verdict.

`monotonic` is injected so the deadline can be pinned in a test. Every other clock read would make
the barrier untestable, and the barrier is where the ordering bugs live.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from time import monotonic as _monotonic
from typing import Any, Callable, Mapping, Sequence

from ..b8_hash import digest
from .contracts import (
    SEATS,
    CouncilResult,
    CouncilState,
    FrozenPacket,
    Seat,
    SeatOutcome,
    seat_for,
)
from .errors import PacketHashMismatch
from .quorum import quorum_report
from .seat import (
    SeatOpinion,
    disabled_outcome,
    failed_outcome,
    run_seat,
    timed_out_outcome,
)

__all__ = [
    "DEFAULT_COUNCIL_TIMEOUT_SECONDS",
    "CouncilPlan",
    "aborted_council",
    "council_input_hash",
    "run_council",
    "verify_packet_hash",
]

#: A minute and a half for the whole council, not per seat. Long enough for a slow strong model and
#: short enough that a hung gateway does not hold a research loop for an afternoon. It is a
#: parameter on `run_council`, so nothing here is load-bearing beyond being a sane default.
DEFAULT_COUNCIL_TIMEOUT_SECONDS = 90.0

SeatWorkerFn = Callable[[FrozenPacket, str], SeatOpinion | None]


def verify_packet_hash(packet: FrozenPacket, packet_hash: str) -> None:
    """§5.1 rule 1: compare, never recompute.

    B7 computes `packet_hash` inside the packet and verifies it there. A council that hashed the
    packet again would be checking its own hashing against itself — which always agrees, including
    when the packet handed over is not the one the caller froze. Comparison catches that;
    recomputation cannot.
    """
    claimed = str(packet_hash or "")
    actual = str(getattr(packet, "packet_hash", "") or "")
    if not claimed or not actual or claimed != actual:
        raise PacketHashMismatch(
            "the packet handed to the council is not the packet the caller froze",
            reason_code="PACKET_HASH_MISMATCH",
            claimed=claimed or "(empty)",
            packet=actual or "(empty)",
        )


def council_input_hash(
    *,
    candidate_id: str,
    packet_hash: str,
    seat_names: Sequence[str],
    disabled: Sequence[str] = (),
    timeout_seconds: float = DEFAULT_COUNCIL_TIMEOUT_SECONDS,
    extra: Mapping[str, Any] | None = None,
) -> str:
    """§5.1 rule 2's `input_hash`: everything deterministic about how this council was run.

    The disabled set and the timeout are in here, and they belong in here. Two councils over the
    same packet where one had the Second Opinion switched off are not the same run, and a hash that
    ignored the difference would let a thinner council replay onto a fuller one's row — with the
    fuller one's `result_id` and the thinner one's evidence.
    """
    return digest(
        {
            "candidate_id": candidate_id,
            "packet_hash": packet_hash,
            "seats": list(seat_names),
            "disabled": sorted(str(name) for name in disabled),
            "timeout_seconds": float(timeout_seconds),
            "extra": dict(extra or {}),
        }
    )


@dataclass(frozen=True)
class CouncilPlan:
    """Which seats run, which sit out, and how long they collectively have.

    A plan object rather than four parameters, because the plan is what `input_hash` covers and a
    hash computed from loose arguments drifts from the run the moment someone adds a fifth.

    ``disabled`` maps a seat name to the reason it is sitting out. A set would have been enough to
    skip the seat and not enough to explain the row afterwards, and `SeatOutcome` refuses a silent
    non-completion for exactly that reason.
    """

    workers: Mapping[str, SeatWorkerFn]
    disabled: Mapping[str, str] = field(default_factory=dict)
    timeout_seconds: float = DEFAULT_COUNCIL_TIMEOUT_SECONDS
    extra: Mapping[str, Any] = field(default_factory=dict)

    def seats(self) -> tuple[Seat, ...]:
        return SEATS


def run_council(
    candidate_id: str,
    packet: FrozenPacket,
    packet_hash: str,
    plan: CouncilPlan,
    *,
    monotonic: Callable[[], float] = _monotonic,
    hypothesis_version_id: str | None = None,
) -> CouncilResult:
    """§9.1: nine seats over one frozen packet, and a `CouncilResult` that always has nine outcomes.

    The sequence is §5.1's, in order: verify the hash, snapshot the deterministic inputs, dispatch
    all nine, collect every one of them, then assemble. `quorum_report` runs last and reads only the
    assembled outcomes, so the quorum cannot be influenced by the order the answers arrived in.
    """
    verify_packet_hash(packet, packet_hash)

    seats = plan.seats()
    input_hash = council_input_hash(
        candidate_id=candidate_id,
        packet_hash=packet_hash,
        seat_names=[seat.name for seat in seats],
        disabled=tuple(plan.disabled),
        timeout_seconds=plan.timeout_seconds,
        extra=plan.extra,
    )

    deadline = monotonic() + float(plan.timeout_seconds)
    outcomes = _dispatch_and_collect(
        seats=seats,
        plan=plan,
        packet=packet,
        packet_hash=packet_hash,
        deadline=deadline,
        monotonic=monotonic,
    )

    # The quorum is computed from a result that does not claim one yet. `quorum_report` reads only
    # the outcomes, and building the un-quorumed council first is what makes that literally true —
    # a reducer handed nine outcomes and a partially built council cannot accidentally read the
    # answer it is supposed to be producing. `ABORTED` is the only legal state for a council with no
    # quorum (§8.1's `CHECK`), so the intermediate is well-formed rather than a placeholder.
    provisional = CouncilResult(
        candidate_id=candidate_id,
        packet_hash=packet_hash,
        input_hash=input_hash,
        outcomes=outcomes,
        quorum=None,
        state=CouncilState.ABORTED,
        hypothesis_version_id=hypothesis_version_id,
    )
    report = quorum_report(provisional)
    return CouncilResult(
        candidate_id=candidate_id,
        packet_hash=packet_hash,
        input_hash=input_hash,
        outcomes=outcomes,
        quorum=report.verdict,
        disagreement=report.disagreement,
        state=CouncilState.ASSEMBLED,
        hypothesis_version_id=hypothesis_version_id,
    )


def _dispatch_and_collect(
    *,
    seats: Sequence[Seat],
    plan: CouncilPlan,
    packet: FrozenPacket,
    packet_hash: str,
    deadline: float,
    monotonic: Callable[[], float],
) -> tuple[SeatOutcome, ...]:
    """Dispatch every runnable seat, then wait for all of them against one deadline.

    The disabled and unregistered seats are resolved *before* the executor opens, so a seat that
    cannot run does not occupy a worker thread while a seat that can run waits for one. With nine
    workers for nine seats that never bites in practice; it would the moment someone caps the pool.
    """
    settled: dict[str, SeatOutcome] = {}
    pending: dict[str, Future[SeatOutcome]] = {}

    runnable: list[tuple[Seat, SeatWorkerFn]] = []
    for seat in seats:
        if seat.name in plan.disabled:
            settled[seat.name] = disabled_outcome(
                seat, packet_hash=packet_hash, reason=plan.disabled[seat.name]
            )
            continue
        worker = plan.workers.get(seat.name)
        if worker is None:
            # An unregistered seat is a `FAILED` outcome and not an omission. §6.2's nine hold
            # whatever went wrong, and "the deployment forgot to wire the Explainer" is exactly the
            # kind of thing that otherwise shows up as a council that quietly had eight opinions.
            settled[seat.name] = failed_outcome(
                seat,
                packet_hash=packet_hash,
                reason="no worker is registered for this seat",
            )
            continue
        runnable.append((seat, worker))

    if runnable:
        executor = ThreadPoolExecutor(
            max_workers=len(runnable), thread_name_prefix="b8-council"
        )
        try:
            for seat, worker in runnable:
                pending[seat.name] = executor.submit(
                    run_seat, seat, worker, packet=packet, packet_hash=packet_hash
                )
            for seat, _ in runnable:
                future = pending[seat.name]
                remaining = deadline - monotonic()
                waited = float(plan.timeout_seconds)
                try:
                    settled[seat.name] = future.result(
                        timeout=remaining if remaining > 0 else 0
                    )
                except FutureTimeout:
                    # No `future.cancel()` here, on purpose — see the module docstring. The thread
                    # keeps running and its answer is discarded rather than the work being thrown
                    # away mid-call; what the record says is that this seat did not answer in time,
                    # which is the fact a retry decision is made from.
                    settled[seat.name] = timed_out_outcome(
                        seat, packet_hash=packet_hash, waited_seconds=waited
                    )
        finally:
            # `wait=False`: a hung seat must not hold the caller past the deadline it was given. The
            # thread is left to finish on its own; the alternative is a context manager that joins
            # every worker and makes the shared deadline advisory.
            executor.shutdown(wait=False)

    return tuple(settled[seat.name] for seat in seats)


def aborted_council(
    *,
    candidate_id: str,
    packet_hash: str,
    input_hash: str,
    reason: str,
    hypothesis_version_id: str | None = None,
) -> CouncilResult:
    """A council that never deliberated, recorded as nine failures and no quorum.

    §8.1 keeps `ABORTED` and `INCOMPLETE_EVIDENCE` apart, and this is why the distinction needs a
    constructor: an aborted council has no quorum at all, while `INCOMPLETE_EVIDENCE` is a quorum
    that was computed and came out inconclusive. Collapsing them would make "we never asked" and
    "we asked and could not tell" the same row, and only one of those is fixed by retrying.
    """
    outcomes = tuple(
        failed_outcome(seat_for(seat.name), packet_hash=packet_hash, reason=reason)
        for seat in SEATS
    )
    return CouncilResult(
        candidate_id=candidate_id,
        packet_hash=packet_hash,
        input_hash=input_hash,
        outcomes=outcomes,
        quorum=None,
        state=CouncilState.ABORTED,
        hypothesis_version_id=hypothesis_version_id,
    )
