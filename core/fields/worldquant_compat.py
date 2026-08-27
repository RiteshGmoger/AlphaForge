from __future__ import annotations
from core.worldquant.capability_profile import TIER_ACCESS
from core.worldquant.thresholds import TURNOVER_RANGE

def turnover_band() -> tuple[float, float]:
    return tuple(TURNOVER_RANGE)

def tier_order() -> tuple[str, ...]:
    """The tiers B1 publishes, least access first (``2.md:4331``).

    Derived from ``TIER_ACCESS``'s field share rather than written out as a list, so the
    order stays whatever B1 says it is; B6 must not hold a second opinion about which tier
    outranks which. Tiers absent from that table have no rank here, which is deliberate --
    :func:`core.fields.tier_availability.tier_rank` answers ``None`` for them instead of
    guessing a position.
    """
    return tuple(
        name for name, access in
        sorted(TIER_ACCESS.items(), key=lambda item: float(item[1]["fields"]))
    )

def tier_field_share(tier: str) -> float | None:
    """B1's published share of the catalogue for ``tier``; ``None`` if unlisted.

    A population figure, and only ever used as one: §3.1 forbids turning "Gold gets 50%"
    into a decision about any individual field.
    """
    for name, access in TIER_ACCESS.items():
        if name.strip().upper() == str(tier).strip().upper():
            return float(access["fields"])
    return None
