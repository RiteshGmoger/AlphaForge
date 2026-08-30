"""The Prosecutor: the strongest case for rejection, built from the same evidence.

The line-up before B8 had nobody in this chair. The Defender argues *for* with numbers, the Skeptic
perturbs the data, the Critic screens before simulation — and every one of them is looking for a
reason the candidate survives. §2.3's observation is that a seat whose only job is to argue against
finds different things, and that the absence of such a seat is why marginal candidates get through.

**The inverted heuristic.** The original design flagged "suspicious parameter roundness" — a
lookback of 20 read as a sign of a hand-tuned, overfitted alpha. `2.md:3481` says the opposite:

> "DO restrict parameter search to simple & reasonable ones. For example 5, 20, 60, 120, 252 in
> case of days, instead of 37, 14 etc."

The platform *requires* roundness. So the heuristic was not merely useless, it was pointed exactly
backwards: it penalised compliance and rewarded the 37-day lookback that is the actual smell. It is
gone, and `UNUSUAL_LOOKBACK` replaced it. There is a test that a lookback of 20 produces no finding,
because the safest place for a reverted heuristic to come back is a refactor that "restores the
roundness check".

The seven smells are all platform-grounded — each one cites the document that makes it matter,
because a smell with no citation is a preference, and a preference in an adversarial seat is a way
to reject whatever the author of the seat happens to dislike.

The Prosecutor cannot say `SUPPORT`. It is not a balanced reviewer and pretending otherwise would
make its silence look like an endorsement; "I have no case to make" is `UNDECIDED`. Its verdict is
advisory and structurally unable to reach a gate (§16.1) — the strongest case for rejection is
evidence for a human, not a veto (I1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ..compliance.policy_gate import CANONICAL_LOOKBACKS
from ..worldquant.thresholds import WEIGHT_LIMIT_IS_SUBMISSION, WEIGHT_LIMIT_OS_MANDATORY
from .contracts import FrozenPacket, SeatVerdict
from .seat import SeatOpinion

__all__ = [
    "MAX_DATASET_CATEGORIES",
    "PROSECUTOR_SMELLS",
    "ProsecutionFacts",
    "Smell",
    "TURNOVER_BANDS",
    "TURNOVER_BAND_MARGIN",
    "prosecute",
    "prosecutor_opinion",
    "prosecutor_seat",
]

#: `2.md`: more than two dataset categories earns **zero** pyramid credit. Not reduced credit —
#: none. That makes a three-category alpha a candidate whose diversification is invisible to the
#: only scoring system that pays for it.
MAX_DATASET_CATEGORIES = 2

#: `2.md:3308`'s conditional gate bands. A turnover of 0.11 is not a violation; it is a value that
#: sits one bad month above a threshold where extra requirements switch on, and the researcher who
#: chose it usually did not know the threshold was there.
TURNOVER_BANDS = (0.10, 0.30)

#: How far above a band still counts as "just above". Two points of turnover, because the bands are
#: ten and thirty and a margin fine enough to be precise about would be pretending the estimate is
#: better than it is.
TURNOVER_BAND_MARGIN = 0.02


@dataclass(frozen=True)
class Smell:
    """One platform-grounded objection, with the document that makes it one.

    ``blocking`` separates "this will cost you the submission" from "this is worth knowing". The
    weight band, the category count and local-only evidence are the three that turn into a wasted
    submission or an ineligible promotion; the rest are arguments. Without the distinction the
    Prosecutor objects to everything, and a seat that always objects gets read as noise — which is
    how the 8–10% weight band gets missed in the one council that would have caught it.
    """

    kind: str
    detail: str
    citation: str
    blocking: bool = False
    observed: str = ""

    def __str__(self) -> str:
        weight = "OBJECTION" if self.blocking else "CONCERN"
        return f"{weight} {self.kind}: {self.detail} [{self.citation}]"


#: Every smell this seat knows how to raise, so a UI can list them and a test can assert the set is
#: complete rather than "at least these".
PROSECUTOR_SMELLS = (
    "DATASET_CATEGORY_COUNT",
    "SINGLE_DATASET_CONCENTRATION",
    "TURNOVER_IN_CONDITIONAL_BAND",
    "UNUSUAL_LOOKBACK",
    "WEIGHT_IN_OS_MANDATORY_BAND",
    "LOCAL_ONLY_EVIDENCE",
    "BEST_OF_N_WITHOUT_FAMILY_DISCOUNT",
    "PLATFORM_WARNING",
)


@dataclass(frozen=True)
class ProsecutionFacts:
    """What the Prosecutor reads. Every field defaults to "nothing to say".

    Defaults are the absence of a smell, never its presence, and that asymmetry is deliberate in
    the other direction from usual: a fact the caller did not supply is a check the Prosecutor did
    not perform, and inventing an objection from a missing field would fill the record with
    findings nobody can act on. The gates are where missing evidence becomes `NOT_EVALUATED`; here
    it is silence, and `checked` records which smells were actually testable.

    ``platform_warnings`` is B7's `CHILD_WARNING` text (`B8_EXPANDED.md` E-6): a terminal *success*
    that came with a complaint. It reaches the Prosecutor because a warning that only lands on the
    board is a warning that gets scrolled past.
    """

    dataset_categories: tuple[str, ...] = ()
    dataset_ids: tuple[str, ...] = ()
    turnover: float | None = None
    lookbacks: tuple[int, ...] = ()
    max_weight: float | None = None
    promotion_eligible: bool | None = None
    local_only_evidence: bool = False
    selected_from: int | None = None
    family_discount_applied: bool | None = None
    platform_warnings: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, source: Mapping[str, Any]) -> "ProsecutionFacts":
        """Build from a plain mapping, ignoring keys this seat does not read.

        Tolerant of extra keys on purpose: the caller is usually handing over a slice of a B7
        evidence packet, and a constructor that raised on an unfamiliar field would break every
        time B7 gained one — which would mean the Prosecutor is the seat that fails whenever the
        upstream packet grows.
        """
        return cls(
            dataset_categories=tuple(source.get("dataset_categories") or ()),
            dataset_ids=tuple(source.get("dataset_ids") or ()),
            turnover=source.get("turnover"),
            lookbacks=tuple(int(value) for value in source.get("lookbacks") or ()),
            max_weight=source.get("max_weight"),
            promotion_eligible=source.get("promotion_eligible"),
            local_only_evidence=bool(source.get("local_only_evidence", False)),
            selected_from=source.get("selected_from"),
            family_discount_applied=source.get("family_discount_applied"),
            platform_warnings=tuple(source.get("platform_warnings") or ()),
        )


def prosecute(facts: ProsecutionFacts) -> tuple[Smell, ...]:
    """Every smell the evidence supports, in a fixed order.

    Ordered by declaration and not by severity, so the same facts always produce the same list and
    the seat's `findings` are reproducible (§5.1 rule 4 needs the outcome to hash stably). Severity
    is on the `Smell`, where a reader can sort by it if they want to.
    """
    smells: list[Smell] = []

    categories = tuple(dict.fromkeys(facts.dataset_categories))
    if len(categories) > MAX_DATASET_CATEGORIES:
        smells.append(
            Smell(
                kind="DATASET_CATEGORY_COUNT",
                detail=(
                    f"{len(categories)} dataset categories; more than {MAX_DATASET_CATEGORIES} "
                    "earns zero pyramid credit"
                ),
                citation="2.md",
                blocking=True,
                observed=", ".join(categories),
            )
        )

    datasets = tuple(dict.fromkeys(facts.dataset_ids))
    if len(datasets) == 1 and len(facts.dataset_ids) > 1:
        smells.append(
            Smell(
                kind="SINGLE_DATASET_CONCENTRATION",
                detail=(
                    f"every field comes from {datasets[0]}; one decommissioning event ends the "
                    "pyramid contribution"
                ),
                citation="8.md:200",
                observed=datasets[0],
            )
        )

    if facts.turnover is not None:
        for band in TURNOVER_BANDS:
            if band < facts.turnover <= band + TURNOVER_BAND_MARGIN:
                smells.append(
                    Smell(
                        kind="TURNOVER_IN_CONDITIONAL_BAND",
                        detail=(
                            f"turnover {facts.turnover:.4f} sits just above the {band:.0%} band "
                            "where conditional requirements switch on"
                        ),
                        citation="2.md:3308",
                        observed=f"{facts.turnover:.4f}",
                    )
                )

    unusual = tuple(value for value in facts.lookbacks if value not in CANONICAL_LOOKBACKS)
    if unusual:
        # §2.3's correction, in the one place it could be re-inverted. The smell is the *unusual*
        # value. A lookback of 20 or 252 is what the platform asks for and produces nothing here.
        smells.append(
            Smell(
                kind="UNUSUAL_LOOKBACK",
                detail=(
                    "lookbacks outside the canonical set "
                    f"{sorted(CANONICAL_LOOKBACKS)}: {list(unusual)}"
                ),
                citation="2.md:3481",
                observed=", ".join(str(value) for value in unusual),
            )
        )

    if facts.max_weight is not None and (
        WEIGHT_LIMIT_OS_MANDATORY <= facts.max_weight < WEIGHT_LIMIT_IS_SUBMISSION
    ):
        # R-5: the band that looks like a success. Submission accepts it, and the mandatory OS test
        # fails it weeks later — by which time the researcher has moved on and the failure reads as
        # bad luck rather than as a limit that was known in advance.
        smells.append(
            Smell(
                kind="WEIGHT_IN_OS_MANDATORY_BAND",
                detail=(
                    f"max weight {facts.max_weight:.4f} is inside "
                    f"[{WEIGHT_LIMIT_OS_MANDATORY:.0%}, {WEIGHT_LIMIT_IS_SUBMISSION:.0%}): passes "
                    "submission and fails a mandatory OS test"
                ),
                citation="9.md:1512",
                blocking=True,
                observed=f"{facts.max_weight:.4f}",
            )
        )

    if facts.local_only_evidence or facts.promotion_eligible is False:
        smells.append(
            Smell(
                kind="LOCAL_ONLY_EVIDENCE",
                detail=(
                    "the supporting evidence is local (BrainLabs); it cannot promote a candidate "
                    "however good it looks"
                ),
                citation="B7 §promotion_eligible; invariant I8",
                blocking=True,
            )
        )

    if (facts.selected_from or 0) > 1 and facts.family_discount_applied is not True:
        smells.append(
            Smell(
                kind="BEST_OF_N_WITHOUT_FAMILY_DISCOUNT",
                detail=(
                    f"best of {facts.selected_from} with no family selection adjustment; the "
                    "reported edge is a selection artifact"
                ),
                citation="B5 selection adjustment",
                blocking=True,
                observed=str(facts.selected_from),
            )
        )

    for warning in facts.platform_warnings:
        smells.append(
            Smell(
                kind="PLATFORM_WARNING",
                detail=f"the platform returned a warning with the successful result: {warning}",
                citation="B8_EXPANDED.md E-6",
                observed=warning,
            )
        )

    return tuple(smells)


def prosecutor_opinion(facts: ProsecutionFacts) -> SeatOpinion:
    """The Prosecutor's seat opinion: `OBJECT`, `CONCERN`, or `UNDECIDED`.

    Never `SUPPORT`. The seat is one-sided by construction, and a `SUPPORT` from it would be read as
    a two-sided reviewer's endorsement rather than as "the prosecution rests". `UNDECIDED` says
    exactly what happened: no case could be built from this evidence.
    """
    smells = prosecute(facts)
    findings = tuple(str(smell) for smell in smells)
    if any(smell.blocking for smell in smells):
        return SeatOpinion(
            verdict=SeatVerdict.OBJECT,
            reason="the rejection case rests on a platform rule, not a preference",
            findings=findings,
        )
    if smells:
        return SeatOpinion(
            verdict=SeatVerdict.CONCERN,
            reason="the rejection case is real but not disqualifying",
            findings=findings,
        )
    return SeatOpinion(
        verdict=SeatVerdict.UNDECIDED,
        reason="no platform-grounded case for rejection could be built from this evidence",
    )


def prosecutor_seat(facts: ProsecutionFacts):
    """Adapt the Prosecutor to `SeatWorker`, which receives only the packet and its hash.

    The facts are bound here rather than extracted from the packet inside the worker, because
    extraction is the caller's job: whoever assembled the evidence knows which of B7's fields mean
    what, and a seat that reached into the packet's internals would have to be updated whenever B7
    renamed one.
    """

    def worker(packet: FrozenPacket, packet_hash: str) -> SeatOpinion:
        del packet, packet_hash  # §5.1 rule 2: it receives them; this seat reads neither
        return prosecutor_opinion(facts)

    return worker
