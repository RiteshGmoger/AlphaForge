"""Universe concurrency facts; unknown limits are never guessed."""

from __future__ import annotations

from dataclasses import dataclass


UNIVERSE_CONCURRENCY: dict[str, int | None] = {
    "MINVOL1M": None,
    "ILLIQUID_MINVOL1M": None,
}


@dataclass
class UniverseLimits:
    global_parent_cap: int = 8

    def __post_init__(self) -> None:
        self.observed_caps: dict[str, int] = {}

    def cap_for(self, universe: str) -> int | None:
        if universe in self.observed_caps:
            return self.observed_caps[universe]
        return UNIVERSE_CONCURRENCY.get(universe, self.global_parent_cap)

    def allows(self, universe: str, active: int, requested: int) -> bool:
        cap = self.cap_for(universe)
        return cap is None or active + requested <= cap

    def observe_resource_error(self, universe: str, active: int) -> int:
        cap = max(1, active)
        old = self.observed_caps.get(universe)
        self.observed_caps[universe] = min(old, cap) if old is not None else cap
        return self.observed_caps[universe]
