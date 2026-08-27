"""Explicit state machines and legal transitions for B2."""

from __future__ import annotations

from enum import Enum


class HypothesisState(str, Enum):
    DRAFT = "DRAFT"; SCOUTING = "SCOUTING"; PLAN_READY = "PLAN_READY"; TEMPLATE_REVIEW = "TEMPLATE_REVIEW"
    READY_FOR_SIMULATION = "READY_FOR_SIMULATION"; RUNNING = "RUNNING"; ANALYZING = "ANALYZING"
    SWEEP_PENDING = "SWEEP_PENDING"; PROMOTION_REVIEW = "PROMOTION_REVIEW"; ALIVE = "ALIVE"
    PROMOTED = "PROMOTED"; PAUSED = "PAUSED"; KILLED = "KILLED"; FAILED = "FAILED"


class SimulationState(str, Enum):
    DRAFT = "DRAFT"; QUEUED = "QUEUED"; RESERVED = "RESERVED"; SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"; MONITORING = "MONITORING"; COMPLETE = "COMPLETE"; WARNING = "WARNING"
    ERROR = "ERROR"; TIMEOUT = "TIMEOUT"; FAIL = "FAIL"; FAILED = "FAILED"; CANCELLED = "CANCELLED"
    PAUSED = "PAUSED"; UNKNOWN_EXTERNAL_STATE = "UNKNOWN_EXTERNAL_STATE"


class PostSubmissionState(str, Enum):
    SUBMITTED = "SUBMITTED"; OS_TESTING = "OS_TESTING"; PRODUCTION = "PRODUCTION"; ACTIVE = "ACTIVE"
    DECOMMISSIONED = "DECOMMISSIONED"; REINSTATED = "REINSTATED"


class PreregistrationState(str, Enum):
    DRAFT = "DRAFT"; FROZEN = "FROZEN"



class ReservationState(str, Enum):
    RESERVED = "RESERVED"; SUBMITTING = "SUBMITTING"; SUBMITTED = "SUBMITTED"; FAILED = "FAILED"
    UNKNOWN_EXTERNAL_STATE = "UNKNOWN_EXTERNAL_STATE"; RECONCILED = "RECONCILED"; QUARANTINED = "QUARANTINED"


class GateDecisionState(str, Enum):
    PASSED = "PASSED"; FAILED = "FAILED"; NOT_EVALUATED = "NOT_EVALUATED"


class ProviderState(str, Enum):
    HEALTHY = "HEALTHY"; DEGRADED = "DEGRADED"; COOLDOWN = "COOLDOWN"


class GlobalShellState(str, Enum):
    LIVE = "LIVE"; STALE = "STALE"; RECONNECTING = "RECONNECTING"; BACKEND_UNAVAILABLE = "BACKEND_UNAVAILABLE"
    READ_ONLY = "READ_ONLY"; PERMISSION_LIMITED = "PERMISSION_LIMITED"; AUTH_INTERACTION_REQUIRED = "AUTH_INTERACTION_REQUIRED"


class CatalogueSnapshotState(str, Enum):
    """`B6_EXPANDED.md` §8.1. All four outcomes of ``RUNNING`` are terminal.

    ``UNAVAILABLE`` is a state, not an error path, because the alternative — quietly serving
    the 240-row checked-in CSV as if it were the catalogue — is the exact bug B0's G-checks
    exist to catch. ``DRIFTED`` is separate from ``PARTIAL`` for the same kind of reason: a
    sweep whose reported total moved under it did not fetch *less*, it fetched an
    inconsistent *set*, and only one of those two can be safely topped up later.
    """

    RUNNING = "RUNNING"; COMPLETE = "COMPLETE"; PARTIAL = "PARTIAL"
    DRIFTED = "DRIFTED"; UNAVAILABLE = "UNAVAILABLE"


class FunnelRunState(str, Enum):
    """`B6_EXPANDED.md` §8.2. A re-run is a new ``run_id``; nothing here is reopened."""

    RUNNING = "RUNNING"; COMPLETE = "COMPLETE"; PARTIAL = "PARTIAL"
    FAILED = "FAILED"; ABANDONED = "ABANDONED"


