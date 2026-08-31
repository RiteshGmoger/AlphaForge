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


#: `B7_EXPANDED.md` §10's twenty-six simulation-engine events, in that document's
#: order: the packer's two, the submission journal's four, the quarantine's three,
#: the poller's five, the child fan-out's four, the shrink ladder's two, evidence's
#: four, BrainLabs' two, and the two refusals that are never a normal outcome.
#:
#: `SCREAMING_SNAKE` for the same reason B6 kept it: the name in an event row is
#: the name a human greps for in `B7.md`, and translating it here would break that
#: link to buy nothing but a cosmetic convention.
B7_EVENT_TYPES = (
    "BATCH_PACKED", "CANDIDATE_UNPACKABLE",
    "SUBMISSION_INTENT_RECORDED", "SUBMISSION_SENT", "SUBMISSION_REJECTED", "SUBMISSION_UNKNOWN",
    "QUARANTINE_OPENED", "RECONCILIATION_ATTEMPTED", "QUARANTINE_RESOLVED",
    "PARENT_POLLED", "RETRY_AFTER_ABSENT", "PARENT_TERMINAL", "CHILDREN_PENDING",
    "STALE_POLL_DETECTED",
    "CHILD_RESOLVED", "CHILD_WARNING", "CHILD_ERROR_LOCATED",
    "RESOURCE_SHRINK", "SHRINK_RECLASSIFIED",
    "RECORD_SET_FETCHED", "PACKET_BUILT", "COVERAGE_VERDICT", "CORRELATION_BASIS_REFUSED",
    "LOCAL_SCREEN_RECORDED", "LOCAL_SDK_UNAVAILABLE",
    "DETERMINISM_VIOLATION",
)

#: The operational events B7 emits that §10's table does not name, registered for
#: the same reason B6's were: an unregistered event type raises in
#: ``EventEnvelope.__post_init__``, so the only alternative to registering these
#: is not recording the state at all.
#:
#: ``RETRY_AFTER_UNPARSEABLE`` is deliberately separate from §10's
#: ``RETRY_AFTER_ABSENT``. Both make the poller fall back to a configured
#: interval, but "the platform said nothing" and "the platform said something
#: this parser does not understand" are different facts, and only the second is a
#: contract surprise. ``PARENT_POLL_ABANDONED`` records reaching the poll ceiling
#: — it precedes a ``QUARANTINE_OPENED`` and is never itself a verdict on the
#: simulation. ``AUTH_REQUIRED`` is §19 rule 7's own word: B7 may not
#: re-authenticate, so the only thing it can do with a `401`/`403` is hold and say
#: so — and if that cannot be recorded, the operator learns nothing and the batch
#: looks like a read failure.
#:
#: ``SUBMISSION_DEFERRED`` is F-29/D-3's own record. Backoff is enforced in
#: `sim_submission_journal.next_attempt_not_before` rather than in B4's queue,
#: and writing that timestamp is not a journal *transition* — the attempt stays
#: `INTENT` — so there is no state change for an operator to read it off. Without
#: this event, "why has this batch not been retried for ten minutes" has no
#: answer anywhere in the record.
B7_OPERATIONAL_EVENT_TYPES = (
    "PARENT_REGISTERED", "SUBMISSION_RESOLVED", "CHILD_FANOUT_COMPLETED",
    "RETRY_AFTER_UNPARSEABLE", "PARENT_POLL_ABANDONED", "RECORD_SET_FETCH_FAILED",
    "AUTH_REQUIRED", "SUBMISSION_DEFERRED",
)


#: `B8_EXPANDED.md`'s council / gate / judge / sweep / submission / tracking / sentinel / AI
#: events. `SCREAMING_SNAKE`, for the same reason B6's and B7's are: the name in a row is the
#: name a human greps for in the spec, and translating it into the older CamelCase for tidiness
#: would break that link.
#:
#: B8 is the first part that actually *persists* an envelope — `core/b8_store.py`'s
#: `b8_event_outbox`. Until B8 the repository had this contract and nowhere to put a row, so
#: `§5.10`'s `last_applied_event_id` referred to something that was never written. Adding the
#: names here rather than in the store keeps one registry: an unregistered type raises in
#: `EventEnvelope.__post_init__`, before it can reach a column.
B8_EVENT_TYPES = (
    "COUNCIL_DISPATCHED", "COUNCIL_ASSEMBLED", "COUNCIL_ABORTED", "SEAT_FAILED",
    "QUORUM_INCOMPLETE_EVIDENCE", "QUORUM_DISAGREEMENT", "QUORUM_ADVISORY_CLEAR",
    "GATE_EVALUATED", "GATE_NOT_EVALUATED", "LADDER_EVALUATED",
    "JUDGE_DECIDED", "JUDGE_ACTED", "JUDGE_SUPERSEDED",
    "SWEEP_ROUND_AUTHORISED", "SWEEP_VARIANT_ENUMERATED", "SWEEP_CAP_REACHED",
    "PYRAMID_SCORED", "SUBMISSION_DAY_RECORDED", "TAG_CHECKLIST_COMPLETED",
    "APPROVAL_BOUND", "APPROVAL_WITHDRAWN", "APPROVAL_INVALIDATED",
    "POST_SUBMISSION_TRANSITION_OBSERVED", "LIFECYCLE_STATE_UNKNOWN",
    "SENTINEL_BASELINE_SET", "SENTINEL_FINDING_RAISED", "SENTINEL_MEASUREMENT_FAILED",
    "AI_TOOL_ALLOWED", "AI_TOOL_DENIED", "AI_ANSWER_REJECTED_UNCITED",
    "PROJECTION_STALE", "PROJECTION_UNKNOWN", "KEY_COOLDOWN_STARTED", "KEY_DISABLED",
    "ENDPOINT_EXHAUSTED", "PROVIDER_UNAVAILABLE", "LEAK_GUARD_TRIGGERED",
)


# The UI's historical contract has 34 names; B2 adds seven deterministic event
# types. B2 keeps that compatibility fact explicit instead of fabricating a missing
# baseline event from the contradictory prose count.
EVENT_TYPES = (
    BASE_EVENT_TYPES + NEW_EVENT_TYPES + B6_EVENT_TYPES + B6_OPERATIONAL_EVENT_TYPES
    + B7_EVENT_TYPES + B7_OPERATIONAL_EVENT_TYPES
)

#: Every type an :class:`EventEnvelope` accepts, B8 included.
#:
#: B8's names are registered here rather than appended to :data:`EVENT_TYPES` because
#: `EVENT_TYPES` is a *published* tuple with a published length — `tests/test_contracts_events.py`
#: pins it at 106 and `gui/alphaforge_ui/contracts.py` mirrors the historical 34. Growing it
#: would change a number other parts assert about, to describe events those parts never emit.
#:
#: So the registry splits: `EVENT_TYPES` stays what B0–B7 agreed it was, `ALL_EVENT_TYPES` is
#: what the envelope validates against, and there is still exactly one place a new name is
#: added. A future B9 extends this line the same way.
ALL_EVENT_TYPES = EVENT_TYPES + B8_EVENT_TYPES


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
        if self.event_type not in ALL_EVENT_TYPES:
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
