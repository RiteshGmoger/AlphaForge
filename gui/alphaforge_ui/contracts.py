"""Typed, serialisable UI contracts for AlphaForge Part 1.

The contracts contain no behaviour or persistence.  They are deliberately
permissive at the edges so later control-plane implementations can add fields
without changing the shell.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from enum import Enum
from typing import Any, ClassVar, Dict, Mapping, Type, TypeVar


class GlobalState(str, Enum):
    LIVE = "LIVE"
    STALE = "STALE"
    RECONNECTING = "RECONNECTING"
    BACKEND_UNAVAILABLE = "BACKEND UNAVAILABLE"
    READ_ONLY = "READ-ONLY"
    PERMISSION_LIMITED = "PERMISSION LIMITED"
    AUTH_INTERACTION_REQUIRED = "AUTH INTERACTION REQUIRED"


class CheckResultState(str, Enum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    NOT_EVALUATED = "NOT_EVALUATED"


class Availability(str, Enum):
    """Three-way evidence availability; UNKNOWN is not ABSENT."""

    AVAILABLE = "AVAILABLE"
    UNKNOWN = "UNKNOWN"
    ABSENT = "ABSENT"


class SimulationPath(str, Enum):
    REMOTE_API = "REMOTE_API"
    BRAINLABS_LOCAL = "BRAINLABS_LOCAL"
    UNKNOWN = "UNKNOWN"


class QuotaCost(str, Enum):
    COUNTED = "COUNTED"
    UNKNOWN = "UNKNOWN"
    NONE = "NONE"


SIMULATION_STATUSES = (
    "WAITING", "SIMULATING", "CANCELLED", "COMPLETE", "WARNING",
    "ERROR", "TIMEOUT", "FAIL",
)


T = TypeVar("T")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class DTO:
    """Base DTO with lossless dictionary round-tripping."""

    MOCK_MARKER: ClassVar[str] = "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls: Type[T], value: Mapping[str, Any]) -> T:
        known = {f.name for f in fields(cls) if f.init}
        return cls(**{name: value[name] for name in known if name in value})


@dataclass
class ControlTowerDTO(DTO):
    programs: list[dict[str, Any]] = field(default_factory=list)
    active_hypotheses: list[dict[str, Any]] = field(default_factory=list)
    simulation_capacity: dict[str, Any] = field(default_factory=dict)
    quota_state: dict[str, Any] = field(default_factory=dict)
    attention_items: list[dict[str, Any]] = field(default_factory=list)
    provider_summary: dict[str, Any] = field(default_factory=dict)
    recent_learning: list[dict[str, Any]] = field(default_factory=list)
    last_updated: str = field(default_factory=_now)
    snapshot_state: GlobalState = GlobalState.LIVE
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class HypothesisWorkspaceDTO(DTO):
    hypothesis: dict[str, Any] = field(default_factory=dict)
    version: dict[str, Any] = field(default_factory=dict)
    lifecycle: dict[str, Any] = field(default_factory=dict)
    preregistration: dict[str, Any] = field(default_factory=dict)
    pyramid_target: dict[str, Any] = field(default_factory=dict)
    budget: dict[str, Any] = field(default_factory=dict)
    pipeline_stages: list[dict[str, Any]] = field(default_factory=list)
    template_summary: dict[str, Any] = field(default_factory=dict)
    campaign_summary: dict[str, Any] = field(default_factory=dict)
    evidence_summary: dict[str, Any] = field(default_factory=dict)
    council_summary: dict[str, Any] = field(default_factory=dict)
    judge_summary: dict[str, Any] = field(default_factory=dict)
    frontier_summary: dict[str, Any] = field(default_factory=dict)
    failures: list[dict[str, Any]] = field(default_factory=list)
    attention: list[dict[str, Any]] = field(default_factory=list)
    audit_summary: list[dict[str, Any]] = field(default_factory=list)
    last_updated: str = field(default_factory=_now)
    snapshot_state: GlobalState = GlobalState.LIVE
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class SimulationCampaignDTO(DTO):
    campaign_id: str = ""
    hypothesis_id: str = ""
    state: str = "QUEUED"
    batches: list[dict[str, Any]] = field(default_factory=list)
    parent_count: int = 0
    child_count: int = 0
    counts_by_state: dict[str, int] = field(default_factory=dict)
    quota_reserved: int = 0
    quota_accepted: int = 0
    unknown_count: int = 0
    last_event: str = ""
    simulation_path: str = "UNKNOWN"
    quota_cost: str = "UNKNOWN"
    promotion_eligible: bool = True
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class QuartermasterDTO(DTO):
    platform_capacity: dict[str, Any] = field(default_factory=dict)
    project_capacity: dict[str, Any] = field(default_factory=dict)
    active_parents: int = 0
    reserved_parents: int = 0
    child_counts: dict[str, int] = field(default_factory=dict)
    rate_limit_headers: dict[str, Any] = field(default_factory=dict)
    safety_floor: int | str | None = None
    reservations: list[dict[str, Any]] = field(default_factory=list)
    reconciliation_items: list[dict[str, Any]] = field(default_factory=list)
    universe_constraints: list[dict[str, Any]] = field(default_factory=list)
    simulation_quota: dict[str, Any] = field(default_factory=dict)
    submission_quota: dict[str, Any] = field(default_factory=dict)
    submission_buckets: list[dict[str, Any]] = field(default_factory=list)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class EvidencePacketDTO(DTO):
    packet_id: str = ""
    packet_hash: str = ""
    sources: list[str] = field(default_factory=list)
    observed_facts: list[dict[str, Any]] = field(default_factory=list)
    derived_metrics: list[dict[str, Any]] = field(default_factory=list)
    model_interpretations: list[dict[str, Any]] = field(default_factory=list)
    unverified_items: list[str] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    configuration_hash: str = ""
    rule_bundle_hash: str = ""
    model_identities: list[str] = field(default_factory=list)
    parent_entities: dict[str, str] = field(default_factory=dict)
    simulation_ids: list[str] = field(default_factory=list)
    raw_response_reference: str = ""
    daily_pnl: list[dict[str, Any]] = field(default_factory=list)
    data_window: dict[str, Any] = field(default_factory=dict)
    review_timestamps: dict[str, str] = field(default_factory=dict)
    provenance: list[dict[str, Any]] = field(default_factory=list)
    statistical_diagnostics: list[dict[str, Any]] = field(default_factory=list)
    record_sets: list[dict[str, Any]] = field(default_factory=list)
    correlation_basis: str = "daily-pnl (not cumulative PnL)"
    simulation_path: str = "UNKNOWN"
    quota_cost: str = "UNKNOWN"
    promotion_eligible: bool = False
    record_set_availability: dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class CouncilDTO(DTO):
    packet_hash: str = ""
    seats: list[dict[str, Any]] = field(default_factory=list)
    completed_count: int = 0
    running_count: int = 0
    failed_count: int = 0
    unavailable_count: int = 0
    disagreements: list[str] = field(default_factory=list)
    quorum_state: str = "UNKNOWN"
    human_review_required: bool = True
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class SubmissionBoardDTO(DTO):
    candidate_id: str = ""
    expression: str = ""
    expression_hash: str = ""
    configuration_hash: str = ""
    rule_version: str = ""
    evidence_packet_hash: str = ""
    alpha_type: str = "REGULAR"
    region: str = ""
    delay: int | None = None
    dataset_category: str = ""
    checks_in_order: list[dict[str, Any]] = field(default_factory=list)
    eligibility: str = "UNKNOWN"
    missing_evidence: list[str] = field(default_factory=list)
    pyramid_impact: dict[str, Any] = field(default_factory=dict)
    human_review_state: str = "NEEDS HUMAN REVIEW"
    approval_state: str = "NOT REQUESTED"
    ladder_checks: list[dict[str, Any]] = field(default_factory=list)
    robustness_tests: list[dict[str, Any]] = field(default_factory=list)
    weight_limits: dict[str, Any] = field(default_factory=dict)
    subuniverse_formulas: dict[str, Any] = field(default_factory=dict)
    tag_checklist: dict[str, Any] = field(default_factory=dict)
    weight_limit_is_submission: float = 0.10
    weight_limit_os_mandatory: float = 0.08
    weight_observed: float | None = None
    weight_verdict: str = "UNKNOWN"
    crowding: dict[str, Any] = field(default_factory=dict)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class DatasetFieldDTO(DTO):
    field_id: str = ""
    field_name: str = ""
    field_type: str = "UNKNOWN"
    coverage: float | str = "UNKNOWN"
    tier_available: bool = True
    rejection_reason: str = ""
    reduction_note: str = ""
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class DatasetFunnelDTO(DTO):
    catalogue_available: bool = False
    catalogue_path: str = ""
    message: str = "CATALOGUE NOT AVAILABLE — path not configured"
    stages: list[dict[str, Any]] = field(default_factory=list)
    survivors: list[dict[str, Any]] = field(default_factory=list)
    usage_management: list[dict[str, Any]] = field(default_factory=list)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class AlphaPortfolioDTO(DTO):
    submitted_alphas: list[dict[str, Any]] = field(default_factory=list)
    expert_gates: list[dict[str, Any]] = field(default_factory=list)
    distinct_submission_days: dict[str, Any] = field(default_factory=dict)
    empirical_os_prior: dict[str, Any] = field(default_factory=dict)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class ComplianceDTO(DTO):
    rules: list[dict[str, Any]] = field(default_factory=list)
    human_boundary: str = ""
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class ExperimentGraphDTO(DTO):
    nodes: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class ResearchFrontierDTO(DTO):
    tested_dimensions: list[dict[str, Any]] = field(default_factory=list)
    untested_dimensions: list[dict[str, Any]] = field(default_factory=list)
    branches: list[dict[str, Any]] = field(default_factory=list)
    next_experiment: dict[str, Any] = field(default_factory=dict)
    evidence_quality: str = "UNKNOWN"
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class PyramidStrategyDTO(DTO):
    rows: list[dict[str, Any]] = field(default_factory=list)
    category_rule: str = "UNKNOWN"
    source: str = "UNKNOWN"
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class ProviderHealthDTO(DTO):
    providers: list[dict[str, Any]] = field(default_factory=list)
    spend_summary: dict[str, Any] = field(default_factory=dict)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class FailureIntelligenceDTO(DTO):
    failures: list[dict[str, Any]] = field(default_factory=list)
    taxonomy: list[dict[str, Any]] = field(default_factory=list)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class SystemHealthDTO(DTO):
    components: list[dict[str, Any]] = field(default_factory=list)
    dependency_chain: list[dict[str, Any]] = field(default_factory=list)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class AuditLogDTO(DTO):
    events: list[dict[str, Any]] = field(default_factory=list)
    mock_marker: str = DTO.MOCK_MARKER


@dataclass
class ChatReadModelDTO(DTO):
    answers: list[dict[str, Any]] = field(default_factory=list)
    proposed_commands: list[dict[str, Any]] = field(default_factory=list)
    answering_model: str = "FIXTURE MODEL"
    answering_provider: str = "fixture-provider"
    latency_ms: int | str = "UNKNOWN"
    evidence_packet_hash: str = "UNKNOWN"
    fallback_state: str = "FIXTURE FALLBACK"
    mock_marker: str = DTO.MOCK_MARKER


EVENT_TYPES = (
    "ProgramCreated", "HypothesisCreated", "HypothesisVersionCreated",
    "HypothesisStateChanged", "PreregistrationFrozen", "ScoutStarted",
    "ScoutCompleted", "DatasetEligibilityRecorded", "TemplateFamilyCreated",
    "TemplateCandidateValidated", "TemplateCandidateRejected", "TemplateSetApproved",
    "ReservationCreated", "ReservationReleased", "SimulationQueued",
    "SimulationSubmitted", "SimulationProgressed", "SimulationParentCompleted",
    "SimulationChildCompleted", "SimulationFailed", "SimulationUnknownExternalState",
    "EvidencePacketCreated", "ReviewStarted", "ReviewCompleted", "CouncilDisagreement",
    "GateDecisionCreated", "SweepAuthorized", "BudgetChanged", "HumanApprovalRequired",
    "HumanApprovalRecorded", "ProviderHealthChanged", "NotificationRaised",
    "NotificationAcknowledged", "AuditRecorded",
)


@dataclass(frozen=True)
class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    program_id: str | None = None
    hypothesis_id: str | None = None
    entity_version: int = 1
    occurred_at: str = field(default_factory=_now)
    actor_type: str = "FIXTURE"
    actor_id: str = "fixture-provider"
    command_id: str | None = None
    correlation_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    payload_hash: str = "fixture"
    schema_version: int = 1

    def __post_init__(self) -> None:
        if self.event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown event type: {self.event_type}")


@dataclass(frozen=True)
class CommandEnvelope:
    command_id: str
    accepted: bool
    entity_id: str
    before_state: str
    after_state: str
    audit_event_id: str | None
    message: str
    error_code: str | None = None