class CategoryUsageState(str, Enum):
    """`B6_EXPANDED.md` §8.3 — §5.5's hysteresis, as states rather than as an ``if``.

    The two thresholds are deliberately different numbers (disable above 0.30, re-enable
    below 0.15). One threshold would make a category on the boundary flap between disabled
    and available on every observation, and a throttle that oscillates is worse than no
    throttle: it teaches an operator to ignore it.
    """

    UNKNOWN = "UNKNOWN"; AVAILABLE = "AVAILABLE"; AT_RISK = "AT_RISK"
    OVERUSED_DISABLED = "OVERUSED_DISABLED"


class DraftRuleSetState(str, Enum):
    """`B6_EXPANDED.md` §8.4. Both outcomes terminal; a changed rule is a new draft."""

    DRAFT = "DRAFT"; APPROVED = "APPROVED"; REJECTED = "REJECTED"


TRANSITIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "hypothesis": {
        "DRAFT": ("SCOUTING", "KILLED"), "SCOUTING": ("PLAN_READY", "PAUSED", "FAILED", "KILLED"),
        "PLAN_READY": ("TEMPLATE_REVIEW", "PAUSED", "KILLED"), "TEMPLATE_REVIEW": ("READY_FOR_SIMULATION", "PAUSED", "KILLED"),
        "READY_FOR_SIMULATION": ("RUNNING", "PAUSED", "KILLED"), "RUNNING": ("ANALYZING", "PAUSED", "KILLED", "FAILED"),
        "ANALYZING": ("SWEEP_PENDING", "PROMOTION_REVIEW", "ALIVE", "PAUSED", "KILLED"),
        "SWEEP_PENDING": ("RUNNING", "PAUSED", "KILLED"), "PROMOTION_REVIEW": ("ALIVE", "PROMOTED", "PAUSED", "KILLED"),
        "ALIVE": ("RUNNING", "PROMOTION_REVIEW", "PAUSED", "KILLED"), "PROMOTED": ("PAUSED",),
        "PAUSED": ("SCOUTING", "PLAN_READY", "RUNNING", "ANALYZING", "ALIVE", "KILLED"),
        "KILLED": ("REVIVED_AS_NEW_VERSION",), "FAILED": ("PAUSED", "KILLED"),
        # Terminal marker: the revived work is a *new* aggregate that starts its own
        # machine at DRAFT. Nothing flows out of the killed lineage.
        "REVIVED_AS_NEW_VERSION": (),
    },
    "simulation": {
        "DRAFT": ("QUEUED",), "QUEUED": ("RESERVED", "CANCELLED", "UNKNOWN_EXTERNAL_STATE"),
        "RESERVED": ("SUBMITTING", "CANCELLED", "UNKNOWN_EXTERNAL_STATE"), "SUBMITTING": ("SUBMITTED", "FAILED", "UNKNOWN_EXTERNAL_STATE"),
        "SUBMITTED": ("MONITORING", "UNKNOWN_EXTERNAL_STATE"), "MONITORING": ("COMPLETE", "WARNING", "ERROR", "TIMEOUT", "FAIL", "CANCELLED", "PAUSED", "UNKNOWN_EXTERNAL_STATE"),
        "PAUSED": ("MONITORING", "CANCELLED"), "UNKNOWN_EXTERNAL_STATE": ("RECONCILED", "QUARANTINED"),
        "COMPLETE": (), "WARNING": (), "ERROR": (), "TIMEOUT": (), "FAIL": (), "CANCELLED": (), "FAILED": (),
    },
    "post_submission": {"SUBMITTED": ("OS_TESTING",), "OS_TESTING": ("PRODUCTION", "ACTIVE", "DECOMMISSIONED"), "PRODUCTION": ("ACTIVE", "DECOMMISSIONED"), "ACTIVE": ("DECOMMISSIONED",), "DECOMMISSIONED": ("REINSTATED",), "REINSTATED": ("OS_TESTING", "ACTIVE")},
    "preregistration": {"DRAFT": ("FROZEN",), "FROZEN": ()},
    "reservation": {"RESERVED": ("SUBMITTING", "FAILED", "UNKNOWN_EXTERNAL_STATE"), "SUBMITTING": ("SUBMITTED", "FAILED", "UNKNOWN_EXTERNAL_STATE"), "SUBMITTED": (), "FAILED": (), "UNKNOWN_EXTERNAL_STATE": ("RECONCILED", "QUARANTINED"), "RECONCILED": (), "QUARANTINED": ()},
    "gate": {"PASSED": (), "FAILED": (), "NOT_EVALUATED": ()},
    "provider": {"HEALTHY": ("DEGRADED", "COOLDOWN"), "DEGRADED": ("HEALTHY", "COOLDOWN"), "COOLDOWN": ("HEALTHY", "DEGRADED")},
    "global": {state.value: tuple(item.value for item in GlobalShellState if item is not state) for state in GlobalShellState},
    # -- B6 (`B6_EXPANDED.md` §8) --------------------------------------------------
    "catalogue_snapshot": {
        "RUNNING": ("COMPLETE", "PARTIAL", "DRIFTED", "UNAVAILABLE"),
        "COMPLETE": (), "PARTIAL": (), "DRIFTED": (), "UNAVAILABLE": (),
    },
    "funnel_run": {
        "RUNNING": ("COMPLETE", "PARTIAL", "FAILED", "ABANDONED"),
        "COMPLETE": (), "PARTIAL": (), "FAILED": (), "ABANDONED": (),
    },
    "category_usage": {
        # §8.3: ``UNKNOWN`` is reachable from any state (metadata went missing) and leads
        # back to a real state only once a share can be computed. It is never treated as
        # ``AVAILABLE`` — that substitution is how a disabled category would come back to
        # life by losing its own metadata.
        "UNKNOWN": ("AVAILABLE", "AT_RISK", "OVERUSED_DISABLED"),
        "AVAILABLE": ("AT_RISK", "OVERUSED_DISABLED", "UNKNOWN"),
        "AT_RISK": ("AVAILABLE", "OVERUSED_DISABLED", "UNKNOWN"),
        # The only way out of a disable is back to ``AVAILABLE`` under the lower
        # re-enable threshold. There is no ``OVERUSED_DISABLED → AT_RISK`` edge: that
        # would be a partial recovery, and §5.5 does not grant one.
        "OVERUSED_DISABLED": ("AVAILABLE", "UNKNOWN"),
    },
    "draft_rule_set": {
        "DRAFT": ("APPROVED", "REJECTED"), "APPROVED": (), "REJECTED": (),
    },
}


