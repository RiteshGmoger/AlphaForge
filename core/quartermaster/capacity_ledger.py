"""Header-authoritative quota and local reservation accounting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..worldquant.rate_limit import RateLimitSnapshot, parse


@dataclass(frozen=True)
class CapacitySnapshot:
    parent_limit: int
    active_parents: int
    reserved_parents: int
    idle_parents: int
    quota_limit: int | None
    quota_remaining: int | None
    reset_seconds: int | None
    safety_floor: int
    source: str


class CapacityLedger:
    """Header-authoritative quota view.

    Deliberately holds **no** in-memory reservation accounting. Outstanding cost is
    derived from `qm_reservations` inside the same transaction that spends it
    (`Quartermaster._remaining_in_transaction`), because an in-memory counter is lost
    on a crash while the platform's spend is not. The header is the only source of
    truth for `remaining`; when it is absent we report `None` and callers refuse.
    """

    def __init__(self, *, safety_floor: int = 10) -> None:
        self.safety_floor = max(0, int(safety_floor))
        self._snapshot: RateLimitSnapshot | None = None

    def observe_headers(self, headers: Mapping[str, object] | RateLimitSnapshot) -> RateLimitSnapshot | None:
        observed = headers if isinstance(headers, RateLimitSnapshot) else parse(headers)
        if observed is None:
            return None
        previous = self._snapshot
        if previous is not None:
            observed = RateLimitSnapshot(
                observed.limit if observed.limit is not None else previous.limit,
                observed.remaining if observed.remaining is not None else previous.remaining,
                observed.reset_seconds if observed.reset_seconds is not None else previous.reset_seconds,
                observed.observed_at,
                observed.source,
            )
        self._snapshot = observed
        return observed

    def header_snapshot(self) -> RateLimitSnapshot | None:
        """The last observed rate-limit header snapshot, or None if never seen."""
        return self._snapshot

    def remaining(self) -> int | None:
        """Header-reported remaining simulations, or None when unobserved."""
        if self._snapshot is None:
            return None
        return self._snapshot.remaining

    def limit(self) -> int | None:
        return self._snapshot.limit if self._snapshot else None

    def snapshot(self, *, active_parents: int, reserved_parents: int, parent_limit: int,
                 quota_remaining: int | None = None) -> CapacitySnapshot:
        return CapacitySnapshot(
            parent_limit=parent_limit,
            active_parents=active_parents,
            reserved_parents=reserved_parents,
            idle_parents=max(0, parent_limit - active_parents - reserved_parents),
            quota_limit=self.limit(),
            quota_remaining=self.remaining() if quota_remaining is None else quota_remaining,
            reset_seconds=self._snapshot.reset_seconds if self._snapshot else None,
            safety_floor=self.safety_floor,
            source=self._snapshot.source if self._snapshot else "UNKNOWN",
        )
