"""Module 5.1: on-demand cost/ROI data layer for future Dashboard 7.1."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

try:
    from ..memory_bank.query_api import MemoryBankQueryAPI
    from ..storage.trial_record_storage import LLMUsageEvent
except ImportError:  # Support legacy top-level ``core`` imports.
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.trial_record_storage import LLMUsageEvent


@dataclass(frozen=True)
class CostROIDataset:
    window_start: str | None
    window_end: str | None
    total_events: int
    total_tokens: int | None
    events_missing_tokens: int
    total_monetary_cost: float | None
    events_missing_cost: int
    linked_events: int
    unlinked_events: int
    unmatched_trial_ids: int
    survivor_count: int
    accepted_count: int
    acceptance_data_available: bool
    spend_on_survivors_tokens: int | None
    spend_on_survivors_cost: float | None
    cost_per_survivor: float | None
    cost_per_accepted_alpha: float | None
    breakdown: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CostROIDataLayer:
    """Aggregate real 1.3 Trial Records and durable LLM usage events."""

    _SURVIVOR_STATES = frozenset({"kept", "submitted"})

    def __init__(self, query_api: MemoryBankQueryAPI) -> None:
        self.query_api = query_api

    def build(
        self,
        *,
        start: str | None = None,
        end: str | None = None,
    ) -> CostROIDataset:
        _validate_window(start, end)
        events = [
            event for event in self.query_api.llm_usage()
            # Failure rows exist for provider observability and carry no token
            # or cost data; counting them would make every window look as if
            # cost data were missing.
            if event.status == "success" and _in_window(event.timestamp, start, end)
        ]
        records = {
            record.trial_id: record
            for record in self.query_api.query(include_archived=True)
        }
        linked = [event for event in events if event.trial_id in records]
        unmatched = [
            event for event in events
            if event.trial_id is not None and event.trial_id not in records
        ]
        survivors = {
            trial_id for trial_id, record in records.items()
            if record.final_decision in self._SURVIVOR_STATES
        }
        linked_survivor = [event for event in linked if event.trial_id in survivors]
        token_total, missing_tokens = _token_total(events)
        survivor_tokens, _ = _token_total(linked_survivor)
        monetary_total, missing_cost = _money_total(events)
        survivor_cost, survivor_missing_cost = _money_total(linked_survivor)
        complete_money = bool(events) and missing_cost == 0
        complete_survivor_money = bool(linked_survivor) and survivor_missing_cost == 0
        breakdown = _breakdown(events, records)
        return CostROIDataset(
            window_start=start,
            window_end=end,
            total_events=len(events),
            total_tokens=token_total,
            events_missing_tokens=missing_tokens,
            total_monetary_cost=monetary_total if complete_money else None,
            events_missing_cost=missing_cost,
            linked_events=len(linked),
            unlinked_events=sum(event.trial_id is None for event in events),
            unmatched_trial_ids=len(unmatched),
            survivor_count=len(survivors),
            accepted_count=0,
            acceptance_data_available=False,
            spend_on_survivors_tokens=survivor_tokens,
            spend_on_survivors_cost=survivor_cost if complete_survivor_money else None,
            cost_per_survivor=(
                survivor_cost / len(survivors)
                if survivors and complete_survivor_money
                else None
            ),
            cost_per_accepted_alpha=None,
            breakdown=tuple(breakdown),
        )


def _token_total(events: list[LLMUsageEvent]) -> tuple[int | None, int]:
    if not events:
        return 0, 0
    values: list[int] = []
    missing = 0
    for event in events:
        total = event.total_tokens
        if total is None and event.prompt_tokens is not None and event.completion_tokens is not None:
            total = event.prompt_tokens + event.completion_tokens
        if total is None:
            missing += 1
        else:
            values.append(total)
    return (sum(values) if values else None), missing


def _money_total(events: list[LLMUsageEvent]) -> tuple[float | None, int]:
    values = [event.monetary_cost for event in events]
    missing = sum(value is None for value in values)
    known = [value for value in values if value is not None]
    return (sum(known) if known else None), missing


def _breakdown(events: list[LLMUsageEvent], records: dict[str, Any]) -> list[dict[str, Any]]:
    groups: dict[tuple[str | None, str | None, str | None, str | None], list[LLMUsageEvent]] = {}
    for event in events:
        key = (event.role, event.provider, event.model, event.tier)
        groups.setdefault(key, []).append(event)
    result = []
    for (role, provider, model, tier), group in sorted(groups.items(), key=lambda item: repr(item[0])):
        tokens, missing_tokens = _token_total(group)
        money, missing_cost = _money_total(group)
        linked_survivor = sum(
            event.trial_id in records
            and records[event.trial_id].final_decision in CostROIDataLayer._SURVIVOR_STATES
            for event in group
        )
        result.append({
            "role": role,
            "provider": provider,
            "model": model,
            "tier": tier,
            "event_count": len(group),
            "total_tokens": tokens,
            "events_missing_tokens": missing_tokens,
            "monetary_cost": money if missing_cost == 0 else None,
            "events_missing_cost": missing_cost,
            "survivor_linked_event_count": linked_survivor,
        })
    return result


def _validate_window(start: str | None, end: str | None) -> None:
    for value in (start, end):
        if value is not None:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("cost window timestamps must include a timezone")
    if start is not None and end is not None and _timestamp(start) > _timestamp(end):
        raise ValueError("start must not be after end")


def _in_window(timestamp: str, start: str | None, end: str | None) -> bool:
    value = _timestamp(timestamp)
    if start is not None and value < _timestamp(start):
        return False
    if end is not None and value > _timestamp(end):
        return False
    return True


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("usage timestamps must include a timezone")
    return parsed
