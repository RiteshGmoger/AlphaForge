"""Read-only data preparation for Dashboard 7.1."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

try:
    from ..cost_roi import CostROIDataLayer, CostROIDataset
    from ...memory_bank.query_api import MemoryBankQueryAPI
except ImportError:  # Support direct top-level ``core`` imports used by legacy callers.
    from ..cost_roi import CostROIDataLayer, CostROIDataset
    from memory_bank.query_api import MemoryBankQueryAPI


@dataclass(frozen=True)
class DashboardFilters:
    start: Optional[str] = None
    end: Optional[str] = None
    region: Optional[str] = None
    status: Optional[str] = None


@dataclass(frozen=True)
class DashboardSnapshot:
    refreshed_at: str
    filters: DashboardFilters
    funnel: Mapping[str, int]
    records: tuple[Mapping[str, Any], ...]
    defender: Mapping[str, Mapping[str, Any]]
    health: Mapping[str, Any]
    cost: Optional[CostROIDataset]
    acceptance_available: bool
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.cost is not None:
            data["cost"] = self.cost.to_dict()
        return data


class FunnelDataLayer:
    """Build one consistent filtered snapshot from existing read APIs."""

    def __init__(self, query_api: MemoryBankQueryAPI, cost_layer: Optional[CostROIDataLayer] = None,
                 health_provider: Any = None):
        self.query_api = query_api
        self.cost_layer = cost_layer or CostROIDataLayer(query_api)
        self.health_provider = health_provider

    def build(self, filters: DashboardFilters = DashboardFilters()) -> DashboardSnapshot:
        try:
            records = self.query_api.query(
                created_after=filters.start,
                created_before=filters.end,
                region=filters.region,
                final_decision=None if filters.status == "pending" else filters.status,
                include_archived=True,
            )
            if filters.end is not None:
                # 1.3 bounds are inclusive; dashboard windows use an explicit
                # inclusive user range and preserve that contract.
                records = [r for r in records if r.created_at <= filters.end]
            selected = [r for r in records if r.final_decision is None] if filters.status == "pending" else records
            status_counts = {"pending": 0, "rejected": 0, "kept": 0, "submitted": 0}
            rows = []
            defender: dict[str, Mapping[str, Any]] = {}
            health: dict[str, Any] = {}
            for record in selected:
                state = record.final_decision or "pending"
                if state in status_counts:
                    status_counts[state] += 1
                if record.defender_verdict is not None:
                    defender[record.trial_id] = record.defender_verdict
                if self.health_provider is not None:
                    try:
                        value = self.health_provider(record.trial_id)
                        if value is not None:
                            health[record.trial_id] = value.to_dict() if hasattr(value, "to_dict") else value
                    except (KeyError, LookupError):
                        pass
                rows.append({
                    "trial_id": record.trial_id,
                    "created_at": record.created_at,
                    "expression": record.expression_text,
                    "hypothesis": record.hypothesis_text,
                    "region": record.region,
                    "status": state,
                    "metrics": dict(record.metrics),
                    "critic": record.critic_verdict,
                    "defender": record.defender_verdict,
                    "explainer": record.explainer_verdict,
                    "leakage": record.leakage_verdict,
                    "skeptic": record.skeptic_verdict,
                    "judge": record.judge_verdict,
                    "orchestration": dict(record.metrics.get("orchestration", {}))
                    if isinstance(record.metrics.get("orchestration"), Mapping)
                    else {},
                })
            # 5.1 currently exposes date windows, not region/status slices.
            # Do not display an aggregate cost as if it matched narrower filters.
            cost = self.cost_layer.build(start=filters.start, end=filters.end) if not (filters.region or filters.status) else None
            return DashboardSnapshot(
                refreshed_at=datetime.now(timezone.utc).isoformat(),
                filters=filters,
                funnel={
                    "ideas": len({r.expression_text for r in selected}),
                    "trials": len(selected),
                    "survivors": status_counts["kept"] + status_counts["submitted"],
                    "submitted": status_counts["submitted"],
                    **status_counts,
                },
                records=tuple(rows), defender=defender, health=health, cost=cost,
                acceptance_available=bool(cost and cost.acceptance_data_available),
            )
        except Exception as exc:
            return DashboardSnapshot(
                refreshed_at=datetime.now(timezone.utc).isoformat(), filters=filters,
                funnel={}, records=(), defender={}, health={}, cost=None,
                acceptance_available=False, error=f"Memory Bank query failed: {exc}",
            )
