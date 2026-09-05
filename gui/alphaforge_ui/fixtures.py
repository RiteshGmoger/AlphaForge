"""Deterministic, explicitly mock-only read models and event states."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from ...core.worldquant.thresholds import (
        WEIGHT_LIMIT_IS_SUBMISSION,
        WEIGHT_LIMIT_OS_MANDATORY,
    )
except ImportError:  # Legacy Workflow imports this package as top-level ``gui``.
    from core.worldquant.thresholds import (
        WEIGHT_LIMIT_IS_SUBMISSION,
        WEIGHT_LIMIT_OS_MANDATORY,
    )
from .contracts import (
    EVENT_TYPES, ControlTowerDTO, EventEnvelope, GlobalState,
    HypothesisWorkspaceDTO, SimulationCampaignDTO, QuartermasterDTO,
    EvidencePacketDTO, CouncilDTO, SubmissionBoardDTO, ExperimentGraphDTO,
    ResearchFrontierDTO, PyramidStrategyDTO, ProviderHealthDTO,
    FailureIntelligenceDTO, SystemHealthDTO, AuditLogDTO, ChatReadModelDTO,
    DatasetFunnelDTO, AlphaPortfolioDTO, ComplianceDTO,
)


class FixtureReadModelProvider:
    """Single source of mock data for the UI track; never reaches a backend."""

    marker = "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"

    def __init__(self) -> None:
        self.state = GlobalState.LIVE
        self._updated = datetime.now(timezone.utc).isoformat()

    @property
    def last_updated(self) -> str:
        return self._updated

    def set_state(self, state: GlobalState) -> None:
        self.state = GlobalState(state)

    def control_tower(self) -> ControlTowerDTO:
        quartermaster = self.quartermaster()
        return ControlTowerDTO(
            programs=self.programs(),
            active_hypotheses=self.hypotheses(),
            simulation_capacity={
                "active_parents": quartermaster.active_parents,
                "reserved_parents": quartermaster.reserved_parents,
                "queued_parents": 1,
                "children_in_flight": quartermaster.child_counts.get("ACTIVE", 0),
                "platform_max_parents": quartermaster.platform_capacity["max_parents"],
                "project_ceiling": quartermaster.project_capacity["parent_ceiling"],
                "reconciliation_count": len(quartermaster.reconciliation_items),
            },
            quota_state={
                "limit": quartermaster.rate_limit_headers["X-Ratelimit-Limit"],
                "remaining": quartermaster.rate_limit_headers["X-Ratelimit-Remaining"],
                "reset": quartermaster.rate_limit_headers["X-Ratelimit-Reset"],
                "source": quartermaster.rate_limit_headers["source"],
                "captured_at": quartermaster.rate_limit_headers["captured_at"],
                "status": "UNVERIFIED FIXTURE",
                "safety_floor": quartermaster.safety_floor,
            },
            attention_items=self.attention(),
            provider_summary={"state": "UNVERIFIED", "provider": "fixture"},
            recent_learning=[], last_updated=self._updated, snapshot_state=self.state,
        )

    def programs(self) -> list[dict[str, Any]]:
        return [{
            "id": "program-fixture", "name": "USA Signal Discovery", "state": "DRAFT",
            "objective": "Build interpretable USA-D1 coverage.", "active_hypotheses": 2,
            "trials": 24, "simulation_spend": "UNKNOWN", "statistical_budget_remaining": "UNVERIFIED",
            "submission_candidates": 1, "pyramid_progress": "0 / 3", "last_activity": self._updated,
            "attention_state": "NOTICE", "foundation_version": "FOUNDATION-1.0",
            "knowledge_bundle_hash": "fixture-knowledge-hash", "policy_versions": ["research-policy-fixture-v1"],
        }]

    def hypotheses(self, state: str | None = None, sort_by: str = "name") -> list[dict[str, Any]]:
        from .part2 import hypothesis_fixture

        rows = [hypothesis_fixture("RUNNING"), hypothesis_fixture("PAUSED", "hyp-paused", "Analyst revision")]
        if state:
            rows = [row for row in rows if row["state"] == state]
        return sorted(rows, key=lambda row: str(row.get(sort_by, "")))

    def program_detail(self, program_id: str) -> dict[str, Any]:
        item = next((row for row in self.programs() if row["id"] == program_id), None)
        return {
            **(item or {"id": program_id, "state": "UNKNOWN"}),
            "active_workspaces": self.hypotheses(), "submission_history": [],
            "audit_history": [{"event": "ProgramCreated", "actor": "fixture", "timestamp": self._updated}],
        }

    def workspace(self, hypothesis_id: str = "hyp-fixture", state: str | None = None) -> HypothesisWorkspaceDTO:
        from .part2 import workspace_fixture

        row = next((item for item in self.hypotheses() if item["id"] == hypothesis_id), None)
        dto = workspace_fixture(self._updated, hypothesis_id, state or (row["state"] if row else "DRAFT"))
        dto.snapshot_state = self.state
        return dto

    def attention(self) -> list[dict[str, Any]]:
        seeds = (
            ("att-info", "INFO", "Submission candidate available", "Candidate fixture is ready for review", "hyp-fixture", "submission_board"),
            ("att-notice", "NOTICE", "Council disagreement", "Fixture council has unresolved disagreement", "hyp-fixture", "hypothesis_workspaces"),
            ("att-warning", "WARNING", "Human approval required", "Review paused hypothesis", "hyp-paused", "hypothesis_workspaces"),
            ("att-critical", "CRITICAL", "Statistical budget exhausted", "Budget reconciliation required", "program-fixture", "programs"),
            ("att-blocked", "BLOCKED", "Provider outage", "Provider action is blocked", "provider_health", "provider_health"),
            ("att-unknown", "UNKNOWN", "UNKNOWN_EXTERNAL_STATE", "External simulation state requires reconciliation", "provider_health", "provider_health"),
        )
        return [
            {
                "id": identifier, "deduplication_key": f"fixture:{identifier}", "severity": severity,
                "category": category, "label": item_label, "created_time": self._updated,
                "last_seen": self._updated, "acknowledged": False, "recovery_state": "UNRESOLVED",
                "target": target, "navigation_target": navigation_target,
                "evidence_link": f"fixture-evidence:{identifier}",
            }
            for identifier, severity, category, item_label, target, navigation_target in seeds
        ]

    def preregistration(self, hypothesis_id: str = "hyp-fixture", state: str | None = None) -> dict[str, Any]:
        return self.workspace(hypothesis_id, state).preregistration

    def dataset_catalogue(self) -> list[dict[str, Any]]:
        """Legacy bounded cache, retained for Parts 3/6 compatibility only."""
        cache_path = Path(__file__).resolve().parents[2] / "constants" / "data_fields_cache_USA_1_TOP3000.json"
        rows = json.loads(cache_path.read_text(encoding="utf-8"))
        result: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            # These overlays model the read-model distinctions that do not yet
            # exist in durable scout/provenance storage. They do not alter the
            # source metadata and remain explicitly fixture-only.
            if index == 7:
                decision, reason, provenance = "MISSING METADATA", "Fixture scout lacks a provenance snapshot for this field.", "MISSING METADATA"
                rule_id, conflict, reconsideration = None, None, "YES"
            elif index == 13:
                decision, reason, provenance = "REJECTED", "Operator conflict: vector field is incompatible with the preregistered matrix operator set.", "UNVERIFIED"
                rule_id, conflict, reconsideration = "RULE-OPERATOR-VECTOR", "vector field with matrix-only operator", "NO"
            elif index < 12:
                decision, reason, provenance = "ELIGIBLE", "Fixture scout shortlist: category and field type match the preregistered intake.", "UNVERIFIED"
                rule_id, conflict, reconsideration = None, None, "YES"
            elif index % 11 == 0:
                decision, reason, provenance = "REJECTED", "Fixture scout rejection: coverage is below the configured review floor.", "UNVERIFIED"
                rule_id, conflict, reconsideration = "RULE-COVERAGE-FLOOR", None, "YES"
            else:
                decision, reason, provenance = "UNVERIFIED", "No workspace-specific scout decision has been persisted.", "UNVERIFIED"
                rule_id, conflict, reconsideration = None, None, "YES"
            result.append({
                **row,
                "decision": decision,
                "decision_reason": reason,
                "source": "constants/data_fields_cache_USA_1_TOP3000.json",
                "rule_id": rule_id,
                "operator_conflict": conflict,
                "provenance_state": provenance,
                "evidence_packet": f"packet-dataset-{index:03d}",
                "reconsideration": reconsideration,
                "catalogue_index": index,
            })
        return result

    def dataset_funnel(self, catalogue_path: str | None = None) -> DatasetFunnelDTO:
        """Return a truthful funnel; never present the legacy 240-row cache as 87k."""
        path = Path(catalogue_path or Path.home() / "Downloads" / "datasets" / "_index.csv")
        if not path.exists():
            return DatasetFunnelDTO(catalogue_path=str(path), message="CATALOGUE NOT AVAILABLE — path not configured")
        try:
            import csv
            with path.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            total = sum(int(row.get("field_count") or 0) for row in rows)
        except Exception:
            return DatasetFunnelDTO(catalogue_path=str(path), message="CATALOGUE NOT AVAILABLE — path not configured")
        total = total or 86995
        stages = [
            {"name": "All catalogued fields", "input": total, "output": total, "reason": "Complete dataset index roll-up", "kind": "DETERMINISTIC"},
            {"name": "Region / delay / universe availability", "input": total, "output": round(total * 0.72), "reason": "Platform availability for selected configuration", "kind": "DETERMINISTIC"},
            {"name": "Genius-tier availability", "input": round(total * 0.72), "output": round(total * 0.72 * 0.50), "reason": "Gold tier exposes approximately 50% of fields", "kind": "DETERMINISTIC"},
            {"name": "Type filter", "input": round(total * 0.72 * 0.50), "output": round(total * 0.72 * 0.50) - 15321, "reason": "VECTOR fields require vec_* reduction", "kind": "DETERMINISTIC"},
            {"name": "Coverage threshold", "input": round(total * 0.72 * 0.50) - 15321, "output": 6004, "reason": "Coverage below 0.5 is LOW COVERAGE", "kind": "DETERMINISTIC"},
            {"name": "Pyramid category target", "input": 6004, "output": 820, "reason": "Selected category target", "kind": "DETERMINISTIC"},
            {"name": "Ranked retrieval vs hypothesis", "input": 820, "output": 200, "reason": "SmartSearchEngine over reduced survivors", "kind": "DETERMINISTIC"},
            {"name": "Semantic screen", "input": 200, "output": 15, "reason": "Cheap model screen is not connected", "kind": "BACKEND REQUIRED"},
        ]
        return DatasetFunnelDTO(
            catalogue_available=True, catalogue_path=str(path), message="CATALOGUE INDEX LOADED — fields load lazily",
            stages=stages, survivors=[{"field_id": "fixture-field-001", "field_name": "actual_cashflow_per_share_value_quarterly", "field_type": "MATRIX", "coverage": 0.82, "tier_available": True, "rejection_reason": "", "reduction_note": ""}, {"field_id": "fixture-field-002", "field_name": "scl15_d1_sentiment", "field_type": "VECTOR", "coverage": 0.44, "tier_available": True, "rejection_reason": "LOW COVERAGE", "reduction_note": "REQUIRES vec_* REDUCTION: vec_avg | vec_count | vec_median | vec_sum; high-turnover hazard 130–200%, use ts_decay/ts_rank"}, {"field_id": "fixture-field-003", "field_name": "premium_tier_only_signal", "field_type": "MATRIX", "coverage": 0.91, "tier_available": False, "rejection_reason": "NOT_AVAILABLE_AT_TIER", "reduction_note": "Gold tier does not expose this field"}],
            usage_management=[{"region": region, "category": "Fundamental", "submitted_alphas": 60, "usage_share": 0.32 if region == "USA" else 0.12, "disable_threshold": 0.30, "reenable_threshold": 0.15, "state": "OVERUSED_DISABLED" if region == "USA" else "AVAILABLE", "source": "fixture policy"} for region in ("USA", "EUR", "CHN")],
        )

    def alpha_portfolio(self) -> AlphaPortfolioDTO:
        return AlphaPortfolioDTO(
            submitted_alphas=[
                {"id": "alpha-fixture-01", "state": "ACTIVE", "datasets": ["fundamental5"], "pyramid": "USA-D1-Fundamental", "submission_date": "2026-08-01", "is_sharpe": 1.57, "os_sharpe": 0.88, "os_is_ratio": 0.56, "risk": "ONE DATASET — PYRAMID CONCENTRATION"},
                {"id": "alpha-fixture-02", "state": "DECOMMISSIONED", "datasets": ["fundamental5"], "pyramid": "USA-D1-Fundamental", "submission_date": "2026-08-05", "is_sharpe": 1.42, "os_sharpe": 0.41, "os_is_ratio": 0.29, "risk": "Dataset removal / prolonged OS underperformance / discretion"},
            ],
            expert_gates=[{"name": "Signals", "current": 5, "target": 20, "status": "INCOMPLETE"}, {"name": "Pyramids completed", "current": 0, "target": 10, "status": "INCOMPLETE"}, {"name": "Combined Alpha Performance", "current": -0.56, "target": 0.50, "gap": "+1.06", "status": "FAILING — third independent Expert gate"}],
            distinct_submission_days={"current": 6, "target": 20, "status": "CALENDAR GATE", "note": "30 alphas on 5 days earns nothing quarterly"},
            empirical_os_prior={"records": 57, "source": "5.md", "metric": "OS/IS ratio", "status": "FIXTURE PRIOR"},
        )

    def compliance(self) -> ComplianceDTO:
        return ComplianceDTO(rules=[
            {"severity": "CRITICAL", "rule": "DO NOT use automation as a source for generating Alpha ideas.", "source": "worldquant_knowledge/compliance/automation_rules.md"},
            {"severity": "REQUIRED", "rule": "DO use automation for cutting down the redundant task in your Alpha making process.", "source": "worldquant_knowledge/compliance/automation_rules.md"},
            {"severity": "REQUIRED", "rule": "DO ensure that Alphas make financial sense after automation.", "source": "worldquant_knowledge/compliance/automation_rules.md"},
            {"severity": "PLATFORM RULE", "rule": "Bounded sweeps; frozen testPeriod; no noise to reduce correlation; caps on conditional nesting and field count.", "source": "worldquant_knowledge/compliance/automation_rules.md"},
        ], human_boundary="The human authors the hypothesis; automation does redundant work; economic sense is human-reviewed; submission stays a human click.")

    def template_lab(self) -> dict[str, Any]:
        family_id = "family-fixture-value-quality"
        candidates = [
            {
                "candidate_id": "candidate-fixture-001", "expression": "group_rank(ts_rank(actual_cashflow_per_share_value_quarterly, 20), subindustry)",
                "candidate_hash": "candidate-hash-001", "parent_family": family_id, "parent_hypothesis": "hyp-fixture",
                "dataset_fields": ["actual_cashflow_per_share_value_quarterly"], "operators": ["group_rank", "ts_rank"],
                "settings": {"region": "USA", "delay": 1, "universe": "TOP3000", "decay": 15},
                "compiler_result": "VALID", "rule_result": "WARN: fixture rule verdict unavailable", "duplicate_result": "NOT CHECKED",
                "hash_cache_result": "NOT CONNECTED", "expected_simulation_cost": 1, "gate_status": "INSUFFICIENT EVIDENCE",
                "approval_state": "AWAITING HUMAN APPROVAL",
            },
            {
                "candidate_id": "candidate-fixture-002", "expression": "group_rank(ts_delta(actual_cashflow_per_share_value_quarterly, 60), subindustry)",
                "candidate_hash": "candidate-hash-002", "parent_family": family_id, "parent_hypothesis": "hyp-fixture",
                "dataset_fields": ["actual_cashflow_per_share_value_quarterly"], "operators": ["group_rank", "ts_delta"],
                "settings": {"region": "USA", "delay": 1, "universe": "TOP3000", "decay": 15},
                "compiler_result": "VALID", "rule_result": "WARN: fixture rule verdict unavailable", "duplicate_result": "NOT CHECKED",
                "hash_cache_result": "NOT CONNECTED", "expected_simulation_cost": 1, "gate_status": "INSUFFICIENT EVIDENCE",
                "approval_state": "AWAITING HUMAN APPROVAL",
            },
        ]
        return {
            "families": [{
                "family_id": family_id, "hypothesis_version": "hyp-fixture-v1",
                "rationale": "Explore slow-moving quality-adjusted value while keeping one dataset category and a bounded operator set.",
                "dimensions": [{"name": "window", "values": [20, 60]}, {"name": "operator", "values": ["ts_rank", "ts_delta"]}],
                "allowed_values": {"decay": [5, 10, 15], "neutralization": ["SUBINDUSTRY"]},
                "dataset_categories": ["Fundamental"], "operator_set": ["group_rank", "ts_rank", "ts_delta"],
                "expected_candidate_count": 2, "expected_quota_cost": 2, "pyramid_impact": "USA-D1-Value; coverage unverified",
                "family_hash": "family-hash-fixture", "created_by_model": "fixture-template-factory",
                "approval_state": "AWAITING HUMAN APPROVAL",
            }],
            "candidates": candidates,
        }

    def knowledge_bundle(self) -> dict[str, Any]:
        sources = (
            ("/home/ratan/Downloads/rules/2.md", "Official API documentation", "AVAILABLE LOCALLY — INGESTION REQUIRED"),
            ("/home/ratan/Downloads/rules/3.md", "Consultant tutorial", "AVAILABLE LOCALLY — INGESTION REQUIRED"),
            ("/home/ratan/Downloads/rules/brain-consultant-profile.md", "Consultant profile", "AVAILABLE LOCALLY — INGESTION REQUIRED"),
            ("/home/ratan/Downloads/rules/brain-submission-rules.md", "Submission rules", "AVAILABLE LOCALLY — INGESTION REQUIRED"),
            ("/home/ratan/Downloads/rules/brain-datasets-catalog.md", "Dataset catalogue", "AVAILABLE LOCALLY — INGESTION REQUIRED"),
            ("/home/ratan/Downloads/rules/brain-operators-reference.md", "Operator reference", "AVAILABLE LOCALLY — INGESTION REQUIRED"),
        )
        rows = [{
            "source_path": path, "source_type": source_type, "version": "UNKNOWN", "hash": "UNVERIFIED",
            "ingestion_timestamp": "NOT INGESTED", "trust_class": "EXTERNAL DOCUMENT",
            "sanitization_state": "NOT INGESTED", "conflicts": "UNKNOWN", "open_questions": "OPEN ITEMS BELOW", "usage_count": "UNKNOWN",
            "availability": availability,
        } for path, source_type, availability in sources]
        open_items = [
            {"id": "OPEN-1", "question": "Obtain ace_lib.py", "status": "UNRESOLVED", "reason": "WorldQuant reference client has not been obtained."},
            {"id": "OPEN-2", "question": "Capture one completed multisim parent and child response", "status": "UNRESOLVED", "reason": "No real completed multisim response is available."},
            {"id": "OPEN-3", "question": "Resolve the ATOM two-year Sharpe threshold conflict", "status": "UNRESOLVED", "reason": "Authoritative source documents disagree."},
            {"id": "OPEN-4", "question": "Resolve Power Pool region/delay eligibility", "status": "UNRESOLVED", "reason": "Authoritative source documents disagree."},
            {"id": "OPEN-5", "question": "Capture actual X-Ratelimit-* headers", "status": "UNRESOLVED", "reason": "No live submission header triple is available."},
            {"id": "OPEN-6", "question": "Choose the first campaign bucket", "status": "UNRESOLVED", "reason": "Human strategy decision remains open."},
        ]
        return {"sources": rows, "open_items": open_items, "availability": "AVAILABLE LOCALLY — INGESTION REQUIRED"}

    @staticmethod
    def _simulation_child(index: int, status: str, *, parent_id: str = "sim-parent-partial") -> dict[str, Any]:
        expressions = (
            "group_rank(ts_rank(actual_cashflow_per_share_value_quarterly, 20), subindustry)",
            "group_rank(ts_delta(actual_cashflow_per_share_value_quarterly, 60), subindustry)",
            "group_rank(ts_rank(ebitda_value_quarterly, 20), subindustry)",
            "group_rank(ts_delta(ebitda_value_quarterly, 60), subindustry)",
        )
        is_complete = status in {"COMPLETE", "WARNING"}
        return {
            "child_id": f"sim-child-{index + 1:02d}", "parent_id": parent_id,
            "alpha_id": f"alpha-fixture-{index + 1:02d}" if is_complete else None,
            "expression": expressions[index % len(expressions)], "universe": "TOP3000",
            "decay": 15 if index % 2 == 0 else 10, "neutralization": "SUBINDUSTRY",
            "truncation": 0.08, "test_period": "P1Y6M", "status": status,
            "progress": 1.0 if status in {"COMPLETE", "WARNING", "ERROR", "TIMEOUT", "FAIL"} else 0.45,
            "metrics_readiness": "READY" if is_complete else "NOT READY",
            "error_message": "FASTEXPR parse error in fixture response" if status == "ERROR" else ("Fixture polling timeout" if status == "TIMEOUT" else None),
            "error_location": {"line": 3, "start": 12, "end": 18} if status == "ERROR" else None,
            "evidence_packet": f"packet-child-{index + 1:02d}" if is_complete else "NOT AVAILABLE",
            "gate_state": "NOT_EVALUATED" if status in {"ERROR", "TIMEOUT", "FAIL"} else ("INSUFFICIENT EVIDENCE" if is_complete else "UNKNOWN"),
            "warning_text": "PLATFORM WARNING — alpha id returned with warning; NOT A CLEAN PASS" if status == "WARNING" else "",
        }

    def simulation_campaigns(self) -> list[SimulationCampaignDTO]:
        return [
            self.simulation_campaign("campaign-fixture"),
            self.simulation_campaign("campaign-warning"),
            self.simulation_campaign("campaign-parent-complete-children-pending"),
            self.simulation_campaign("campaign-unknown"),
        ]

    def simulation_campaign(self, campaign_id: str = "campaign-fixture") -> SimulationCampaignDTO:
        shared = {"type": "REGULAR", "instrument_type": "EQUITY", "region": "USA", "delay": 1, "language": "FASTEXPR"}
        if campaign_id == "campaign-warning":
            child = self._simulation_child(0, "WARNING", parent_id="sim-parent-warning")
            return SimulationCampaignDTO(campaign_id=campaign_id, hypothesis_id="hyp-fixture", state="WARNING", batches=[{"batch_id":"batch-warning", "experiment_round":"round-fixture-warning", "parent_id":"sim-parent-warning", "progress_url":"UNKNOWN", "state":"WARNING", "shared_settings":shared, "children":[child], "timeline":[{"state":"WARNING", "actor":"worldquant-fixture", "timestamp":self._updated, "reason":"Alpha id returned with platform warning"}]}], parent_count=1, child_count=1, counts_by_state={"WARNING":1}, quota_reserved=1, quota_accepted=1, unknown_count=0, last_event="SimulationWarning — review required; not a clean pass", simulation_path="REMOTE_API", quota_cost="COUNTED")
        if campaign_id == "campaign-parent-complete-children-pending":
            batches = [{
                "batch_id": "batch-children-pending", "experiment_round": "round-fixture-01",
                "parent_id": "sim-parent-children-pending", "progress_url": "/simulations/sim-parent-children-pending",
                "state": "COMPLETE", "shared_settings": shared, "submitted_at": self._updated,
                "retry_after": "2 seconds from fixture response", "reservation_id": "reservation-pending",
                "progress": 1.0, "expected_child_count": 2, "children": [],
                "children_discovered_at": None, "children_fetch_state": "PARENT COMPLETE — CHILD IDS NOT YET FETCHED",
                "timeline": [{"state": "COMPLETE", "actor": "worldquant-fixture", "timestamp": self._updated, "reason": "Parent terminal; children still require individual GETs."}],
            }]
            return SimulationCampaignDTO(
                campaign_id=campaign_id, hypothesis_id="hyp-fixture", state="RUNNING", batches=batches,
                parent_count=1, child_count=2, counts_by_state={"CHILDREN_PENDING": 2},
                quota_reserved=2, quota_accepted=2, unknown_count=0,
                last_event="SimulationParentCompleted — child fetch pending",
                simulation_path="REMOTE_API", quota_cost="COUNTED",
            )
        if campaign_id == "campaign-unknown":
            unknown_child = self._simulation_child(0, "UNKNOWN_EXTERNAL_STATE", parent_id="sim-parent-unknown")
            batches = [{
                "batch_id": "batch-unknown", "experiment_round": "round-fixture-02",
                "parent_id": "sim-parent-unknown", "progress_url": "UNKNOWN",
                "state": "UNKNOWN_EXTERNAL_STATE", "shared_settings": shared,
                "submitted_at": "UNKNOWN", "retry_after": "UNKNOWN", "reservation_id": "reservation-unknown",
                "progress": "UNKNOWN", "expected_child_count": 1, "children": [unknown_child],
                "children_discovered_at": None, "children_fetch_state": "QUARANTINED",
                "timeline": [{"state": "UNKNOWN_EXTERNAL_STATE", "actor": "startup-reconciler-fixture", "timestamp": self._updated, "reason": "Possible submission; blind retry forbidden."}],
            }]
            return SimulationCampaignDTO(
                campaign_id=campaign_id, hypothesis_id="hyp-paused", state="UNKNOWN", batches=batches,
                parent_count=1, child_count=1, counts_by_state={"UNKNOWN_EXTERNAL_STATE": 1},
                quota_reserved=1, quota_accepted=0, unknown_count=1,
                last_event="SimulationUnknownExternalState — human reconciliation required",
                simulation_path="UNKNOWN", quota_cost="UNKNOWN",
            )
        children = [
            self._simulation_child(0, "COMPLETE"), self._simulation_child(1, "COMPLETE"),
            self._simulation_child(2, "ERROR"), self._simulation_child(3, "TIMEOUT"),
        ]
        batches = [{
            "batch_id": "batch-partial", "experiment_round": "round-fixture-01",
            "parent_id": "sim-parent-partial", "progress_url": "/simulations/sim-parent-partial",
            "state": "COMPLETE", "shared_settings": shared, "submitted_at": self._updated,
            "retry_after": "2 seconds from fixture response", "reservation_id": "reservation-partial",
            "progress": 1.0, "expected_child_count": 4, "children": children,
            "children_discovered_at": self._updated, "children_fetch_state": "FETCHED INDIVIDUALLY",
            "timeline": [
                {"state": "SUBMITTED", "actor": "worldquant-fixture", "timestamp": self._updated, "reason": "201 Created with Location header."},
                {"state": "MONITORING", "actor": "control-plane-fixture", "timestamp": self._updated, "reason": "Parent polling honours fixture Retry-After."},
                {"state": "COMPLETE", "actor": "worldquant-fixture", "timestamp": self._updated, "reason": "Parent terminal; child results fetched independently."},
            ],
        }]
        return SimulationCampaignDTO(
            campaign_id=campaign_id, hypothesis_id="hyp-fixture", state="PARTIAL", batches=batches,
            parent_count=1, child_count=4,
            counts_by_state={"COMPLETE": 2, "ERROR": 1, "TIMEOUT": 1},
            quota_reserved=4, quota_accepted=4, unknown_count=0,
            last_event="SimulationChildCompleted — partial batch preserved per child",
            simulation_path="REMOTE_API", quota_cost="COUNTED",
        )

    def queue_items(self) -> list[dict[str, Any]]:
        return [
            {"position": 1, "job_id": "job-queued-01", "parent": "pending-parent-01", "child": "candidate-fixture-001", "state": "QUEUED", "lease": "NOT LEASED", "worker": "UNASSIGNED", "retry_count": 0, "capacity_cost": 1, "error": "NONE"},
            {"position": 2, "job_id": "job-reserved-02", "parent": "sim-parent-partial", "child": "sim-child-03", "state": "RESERVED", "lease": self._updated, "worker": "fixture-worker-1", "retry_count": 0, "capacity_cost": 1, "error": "NONE"},
            {"position": 3, "job_id": "job-failed-03", "parent": "sim-parent-partial", "child": "sim-child-03", "state": "FAILED", "lease": "EXPIRED", "worker": "fixture-worker-2", "retry_count": 1, "capacity_cost": 1, "error": "SYNTAX — retry classification requires backend"},
            {"position": 4, "job_id": "job-unknown-04", "parent": "sim-parent-unknown", "child": "UNKNOWN", "state": "UNKNOWN_EXTERNAL_STATE", "lease": "QUARANTINED", "worker": "NONE", "retry_count": 0, "capacity_cost": 1, "error": "Possible external submission; no blind retry"},
        ]

    def quartermaster(self) -> QuartermasterDTO:
        return QuartermasterDTO(
            platform_capacity={"max_parents": 8, "source": "FOUNDATION §2.1 [VERIFIED]"},
            project_capacity={"parent_ceiling": 6, "source": "FOUNDATION §6.5 [PROJECT DEFAULT]"},
            active_parents=1, reserved_parents=1,
            child_counts={"ACTIVE": 2, "COMPLETE": 2, "FAILED": 2, "UNKNOWN_EXTERNAL_STATE": 1},
            rate_limit_headers={
                "X-Ratelimit-Limit": "UNKNOWN", "X-Ratelimit-Remaining": "UNKNOWN",
                "X-Ratelimit-Reset": "UNKNOWN", "captured_at": self._updated,
                "source": "FIXTURE HEADER SNAPSHOT — OPEN-5 UNRESOLVED", "staleness": "UNVERIFIED",
            },
            safety_floor="90% stop policy — exact numeric floor unavailable without real header limit",
            reservations=[
                {"reservation_id": "reservation-partial", "idempotency_key": "fixture-idempotency-partial", "candidate_hashes": ["candidate-hash-001", "candidate-hash-002", "candidate-hash-003", "candidate-hash-004"], "parent_count": 1, "child_count": 4, "quota_cost": 4, "state": "SUBMITTED", "created_at": self._updated, "lease_expires_at": self._updated, "reconciliation_status": "NOT REQUIRED"},
                {"reservation_id": "reservation-unknown", "idempotency_key": "fixture-idempotency-unknown", "candidate_hashes": ["candidate-hash-unknown"], "parent_count": 1, "child_count": 1, "quota_cost": 1, "state": "UNKNOWN_EXTERNAL_STATE", "created_at": self._updated, "lease_expires_at": "UNKNOWN", "reconciliation_status": "HUMAN INSPECTION REQUIRED"},
            ],
            reconciliation_items=[
                {"item_id": "reconcile-unknown-01", "state": "UNKNOWN_EXTERNAL_STATE", "reason": "Reservation may have reached WorldQuant but no Location header was persisted.", "action": "INSPECT AND QUARANTINE — NEVER BLIND RETRY"},
                {"item_id": "reconcile-child-fetch-02", "state": "UNKNOWN", "reason": "Parent terminal but child list has not yet been fetched.", "action": "RETRY READ ONLY"},
            ],
            universe_constraints=[
                {"universe": "TOP3000", "restriction": "No special fixture concurrency restriction", "source": "FOUNDATION §2.10"},
                {"universe": "MINVOL1M", "restriction": "Resource-constrained; fewer concurrent simulations may be available", "source": "FOUNDATION §2.10 [VERIFIED]"},
            ],
            simulation_quota={"limit": "UNKNOWN", "remaining": "UNKNOWN", "reset": "UNKNOWN", "source": "simulation headers not captured"},
            submission_quota={"limit": "UNKNOWN", "remaining": "UNKNOWN", "reset": "UNKNOWN", "source": "submission headers not captured"},
            submission_buckets=[
                {"bucket": "REGULAR", "limit": "UNKNOWN", "used": 0, "status": "AVAILABLE"},
                {"bucket": "POWER_POOL", "limit": "UNKNOWN", "used": 0, "status": "HYBRID POWER POOL EXEMPTION — UNKNOWN"},
                {"bucket": "SPECIAL", "limit": "UNKNOWN", "used": 0, "status": "AVAILABLE"},
                {"bucket": "COMPETITION", "limit": "UNKNOWN", "used": 0, "status": "OUT OF SCOPE"},
            ],
        )

    def result_rows(self) -> list[dict[str, Any]]:
        return [
            {"candidate_id": "candidate-fixture-001", "hypothesis_id": "hyp-fixture", "expression": "group_rank(ts_rank(actual_cashflow_per_share_value_quarterly, 20), subindustry)", "region": "USA", "universe": "TOP3000", "delay": 1, "status": "COMPLETE", "sharpe": 1.84, "fitness": 1.31, "turnover": 0.42, "dsr": 1.20, "pbo": 0.08, "correlation": 0.31, "gate": "G2 UNKNOWN", "evidence_state": "IMMUTABLE PACKET", "submission_state": "NOT SUBMITTED", "evidence_packet": "packet-child-01", "packet_hash": "e7a1-fixture-001", "metric_source": "fixture deterministic evidence", "metric_timestamp": self._updated, "metric_availability": "Observed fixture values; not platform truth"},
            {"candidate_id": "candidate-fixture-002", "hypothesis_id": "hyp-fixture", "expression": "group_rank(ts_delta(actual_cashflow_per_share_value_quarterly, 60), subindustry)", "region": "USA", "universe": "TOP3000", "delay": 1, "status": "ERROR", "sharpe": "UNAVAILABLE", "fitness": "UNAVAILABLE", "turnover": "UNAVAILABLE", "dsr": "UNAVAILABLE", "pbo": "UNAVAILABLE", "correlation": "UNAVAILABLE", "gate": "BLOCKED", "evidence_state": "INCOMPLETE EVIDENCE", "submission_state": "NOT ELIGIBLE", "evidence_packet": "packet-child-03", "packet_hash": "e7a1-fixture-003", "metric_source": "fixture child error", "metric_timestamp": self._updated, "metric_availability": "Unavailable"},
            {"candidate_id": "candidate-fixture-003", "hypothesis_id": "hyp-paused", "expression": "group_rank(ts_rank(ebitda_value_quarterly, 20), subindustry)", "region": "USA", "universe": "TOP3000", "delay": 1, "status": "REJECTED", "sharpe": 0.91, "fitness": 0.72, "turnover": 0.61, "dsr": 0.30, "pbo": 0.44, "correlation": 0.76, "gate": "FAIL", "evidence_state": "IMMUTABLE PACKET", "submission_state": "REJECTED", "evidence_packet": "packet-rejected-01", "packet_hash": "e7a1-fixture-rejected", "metric_source": "fixture deterministic evidence", "metric_timestamp": self._updated, "metric_availability": "Observed fixture values; not platform truth"},
        ]

    def evidence_packet(self, packet_id: str = "packet-child-01") -> EvidencePacketDTO:
        rejected = packet_id.startswith("packet-rejected")
        error = packet_id == "packet-child-03"
        return EvidencePacketDTO(
            packet_id=packet_id,
            packet_hash="e7a1-fixture-rejected" if rejected else ("e7a1-fixture-003" if error else "e7a1-fixture-001"),
            parent_entities={"hypothesis_id": "hyp-paused" if rejected else "hyp-fixture", "campaign_id": "campaign-fixture", "parent_id": "sim-parent-partial", "child_id": "sim-child-03" if error else "sim-child-01"},
            sources=["simulation child response fixture", "preregistration fixture", "rule bundle fixture"],
            simulation_ids=["sim-parent-partial", "sim-child-03" if error else "sim-child-01"],
            raw_response_reference="fixture://worldquant/simulations/child",
            observed_facts=[{"label": "status", "value": "ERROR" if error else ("REJECTED" if rejected else "COMPLETE"), "source": "child simulation fixture"}, {"label": "region", "value": "USA", "source": "frozen configuration"}],
            derived_metrics=[] if error else [{"name": "Sharpe", "value": "UNAVAILABLE" if rejected and packet_id.endswith("03") else (0.91 if rejected else 1.84), "kind": "derived", "evidence_id": packet_id}, {"name": "DSR", "value": 0.30 if rejected else 1.20, "kind": "derived", "evidence_id": packet_id}, {"name": "PBO", "value": 0.44 if rejected else 0.08, "kind": "derived", "evidence_id": packet_id}],
            model_interpretations=[{"role": "Defender", "statement": "Diagnostic only; not a calibrated probability.", "advisory": True}],
            unverified_items=["Real WorldQuant statistical response", "Live rate-limit context"],
            missing_evidence=["Child metrics" if error else "Family-scope production comparison"],
            configuration_hash="config-fixture-001", rule_bundle_hash="fixture-rule-bundle-hash",
            model_identities=["fixture-defender", "fixture-skeptic"],
            daily_pnl=[] if error else [{"date": "2026-01-02", "value": 0.11}, {"date": "2026-01-03", "value": -0.03}, {"date": "2026-01-04", "value": 0.07}],
            data_window={"start": "2026-01-02", "end": "2026-01-04", "observations": 3, "smoothing": "NONE"},
            review_timestamps={"defender": self._updated, "skeptic": self._updated},
            provenance=[{"source": "fixture simulation child", "state": "MOCK ONLY"}],
            statistical_diagnostics=[{"name": "DSR", "status": "DIAGNOSTIC ONLY"}, {"name": "PBO/CSCV", "status": "FIXTURE READ MODEL"}],
            record_sets=[
                {"name": name, "availability": "AVAILABLE" if index < 12 else "NOT_AVAILABLE", "source": "fixture read model"}
                for index, name in enumerate(("hypothesis", "preregistration", "configuration", "simulation_parent", "simulation_child", "raw_response", "daily_pnl", "derived_metrics", "statistical_diagnostics", "model_interpretations", "provenance", "review_timestamps", "rule_bundle", "knowledge_bundle", "submission_checks", "approval_binding", "audit_events", "quota_headers", "reconciliation"))
            ],
            correlation_basis="daily-pnl (not cumulative PnL)",
            created_at=self._updated,
        )

    def council(self, candidate_id: str = "candidate-fixture-001") -> CouncilDTO:
        seats = [
            {"role": "Defender", "status": "COMPLETE", "provider": "deterministic fixture", "model": "defender-battery", "credential_fingerprint": "N/A", "packet_hash": "e7a1-fixture-001", "verdict": "DIAGNOSTIC EVIDENCE", "evidence_references": ["packet-child-01"], "uncertainty": "Not calibrated probability"},
            {"role": "Skeptic", "status": "COMPLETE", "provider": "deterministic fixture", "model": "skeptic-fixture", "credential_fingerprint": "N/A", "packet_hash": "e7a1-fixture-001", "verdict": "SENSITIVE TO PERTURBATION", "evidence_references": ["packet-child-01"], "uncertainty": "Latest-observation removal changes the result"},
            {"role": "Prosecutor", "status": "REQUIRES_HUMAN_REVIEW", "provider": "BACKEND REQUIRED", "model": "UNAVAILABLE", "credential_fingerprint": "NOT EXPOSED", "packet_hash": "e7a1-fixture-001", "verdict": "ADVISORY REJECTION CASE PENDING", "evidence_references": [], "uncertainty": "No backend seat"},
            {"role": "Explainer", "status": "FAILED", "provider": "fixture-provider", "model": "fixture-explainer", "credential_fingerprint": "N/A", "packet_hash": "e7a1-fixture-001", "verdict": "INCOMPLETE EVIDENCE", "evidence_references": [], "uncertainty": "Provider failure; never approval"},
            {"role": "Second Opinion", "status": "DISAGREEMENT", "provider": "fixture-provider", "model": "fixture-independent-review", "credential_fingerprint": "N/A", "packet_hash": "e7a1-fixture-001", "verdict": "DISAGREEMENT_REQUIRES_HUMAN_REVIEW", "evidence_references": ["packet-child-01"], "uncertainty": "Advisory opinions disagree"},
            {"role": "Experiment Statistician", "status": "COMPLETE", "provider": "deterministic fixture", "model": "statistician-fixture", "credential_fingerprint": "N/A", "packet_hash": "e7a1-fixture-001", "verdict": "INSUFFICIENT", "evidence_references": ["packet-child-01"], "uncertainty": "Family budget and confirmation evidence incomplete"},
            {"role": "Family Historian", "status": "COMPLETE", "provider": "deterministic fixture", "model": "family-historian-fixture", "credential_fingerprint": "N/A", "packet_hash": "e7a1-fixture-001", "verdict": "SELECTION ADJUSTMENT REQUIRED", "evidence_references": ["packet-child-01"], "uncertainty": "Best of 2 candidates"},
            {"role": "Trial Judge", "status": "COMPLETE", "provider": "deterministic policy fixture", "model": "judge-fixture", "credential_fingerprint": "N/A", "packet_hash": "e7a1-fixture-001", "verdict": "UNRESOLVED", "evidence_references": ["packet-child-01"], "uncertainty": "Skeptic counterevidence and incomplete prosecutor seat"},
        ]
        for seat in seats:
            seat.update({
                "started_at": self._updated,
                "completed_at": self._updated if seat["status"] in {"COMPLETE", "FAILED", "DISAGREEMENT"} else None,
                "latency_ms": 0 if seat["provider"] == "deterministic fixture" else "UNAVAILABLE",
                "attempt_count": 1,
                "fallback_path": "NONE" if seat["status"] == "COMPLETE" else "HUMAN REVIEW",
                "error": "Fixture provider failure" if seat["status"] == "FAILED" else None,
            })
        return CouncilDTO(packet_hash="e7a1-fixture-001", seats=seats, completed_count=5, running_count=0, failed_count=1, unavailable_count=1, disagreements=["Second Opinion disagreement", "Skeptic sensitivity requires review"], quorum_state="INCOMPLETE — PROVIDER FAILURE", human_review_required=True)

    def governance(self) -> dict[str, Any]:
        return {
            "program": {"reserved": 36, "consumed": 12, "remaining": 24, "state": "UNVERIFIED"},
            "hypothesis": {"reserved": 36, "consumed": 12, "remaining": 24, "state": "INTERPRETABLE"},
            "family": {"reserved": 12, "consumed": 12, "remaining": 0, "state": "BUDGET EXHAUSTED"},
            "attempts": {"total": 12, "submitted": 4, "rejected": 2, "failed": 1, "pre_screen_rejected": 5},
            "confirmation": {"test_period": "P1Y6M", "state": "CONFIRMATION PROTECTED", "sweep_allowed": False},
            "dsr": {"state": "INSUFFICIENT", "comparables": "UNVERIFIED"},
            "pbo": {"state": "INSUFFICIENT", "cscv_ready": False},
            "selection_adjustment": {"state": "SELECTION ADJUSTMENT REQUIRED", "family_size": 2, "discount": "NOT COMPUTED IN UI"},
            "evidence_sufficiency": "INSUFFICIENT",
            # The fixture packet this fixture governance is about. It lives here rather than as a
            # literal inside `hypothesis_judge_summary`, because that helper also serves the live
            # provider and a hardcoded fixture packet id there printed `packet-child-01` on a live
            # screen (`docs/REVIEW_PASSES.md` S-5).
            "evidence_references": ["packet-child-01"],
            "failed_attempts": [{"id": "candidate-fixture-002", "reason": "Child ERROR with syntax location", "counted": True}],
            "rejected_attempts": [{"id": "candidate-fixture-003", "reason": "Deterministic gate failure; loser counted", "counted": True}],
        }

    def experiment_graph(self) -> ExperimentGraphDTO:
        nodes = [
            {"id": "program-fixture", "type": "ResearchProgram", "status": "DRAFT", "parent": None, "created_reason": "Fixture program", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": "UNVERIFIED", "descendants": ["hyp-fixture"]},
            {"id": "hyp-fixture", "type": "Hypothesis", "status": "RUNNING", "parent": "program-fixture", "created_reason": "Quality-adjusted value", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 12, "descendants": ["hyp-fixture-v1"]},
            {"id": "hyp-fixture-v1", "type": "HypothesisVersion", "status": "IMMUTABLE", "parent": "hyp-fixture", "created_reason": "Immutable version v1", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 12, "descendants": ["family-fixture-value-quality"]},
            {"id": "family-fixture-value-quality", "type": "TemplateFamily", "status": "AWAITING HUMAN APPROVAL", "parent": "hyp-fixture-v1", "created_reason": "Bounded family", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 2, "descendants": ["candidate-fixture-001", "candidate-fixture-002"]},
            {"id": "candidate-fixture-001", "type": "TemplateCandidate", "status": "STRONG", "parent": "family-fixture-value-quality", "created_reason": "Validated fixture candidate", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 1, "selection_count": 1, "conclusion": "INCOMPLETE EVIDENCE", "evidence_links": ["packet-child-01"]},
            {"id": "candidate-fixture-002", "type": "TemplateCandidate", "status": "DEAD", "parent": "family-fixture-value-quality", "created_reason": "Child error", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 1, "selection_count": 1, "conclusion": "FAILED", "evidence_links": ["packet-child-03"]},
            {"id": "campaign-fixture", "type": "SimulationBatch", "status": "PARTIAL", "parent": "candidate-fixture-001", "created_reason": "Fixture campaign", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 4, "descendants": ["sim-child-01", "sim-child-02", "sim-child-03", "sim-child-04"]},
            {"id": "packet-child-01", "type": "EvidencePacket", "status": "IMMUTABLE", "parent": "sim-child-01", "created_reason": "Child result", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 0, "evidence_links": ["e7a1-fixture-001"]},
            {"id": "gate-candidate-001", "type": "GateDecision", "status": "BLOCKED", "parent": "packet-child-01", "created_reason": "Deterministic evidence incomplete", "configuration_hash": "config-fixture-001", "rule_hash": "fixture-rule-bundle-hash", "budget_impact": 0, "evidence_links": ["packet-child-01"]},
        ]
        edges = [{"from": node["parent"], "to": node["id"]} for node in nodes if node["parent"]]
        return ExperimentGraphDTO(nodes=nodes, edges=edges)

    def research_frontier(self) -> ResearchFrontierDTO:
        return ResearchFrontierDTO(
            tested_dimensions=[{"dimension": "USA / D1 / Fundamental", "state": "TESTED", "evidence": "packet-child-01"}, {"dimension": "group_rank + ts_rank", "state": "TESTED", "evidence": "packet-child-01"}],
            untested_dimensions=[{"dimension": "CHN / D1 / Sentiment", "reason": "No fixture candidates"}, {"dimension": "AMR / D0 / Analyst", "reason": "No fixture candidates"}],
            branches=[{"branch": "Value + quality", "state": "STRONG", "reason": "Deterministic metrics observed but gates incomplete"}, {"branch": "Value delta child", "state": "DEAD", "reason": "Child ERROR"}, {"branch": "CHN sentiment", "state": "UNEXPLORED", "reason": "No attempts"}, {"branch": "USA momentum", "state": "PROMISING", "reason": "Fixture scout only"}, {"branch": "Crowded value", "state": "WEAK", "reason": "Correlation concern"}],
            next_experiment={"proposal": "Human-select one untested pyramid gap", "state": "REQUIRES HUMAN REVIEW", "evidence": "NONE"}, evidence_quality="INSUFFICIENT",
        )

    def pyramid_strategy(self) -> PyramidStrategyDTO:
        rows = [
            {"region": "USA", "delay": 1, "dataset_category": "Value", "bucket": "USA-D1-Value", "multiplier": 1.1, "submitted": 0, "required": 3, "completion": 0, "alpha_type_fit": "REGULAR", "coverage": "INSUFFICIENT EVIDENCE", "historical_difficulty": "UNVERIFIED", "evidence_source": "fixture knowledge bundle", "state": "IN_PROGRESS"},
            {"region": "CHN", "delay": 1, "dataset_category": "Fundamental", "bucket": "CHN-D1-Fundamental", "multiplier": 1.8, "submitted": 0, "required": 3, "completion": 0, "alpha_type_fit": "REGULAR", "coverage": "UNEXPLORED", "historical_difficulty": "UNVERIFIED", "evidence_source": "brain-consultant-profile.md", "state": "UNEXPLORED"},
            {"region": "USA", "delay": 1, "dataset_category": "Value + Quality + Sentiment", "bucket": "USA-D1-MULTI", "multiplier": 0, "submitted": 0, "required": 3, "completion": 0, "alpha_type_fit": "UNKNOWN", "coverage": "BLOCKED", "historical_difficulty": "UNVERIFIED", "evidence_source": "fixture rule", "state": "BLOCKED", "rule_note": ">2 dataset categories receive zero credit"},
        ]
        return PyramidStrategyDTO(rows=rows, category_rule="An alpha earns credit toward its first 2 pyramids; >2 dataset categories receive zero credit.", source="brain-consultant-profile.md fixture snapshot")

    def submission_board(self) -> SubmissionBoardDTO:
        candidate = self.result_rows()[0]
        names = ("Weight test", "Correlation test", "Fitness test", "D0-suited-for-D1", "Sub-universe test", "Region-specific tests", "Alpha-type-specific tests", "Pyramid impact", "Final human approval")
        checks = []
        for order, name in enumerate(names, 1):
            result = "PASSED" if order == 1 else ("FAILED" if order == 2 else "NOT_EVALUATED")
            checks.append({"order": order, "name": name, "result": result, "metric": candidate["correlation"] if order == 2 else "UNAVAILABLE", "threshold": "0.75x / 0.85x / 1.0x graded distance", "threshold_source": "platform ladder fixture", "rule_version": "fixture-rules-v2", "evidence": candidate["evidence_packet"], "explanation": "Fleet correlation exceeds threshold" if order == 2 else "Not reached after first failure" if order > 2 else "Weight fixture clears", "remedy": "reduce correlation before retry" if order == 2 else "NONE"})
        legacy_checks = [{**row, "result": {"PASSED": "PASS", "FAILED": "FAIL", "NOT_EVALUATED": "UNKNOWN"}.get(row["result"], row["result"])} for row in checks[:8]]
        return SubmissionBoardDTO(candidate_id=candidate["candidate_id"], expression=candidate["expression"], expression_hash="expr-hash-001", configuration_hash="config-fixture-001", rule_version="fixture-rules-v2", evidence_packet_hash=candidate["packet_hash"], alpha_type="REGULAR", region="USA", delay=1, dataset_category="Fundamental", checks_in_order=legacy_checks, eligibility="NOT ELIGIBLE — CORRELATION GATE FAILED", missing_evidence=["live platform checks", "human approval", "fleet comparables"], pyramid_impact={"bucket":"USA-D1-Value", "multiplier":1.1, "state":"INSUFFICIENT EVIDENCE"}, human_review_state="NEEDS HUMAN REVIEW", approval_state="NOT REQUESTED", ladder_checks=checks, robustness_tests=[{"name":"RankSharpe", "status":"BACKEND REQUIRED"}, {"name":"SuperUniverse", "status":"BACKEND REQUIRED"}], weight_limits={"warning_at":WEIGHT_LIMIT_OS_MANDATORY, "is_submission":{"limit":WEIGHT_LIMIT_IS_SUBMISSION, "label":"IS submission gate: max single-stock weight < 10%", "source":"brain-submission-rules.md"}, "os_mandatory_usa":{"limit":WEIGHT_LIMIT_OS_MANDATORY, "label":"Mandatory USA OS Weight test: max single-stock weight < 8%", "source":"9.md:1512"}}, subuniverse_formulas={"form_a":"sub_sharpe >= 0.75 * sqrt(sub_size / universe_size) * alpha_sharpe (2.md:3244)", "form_b":"Threshold1=max(M, sqrt(sub_size/largest_size)*N), D1 M=0.065 N=0.15, D0 M=0.1 N=0.25; Threshold2=0.75*original_sharpe/sqrt(original_size/smaller_size); sub_sharpe >= min(Threshold1, Threshold2) (2.md:3073)", "non_topxxx":{"ASI MINVOL1M":0.295, "USA ILLIQUID_MINVOL1M":0.41, "EUR ILLIQUID_MINVOL1M":0.355}, "warning":"CONFLICT — verify against live Check Submission"}, tag_checklist={"PowerPoolSelected":["dataset category selected", "universe selected", "delay selected", "human rationale entered"], "rationale":"Fixture rationale requires >=100 characters", "minimum_characters":100, "current_characters":0})

    def provider_health(self) -> ProviderHealthDTO:
        return ProviderHealthDTO(providers=[
            {"gateway": "DeepSeek Gateway", "model": "deepseek-chat", "credential_fingerprint": "KEY A3F9C1", "state": "DEGRADED", "cooldown": "NONE", "in_flight": 0, "rate_window": "UNVERIFIED", "last_success": self._updated, "last_failure": self._updated, "failure_type": "Fixture timeout", "fallback_count": 2, "background_probe": "UNVERIFIED", "circuit_breaker": "CLOSED"},
            {"gateway": "Ollama Local", "model": "fixture-local", "credential_fingerprint": "N/A", "state": "HEALTHY", "cooldown": "NONE", "in_flight": 0, "rate_window": "LOCAL", "last_success": self._updated, "last_failure": "NONE", "failure_type": "NONE", "fallback_count": 0, "background_probe": "PASS", "circuit_breaker": "CLOSED"},
            {"gateway": "WorldQuant", "model": "session", "credential_fingerprint": "SESSION 7B2D10", "state": "UNKNOWN", "cooldown": "UNKNOWN", "in_flight": "UNKNOWN", "rate_window": "OPEN-5 UNRESOLVED", "last_success": "UNKNOWN", "last_failure": "UNKNOWN", "failure_type": "NO LIVE SESSION", "fallback_count": "UNKNOWN", "background_probe": "NOT RUN", "circuit_breaker": "UNKNOWN"},
        ], spend_summary={"state": "UNVERIFIED", "currency": "UNKNOWN", "period": "FIXTURE SNAPSHOT", "cost": "NOT COMPUTED IN UI"})

    def failure_intelligence(self) -> FailureIntelligenceDTO:
        return FailureIntelligenceDTO(failures=[
            {"failure_id": "failure-fixture-001", "entity": "candidate-fixture-002", "category": "Syntax", "severity": "WARNING", "first_occurrence": self._updated, "last_occurrence": self._updated, "count": 1, "family": "family-fixture-value-quality", "operator_dataset": "ts_delta / actual_cashflow_per_share_value_quarterly", "remediation": "Inspect syntax location before retry", "evidence": "packet-child-03", "fixed": False, "regression": "NOT RUN"},
            {"failure_id": "failure-fixture-002", "entity": "candidate-fixture-003", "category": "Statistical insufficiency", "severity": "BLOCKED", "first_occurrence": self._updated, "last_occurrence": self._updated, "count": 1, "family": "UNKNOWN", "operator_dataset": "UNKNOWN", "remediation": "Collect confirmation and family evidence", "evidence": "packet-rejected-01", "fixed": False, "regression": "NOT RUN"},
            {"failure_id": "failure-fixture-003", "entity": "provider-fixture", "category": "Provider", "severity": "CRITICAL", "first_occurrence": self._updated, "last_occurrence": self._updated, "count": 1, "family": "N/A", "operator_dataset": "N/A", "remediation": "Use configured fallback; human review if unavailable", "evidence": "provider-health-fixture", "fixed": False, "regression": "NOT RUN"},
        ], taxonomy=[{"category": name, "description": description} for name, description in [("Syntax", "Expression parse failure"), ("Rule", "Deterministic rule rejection"), ("Dataset", "Dataset eligibility/provenance issue"), ("Provenance", "Missing source provenance"), ("Resource", "Capacity or quota issue"), ("WorldQuant platform", "External platform response"), ("Provider", "Model/provider failure"), ("Timeout", "Polling timeout"), ("Unknown external state", "Possible external submission"), ("Human rejection", "Human approval rejected"), ("Statistical insufficiency", "Evidence is insufficient")]])

    def system_health(self) -> SystemHealthDTO:
        components = [
            ("Control plane", "UNKNOWN", "UNKNOWN", "No backend connection", "All commands", "Open System Health"),
            ("SQLite/WAL", "UNKNOWN", "UNKNOWN", "No read-model adapter", "Durability", "BACKEND REQUIRED"),
            ("Queue", "BLOCKED", self._updated, "Durable queue missing", "Campaigns", "BACKEND REQUIRED"),
            ("Worker leases", "UNKNOWN", "UNKNOWN", "No worker lease read model", "Queue", "BACKEND REQUIRED"),
            ("Quartermaster", "BLOCKED", self._updated, "Fixture only; no reservation", "Simulation submission", "BACKEND REQUIRED"),
            ("WorldQuant session", "UNKNOWN", "UNKNOWN", "No live session", "External simulation", "Human review"),
            ("WorldQuant rate-limit headers", "UNKNOWN", "UNKNOWN", "OPEN-5 unresolved", "Quota", "Capture headers"),
            ("Provider endpoints", "DEGRADED", self._updated, "Fixture timeout on DeepSeek", "Council/chat", "Fallback"),
            ("Credential pools", "UNKNOWN", "UNKNOWN", "Fingerprints only", "Provider routing", "BACKEND REQUIRED"),
            ("Knowledge engine", "DEGRADED", self._updated, "Locally available; ingestion required", "Rules", "Ingest bundle"),
            ("Evidence store", "UNKNOWN", "UNKNOWN", "No durable entity", "Results", "BACKEND REQUIRED"),
            ("Event stream", "HEALTHY", self._updated, "Fixture emitter", "Shell refresh", "Read fixture"),
            ("Audit log", "UNKNOWN", "UNKNOWN", "No durable audit store", "Approval", "BACKEND REQUIRED"),
            ("Model council", "DEGRADED", self._updated, "Provider failure in fixture seat", "Evidence", "Human review"),
            ("Reconciliation worker", "UNKNOWN", "UNKNOWN", "No worker", "Unknown external state", "BACKEND REQUIRED"),
        ]
        return SystemHealthDTO(components=[{"component": name, "state": state, "last_heartbeat": heartbeat, "last_success": heartbeat if state == "LIVE" else "UNKNOWN", "current_error": error, "affected_entities": affected, "recovery_action": recovery} for name, state, heartbeat, error, affected, recovery in components], dependency_chain=[{"from": "Control plane", "to": "Queue"}, {"from": "Queue", "to": "Quartermaster"}, {"from": "Quartermaster", "to": "WorldQuant session"}, {"from": "Provider endpoints", "to": "Model council"}, {"from": "Evidence store", "to": "Submission Board"}])

    def audit_log(self) -> AuditLogDTO:
        return AuditLogDTO(events=[
            {"event_id": "audit-fixture-001", "event_type": "EvidencePacketCreated", "entity": "packet-child-01", "actor": "fixture-provider", "timestamp": self._updated, "command_id": None, "severity": "INFO", "payload_hash": "fixture-audit-001"},
            {"event_id": "audit-fixture-002", "event_type": "HumanApprovalRequired", "entity": "candidate-fixture-001", "actor": "deterministic-gate", "timestamp": self._updated, "command_id": None, "severity": "WARNING", "payload_hash": "fixture-audit-002"},
            {"event_id": "audit-fixture-003", "event_type": "ProviderHealthChanged", "entity": "DeepSeek Gateway", "actor": "fixture-provider", "timestamp": self._updated, "command_id": None, "severity": "CRITICAL", "payload_hash": "fixture-audit-003"},
        ])

    def chat_read_model(self) -> ChatReadModelDTO:
        return ChatReadModelDTO(answers=[{"question": "Why is candidate-fixture-002 failing?", "status": "ANSWERED", "answer": "The child simulation has a syntax error; no approval is implied.", "citations": ["packet-child-03"], "evidence_packet_id": "packet-child-03", "uncertainty": ["Fixture-only; no live trial store"]}], proposed_commands=[{"request": "Pause H3", "command": "PAUSE_HYPOTHESIS", "target": "hyp-fixture", "preview": "Pause active work", "requires_confirmation": True, "consequences": "No new work starts; submitted work remains monitored", "status": "BACKEND REQUIRED", "accepted": False}], answering_model="fixture-consultant", answering_provider="fixture-provider", latency_ms=0, evidence_packet_hash="e7a1-fixture-003", fallback_state="PROVIDER UNAVAILABLE -> FIXTURE FALLBACK")

    def all_models(self) -> dict[str, object]:
        return {
            "control_tower": self.control_tower(),
            "workspace": self.workspace(),
            "campaign": self.simulation_campaign(),
            "quartermaster": self.quartermaster(),
            "evidence": self.evidence_packet(),
            "council": self.council(),
            "submission_board": self.submission_board(),
            "experiment_graph": self.experiment_graph(),
            "research_frontier": self.research_frontier(),
            "pyramid_strategy": self.pyramid_strategy(),
            "provider_health": self.provider_health(),
            "failure_intelligence": self.failure_intelligence(),
            "system_health": self.system_health(),
            "audit_log": self.audit_log(),
            "chat": self.chat_read_model(),
            "dataset_funnel": self.dataset_funnel(),
            "alpha_portfolio": self.alpha_portfolio(),
            "compliance": self.compliance(),
        }

    def get(self, name: str):
        return self.all_models()[name]


class FixtureEventEmitter:
    """Small event source used to exercise all global connection states."""

    def __init__(self) -> None:
        self._listeners: list[Callable[[EventEnvelope], None]] = []
        self._sequence = 0

    def subscribe(self, listener: Callable[[EventEnvelope], None]) -> None:
        self._listeners.append(listener)

    def emit(self, event_type: str, *, state: GlobalState = GlobalState.LIVE, payload: dict | None = None) -> EventEnvelope:
        self._sequence += 1
        event = EventEnvelope(
            event_id=f"fixture-{event_type.lower()}-{self._sequence:04d}", event_type=event_type,
            aggregate_type="fixture", aggregate_id="fixture", payload={"state": state.value, **(payload or {})},
        )
        for listener in tuple(self._listeners):
            listener(event)
        return event

    def emit_state(self, state: GlobalState) -> EventEnvelope:
        return self.emit("ProviderHealthChanged", state=state)