def legal_transitions(machine: str, frm: str) -> tuple[str, ...]:
    return TRANSITIONS.get(machine, {}).get(frm, ())


def can_transition(machine: str, frm: str, to: str) -> bool:
    return to in legal_transitions(machine, frm)


#: Which state machine governs each command target entity. ``None`` means the
#: entity has no B2 machine yet (its states arrive with the owning part).
MACHINE_FOR_ENTITY: dict[str, str | None] = {
    "hypothesis": "hypothesis",
    "preregistration": "preregistration",
    "simulation_job": "simulation",
    "program": None,
    "model_review": None,
    "evidence_packet": None,
    "candidate": None,
    "submission_candidate": None,
    "queue": None,
    "entity": None,
    # B6's three command targets (`B6_EXPANDED.md` §4 row 8), each with a real machine.
    "draft_rule_set": "draft_rule_set",
    "catalogue_snapshot": "catalogue_snapshot",
    "funnel_run": "funnel_run",
}

#: Every machine's enum, so a test can prove the table names only real states.
STATE_ENUMS: dict[str, type[Enum]] = {
    "hypothesis": HypothesisState, "simulation": SimulationState,
    "post_submission": PostSubmissionState, "preregistration": PreregistrationState,
    "reservation": ReservationState, "gate": GateDecisionState,
    "provider": ProviderState, "global": GlobalShellState,
    "catalogue_snapshot": CatalogueSnapshotState, "funnel_run": FunnelRunState,
    "category_usage": CategoryUsageState, "draft_rule_set": DraftRuleSetState,
}

#: Names that appear as transition targets without being states of that machine —
#: each one hands off to a different aggregate and is terminal here.
HANDOFF_TARGETS: frozenset[str] = frozenset({"REVIVED_AS_NEW_VERSION", "RECONCILED", "QUARANTINED"})

__all__ = [
    "HypothesisState", "SimulationState", "PostSubmissionState", "PreregistrationState",
    "ReservationState", "GateDecisionState", "ProviderState", "GlobalShellState",
    "CatalogueSnapshotState", "FunnelRunState", "CategoryUsageState", "DraftRuleSetState",
    "TRANSITIONS", "MACHINE_FOR_ENTITY", "STATE_ENUMS", "HANDOFF_TARGETS",
    "legal_transitions", "can_transition",
]
