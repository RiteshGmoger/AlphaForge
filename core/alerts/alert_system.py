"""7.4 structured alert evaluation with deterministic identity/deduplication."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional


@dataclass(frozen=True)
class AlertConfig:
    strong_candidate_threshold: float = 0.8
    quota_remaining_threshold: int = 500

    def __post_init__(self) -> None:
        if not 0.0 <= self.strong_candidate_threshold <= 1.0:
            raise ValueError("strong_candidate_threshold must be between 0 and 1")
        if self.quota_remaining_threshold < 0:
            raise ValueError("quota_remaining_threshold must be non-negative")


@dataclass(frozen=True)
class AlertEvent:
    event_id: str
    alert_type: str
    severity: str
    created_at: str
    source_module: str
    source_entity_id: Optional[str]
    title: str
    reason: str
    evidence: Mapping[str, Any]
    deduplication_key: str
    status: str = "fired"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AlertSystem:
    """Consume existing source findings; never recompute their signals."""

    def __init__(self, config: Optional[AlertConfig] = None):
        self.config = config or AlertConfig()
        self._seen: set[str] = set()

    def evaluate(self, *, defender: Any = None, rule_verdicts: Iterable[Any] = (), schedule: Any = None,
                 provider_health: Any = None, drift_reports: Iterable[Any] = (), now: Optional[datetime] = None,
                 source_window: Optional[str] = None) -> tuple[AlertEvent, ...]:
        timestamp = (now or datetime.now(timezone.utc)).isoformat()
        events: list[AlertEvent] = []
        events.extend(self._strong_candidate(defender, timestamp, source_window))
        events.extend(self._quota(schedule, timestamp, source_window))
        events.extend(self._rules(rule_verdicts, timestamp, source_window))
        events.extend(self._provider(provider_health, timestamp, source_window))
        events.extend(self._drift(drift_reports, timestamp, source_window))
        unique: list[AlertEvent] = []
        for event in events:
            if event.event_id in self._seen:
                continue
            self._seen.add(event.event_id)
            unique.append(event)
        return tuple(unique)

    def _strong_candidate(self, value: Any, timestamp: str, window: Optional[str]) -> list[AlertEvent]:
        data = _mapping(value)
        if not data:
            return []
        score = data.get("probability_of_real")
        if not _number(score) or float(score) < self.config.strong_candidate_threshold:
            return []
        entity = data.get("target_trial_id") or data.get("trial_id")
        return [self._event("strong_candidate", "info", "defender_ai", entity, "Strong candidate", f"Defender probability-of-real {score} meets configured threshold {self.config.strong_candidate_threshold}.", {"probability_of_real": score, "threshold": self.config.strong_candidate_threshold, "defender": data}, window, "strong_candidate")]

    def _quota(self, value: Any, timestamp: str, window: Optional[str]) -> list[AlertEvent]:
        data = _mapping(value)
        if not data or "daily_remaining" not in data and "remaining" not in data:
            return []
        remaining = data.get("daily_remaining", data.get("remaining"))
        if not _number(remaining) or float(remaining) > self.config.quota_remaining_threshold:
            return []
        return [self._event("quota_near_limit", "warning", "slot_budget_negotiator", None, "Simulation quota near limit", f"Upstream capacity reports {remaining} remaining, at or below configured threshold {self.config.quota_remaining_threshold}.", {"remaining": remaining, "threshold": self.config.quota_remaining_threshold, "capacity": data}, window, "quota_near_limit")]

    def _rules(self, values: Iterable[Any], timestamp: str, window: Optional[str]) -> list[AlertEvent]:
        result = []
        for verdict in values:
            data = _mapping(verdict)
            if data.get("verdict") not in {"fail", "warn"}:
                continue
            rule_id = data.get("rule_id") or "unknown-rule"
            result.append(self._event("rule_violation", "critical" if data.get("verdict") == "fail" else "warning", "rule_engine", data.get("trial_id"), f"Rule {rule_id} {data.get('verdict')}", data.get("reasoning", "Rule Engine reported a violation."), data, window, f"rule:{rule_id}:{data.get('rule_version', '')}:{data.get('trial_id', '')}"))
        return result

    def _provider(self, value: Any, timestamp: str, window: Optional[str]) -> list[AlertEvent]:
        data = _mapping(value)
        status = data.get("status")
        if status != "outage":
            return []
        return [self._event("provider_outage", "critical", str(data.get("provider", "ollama")), None, "Provider outage", data.get("reason", "Provider health source reports an outage."), data, window, f"provider:{data.get('provider', 'ollama')}:outage")]

    def _drift(self, reports: Iterable[Any], timestamp: str, window: Optional[str]) -> list[AlertEvent]:
        result = []
        for report in reports:
            data = _mapping(report)
            findings = data.get("findings", getattr(report, "findings", ()))
            for finding in findings:
                item = _mapping(finding)
                drift_type = item.get("drift_type")
                if not drift_type or drift_type == "CACHE_STALE":
                    continue
                key = f"{drift_type}:{item.get('region')}:{item.get('universe')}:{item.get('field')}"
                result.append(self._event("dataset_drift", "critical" if item.get("severity") == "critical" else "warning", "dataset_drift_watchdog", item.get("field"), f"Dataset drift: {drift_type}", item.get("explanation", "4.4 reported structural drift."), item, window, key))
        return result

    def _event(self, alert_type: str, severity: str, source: str, entity: Optional[str], title: str, reason: str, evidence: Mapping[str, Any], window: Optional[str], condition: str) -> AlertEvent:
        key_data = {"alert_type": alert_type, "source": source, "entity": entity, "condition": condition, "window": window}
        key = json.dumps(key_data, sort_keys=True, default=str)
        event_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        return AlertEvent(event_id, alert_type, severity, datetime.now(timezone.utc).isoformat(), source, entity, title, reason, dict(evidence), key, "fired")


def _mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "to_dict"):
        result = value.to_dict()
        return dict(result) if isinstance(result, Mapping) else {}
    if hasattr(value, "__dict__"):
        return dict(value.__dict__)
    return {}


def _number(value: Any) -> bool:
    try:
        return value is not None and float(value) == float(value)
    except (TypeError, ValueError):
        return False
