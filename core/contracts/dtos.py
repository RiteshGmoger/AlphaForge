"""Backend read-model DTOs mirroring the authoritative AlphaForge UI shapes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from types import UnionType
from typing import Any, ClassVar, Mapping, TypeVar, Union, get_args, get_origin, get_type_hints

from ..worldquant.thresholds import WEIGHT_LIMIT_IS_SUBMISSION, WEIGHT_LIMIT_OS_MANDATORY

T = TypeVar("T", bound="DTO")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Availability(str, Enum):
    AVAILABLE = "AVAILABLE"
    UNKNOWN = "UNKNOWN"
    ABSENT = "ABSENT"


class RecordSetAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    MISSING = "MISSING"
    NOT_FETCHED = "NOT_FETCHED"
    UNKNOWN = "UNKNOWN"


class SimulationPath(str, Enum):
    REMOTE_API = "REMOTE_API"
    BRAINLABS_LOCAL = "BRAINLABS_LOCAL"
    UNKNOWN = "UNKNOWN"


class QuotaCost(str, Enum):
    COUNTED = "COUNTED"
    UNKNOWN = "UNKNOWN"
    NONE = "NONE"


class WeightVerdict(str, Enum):
    PASS = "PASS"
    FAIL_IS = "FAIL_IS"
    WARN_OS = "WARN_OS"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Provenance:
    entity_id: str = "UNKNOWN"
    parent_id: str | None = None
    version: int = 1
    created_at: str = field(default_factory=_now)
    config_hash: str = "UNKNOWN"
    rule_bundle_hash: str = "UNKNOWN"
    model_identity: str | None = None
    status: str = "UNKNOWN"


@dataclass(frozen=True)
class RecordSetRef:
    name: str
    title: str
    availability: RecordSetAvailability = RecordSetAvailability.UNKNOWN
    source: str = "UNKNOWN"
    fetched_at: str | None = None

    #: The UI writes availability words the backend enum does not use. Mapping them
    #: here keeps "not measured" and "measured, genuinely none" distinct instead of
    #: collapsing an unrecognised word into AVAILABLE.
    _AVAILABILITY_ALIASES: ClassVar[dict[str, RecordSetAvailability]] = {
        "NOT_AVAILABLE": RecordSetAvailability.MISSING,
        "UNAVAILABLE": RecordSetAvailability.MISSING,
        "ABSENT": RecordSetAvailability.MISSING,
        "PENDING": RecordSetAvailability.NOT_FETCHED,
        "": RecordSetAvailability.UNKNOWN,
    }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RecordSetRef":
        """Build from a loose UI row: ``title`` is optional, availability is normalised."""
        name = str(value.get("name", "UNKNOWN"))
        raw = value.get("availability", RecordSetAvailability.UNKNOWN)
        if isinstance(raw, RecordSetAvailability):
            availability = raw
        else:
            key = str(raw).upper()
            try:
                availability = RecordSetAvailability(key)
            except ValueError:
                availability = cls._AVAILABILITY_ALIASES.get(key, RecordSetAvailability.UNKNOWN)
        return cls(
            name=name,
            title=str(value.get("title") or name.replace("-", " ").replace("_", " ").title()),
            availability=availability,
            source=str(value.get("source", "UNKNOWN")),
            fetched_at=value.get("fetched_at"),
        )


@dataclass(frozen=True)
class CrowdingRef:
    region: str
    delay: int
    universe: str
    user_count: int | None = None
    alpha_count: int | None = None
    pyramid_multiplier: float | None = None
    observed_at: str = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not self.region or not self.universe:
            raise ValueError("crowding requires region, delay, and universe")
        if isinstance(self.delay, bool) or not isinstance(self.delay, int):
            raise ValueError("crowding delay must be an integer")


RECORD_SET_NAMES = (
    "pnl", "sharpe", "turnover", "daily-pnl", "yearly-stats", "coverage",
    "coverage-by-industry", "coverage-by-sector", "average-size-by-industry",
    "average-size-by-sector", "average-size-by-capitalization", "pnl-by-industry",
    "pnl-by-sector", "pnl-by-capitalization", "sharpe-by-industry",
    "sharpe-by-sector", "sharpe-by-capitalization", "average-value-by-industry",
    "average-value-by-sector",
)

#: RECORDED SEAM DIVERGENCE (B2 §2, resolved in B8).
#:
#: Two different nineteen-item concepts were both called ``record_sets``:
#:   * the platform's 19 API record sets — ``RECORD_SET_NAMES`` above,
#:     ``GET /alphas/<id>/recordsets`` (``2.md:4940``); this is what B2 §4.2 means;
#:   * the UI fixture's 19 evidence-completeness sections — ``hypothesis``,
#:     ``preregistration``, … ``reconciliation``.
#: The UI keeps its field name (it is the shape authority). The backend partitions
#: an incoming ``record_sets`` list by membership of ``RECORD_SET_NAMES``: platform
#: sets stay in ``record_sets``, everything else lands in ``evidence_sections``.
EVIDENCE_SECTION_NAMES = (
    "hypothesis", "preregistration", "configuration", "simulation_parent",
    "simulation_child", "raw_response", "daily_pnl", "derived_metrics",
    "statistical_diagnostics", "model_interpretations", "provenance",
    "review_timestamps", "rule_bundle", "knowledge_bundle", "submission_checks",
    "approval_binding", "audit_events", "quota_headers", "reconciliation",
)


def all_record_sets(*, availability: RecordSetAvailability = RecordSetAvailability.NOT_FETCHED) -> tuple[RecordSetRef, ...]:
    return tuple(RecordSetRef(name=name, title=name.replace("-", " ").title(), availability=availability) for name in RECORD_SET_NAMES)


def weight_verdict(observed: float | None) -> WeightVerdict:
    if observed is None:
        return WeightVerdict.UNKNOWN
    if observed >= WEIGHT_LIMIT_IS_SUBMISSION:
        return WeightVerdict.FAIL_IS
    if observed >= WEIGHT_LIMIT_OS_MANDATORY:
        return WeightVerdict.WARN_OS
    return WeightVerdict.PASS


#: The only legal correlation basis. Cumulative PnL inflates correlation
#: (``2.md:3077``); the UI renders the longer label ``"daily-pnl (not cumulative
#: PnL)"``, so the contract accepts any label that *starts* with ``daily-pnl``
#: and refuses everything else.
CORRELATION_BASIS_PREFIX = "daily-pnl"

_HINT_CACHE: dict[type, dict[str, Any]] = {}


def _hints(cls: type) -> dict[str, Any]:
    if cls not in _HINT_CACHE:
        _HINT_CACHE[cls] = get_type_hints(cls)
    return _HINT_CACHE[cls]


def _coerce(annotation: Any, value: Any) -> Any:
    """Rebuild a typed field value from its serialised form, driven by the annotation."""
    if value is None:
        return None
    origin = get_origin(annotation)
    if origin is Union or origin is UnionType:
        args = [item for item in get_args(annotation) if item is not type(None)]
        optional = len(args) < len(get_args(annotation))
        if optional and isinstance(value, Mapping) and not value:
            # An empty block is "not measured", not a partially-scoped record.
            return None
        return _coerce(args[0], value) if len(args) == 1 else value
    if origin in {tuple, list}:
        inner_args = [item for item in get_args(annotation) if item is not Ellipsis]
        inner = inner_args[0] if inner_args else Any
        items = [_coerce(inner, item) for item in value]
        return tuple(items) if origin is tuple else items
    if origin is not None:
        return value
    if isinstance(annotation, type):
        if issubclass(annotation, Enum):
            return annotation(value)
        if is_dataclass(annotation) and isinstance(value, Mapping):
            factory = getattr(annotation, "from_mapping", None)
            if callable(factory):
                # Tolerant construction where a type opts in. Strict types such as
                # CrowdingRef deliberately do not, so a partial scope still raises.
                return factory(value)
            allowed = {item.name for item in fields(annotation) if item.init}
            hints = _hints(annotation)
            return annotation(**{
                key: _coerce(hints.get(key, Any), item)
                for key, item in value.items() if key in allowed
            })
    return value


def _jsonify(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _jsonify(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonify(item) for item in value]
    return value


@dataclass
class DTO:
    """Lossless serialisable boundary object with mandatory provenance."""

    MOCK_MARKER: ClassVar[str] = "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"
    provenance_block: Provenance = field(default_factory=Provenance, kw_only=True)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json_dict(self) -> dict[str, Any]:
        """Return a JSON-safe projection: enums become their values, tuples become lists."""
        return _jsonify(asdict(self))

    @classmethod
    def from_dict(cls: type[T], value: Mapping[str, Any]) -> T:
        """Rebuild from any mapping, including the UI's untyped dict shapes.

        Coercion is annotation-driven so every DTO — present and future — is
        covered without a per-class branch.
        """
        hints = _hints(cls)
        known = {item.name for item in fields(cls) if item.init}
        payload = {
            name: _coerce(hints.get(name, Any), value[name])
            for name in known if name in value
        }
        return cls(**payload)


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
    snapshot_state: str = "LIVE"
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
    snapshot_state: str = "LIVE"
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
    simulation_path: SimulationPath = SimulationPath.UNKNOWN
    quota_cost: QuotaCost = QuotaCost.UNKNOWN
    promotion_eligible: bool = True
    mock_marker: str = DTO.MOCK_MARKER

    def __post_init__(self) -> None:
        if self.simulation_path is SimulationPath.BRAINLABS_LOCAL:
            if self.quota_cost is QuotaCost.NONE:
                raise ValueError("BrainLabs quota cost is UNKNOWN, never NONE")
            self.promotion_eligible = False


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
    record_sets: tuple[RecordSetRef, ...] = field(default_factory=all_record_sets)
    evidence_sections: tuple[RecordSetRef, ...] = ()
    correlation_basis: str = "daily-pnl"
    simulation_path: SimulationPath = SimulationPath.UNKNOWN
    quota_cost: QuotaCost = QuotaCost.UNKNOWN
    promotion_eligible: bool = False
    record_set_availability: dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    mock_marker: str = DTO.MOCK_MARKER

    def __post_init__(self) -> None:
        if not str(self.correlation_basis).startswith(CORRELATION_BASIS_PREFIX):
            raise ValueError("correlation_basis must be daily-pnl")
        platform, sections = [], [
            item if isinstance(item, RecordSetRef) else RecordSetRef.from_mapping(item)
            for item in self.evidence_sections
        ]
        for item in self.record_sets:
            ref = item if isinstance(item, RecordSetRef) else RecordSetRef.from_mapping(item)
            (platform if ref.name in RECORD_SET_NAMES else sections).append(ref)
        # All 19 platform sets stay enumerable; "no rows" is NOT_FETCHED, never absent.
        self.record_sets = tuple(platform) or all_record_sets()
        self.evidence_sections = tuple(sections)
        if self.simulation_path is SimulationPath.BRAINLABS_LOCAL:
            if self.quota_cost is QuotaCost.NONE:
                raise ValueError("BrainLabs quota cost is UNKNOWN, never NONE")
            self.promotion_eligible = False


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
    weight_limit_is_submission: float = WEIGHT_LIMIT_IS_SUBMISSION
    weight_limit_os_mandatory: float = WEIGHT_LIMIT_OS_MANDATORY
    weight_observed: float | None = None
    weight_verdict: WeightVerdict = WeightVerdict.UNKNOWN
    crowding: CrowdingRef | None = None
    mock_marker: str = DTO.MOCK_MARKER

    def __post_init__(self) -> None:
        expected = weight_verdict(self.weight_observed)
        if self.weight_verdict is WeightVerdict.UNKNOWN and self.weight_observed is not None:
            self.weight_verdict = expected
        elif self.weight_verdict is not expected:
            raise ValueError("weight_verdict does not match weight_observed")


@dataclass
class DatasetFieldDTO(DTO):
    field_id: str = ""
    field_name: str = ""
    field_type: str = "UNKNOWN"
    coverage: float | str = "UNKNOWN"
    tier_available: bool = True
    rejection_reason: str = ""
    reduction_note: str = ""
    crowding: CrowdingRef | None = None
    availability: Availability = Availability.UNKNOWN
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
    answering_model: str = "UNKNOWN"
    answering_provider: str = "UNKNOWN"
    latency_ms: int | str = "UNKNOWN"
    evidence_packet_hash: str = "UNKNOWN"
    fallback_state: str = "UNKNOWN"
    mock_marker: str = DTO.MOCK_MARKER


#: Read-model DTOs in the order B2 §4.1 lists them: the authoritative seven, then
#: the Part 7 additions. ``READ_MODEL_DTOS`` is what the B8 adapters must supply.
READ_MODEL_DTOS: tuple[type[DTO], ...] = (
    ControlTowerDTO, HypothesisWorkspaceDTO, SimulationCampaignDTO, QuartermasterDTO,
    EvidencePacketDTO, CouncilDTO, SubmissionBoardDTO, DatasetFieldDTO, DatasetFunnelDTO,
    AlphaPortfolioDTO, ComplianceDTO, ExperimentGraphDTO, ResearchFrontierDTO,
    PyramidStrategyDTO, ProviderHealthDTO, FailureIntelligenceDTO, SystemHealthDTO,
    AuditLogDTO, ChatReadModelDTO,
)

__all__ = [
    "Availability", "RecordSetAvailability", "SimulationPath", "QuotaCost", "WeightVerdict",
    "Provenance", "RecordSetRef", "CrowdingRef", "DTO",
    "RECORD_SET_NAMES", "EVIDENCE_SECTION_NAMES", "CORRELATION_BASIS_PREFIX", "READ_MODEL_DTOS",
    "all_record_sets", "weight_verdict",
    *[item.__name__ for item in READ_MODEL_DTOS],
]
