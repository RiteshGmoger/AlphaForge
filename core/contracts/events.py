"""Append-only event contracts and deterministic idempotent replay."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Mapping

from .identifiers import stable_hash

BASE_EVENT_TYPES = (
    "ProgramCreated", "HypothesisCreated", "HypothesisVersionCreated", "HypothesisStateChanged",
    "PreregistrationFrozen", "ScoutStarted", "ScoutCompleted", "DatasetEligibilityRecorded",
    "TemplateFamilyCreated", "TemplateCandidateValidated", "TemplateCandidateRejected",
    "TemplateSetApproved", "ReservationCreated", "ReservationReleased", "SimulationQueued",
    "SimulationSubmitted", "SimulationProgressed", "SimulationParentCompleted", "SimulationChildCompleted",
    "SimulationFailed", "SimulationUnknownExternalState", "EvidencePacketCreated", "ReviewStarted",
    "ReviewCompleted", "CouncilDisagreement", "GateDecisionCreated", "SweepAuthorized", "BudgetChanged",
    "HumanApprovalRequired", "HumanApprovalRecorded", "ProviderHealthChanged", "NotificationRaised",
    "NotificationAcknowledged", "AuditRecorded",
)

NEW_EVENT_TYPES = (
    "AgentMistakeRecorded", "SentinelAlertRaised", "AuthInteractionRequired",
    "LocalScreeningCompleted", "BudgetReserved", "BudgetReleased", "DatasetCategoryThrottled",
)

#: `B6_EXPANDED.md` §10's eighteen field-funnel events, in the order that document's table
#: lists them: the snapshot lifecycle, the cache, the funnel, the two validator refusals, the
#: three category edges, the rule lawyer's two, the screener's grounding refusal, and the
#: provenance auditor's unknown verdict.
#:
#: These keep B6's `SCREAMING_SNAKE` spelling rather than being renamed into the CamelCase of
#: the older inventory. The name in an event row is the name a human greps for in `B6.md`, and
#: silently translating it here would break that link for the sake of a cosmetic convention.
B6_EVENT_TYPES = (
    "CATALOGUE_SNAPSHOT_STARTED", "CATALOGUE_PAGE_FETCHED", "CATALOGUE_SNAPSHOT_DRIFTED",
    "CATALOGUE_SNAPSHOT_COMPLETED", "CATALOGUE_SNAPSHOT_UNAVAILABLE",
    "CACHE_MANIFEST_MISMATCH", "FUNNEL_STAGE_COMPLETED", "FUNNEL_RUN_COMPLETED",
    "FIELD_REJECTED", "VECTOR_REDUCTION_MISSING", "TURNOVER_HAZARD_FLAGGED",
    "CATEGORY_AT_RISK", "CATEGORY_DISABLED", "CATEGORY_REENABLED",
    "DRAFT_RULES_PROPOSED", "DRAFT_RULES_APPROVED", "SCREEN_UNGROUNDED_FIELD",
    "PROVENANCE_UNKNOWN",
)

#: The operational events B6's modules emit that §10's table does not name. §10 is the
#: *human-facing* contract — the eighteen an operator subscribes to. These thirteen exist
#: because the implementation has states §10 does not enumerate: a run that started and has
#: not finished, a run a human cancelled, a screen the model could not serve, a screen answer
#: reused from cache. Registering them here is what makes them auditable; leaving them
#: unregistered would mean the only way to see them was a debugger.
B6_OPERATIONAL_EVENT_TYPES = (
    "CATEGORY_USAGE_STATE_CHANGED", "FUNNEL_RUN_STARTED", "FUNNEL_RUN_CANCELLED",
    "FUNNEL_RUN_FAILED", "FUNNEL_RUN_QUARANTINED", "FUNNEL_RUN_REPLAYED",
    "FUNNEL_SCREEN_SKIPPED", "PROVENANCE_AUDITED", "SCREEN_BATCH_CAP_REACHED",
    "SCREEN_CANDIDATES_UNANSWERED", "SCREEN_MODEL_RETURNED_DUPLICATES",
    "SCREEN_RESULT_REUSED", "SCREEN_SKIPPED_MODEL_UNAVAILABLE",
)


# The UI's historical contract has 34 names; B2 adds seven deterministic event
# types. B2 keeps that compatibility fact explicit instead of fabricating a missing
# baseline event from the contradictory prose count.
EVENT_TYPES = BASE_EVENT_TYPES + NEW_EVENT_TYPES + B6_EVENT_TYPES + B6_OPERATIONAL_EVENT_TYPES


@dataclass(frozen=True)
class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    program_id: str | None = None
    hypothesis_id: str | None = None
    entity_version: int = 1
    occurred_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    actor_type: str = "SYSTEM"
    actor_id: str = "deterministic"
    command_id: str | None = None
    correlation_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    payload_hash: str = ""
    schema_version: int = 1

    def __post_init__(self) -> None:
        if self.event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type: {self.event_type}")
        if self.entity_version < 1 or self.schema_version < 1:
            raise ValueError("event versions must be positive")
        if not self.payload_hash:
            object.__setattr__(self, "payload_hash", stable_hash(self.payload))


def apply(state: Mapping[str, Any], event: EventEnvelope) -> dict[str, Any]:
    """Pure fold for a small generic read-model projection."""
    next_state = dict(state)
    if event.event_type == "HypothesisStateChanged":
        next_state["state"] = event.payload.get("state", next_state.get("state"))
    elif event.event_type in {"SimulationProgressed", "SimulationChildCompleted", "SimulationParentCompleted", "SimulationFailed", "LocalScreeningCompleted"}:
        next_state.update({key: value for key, value in event.payload.items() if key in {"state", "status", "alpha_id", "simulation_path", "quota_cost"}})
    elif event.event_type == "GateDecisionCreated":
        next_state["gate_decision"] = dict(event.payload)
    elif event.event_type == "AuditRecorded":
        next_state["last_audit_event_id"] = event.event_id
    else:
        next_state.update({key: value for key, value in event.payload.items() if not str(key).startswith("_")})
    next_state["entity_version"] = event.entity_version
    next_state["last_event_id"] = event.event_id
    return next_state


def replay(events: list[EventEnvelope] | tuple[EventEnvelope, ...], initial: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Replay events ordered per aggregate; duplicate IDs are no-ops.

    ``entity_version`` is the *entity* revision, not an event sequence number, so
    several events may share a version (an audit record and the notification it
    raised). Only a decrease is an ordering violation.
    """
    state = dict(initial or {})
    seen: set[str] = set()
    versions: dict[str, int] = {}
    for event in events:
        if event.event_id in seen:
            continue
        previous = versions.get(event.aggregate_id, 0)
        if event.entity_version < previous:
            raise ValueError(f"event ordering violation for aggregate {event.aggregate_id}")
        state = apply(state, event)
        versions[event.aggregate_id] = event.entity_version
        seen.add(event.event_id)
    return state
