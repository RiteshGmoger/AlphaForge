"""B6's public surface: the field catalogue, the deterministic funnel, and the audit record.

§3.1 gives this file one job — *be* the public surface — and one prohibition: **it may not
re-export a private helper.** So everything below is a name another package is meant to call,
and nothing beginning with an underscore appears in ``__all__``. A caller that needs
``_stage_iter`` is reaching past a boundary and should import the module directly, where the
name's privacy is visible at the call site.

The imports are grouped the way §3.1's table is: contracts and refusals first (they are what
every other module speaks in), then the storage layer, then the pure stages, then the
orchestrator. Nothing here performs I/O at import time.
"""
from __future__ import annotations

from . import filters, retrieval, snapshot, tier_availability, vector_validator
from .cache_integrity import CsvCache
from .catalogue import FieldCatalogue
from .contracts import (
    Annotation, ApprovedRuleSet, CatalogueSnapshot, Constraints, CoverageAdvice, CrowdingRead,
    DataFieldDetails, DataFieldRecord, DatasetSummary, DraftRule, DraftRuleSet, FieldChoice,
    FieldRejection, FieldScope, FunnelRun, FunnelStage, Hazard, PairedVector,
    ProvenanceFinding, RecoveryAdvice, Rejection, ScoredField, ScreenResult, Share,
    StageOutput, Survival, ThemeRef, UnquantifiedRule, UsageState, WrappedText,
)
from .coverage_auditor import below_threshold, coverage_verdict, initial_period_advice
from .crowding_reader import CrowdingReader, crowded_by_count, is_crowded, require_full_scope
from .dataset_usage_monitor import DatasetUsageMonitor, disabled_from_states, is_capped
from .errors import (
    ApprovalRequired, B6Error, B6_ERROR_TYPES, CacheIntegrityFailure, Cancelled,
    CatalogueUnavailable, CategoryDisabled, ClockSkew, DeterminismViolation,
    FieldNotInSnapshot, ForeignKeysDisabled, FunnelRunFailed, MalformedResponse,
    ModelUnavailable, PagingInconsistent, PreregistrationNotFrozen, RequestBudgetExhausted,
    RuleBundleMismatch, SchemaIncomplete, ScopeRequired, SnapshotStale, SnapshotTampered,
    ThresholdsNotPreregistered, UngroundedField,
)
from .field_store import FieldStore
from .filters import (
    field_categories, stage1_availability, stage2_tier, stage3_type, stage4_coverage,
    stage5_pyramid, stage6_retrieval,
)
from .funnel import STAGE_PLANS, Funnel, FunnelConfig, config_from_prereg, deterministic_stages
from .paging import PageReceipt, RequestBudget, fetch_pages
from .reason_codes import MODEL_REJECTION_REASONS, ReasonCode
from .retrieval import rank
from .service import (
    B6_HANDLERS, B6_JOB_KINDS, QUARTERMASTER_KINDS, StartupReport, audit_provenance_handler,
    refresh_catalogue_snapshot_handler, register_b6_handlers, run_field_funnel_handler,
    startup_reconcile,
)
from .snapshot import (
    canonical_json, content_hash, fp6, prompt_hash, run_hash, snapshot_hash, stage_hash,
    text_hash,
)
from .vector_validator import (
    detect_paired_vectors, requires_reduction, turnover_hazard, unreduced_vectors,
    validate_expression,
)

#: The seven stages of `B6.md` §3, for a caller that wants to render the funnel without
#: importing ``funnel`` — the stage table is part of the contract, not an implementation
#: detail.
STAGE_COUNT = len(STAGE_PLANS)

__all__ = [
    # sub-modules whose whole surface is meant to be reachable
    "filters", "retrieval", "snapshot", "tier_availability", "vector_validator",
    # contracts (§6)
    "Annotation", "ApprovedRuleSet", "CatalogueSnapshot", "Constraints", "CoverageAdvice",
    "CrowdingRead", "DataFieldDetails", "DataFieldRecord", "DatasetSummary", "DraftRule",
    "DraftRuleSet", "FieldChoice", "FieldRejection", "FieldScope", "FunnelRun", "FunnelStage",
    "Hazard", "PairedVector", "ProvenanceFinding", "RecoveryAdvice", "Rejection",
    "ScoredField", "ScreenResult", "Share", "StageOutput", "Survival", "ThemeRef",
    "UnquantifiedRule", "UsageState", "WrappedText",
    # refusals (§19)
    "ApprovalRequired", "B6Error", "B6_ERROR_TYPES", "CacheIntegrityFailure", "Cancelled",
    "CatalogueUnavailable", "CategoryDisabled", "ClockSkew", "DeterminismViolation",
    "FieldNotInSnapshot", "ForeignKeysDisabled", "FunnelRunFailed", "MalformedResponse",
    "ModelUnavailable", "PagingInconsistent", "PreregistrationNotFrozen",
    "RequestBudgetExhausted", "RuleBundleMismatch", "SchemaIncomplete", "ScopeRequired",
    "SnapshotStale", "SnapshotTampered", "ThresholdsNotPreregistered", "UngroundedField",
    # reasons (§40)
    "MODEL_REJECTION_REASONS", "ReasonCode",
    # storage and catalogue
    "CsvCache", "FieldCatalogue", "FieldStore", "PageReceipt", "RequestBudget", "fetch_pages",
    # the pure stages (§9.2)
    "below_threshold", "coverage_verdict", "detect_paired_vectors", "field_categories",
    "initial_period_advice", "rank", "requires_reduction", "stage1_availability",
    "stage2_tier", "stage3_type", "stage4_coverage", "stage5_pyramid", "stage6_retrieval",
    "turnover_hazard", "unreduced_vectors", "validate_expression",
    # scoped readers (§9.4, §9.5)
    "CrowdingReader", "DatasetUsageMonitor", "crowded_by_count", "disabled_from_states",
    "is_capped", "is_crowded", "require_full_scope",
    # the orchestrator (§9.9)
    "STAGE_COUNT", "STAGE_PLANS", "Funnel", "FunnelConfig", "config_from_prereg",
    "deterministic_stages",
    # startup and the B4 seam (§24, §4 row 9)
    "B6_HANDLERS", "B6_JOB_KINDS", "QUARTERMASTER_KINDS", "StartupReport",
    "audit_provenance_handler", "refresh_catalogue_snapshot_handler",
    "register_b6_handlers", "run_field_funnel_handler", "startup_reconcile",
    # content addressing (§21)
    "canonical_json", "content_hash", "fp6", "prompt_hash", "run_hash", "snapshot_hash",
    "stage_hash", "text_hash",
]
