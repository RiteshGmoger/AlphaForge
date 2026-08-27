"""Genius-tier availability (``2.md:4331``) — pure, and deliberately tri-state.

The documentation says roughly half the catalogue is available at the higher tier. That is
a fact about a *population*; it is not a fact about any one field, and §3.1 forbids this
module from turning it into one ("may NOT assume 50% as a rule"). A funnel that deleted
half the catalogue on that basis would produce a shortlist whose rejections could not be
explained to anyone.

So availability has three answers, not two:

* ``AVAILABLE`` — a tier list exists and names the tier.
* ``UNAVAILABLE`` — a tier list exists and does not name it. This is evidence, so stage 2
  rejects.
* ``UNKNOWN`` — no tier list at all. The field survives with an annotation. Absence of
  metadata is not evidence of absence of access (§6.2).

``unknown_count`` exists so a caller can *report* how much tier metadata is missing. That
is the one legitimate use of the population figure: measuring the gap, never filling it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal, Mapping, Sequence

from .contracts import DataFieldRecord, Verdict
from .reason_codes import ReasonCode
from .worldquant_compat import tier_order

TierStatus = Literal["AVAILABLE", "UNAVAILABLE", "UNKNOWN"]

AVAILABLE: TierStatus = "AVAILABLE"
UNAVAILABLE: TierStatus = "UNAVAILABLE"
UNKNOWN: TierStatus = "UNKNOWN"

CITATION = "2.md:4331"


def normalise_tier(tier: str) -> str:
    """Upper-cased and stripped.

    No closed vocabulary is enforced. B6 does not know the platform's full tier list, and
    a validator that rejected an unrecognised tier name would fail on the day the platform
    adds one — while the honest answer, ``UNKNOWN`` for every field, is already available.
    """
    return str(tier).strip().upper()


def declared_tiers(
    field: DataFieldRecord,
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> tuple[str, ...]:
    """The tiers this field is known to be in, table first, record second.

    An explicit empty list in the table is honoured as "we asked and the answer was none",
    which is why the lookup distinguishes a missing key from a present-but-empty value.
    """
    if availability_table is not None and field.field_id in availability_table:
        listed = availability_table[field.field_id]
        return tuple(normalise_tier(item) for item in (listed or ()))
    return tuple(normalise_tier(item) for item in field.available_tiers)


def availability(
    field: DataFieldRecord,
    tier: str,
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> TierStatus:
    """``AVAILABLE`` / ``UNAVAILABLE`` / ``UNKNOWN`` — never a coin flip."""
    tiers = declared_tiers(field, availability_table)
    if not tiers:
        return UNKNOWN
    return AVAILABLE if normalise_tier(tier) in tiers else UNAVAILABLE


def available_at_tier(
    field: DataFieldRecord,
    tier: str,
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> bool | None:
    """``True``/``False``/``None``. ``None`` is the point: it is not ``False``.

    Callers that flatten this to a boolean with ``if available_at_tier(...)`` silently
    treat unknown as unavailable, which is the very deletion §3.1 forbids — so prefer
    :func:`availability`, whose three answers cannot be collapsed by accident.
    """
    status = availability(field, tier, availability_table)
    if status == UNKNOWN:
        return None
    return status == AVAILABLE


def unknown_count(
    fields: Sequence[DataFieldRecord],
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> int:
    """How many fields carry no tier metadata — a measurement, not an estimate."""
    return sum(
        1 for field in fields if not declared_tiers(field, availability_table)
    )


def unknown_ids(
    fields: Sequence[DataFieldRecord],
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> tuple[str, ...]:
    """The ids behind :func:`unknown_count`, in input order, for the annotation pass."""
    return tuple(
        field.field_id for field in fields
        if not declared_tiers(field, availability_table)
    )


def rejection_reason() -> ReasonCode:
    """The one reason stage 2 may write. Returned as the enum, never a literal (§40)."""
    return ReasonCode.NOT_AVAILABLE_AT_TIER


# ---------------------------------------------------------------------------------------
# Tier drops (``2.md:4339``). Dropping a tier blocks *re-simulating* an alpha that used a
# field the lower tier cannot see, so the loss has to be visible before someone queues the
# re-run and spends a slot discovering it.
# ---------------------------------------------------------------------------------------

DROP_CITATION = "2.md:4339"


@dataclass(frozen=True, slots=True)
class TierDropImpact:
    """What a move from ``from_tier`` to ``to_tier`` costs a specific set of dependencies.

    ``blocked_field_ids`` and ``unknown_field_ids`` are kept apart for the same reason
    :func:`availability` is tri-state: a field whose tier list is missing has not been
    shown to be lost, and folding it into ``blocked`` would report a block nobody measured.
    ``blocks_resimulation`` follows ``blocked`` alone -- an unknown is surfaced, never
    enforced.
    """

    from_tier: str
    to_tier: str
    blocked_field_ids: tuple[str, ...]
    unknown_field_ids: tuple[str, ...]
    blocks_resimulation: bool
    citation: str = DROP_CITATION


def tier_rank(tier: str) -> int | None:
    """Position of ``tier`` in B1's published order; ``None`` when B1 does not list it."""
    wanted = normalise_tier(tier)
    for index, name in enumerate(tier_order()):
        if normalise_tier(name) == wanted:
            return index
    return None


