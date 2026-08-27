"""Persisted, idempotent orchestration over existing research modules.

The orchestrator owns ordering and lifecycle state only. Existing modules keep
ownership of their verdicts, calculations, storage contracts, and safety gates.
"""
from __future__ import annotations

import copy
import hashlib
import threading
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

try:
    from memory_bank.ingest_api import MemoryBankWriter
    from memory_bank.query_api import MemoryBankQueryAPI
except ImportError:  # package import as generation_two.core.orchestration
    from ...memory_bank.ingest_api import MemoryBankWriter
    from ...memory_bank.query_api import MemoryBankQueryAPI


ORCHESTRATION_VERSION = "1"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
BLOCKED = "BLOCKED"
RUNNING = "RUNNING"
PENDING = "PENDING"


@dataclass(frozen=True)
class StageSnapshot:
    name: str
    status: str
    attempts: int
    reason: str
    error: Optional[str]
    result_ref: Optional[str]
    started_at: Optional[str]
    finished_at: Optional[str]


@dataclass(frozen=True)
class AnalysisResult:
    trial_id: str
    lifecycle_state: str
    overall_evidence_state: str
    stages: tuple[StageSnapshot, ...]
    blockers: tuple[str, ...]
    retryable_stages: tuple[str, ...]
    timeline: tuple[Mapping[str, Any], ...]
    alerts: tuple[Mapping[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "trial_id": self.trial_id,
            "lifecycle_state": self.lifecycle_state,
            "overall_evidence_state": self.overall_evidence_state,
            "stages": [asdict(stage) for stage in self.stages],
            "blockers": list(self.blockers),
            "retryable_stages": list(self.retryable_stages),
            "timeline": [dict(event) for event in self.timeline],
            "alerts": [dict(event) for event in self.alerts],
        }


class ResearchOrchestrator:
    """Run missing post-trial stages once, in dependency order.

    State is stored under ``TrialRecord.metrics['orchestration']``. Verdicts
    remain in their dedicated Trial Record fields. Retirement is assessed but
    never applied automatically.
    """

    STAGE_ORDER = (
        "simulation",
        "critic",
        "defender",
        "leakage",
        "crowding",
        "portfolio",
        "health",
        "skeptic",
        "judge",
        "retirement",
        "cost_roi",
        "alerts",
        "digest",
    )
    _RESULT_REFS = {
        "simulation": "TrialRecord.metrics.simulation_status",
        "critic": "TrialRecord.critic_verdict",
        "defender": "TrialRecord.defender_verdict",
        "leakage": "TrialRecord.leakage_verdict",
        "skeptic": "TrialRecord.skeptic_verdict",
        "judge": "TrialRecord.judge_verdict",
        "crowding": "TrialRecord.metrics.orchestration.results.crowding",
        "portfolio": "TrialRecord.metrics.orchestration.results.portfolio",
        "health": "TrialRecord.metrics.orchestration.results.health",
        "retirement": "TrialRecord.metrics.orchestration.results.retirement",
        "cost_roi": "TrialRecord.metrics.orchestration.results.cost_roi",
        "alerts": "TrialRecord.metrics.orchestration.results.alerts",
        "digest": "TrialRecord.metrics.orchestration.results.digest",
    }

    def __init__(
        self,
        *,
        writer: MemoryBankWriter,
        query_api: MemoryBankQueryAPI,
        defender: Any = None,
        leakage: Any = None,
        skeptic: Any = None,
        judge: Any = None,
        fleet_monitor: Any = None,
        portfolio: Any = None,
        crowding: Any = None,
        health_monitor: Any = None,
        retirement: Any = None,
        alert_system: Any = None,
        digest_generator: Any = None,
        now: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.writer = writer
        self.query_api = query_api
        self.defender = defender
        self.leakage = leakage
        self.skeptic = skeptic
        self.judge = judge
        self.fleet_monitor = fleet_monitor
        self.portfolio = portfolio
        self.crowding = crowding
        self.health_monitor = health_monitor
        self.retirement = retirement
        self.alert_system = alert_system
        self.digest_generator = digest_generator
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}

    @classmethod
    def build_default(
        cls,
        research_pipeline: Any,
        *,
        data_field_fetcher: Any = None,
        health_monitor: Any = None,
    ) -> "ResearchOrchestrator":
        try:
            from ..alerts import AlertSystem
            from ..crowding import CrowdingEstimator
            from ..digest import DigestGenerator
            from ..judge import JudgeAI
            from ..mining import CorrelationFleetMonitor
            from ..portfolio import PortfolioManagerAI
            from ..retirement import AlphaRetirementPolicy
            from ..skeptic import SkepticAI
            from ..leakage import LeakageBiasDetector
            from data_fetcher.provenance import DataFieldProvenanceCatalog
        except ImportError:  # package import as generation_two.core.orchestration
            from ..alerts import AlertSystem
            from ..crowding import CrowdingEstimator
            from ..digest import DigestGenerator
            from ..judge import JudgeAI
            from ..mining import CorrelationFleetMonitor
            from ..portfolio import PortfolioManagerAI
            from ..retirement import AlphaRetirementPolicy
            from ..skeptic import SkepticAI
            from ..leakage import LeakageBiasDetector
            from ...data_fetcher.provenance import DataFieldProvenanceCatalog
        query_api = research_pipeline.query_api
        writer = research_pipeline.writer
        leakage = None
        if data_field_fetcher is not None:
            leakage = LeakageBiasDetector(
                query_api,
                writer,
                DataFieldProvenanceCatalog(data_field_fetcher),
            )
        fleet = CorrelationFleetMonitor(query_api)
        return cls(
            writer=writer,
            query_api=query_api,
            defender=research_pipeline.defender,
            leakage=leakage,
            skeptic=SkepticAI(query_api, writer),
            judge=JudgeAI(query_api, writer),
            fleet_monitor=fleet,
            portfolio=PortfolioManagerAI(),
            crowding=CrowdingEstimator(query_api=query_api),
            health_monitor=health_monitor,
            retirement=AlphaRetirementPolicy(
                query_api=query_api,
                health_monitor=health_monitor,
                writer=writer,
            ),
            alert_system=AlertSystem(),
            digest_generator=DigestGenerator(query_api),
        )

    def analyze_trial(
        self,
        trial_id: str,
        *,
        retry_failed: bool = False,
        stages: Optional[Iterable[str]] = None,
    ) -> AnalysisResult:
        """Execute eligible missing stages and return the persisted snapshot."""
        requested = set(stages) if stages is not None else None
        unknown = set(requested or ()) - set(self.STAGE_ORDER)
        if unknown:
            raise ValueError(f"unknown orchestration stage(s): {sorted(unknown)}")
        with self._trial_lock(trial_id):
            record = self._require_record(trial_id)
            self._persist_inferred_state(record)
            for stage in self.STAGE_ORDER:
                if stage in {"simulation", "critic"}:
                    continue
                if requested is not None and stage not in requested:
                    continue
                record = self._require_record(trial_id)
                state = self._state(record)
                snapshot = state["stages"].get(stage, {})
                status = snapshot.get("status", PENDING)
                if status == COMPLETED:
                    continue
                if status == FAILED and not retry_failed:
                    break
                eligible, reason = self._eligibility(stage, record, state)
                if not eligible:
                    self._transition(trial_id, stage, BLOCKED, reason=reason)
                    continue
                self._transition(trial_id, stage, RUNNING, reason="Eligible stage started.")
                try:
                    result = self._run_stage(stage, self._require_record(trial_id))
                except Exception as exc:
                    self._transition(
                        trial_id,
                        stage,
                        FAILED,
                        reason="Stage failed without changing prior completed evidence.",
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    break
                self._transition(
                    trial_id,
                    stage,
                    COMPLETED,
                    reason=self._completion_reason(stage, result),
                    result=result,
                )
            self._update_lifecycle(trial_id)
            return self.describe_trial(trial_id)

    def describe_trial(self, trial_id: str) -> AnalysisResult:
        """Return a read-only workbench snapshot; never executes a stage."""
        record = self._require_record(trial_id)
        state = self._state(record)
        self._infer_canonical_stages(record, state)
        stages = tuple(
            self._snapshot(name, state["stages"].get(name, {}))
            for name in self.STAGE_ORDER
        )
        blockers = tuple(
            f"{stage.name}: {stage.reason}"
            for stage in stages
            if stage.status == BLOCKED
        )
        retryable = tuple(stage.name for stage in stages if stage.status == FAILED)
        results = state.get("results", {})
        alerts = results.get("alerts", {}).get("events", [])
        timeline = sorted(
            state.get("events", ()),
            key=lambda event: (str(event.get("timestamp", "")), str(event.get("event_id", ""))),
        )
        return AnalysisResult(
            trial_id=trial_id,
            lifecycle_state=state.get("current_state") or self._lifecycle(record, state),
            overall_evidence_state=self._evidence_state(record, state),
            stages=stages,
            blockers=blockers,
            retryable_stages=retryable,
            timeline=tuple(timeline),
            alerts=tuple(alerts if isinstance(alerts, list) else ()),
        )

    def preview_trial(self, trial_id: str) -> dict[str, Any]:
        """Dry-run/read-only boundary used by Sleep Mode."""
        return self.describe_trial(trial_id).to_dict()

    def trials_needing_attention(self) -> tuple[AnalysisResult, ...]:
        results = []
        for record in self.query_api.query(include_archived=True):
            result = self.describe_trial(record.trial_id)
            if result.retryable_stages or result.blockers or result.lifecycle_state != "RESEARCH_COMPLETE":
                results.append(result)
        return tuple(results)

    def _eligibility(
        self, stage: str, record: Any, state: Mapping[str, Any]
    ) -> tuple[bool, str]:
        success = record.metrics.get("simulation_success") is True
        if stage == "defender":
            if not success:
                return False, "Defender requires a successful simulation."
            if record.metrics.get("defender_status") == "unavailable":
                return True, "Defender retry is available after the recorded provider/check failure."
            return (self.defender is not None, "Defender is not configured.")
        if not success:
            return False, "Post-trial analysis requires a successful simulation."
        if stage == "leakage":
            return (self.leakage is not None, "Data provenance catalog is unavailable.")
        if stage == "crowding":
            if self.crowding is None:
                return False, "Crowding estimator is not configured."
            population = self.query_api.query(include_archived=True)
            return (len(population) >= 2, "Crowding requires at least one other Trial Record.")
        if stage == "portfolio":
            if self.portfolio is None or self.fleet_monitor is None:
                return False, "Portfolio/fleet analysis is not configured."
            if not record.defender_verdict:
                return False, "Portfolio analysis requires persisted Defender evidence."
            if not record.pnl_series:
                return False, "Portfolio analysis requires candidate PnL history."
            members = [
                item for item in self.fleet_monitor.get_fleet_members()
                if item.get("trial_id") != record.trial_id
            ]
            return (bool(members), "Portfolio analysis requires another kept/submitted fleet member.")
        if stage == "health":
            return (self.health_monitor is not None, "Health monitor is not configured.")
        if stage == "skeptic":
            if self.skeptic is None:
                return False, "Skeptic is not configured."
            if record.final_decision not in {"kept", "submitted"}:
                return False, "Skeptic requires a human/policy survivor decision (kept or submitted)."
            minimum = getattr(getattr(self.skeptic, "config", None), "minimum_observations", 3)
            return (
                len(record.pnl_series) >= minimum,
                f"Skeptic requires at least {minimum} PnL observations.",
            )
        if stage == "judge":
            if self.judge is None:
                return False, "Judge is not configured."
            missing = [
                name for name, value in (
                    ("Critic", record.critic_verdict),
                    ("Defender", record.defender_verdict),
                    ("Skeptic", record.skeptic_verdict),
                ) if not value
            ]
            return (not missing, "Judge is waiting for " + ", ".join(missing) + " evidence.")
        if stage == "retirement":
            if self.retirement is None:
                return False, "Retirement policy is not configured."
            results = state.get("results", {})
            health = results.get("health", {})
            marginal = results.get("portfolio", {})
            if health.get("sufficient_history") is not True:
                return False, "Retirement requires sufficient 3.4 health history."
            if marginal.get("evidence_sufficient") is not True:
                return False, "Retirement requires sufficient 2.12 marginal-value evidence."
            return True, "Retirement eligibility can be assessed; application remains human-controlled."
        if stage == "cost_roi":
            return True, "Canonical usage events can be summarized through 1.3."
        if stage == "alerts":
            return (self.alert_system is not None, "Alert engine is not configured.")
        if stage == "digest":
            return (self.digest_generator is not None, "Digest generator is not configured.")
        return False, "Stage has no orchestration runner."

    def _run_stage(self, stage: str, record: Any) -> Any:
        if stage == "defender":
            payload = dict(record.metrics)
            payload.update({
                "target_trial_id": record.trial_id,
                "trial_id": record.trial_id,
                "template": record.expression_text,
                "expression": record.expression_text,
                "region": record.region,
                "settings": record.metrics.get("simulation_settings", {}),
                "success": record.metrics.get("simulation_success") is True,
                "pnl_series": dict(record.pnl_series),
            })
            return self.defender.evaluate(payload, target_trial_id=record.trial_id)
        if stage == "leakage":
            return self.leakage.evaluate(record.trial_id)
        if stage == "crowding":
            return self.crowding.evaluate_trial(record.trial_id)
        if stage == "portfolio":
            try:
                fleet = self.fleet_monitor.evaluate_candidate(
                    expression=record.expression_text,
                    returns=record.pnl_series,
                    exclude_trial_id=record.trial_id,
                )
            except TypeError:
                fleet = self.fleet_monitor.evaluate_candidate(
                    expression=record.expression_text,
                    returns=record.pnl_series,
                )
            return self.portfolio.evaluate(record.defender_verdict, fleet)
        if stage == "health":
            self.health_monitor.track_alpha(
                record.trial_id,
                {
                    "sharpe": record.metrics.get("sharpe", 0.0),
                    "fitness": record.metrics.get("fitness", 0.0),
                    "returns": record.metrics.get("returns", 0.0),
                    "turnover": record.metrics.get("turnover"),
                    "max_drawdown": record.metrics.get("max_drawdown"),
                },
            )
            return self.health_monitor.get_alpha_health_status(record.trial_id)
        if stage == "skeptic":
            return self.skeptic.evaluate(record.trial_id)
        if stage == "judge":
            return self.judge.judge_trial(record.trial_id, persist=True)
        if stage == "retirement":
            marginal = self._state(record).get("results", {}).get("portfolio", {})
            return self.retirement.evaluate_trial(record.trial_id, marginal)
        if stage == "cost_roi":
            events = [event for event in self.query_api.llm_usage() if event.trial_id == record.trial_id]
            total_tokens = sum(event.total_tokens or 0 for event in events)
            costs = [event.monetary_cost for event in events if event.monetary_cost is not None]
            return {
                "usage_event_ids": [event.event_id for event in events],
                "usage_event_count": len(events),
                "total_tokens": total_tokens,
                "monetary_cost": sum(costs) if costs else None,
                "limitations": (
                    "Pre-Trial generation usage is unlinked when no Trial ID existed yet."
                    if not events else
                    "Only usage events carrying this canonical Trial ID are included."
                ),
            }
        if stage == "alerts":
            rule_verdicts = record.metrics.get("rule_verdicts", ())
            events = self.alert_system.evaluate(
                defender=record.defender_verdict,
                rule_verdicts=rule_verdicts,
                source_window=f"trial:{record.trial_id}",
            )
            return {"events": [_as_dict(event) for event in events]}
        if stage == "digest":
            end = self._timestamp()
            digest = self.digest_generator.generate("daily", record.created_at, end)
            data = _as_dict(digest)
            return {
                "period_kind": data.get("period_kind"),
                "period_start": data.get("period_start"),
                "period_end": data.get("period_end"),
                "generated_at": data.get("generated_at"),
                "trial_count": data.get("trial_count"),
                "survivor_count": data.get("survivor_count"),
                "submitted_count": data.get("submitted_count"),
                "error": data.get("error"),
                "content_available": data.get("error") is None,
            }
        raise ValueError(f"stage {stage!r} has no runner")

    def _persist_inferred_state(self, record: Any) -> None:
        state = self._state(record)
        before = copy.deepcopy(state)
        self._infer_canonical_stages(record, state)
        if state != before:
            self._write_state(record.trial_id, state)

    def _infer_canonical_stages(self, record: Any, state: dict[str, Any]) -> None:
        simulation = record.metrics.get("simulation_status")
        if simulation in {"success", "failed", "failed_to_submit", "not_submitted"}:
            reason = f"Canonical simulation status is {simulation}."
            self._infer_complete(
                state,
                record.trial_id,
                "simulation",
                reason,
                timestamp=_coerce_timestamp(record.metrics.get("timestamp")),
            )
        if record.critic_verdict:
            self._infer_complete(
                state,
                record.trial_id,
                "critic",
                "Canonical Critic verdict is persisted.",
                timestamp=_mapping_timestamp(record.critic_verdict),
            )
        if record.defender_verdict:
            self._infer_complete(
                state,
                record.trial_id,
                "defender",
                "Canonical Defender verdict is persisted.",
                timestamp=_mapping_timestamp(record.defender_verdict),
            )
        elif record.metrics.get("defender_status") == "unavailable":
            self._infer_failed(
                state,
                record.trial_id,
                "defender",
                record.metrics.get("defender_error") or "Defender was unavailable during simulation finalization.",
            )
        for stage, value in (
            ("leakage", record.leakage_verdict),
            ("skeptic", record.skeptic_verdict),
            ("judge", record.judge_verdict),
        ):
            if value:
                self._infer_complete(
                    state,
                    record.trial_id,
                    stage,
                    f"Canonical {stage.title()} verdict is persisted.",
                    timestamp=_mapping_timestamp(value),
                )
        results = state.get("results", {})
        for stage in ("crowding", "portfolio", "health", "retirement", "cost_roi", "alerts", "digest"):
            if stage in results:
                self._infer_complete(state, record.trial_id, stage, "Persisted orchestration result is available.")

    def _infer_complete(
        self,
        state: dict[str, Any],
        trial_id: str,
        stage: str,
        reason: str,
        *,
        timestamp: Optional[str] = None,
    ) -> None:
        current = state["stages"].get(stage, {})
        if current.get("status") == COMPLETED:
            return
        now = timestamp or self._timestamp()
        state["stages"][stage] = {
            **current,
            "status": COMPLETED,
            "attempts": int(current.get("attempts", 0)),
            "reason": reason,
            "error": None,
            "finished_at": current.get("finished_at") or now,
            "result_ref": self._RESULT_REFS.get(stage),
        }
        self._append_event(state, trial_id, stage, COMPLETED, reason, timestamp=now)

    def _infer_failed(self, state: dict[str, Any], trial_id: str, stage: str, error: str) -> None:
        current = state["stages"].get(stage, {})
        if current.get("status") in {COMPLETED, FAILED}:
            return
        state["stages"][stage] = {
            **current,
            "status": FAILED,
            "attempts": max(1, int(current.get("attempts", 0))),
            "reason": "Canonical pipeline recorded the stage as unavailable.",
            "error": error,
            "finished_at": self._timestamp(),
            "result_ref": self._RESULT_REFS.get(stage),
        }
        self._append_event(state, trial_id, stage, FAILED, error)

    def _transition(
        self,
        trial_id: str,
        stage: str,
        status: str,
        *,
        reason: str,
        error: Optional[str] = None,
        result: Any = None,
    ) -> None:
        record = self._require_record(trial_id)
        state = self._state(record)
        current = state["stages"].get(stage, {})
        attempts = int(current.get("attempts", 0)) + (1 if status == RUNNING else 0)
        now = self._timestamp()
        entry = {
            **current,
            "status": status,
            "attempts": attempts,
            "reason": reason,
            "error": error,
            "result_ref": self._RESULT_REFS.get(stage),
        }
        if status == RUNNING:
            entry["started_at"] = now
            entry["finished_at"] = None
        elif status in {COMPLETED, FAILED, BLOCKED}:
            entry["finished_at"] = now
        state["stages"][stage] = entry
        if status == COMPLETED and result is not None and stage not in {"defender", "leakage", "skeptic", "judge"}:
            state["results"][stage] = _as_dict(result)
        self._append_event(state, trial_id, stage, status, error or reason)
        self._write_state(trial_id, state)

    def _append_event(
        self,
        state: dict[str, Any],
        trial_id: str,
        stage: str,
        status: str,
        detail: str,
        *,
        timestamp: Optional[str] = None,
    ) -> None:
        attempt = int(state["stages"].get(stage, {}).get("attempts", 0))
        identity = f"{trial_id}|{stage}|{status}|{attempt}|{detail}"
        event_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        if any(event.get("event_id") == event_id for event in state["events"]):
            return
        state["events"].append({
            "event_id": event_id,
            "stage": stage,
            "event_type": f"STAGE_{status}",
            "timestamp": timestamp or self._timestamp(),
            "status": status,
            "detail": detail,
            "evidence_refs": [self._RESULT_REFS[stage]] if stage in self._RESULT_REFS else [],
        })

    def _update_lifecycle(self, trial_id: str) -> None:
        record = self._require_record(trial_id)
        state = self._state(record)
        state["current_state"] = self._lifecycle(record, state)
        state["updated_at"] = self._timestamp()
        self._write_state(trial_id, state)

    def _lifecycle(self, record: Any, state: Mapping[str, Any]) -> str:
        simulation = record.metrics.get("simulation_status")
        if simulation in {"failed", "failed_to_submit", "not_submitted"}:
            return "TERMINAL_REJECTED"
        statuses = {name: value.get("status") for name, value in state.get("stages", {}).items()}
        if FAILED in statuses.values():
            return "POST_ANALYSIS_BLOCKED"
        if record.judge_verdict:
            return "RESEARCH_COMPLETE"
        core = ("leakage", "health", "cost_roi", "alerts", "digest")
        if all(statuses.get(name) in {COMPLETED, BLOCKED} for name in core):
            return "HUMAN_REVIEW"
        if simulation == "success":
            return "POST_ANALYSIS"
        if record.critic_verdict:
            return "VALIDATED"
        return "CREATED"

    def _evidence_state(self, record: Any, state: Mapping[str, Any]) -> str:
        statuses = [value.get("status") for value in state.get("stages", {}).values()]
        if FAILED in statuses:
            return "BLOCKED_RETRY_AVAILABLE"
        if record.judge_verdict:
            return str(record.judge_verdict.get("final_verdict", "RESEARCH_COMPLETE"))
        if record.metrics.get("simulation_success") is not True:
            return "NOT_APPLICABLE"
        if record.final_decision not in {"kept", "submitted"}:
            return "SIMULATION_EVIDENCE_READY_HUMAN_DECISION_PENDING"
        return "EVIDENCE_ACCUMULATING"

    def _state(self, record: Any) -> dict[str, Any]:
        raw = record.metrics.get("orchestration")
        if not isinstance(raw, Mapping):
            raw = {}
        state = copy.deepcopy(dict(raw))
        state.setdefault("version", ORCHESTRATION_VERSION)
        state.setdefault("current_state", None)
        state.setdefault("updated_at", None)
        state.setdefault("stages", {})
        state.setdefault("events", [])
        state.setdefault("results", {})
        return state

    def _write_state(self, trial_id: str, state: Mapping[str, Any]) -> None:
        record = self._require_record(trial_id)
        metrics = dict(record.metrics)
        metrics["orchestration"] = copy.deepcopy(dict(state))
        self.writer.log_trial({"metrics": metrics}, trial_id=trial_id)

    def _require_record(self, trial_id: str) -> Any:
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"no Trial Record with trial_id={trial_id!r}")
        return record

    def _trial_lock(self, trial_id: str) -> threading.RLock:
        with self._locks_guard:
            return self._locks.setdefault(trial_id, threading.RLock())

    def _timestamp(self) -> str:
        value = self._now()
        if value.tzinfo is None:
            raise ValueError("orchestration clock must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _snapshot(name: str, value: Mapping[str, Any]) -> StageSnapshot:
        return StageSnapshot(
            name=name,
            status=str(value.get("status", PENDING)),
            attempts=int(value.get("attempts", 0)),
            reason=str(value.get("reason", "Not analyzed yet.")),
            error=value.get("error"),
            result_ref=value.get("result_ref"),
            started_at=value.get("started_at"),
            finished_at=value.get("finished_at"),
        )

    @staticmethod
    def _completion_reason(stage: str, result: Any) -> str:
        data = _as_dict(result)
        if stage == "retirement":
            return f"Retirement assessment completed with {data.get('decision', 'NO_DECISION')}; no tracking state was changed."
        if stage == "portfolio" and data.get("evidence_sufficient") is False:
            return "Portfolio analysis completed with explicit insufficient evidence."
        if stage == "crowding" and data.get("evidence_sufficient") is False:
            return "Crowding analysis completed with explicit insufficient evidence."
        return "Stage completed and supporting evidence was persisted."


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return _json_safe(copy.deepcopy(dict(value)))
    if hasattr(value, "to_dict"):
        result = value.to_dict()
        return _json_safe(copy.deepcopy(dict(result))) if isinstance(result, Mapping) else {}
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if hasattr(value, "__dict__"):
        return _json_safe(copy.deepcopy(dict(value.__dict__)))
    return {"value": str(value)}


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).isoformat()
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return value


def _mapping_timestamp(value: Any) -> Optional[str]:
    if not isinstance(value, Mapping):
        return None
    for key in ("timestamp", "generated_at", "decision_timestamp"):
        timestamp = _coerce_timestamp(value.get(key))
        if timestamp is not None:
            return timestamp
    return None


def _coerce_timestamp(value: Any) -> Optional[str]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc).isoformat()
    return None
