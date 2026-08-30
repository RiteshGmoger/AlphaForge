"""Running one seat, so that no seat can end its turn without producing a row.

The whole point of §5.1 rule 3 is that a seat which fails is a `SeatOutcome`, not an absence. That
guarantee cannot live in the nine seat implementations — one of them will eventually raise something
nobody anticipated, and a `KeyError` propagating out of the Explainer would abort the council and
lose the eight seats that did answer. So it lives here, once, in a wrapper that has no path out
except a `SeatOutcome`.

Three things happen on the way out, and each exists because of a specific failure:

- **The exception becomes a reason.** Scrubbed on the way (I7): a provider's error text is the most
  likely place in the whole backend for a key fragment to appear, because it is the one string
  assembled from an HTTP response body. `scrub` is applied here rather than trusted to the store,
  since the reason also reaches the GUI and the journal.
- **A binding seat's `model_link` is dropped, loudly.** `SeatOutcome` refuses the combination (I1);
  `run_seat` refuses it one step earlier so the error names the seat implementation that tried,
  rather than the assembly that passed it along.
- **A seat that returns nothing becomes `UNDECIDED`, never `SUPPORT`.** A `None` verdict from a
  worker is a worker that did not decide, and the only safe reading of a non-answer is that no
  answer was given.

No clock, no threads, no provider. `run_seat` calls what it is given; the deadline lives in
`orchestrator.py` because a deadline is a property of the council, not of a seat.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from ..security.redaction import scrub
from .contracts import FrozenPacket, Seat, SeatOutcome, SeatStatus, SeatVerdict
from .errors import CouncilContractViolation, SeatCannotBeSkipped

__all__ = [
    "SeatOpinion",
    "SeatWorker",
    "disabled_outcome",
    "failed_outcome",
    "run_seat",
    "timed_out_outcome",
]


@dataclass(frozen=True)
class SeatOpinion:
    """What a seat implementation returns: a verdict and the text behind it.

    Deliberately not a `SeatOutcome`. The outcome carries `seat_name`, `tier`, `binding` and
    `packet_hash` — facts about the seat and the run, which the seat implementation has no business
    asserting. A worker that could set its own `binding` flag could set it to `False` and slip an
    I1 violation past a `CHECK` that only looks at the pair.

    ``findings`` is the evidence a human reads. It stays a tuple of short strings rather than free
    prose so the adversarial seats' output can be listed in a UI without a renderer deciding where
    to cut it.
    """

    verdict: SeatVerdict | None = None
    reason: str | None = None
    findings: tuple[str, ...] = ()
    model_link: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class SeatWorker(Protocol):
    """§5.1 rule 2: a seat receives the packet and its hash, and nothing else.

    Nothing else is not a stylistic preference. A seat handed the store could write; a seat handed
    the other seats' outcomes could agree with them, and nine seats that can read each other are
    one seat with nine names. The narrow signature is what makes independence structural rather
    than an instruction in a prompt.
    """

    def __call__(self, packet: FrozenPacket, packet_hash: str) -> SeatOpinion | None: ...


def run_seat(
    seat: Seat,
    worker: SeatWorker,
    *,
    packet: FrozenPacket,
    packet_hash: str,
) -> SeatOutcome:
    """Run one seat and return its outcome, whatever happened.

    `except Exception` is deliberate and broad. The alternative is a list of provider exception
    types that is correct on the day it is written and silently incomplete after the next SDK
    upgrade — and the symptom of it being incomplete is a lost council, discovered when a researcher
    asks why the run has no result. `BaseException` is *not* caught: a `KeyboardInterrupt` or a
    `SystemExit` is the operator stopping the process, and swallowing it into a `FAILED` seat would
    make the council keep going after being told to stop.
    """
    try:
        opinion = worker(packet, packet_hash)
    except Exception as failure:  # noqa: BLE001 — see the docstring; a lost seat is worse
        return failed_outcome(
            seat,
            packet_hash=packet_hash,
            reason=f"{type(failure).__name__}: {failure}",
        )

    if opinion is None:
        return SeatOutcome(
            seat_name=seat.name,
            tier=seat.tier,
            binding=seat.binding,
            status=SeatStatus.COMPLETED,
            packet_hash=packet_hash,
            verdict=SeatVerdict.UNDECIDED,
            reason="the seat returned no opinion",
        )

    if seat.binding and opinion.model_link is not None:
        raise CouncilContractViolation(
            "a binding seat's worker returned a model link (I1)",
            reason_code="BINDING_SEAT_NAMED_A_MODEL",
            seat=seat.name,
        )

    return SeatOutcome(
        seat_name=seat.name,
        tier=seat.tier,
        binding=seat.binding,
        status=SeatStatus.COMPLETED,
        packet_hash=packet_hash,
        verdict=opinion.verdict if opinion.verdict is not None else SeatVerdict.UNDECIDED,
        model_link=None if seat.binding else opinion.model_link,
        reason=scrub(opinion.reason) if opinion.reason else None,
        findings=tuple(scrub(item) for item in opinion.findings),
    )


def failed_outcome(seat: Seat, *, packet_hash: str, reason: str) -> SeatOutcome:
    """§5.1 rule 3: a failure is a row that says it failed.

    The reason is scrubbed and, if it arrives empty, replaced with a placeholder rather than left
    blank — `SeatOutcome` refuses a silent failure, and a refusal raised from inside the wrapper
    whose job is to never raise would defeat the wrapper.
    """
    return SeatOutcome(
        seat_name=seat.name,
        tier=seat.tier,
        binding=seat.binding,
        status=SeatStatus.FAILED,
        packet_hash=packet_hash,
        reason=scrub(reason) or "the seat failed without a reason",
    )


def timed_out_outcome(seat: Seat, *, packet_hash: str, waited_seconds: float) -> SeatOutcome:
    """A seat that did not answer inside the council's deadline.

    Distinguished from `FAILED` because the two call for different responses: a failure is usually
    a bad request and a timeout is usually a busy provider, and an operator who cannot tell them
    apart retries the wrong one. The wait is recorded in the reason so "the deadline is too tight"
    is answerable from the row.
    """
    return SeatOutcome(
        seat_name=seat.name,
        tier=seat.tier,
        binding=seat.binding,
        status=SeatStatus.TIMEOUT,
        packet_hash=packet_hash,
        reason=f"no answer within {waited_seconds:.1f}s of the council deadline",
    )


def disabled_outcome(seat: Seat, *, packet_hash: str, reason: str) -> SeatOutcome:
    """A seat that was switched off before the council started.

    Refused for a binding seat. The four binding seats are the deterministic ones, so there is no
    provider to be unavailable and no cost to save — "skip the Skeptic" is a request to drop
    computed evidence, and the only reason anyone makes it is that the Skeptic keeps objecting.
    """
    if seat.binding:
        raise SeatCannotBeSkipped(
            "a binding deterministic seat always runs",
            reason_code="SEAT_CANNOT_BE_SKIPPED",
            seat=seat.name,
        )
    return SeatOutcome(
        seat_name=seat.name,
        tier=seat.tier,
        binding=seat.binding,
        status=SeatStatus.SKIPPED_DISABLED,
        packet_hash=packet_hash,
        reason=scrub(reason) or "the seat was disabled",
    )


#: The shape a seat registry maps names to. Spelled here so `orchestrator.py` and the tests agree
#: on it without either importing the other.
SeatRegistry = dict[str, Callable[[FrozenPacket, str], SeatOpinion | None]]
