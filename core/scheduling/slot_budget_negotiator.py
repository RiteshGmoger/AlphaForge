"""3.3 pacing/order layer for the existing simulation infrastructure."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Iterable, Optional

from ..slot_manager import SlotManager, SlotStatus
from ..simulation_counter import SimulationCounter


@dataclass(frozen=True)
class SimulationCandidate:
    candidate_id: str
    template: str
    region: str
    priority: Optional[float] = None
    planner_priority: Optional[float] = None
    sequence: int = 0

    @property
    def effective_priority(self) -> Optional[float]:
        if self.planner_priority is not None:
            return float(self.planner_priority)
        return float(self.priority) if self.priority is not None else None

    @classmethod
    def from_priority_sources(cls, *, candidate_id: str, template: str, region: str,
                              idea_priority: Any = None, planner_result: Any = None,
                              sequence: int = 0) -> "SimulationCandidate":
        """Adapt the real 3.6/2.14 result contracts without recalculating them."""
        return cls(candidate_id, template, region,
                   getattr(idea_priority, "priority_score", None),
                   getattr(planner_result, "priority_score", None), sequence)


@dataclass(frozen=True)
class ScheduleResult:
    scheduled: tuple[SimulationCandidate, ...]
    pending: tuple[SimulationCandidate, ...]
    capacity_slots: int
    capacity_requests: int
    daily_remaining: int | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "scheduled": [asdict(x) for x in self.scheduled],
            "pending": [asdict(x) for x in self.pending],
            "capacity_slots": self.capacity_slots,
            "capacity_requests": self.capacity_requests,
            "daily_remaining": self.daily_remaining,
            "reason": self.reason,
        }


class SlotBudgetNegotiator:
    """Order candidates without submitting or reserving simulator slots."""

    def __init__(self, slot_manager: SlotManager, simulation_counter: SimulationCounter):
        self.slot_manager = slot_manager
        self.simulation_counter = simulation_counter
        self._active_ids: set[str] = set()
        self.quartermaster = getattr(slot_manager, "quartermaster", None) or getattr(simulation_counter, "quartermaster", None)

    def mark_completed(self, candidate_id: str) -> None:
        self._active_ids.discard(candidate_id)

    def schedule(self, candidates: Iterable[SimulationCandidate]) -> ScheduleResult:
        unique: list[SimulationCandidate] = []
        seen = set(self._active_ids)
        for candidate in candidates:
            if not isinstance(candidate, SimulationCandidate) or not candidate.candidate_id or candidate.candidate_id in seen:
                continue
            seen.add(candidate.candidate_id)
            unique.append(candidate)

        try:
            if self.quartermaster is not None:
                capacity = self.quartermaster.capacity()
                slot_capacity = capacity.idle_parents
                idle = [True] * slot_capacity
                daily = {"remaining": capacity.quota_remaining}
            else:
                slot_snapshot = self.slot_manager.get_all_slots_status()
                idle = [slot.status == SlotStatus.IDLE for slot in slot_snapshot]
                slot_capacity = sum(idle)
                daily = self.simulation_counter.get_status()
            # B1 makes an unobserved X-Ratelimit-* quota explicitly unknown.
            # This scheduler is a dry-run/order layer; it may use available
            # slots while leaving real submission authorization to the later
            # Quartermaster, but it must never turn UNKNOWN into a number.
            raw_remaining = daily["remaining"]
            daily_remaining = None if raw_remaining is None else int(raw_remaining)
        except (AttributeError, KeyError, TypeError, ValueError, OSError):
            return ScheduleResult((), tuple(unique), 0, 0, 0, "capacity unavailable; scheduling deferred")

        capacity_requests = slot_capacity if daily_remaining is None else min(slot_capacity, max(0, daily_remaining))
        ordered = sorted(unique, key=lambda c: (
            c.effective_priority is None,
            -(c.effective_priority if c.effective_priority is not None else 0.0),
            c.sequence,
            c.candidate_id,
        ))
        scheduled: list[SimulationCandidate] = []
        for candidate in ordered:
            required = int(self.slot_manager.get_slots_required(candidate.region))
            if len(scheduled) >= capacity_requests:
                continue
            allocation = None
            for start in range(len(idle) - required + 1):
                if all(idle[start:start + required]):
                    allocation = range(start, start + required)
                    break
            if allocation is None:
                continue
            scheduled.append(candidate)
            for index in allocation:
                idle[index] = False
        scheduled_ids = {c.candidate_id for c in scheduled}
        pending = tuple(c for c in ordered if c.candidate_id not in scheduled_ids)
        self._active_ids.update(scheduled_ids)
        reason = "ordered by supplied priority; bounded by current slots and daily counter"
        if not scheduled and ordered:
            reason = "no safe capacity available; candidates remain pending"
        return ScheduleResult(tuple(scheduled), pending, slot_capacity, capacity_requests, daily_remaining, reason)
