"""Frozen B6 models (§6), importable without storage.

§6 rule: no model carries a credential, a session cookie, a full URL with a query
string, or a raw platform response body. Platform prose lives in a
:class:`WrappedText` envelope and nowhere else.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Literal
from .reason_codes import ReasonCode

@dataclass(frozen=True, slots=True)
class FieldScope:
    instrument_type: str
    region: str
    delay: int
    universe: str

@dataclass(frozen=True, slots=True)
class ThemeRef:
    id: str
    name: str
    multiplier: float | None = None

@dataclass(frozen=True, slots=True)
class WrappedText:
    text: str
    label: str = "UNTRUSTED_PLATFORM_TEXT"

@dataclass(frozen=True, slots=True)
class DataFieldRecord:
    field_id: str
    description_wrapped: WrappedText
    type: str
    dataset: str
    category: str | None
    subcategory: str | None
    coverage: float | None
    turnover: float | None
    user_count: int | None
    alpha_count: int | None
    pyramid_multiplier: float | None
    themes: tuple[ThemeRef, ...]
    scope: FieldScope
    source: str
    snapshot_id: str = ""
    available_tiers: tuple[str, ...] = ()
    schema_version: int = 1

    @property
    def id(self) -> str: return self.field_id
    @property
    def description(self) -> str: return self.description_wrapped.text

@dataclass(frozen=True, slots=True)
class Rejection:
    field_id: str
    stage: int
    reason_code: ReasonCode
    citation: str | None
    detail: str | None
    snapshot_id: str = ""
    schema_version: int = 1

@dataclass(frozen=True, slots=True)
class Annotation:
    """A reason attached to a **survivor**, never to a rejection.

    ``COVERAGE_UNKNOWN`` is the case that forces this type to exist: §9.2 requires the
    field to pass stage 4 *and* to carry the fact that no coverage was reported. Writing
    that into ``fld_rejection`` would make a surviving field look rejected, and dropping
    it would make missing metadata indistinguishable from measured metadata. Annotations
    are carried on the stage and surfaced by ``explain()``; they are never persisted as
    rejections.
    """

    field_id: str
    stage: int
    reason_code: ReasonCode
    citation: str | None = None
    detail: str | None = None
    schema_version: int = 1

@dataclass(frozen=True, slots=True)
class StageOutput:
    survivors: tuple[DataFieldRecord, ...]
    rejections: tuple[Rejection, ...]
    deterministic_hash: str
    annotations: tuple[Annotation, ...] = ()

@dataclass(frozen=True, slots=True)
class FunnelStage:
    stage: int
    name: str
    kind: Literal["DETERMINISTIC_API", "DETERMINISTIC_LOCAL", "MODEL"]
    input_count: int
    output_count: int
    rejections: tuple[Rejection, ...]
    duration_ms: int
    source: str
    snapshot_id: str = ""
    request_count: int = 0
    rejection_count: int = 0
    deterministic_hash: str = ""
    annotations: tuple[Annotation, ...] = ()
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class CatalogueSnapshot:
    snapshot_id: str
    taken_at: str
    source: Literal["LIVE_API", "CSV_CACHE", "UNAVAILABLE"]
    scope: FieldScope
    filters_applied: dict[str, Any]
    field_count: int
    dataset_count: int
    reported_total_first_page: int | None
    drift_detected: bool
    request_count: int
    snapshot_hash: str | None
    profile_version: str
    cache_manifest_hash: str | None
    status: Literal["COMPLETE", "PARTIAL", "DRIFTED", "UNAVAILABLE"]
    partial_reason: str | None = None
    #: Fingerprint of the pinned rows, written on every close. ``snapshot_hash`` is the pin's
    #: *identity* and is surrendered by a pin whose content collides with a pin of a different
    #: status, so it is the wrong thing to fingerprint a partial pin with; this is not.
    content_hash: str | None = None
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class FunnelRun:
    run_id: str
    hypothesis_version_id: str
    family_id: str | None
    snapshot_id: str
    preregistration_id: str
    started_at: str
    finished_at: str | None
    status: str
    stage_count: int
    final_shortlist: tuple[str, ...]
    run_hash: str | None
    rule_book_version: str
    profile_version: str
    model_name: str | None
    model_hash: str | None
    request_count: int
    partial_reason: str | None = None
    schema_version: int = 1

@dataclass(frozen=True, slots=True)
class CrowdingRead:
    field_id: str
    scope: FieldScope
    user_count: int | None
    alpha_count: int | None
    pyramid_multiplier: float | None
    estimator_similarity: float | None
    snapshot_id: str
    read_at: str
    count_basis: str = "UNKNOWN"
    is_crowded: bool | None = None
    threshold_used: float | None = None
    schema_version: int = 1

@dataclass(frozen=True, slots=True)
class PairedVector:
    value_field_id: str
    key_field_id: str
    evidence: Literal["DOCUMENTED", "INFERRED_NAMING"]
    confidence_basis: str
    detected_at: str
    schema_version: int = 1

@dataclass(frozen=True, slots=True)
class Hazard:
    kind: str
    field_id: str
    observed: float | None
    band: tuple[float, float] | None
    remedy: tuple[str, ...]
    citation: str

@dataclass(frozen=True, slots=True)
class Verdict:
    allowed: bool
    reason: str = ""
    details: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class CoverageAdvice:
    remove_initial_period: bool
    cutoff_count: int
    reason: str
    drop_periods: int = 0
    basis: str = "STOCK_COUNT"
    citation: str = "7.md:732"
    schema_version: int = 1

@dataclass(frozen=True, slots=True)
class Share:
    value: float
    numerator: int
    denominator_kind: str
    region: str
    category: str
    computed_at: str

@dataclass(frozen=True, slots=True)
class UsageState:
    region: str
    category: str
    state: str
    share: Share | None
    at_risk_threshold: float | None
    updated_at: str

@dataclass(frozen=True, slots=True)
class DraftRule:
    predicate: str
    citation: str
    confidence: float

@dataclass(frozen=True, slots=True)
class UnquantifiedRule:
    text: str
    citation: str

@dataclass(frozen=True, slots=True)
class DraftRuleSet:
    draft_id: str
    source_docs: tuple[tuple[str, str], ...]
    rules: tuple[DraftRule, ...]
    unquantified: tuple[UnquantifiedRule, ...]
    status: str
    approved_by: str | None
    approved_at: str | None
    bundle_hash: str
    model_name: str

@dataclass(frozen=True, slots=True)
class ProvenanceFinding:
    field_id: str
    check: str
    verdict: str
    detail: str
    citation: str | None
    narration: str | None = None
    narration_hash: str | None = None
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class DataFieldDetails:
    """One field as the platform describes it *for a scope* (§9.1 ``details``).

    ``detail_available=False`` records that the platform served no per-field detail
    for this scope. §6.2's rule holds: absence is ``None``, never a filled-in guess.
    """

    field_id: str
    scope: FieldScope
    description_wrapped: WrappedText
    type: str
    dataset: str
    category: str | None
    subcategory: str | None
    coverage: float | None
    turnover: float | None
    user_count: int | None
    alpha_count: int | None
    pyramid_multiplier: float | None
    themes: tuple[ThemeRef, ...]
    source: str
    snapshot_id: str = ""
    detail_available: bool = True
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class DatasetSummary:
    """A dataset row rolled up from ``_index.csv`` or from the pinned snapshot.

    The rollup exists so B6 can decide which of the 286 per-dataset files is worth
    opening (§4 rule 2) without opening any of them.
    """

    dataset: str
    field_count: int
    category: str | None = None
    subcategory: str | None = None
    coverage: float | None = None
    source: str = "CSV_CACHE"
    snapshot_id: str = ""
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class RecoveryAdvice:
    """What it takes to get a disabled category back (§9.5 ``recovery_path``).

    ``recovery_days`` is ``None`` on purpose: the platform documents the 15%/30%
    thresholds but not how long re-enabling takes, and inventing a number here would
    put an unmeasured figure in front of a human making a scheduling decision.
    """

    region: str
    category: str
    state: str
    current_share: float | None
    disable_above: float
    reenable_below: float
    at_risk_threshold: float | None
    steps: tuple[str, ...]
    citation: str
    recovery_days: int | None = None
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class ApprovedRuleSet:
    """A draft a named human approved by naming its exact bytes (§9.7).

    Distinct from ``DraftRuleSet`` by type, not by a status string, so a draft cannot
    be passed where an approval is required.
    """

    draft_id: str
    bundle_hash: str
    rules: tuple[DraftRule, ...]
    unquantified: tuple[UnquantifiedRule, ...]
    approved_by: str
    approved_at: str
    source_docs: tuple[tuple[str, str], ...] = ()
    model_name: str = ""
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class Survival:
    """``explain()``'s other half: this field was never rejected (§9.9, test 71)."""

    field_id: str
    run_id: str
    stages_passed: tuple[int, ...]
    in_final_shortlist: bool
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class ScoredField:
    """Stage 6 output: a field, its retrieval score, and its 1-based rank."""

    field_id: str
    score: float
    rank: int