def is_downgrade(from_tier: str, to_tier: str) -> bool | None:
    """``True``/``False``/``None`` -- ``None`` when either tier is outside B1's table.

    An unrecognised tier name is not evidence of a downgrade. Returning ``False`` there
    would let a real drop through on a spelling B6 happens not to know.
    """
    before, after = tier_rank(from_tier), tier_rank(to_tier)
    if before is None or after is None:
        return None
    return after < before


def tier_drop_impact(
    fields: Sequence[DataFieldRecord],
    *,
    from_tier: str,
    to_tier: str,
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> TierDropImpact:
    """Which of ``fields`` an alpha could no longer be re-simulated with at ``to_tier``.

    Only fields that were *available* before and are *unavailable* after count as blocked.
    A field that was already unavailable at ``from_tier`` is not a new loss, and saying so
    would blame the tier change for a rejection that predates it.
    """
    blocked: list[str] = []
    unknown: list[str] = []
    for field in fields:
        before = availability(field, from_tier, availability_table)
        after = availability(field, to_tier, availability_table)
        if before == UNKNOWN or after == UNKNOWN:
            unknown.append(field.field_id)
        elif before == AVAILABLE and after == UNAVAILABLE:
            blocked.append(field.field_id)
    return TierDropImpact(
        from_tier=normalise_tier(from_tier),
        to_tier=normalise_tier(to_tier),
        blocked_field_ids=tuple(blocked),
        unknown_field_ids=tuple(unknown),
        blocks_resimulation=bool(blocked),
    )


def resimulation_verdict(
    fields: Sequence[DataFieldRecord],
    *,
    from_tier: str,
    to_tier: str,
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> Verdict:
    """The pre-simulation answer: may this alpha be re-simulated after the tier change?

    Refused with ``NOT_AVAILABLE_AT_TIER`` -- the same code stage 2 uses, because it is the
    same fact about the same field, seen later. The unknowns ride along in ``details`` so
    the surface that shows the refusal can also show what it could not check.
    """
    impact = tier_drop_impact(fields, from_tier=from_tier, to_tier=to_tier,
                              availability_table=availability_table)
    details = {
        "from_tier": impact.from_tier, "to_tier": impact.to_tier,
        "blocked_field_ids": impact.blocked_field_ids,
        "unknown_field_ids": impact.unknown_field_ids,
        "citation": DROP_CITATION,
    }
    if impact.blocks_resimulation:
        details["field_id"] = impact.blocked_field_ids[0]
        return Verdict(False, ReasonCode.NOT_AVAILABLE_AT_TIER.value, details)
    return Verdict(True, "", details)


def tier_marginal_ids(
    fields: Sequence[DataFieldRecord],
    *,
    tier: str,
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> tuple[str, ...]:
    """Fields available at ``tier`` and at no tier below it -- one drop from being lost.

    ``B6.md`` §7 calls these out as "worth surfacing when a candidate depends on a
    tier-marginal field": they are the fields whose availability is a property of the
    account's current standing rather than of the catalogue.
    """
    order = [normalise_tier(name) for name in tier_order()]
    rank = tier_rank(tier)
    if rank is None:
        return ()
    lower = order[:rank]
    marginal: list[str] = []
    for field in fields:
        if availability(field, tier, availability_table) != AVAILABLE:
            continue
        if all(
            availability(field, name, availability_table) == UNAVAILABLE
            for name in lower
        ):
            marginal.append(field.field_id)
    return tuple(marginal)


__all__ = [
    "AVAILABLE", "CITATION", "DROP_CITATION", "UNAVAILABLE", "UNKNOWN", "TierDropImpact",
    "TierStatus", "availability", "available_at_tier", "declared_tiers", "is_downgrade",
    "normalise_tier", "rejection_reason", "resimulation_verdict", "tier_drop_impact",
    "tier_marginal_ids", "tier_rank", "unknown_count", "unknown_ids",
]
