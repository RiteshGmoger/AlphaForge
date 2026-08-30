"""The Devil's Advocate: attack the novelty claim, before anything is simulated.

Every other seat looks at a candidate and asks whether it works. This one asks whether it is *new*,
and it asks before the simulation runs — which is the only point where the answer changes what
happens next. Afterwards the compute is already spent, and "this was the eleventh variation of a
family that is already saturated" is a post-mortem rather than a decision.

That timing is enforced, not documented. `devils_advocate_opinion` refuses a post-simulation stage,
because a seat that will run at either point will end up running at the cheap-to-call one — after
the results are in, where its objection is free to ignore.

**The one thing it must not do is invent a crowding threshold.** B6 publishes `alphaCount`, and
nobody has measured the count at which a signal stops working (U-16). G3 handles this by reporting
the figure and never failing on it, and this seat holds the same line: `CROWDING_REPORTED` is a
finding with no verdict weight, marked `UNMEASURED`. A seat that objected at, say, 500 alphas would
be dressing a guess as a limit, and the guess would then be cited by everything downstream as though
someone had checked.

What it *can* object to is what the platform actually measures: self-correlation against the
existing fleet, a pyramid bucket already past the point where more alphas earn credit, and a
hypothesis that restates one already rejected. Advisory throughout — its verdict cannot reach a gate
(§16.1), and novelty is a judgement a human makes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ..worldquant.thresholds import SELF_CORR_MAX
from .contracts import FrozenPacket, SeatVerdict
from .errors import CouncilContractViolation
from .seat import SeatOpinion

__all__ = [
    "DEVILS_ADVOCATE_FINDINGS",
    "PRE_SIMULATION",
    "PYRAMID_BUCKET_SATURATION",
    "NoveltyFacts",
    "NoveltyFinding",
    "attack_novelty",
    "devils_advocate_opinion",
    "devils_advocate_seat",
]

#: The only stage this seat runs at. A string rather than a bool so the refusal can name what it was
#: handed — "POST_SIMULATION" in an error is diagnosable; `False` is not.
PRE_SIMULATION = "PRE_SIMULATION"

#: §7.2: a pyramid is region × delay × dataset category and **3 alphas** completes one; past three,
#: another alpha in the same bucket earns diminishing credit. Not zero and not an error — which is
#: why this is a `CONCERN` and not an objection.
PYRAMID_BUCKET_SATURATION = 3

DEVILS_ADVOCATE_FINDINGS = (
    "SELF_CORRELATION_EXCEEDS_LIMIT",
    "RESTATES_A_REJECTED_HYPOTHESIS",
    "NO_DISTINCT_DIMENSION",
    "PYRAMID_BUCKET_SATURATED",
    "MECHANISM_UNSTATED",
    "CROWDING_REPORTED",
)


@dataclass(frozen=True)
class NoveltyFinding:
    """One attack on the novelty claim.

    ``measured`` is the field that keeps this seat honest. `True` means a platform-published number
    was compared against a platform-published limit; `False` means the finding is an argument. Only
    a measured finding may be `blocking`, and `__post_init__` refuses the other combination — that
    refusal is the whole defence against a crowding threshold reappearing as a hard objection.
    """

    kind: str
    detail: str
    citation: str
    measured: bool = False
    blocking: bool = False
    observed: str = ""

    def __post_init__(self) -> None:
        if self.blocking and not self.measured:
            raise CouncilContractViolation(
                "an unmeasured novelty finding may not block; it is an argument, not a limit",
                reason_code="UNMEASURED_FINDING_CANNOT_BLOCK",
                seat="devils_advocate",
                kind=self.kind,
            )

    def __str__(self) -> str:
        weight = "OBJECTION" if self.blocking else "ARGUMENT"
        measured = "MEASURED" if self.measured else "UNMEASURED"
        return f"{weight} [{measured}] {self.kind}: {self.detail} [{self.citation}]"


@dataclass(frozen=True)
class NoveltyFacts:
    """What the Devil's Advocate reads about a *proposal*, not about a result.

    There is no `sharpe` and no `fitness` here, deliberately. Those are simulation outputs, and a
    seat that could read them would start arguing about performance — which is the Defender's chair
    and the one thing a novelty attack has no standing to comment on before the numbers exist.
    """

    stage: str = PRE_SIMULATION
    self_correlation: float | None = None
    crowding: float | None = None
    prior_rejections: tuple[str, ...] = ()
    distinct_dimensions: tuple[str, ...] = ()
    family_members: int | None = None
    bucket_submitted: int | None = None
    economic_rationale: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, source: Mapping[str, Any]) -> "NoveltyFacts":
        return cls(
            stage=str(source.get("stage", PRE_SIMULATION)),
            self_correlation=source.get("self_correlation"),
            crowding=source.get("crowding"),
            prior_rejections=tuple(source.get("prior_rejections") or ()),
            distinct_dimensions=tuple(source.get("distinct_dimensions") or ()),
            family_members=source.get("family_members"),
            bucket_submitted=source.get("bucket_submitted"),
            economic_rationale=source.get("economic_rationale"),
        )


def attack_novelty(facts: NoveltyFacts) -> tuple[NoveltyFinding, ...]:
    """Every novelty argument the facts support, in a fixed order.

    Fixed so the seat's `findings` hash stably (§5.1 rule 4). The order is declaration order, which
    happens to put the measured findings first — a reader skimming the list sees the ones that
    matter before the ones that are arguments, without the list having been sorted by a severity
    key someone could reweight.
    """
    findings: list[NoveltyFinding] = []

    if facts.self_correlation is not None and facts.self_correlation > SELF_CORR_MAX:
        findings.append(
            NoveltyFinding(
                kind="SELF_CORRELATION_EXCEEDS_LIMIT",
                detail=(
                    f"self-correlation {facts.self_correlation} exceeds the platform limit "
                    f"{SELF_CORR_MAX}; this is a variation of something already in the fleet"
                ),
                citation="2.md self-correlation limit",
                measured=True,
                blocking=True,
                observed=str(facts.self_correlation),
            )
        )

    if facts.prior_rejections:
        findings.append(
            NoveltyFinding(
                kind="RESTATES_A_REJECTED_HYPOTHESIS",
                detail=(
                    "the same hypothesis has been rejected before: "
                    + ", ".join(facts.prior_rejections)
                ),
                citation="I3 — every attempt counted, including the losers",
                measured=True,
                blocking=True,
                observed=", ".join(facts.prior_rejections),
            )
        )

    if not facts.distinct_dimensions:
        findings.append(
            NoveltyFinding(
                kind="NO_DISTINCT_DIMENSION",
                detail=(
                    "the proposal names no dimension that distinguishes it from its family; a "
                    "sweep with no named dimension is a re-run"
                ),
                citation="B8.md §7.4 — families with named dimensions",
            )
        )

    if (facts.bucket_submitted or 0) >= PYRAMID_BUCKET_SATURATION:
        findings.append(
            NoveltyFinding(
                kind="PYRAMID_BUCKET_SATURATED",
                detail=(
                    f"{facts.bucket_submitted} alphas already submitted in this pyramid bucket; "
                    f"credit diminishes past {PYRAMID_BUCKET_SATURATION}"
                ),
                citation="B8.md §7.2; 8.md",
                observed=str(facts.bucket_submitted),
            )
        )

    if not str(facts.economic_rationale or "").strip():
        findings.append(
            NoveltyFinding(
                kind="MECHANISM_UNSTATED",
                detail=(
                    "no economic mechanism is stated, so the novelty claim rests on the code "
                    "being different rather than on the idea being different"
                ),
                citation="2.md:3488",
            )
        )

    if facts.crowding is not None:
        # Reported, never weighed. §2.3's neighbour mistake: the number is published and looks like
        # a threshold, so the temptation is to pick one. U-16 says nobody has measured where the
        # cliff is, and `measured=False` here makes `blocking=True` structurally impossible.
        findings.append(
            NoveltyFinding(
                kind="CROWDING_REPORTED",
                detail=(
                    f"published crowding figure {facts.crowding}; there is no measured count at "
                    "which a signal stops working, so this is context for a human"
                ),
                citation="B6 alphaCount; U-16",
                observed=str(facts.crowding),
            )
        )

    return tuple(findings)


def devils_advocate_opinion(facts: NoveltyFacts) -> SeatOpinion:
    """`OBJECT` on a measured limit, `CONCERN` on an argument, `UNDECIDED` on neither.

    Never `SUPPORT`, for the same reason the Prosecutor never says it: the seat argues one side, and
    an endorsement from a one-sided seat would be read as a two-sided reviewer's clearance.

    Refuses a post-simulation stage. §2.2 says pre-simulation and `B8_EXPANDED.md` repeats it,
    because the value of this seat is entirely in arriving before the compute is spent.
    """
    if facts.stage != PRE_SIMULATION:
        raise CouncilContractViolation(
            "the Devil's Advocate runs before simulation; afterwards it is a post-mortem",
            reason_code="DEVILS_ADVOCATE_AFTER_SIMULATION",
            seat="devils_advocate",
            stage=str(facts.stage),
        )

    findings = attack_novelty(facts)
    rendered = tuple(str(finding) for finding in findings)
    if any(finding.blocking for finding in findings):
        return SeatOpinion(
            verdict=SeatVerdict.OBJECT,
            reason="the novelty claim fails against a measured platform limit",
            findings=rendered,
        )
    if any(not finding.measured and finding.kind != "CROWDING_REPORTED" for finding in findings):
        return SeatOpinion(
            verdict=SeatVerdict.CONCERN,
            reason="the novelty claim is arguable but not disproved",
            findings=rendered,
        )
    return SeatOpinion(
        verdict=SeatVerdict.UNDECIDED,
        reason="no case against the novelty claim could be built before simulation",
        findings=rendered,
    )


def devils_advocate_seat(facts: NoveltyFacts):
    """Adapt to `SeatWorker`. Bound facts, for the reason `prosecutor_seat` gives."""

    def worker(packet: FrozenPacket, packet_hash: str) -> SeatOpinion:
        del packet, packet_hash  # §5.1 rule 2: received, and this seat reads neither
        return devils_advocate_opinion(facts)

    return worker