@dataclass(frozen=True, slots=True)
class Constraints:
    """What stage 7 is allowed to assume, all of it supplied by the caller.

    Every threshold here originates in a frozen B5 preregistration. The screener has
    no defaults of its own beyond the batch caps, because a funnel that supplies its
    own thresholds has escaped preregistration (§9.2).
    """

    max_candidates_per_call: int = 40
    max_batches_per_run: int = 4
    shortlist_target: int = 15
    target_bucket: str | None = None
    max_categories: int = 2
    coverage_threshold: float | None = None
    hypothesis_version_id: str = ""
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class FieldChoice:
    field_id: str
    dataset: str
    category: str | None
    why: str


@dataclass(frozen=True, slots=True)
class FieldRejection:
    """A model rejection. ``why`` is required; "not selected" is not a reason (§11)."""

    field_id: str
    reason_code: ReasonCode
    why: str


@dataclass(frozen=True, slots=True)
class ScreenResult:
    """The single model call's output (§11).

    ``status`` is ``SKIPPED_MODEL_UNAVAILABLE`` when no model was reachable: §20.1's
    failure direction says the run then keeps stage 5's deterministic survivors rather
    than silently shortlisting nothing.
    """

    eligible: tuple[FieldChoice, ...]
    rejected: tuple[FieldRejection, ...]
    missing_metadata: tuple[str, ...] = ()
    operator_conflicts: tuple[str, ...] = ()
    paired_vectors: tuple[tuple[str, str], ...] = ()
    model_name: str = ""
    prompt_hash: str = ""
    snapshot_id: str = ""
    ungrounded_count: int = 0
    status: Literal["COMPLETE", "SKIPPED_MODEL_UNAVAILABLE"] = "COMPLETE"
    schema_version: int = 1


__all__ = [
    "Annotation", "ApprovedRuleSet", "CatalogueSnapshot", "Constraints", "CoverageAdvice",
    "CrowdingRead", "DataFieldDetails", "DataFieldRecord", "DatasetSummary", "DraftRule",
    "DraftRuleSet", "FieldChoice", "FieldRejection", "FieldScope", "FunnelRun", "FunnelStage",
    "Hazard", "PairedVector", "ProvenanceFinding", "RecoveryAdvice", "Rejection", "ScoredField",
    "ScreenResult", "Share", "StageOutput", "Survival", "ThemeRef", "UnquantifiedRule",
    "UsageState", "Verdict", "WrappedText",
]
