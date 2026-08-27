"""Typed command matrix and validation. B2 defines no command handlers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from ..compliance.policy_gate import CompliancePolicyGate, REFUSED
from .identifiers import CommandId


class CommandName(str, Enum):
    CREATE_PROGRAM = "CREATE_PROGRAM"
    CREATE_HYPOTHESIS = "CREATE_HYPOTHESIS"
    START_RESEARCH = "START_RESEARCH"
    FREEZE_PREREGISTRATION = "FREEZE_PREREGISTRATION"
    GENERATE_TEMPLATES = "GENERATE_TEMPLATES"
    APPROVE_TEMPLATE_SET = "APPROVE_TEMPLATE_SET"
    REJECT_TEMPLATE_SET = "REJECT_TEMPLATE_SET"
    START_CAMPAIGN = "START_CAMPAIGN"
    PAUSE_HYPOTHESIS = "PAUSE_HYPOTHESIS"
    RESUME_HYPOTHESIS = "RESUME_HYPOTHESIS"
    STOP_HYPOTHESIS = "STOP_HYPOTHESIS"
    KILL_HYPOTHESIS = "KILL_HYPOTHESIS"
    REVIVE_HYPOTHESIS = "REVIVE_HYPOTHESIS"
    AUTHORIZE_SWEEP = "AUTHORIZE_SWEEP"
    CANCEL_QUEUED_JOB = "CANCEL_QUEUED_JOB"
    RETRY_FAILED_JOB = "RETRY_FAILED_JOB"
    RETRY_MODEL_REVIEW = "RETRY_MODEL_REVIEW"
    RUN_DEEP_REVIEW = "RUN_DEEP_REVIEW"
    PROMOTE_CANDIDATE = "PROMOTE_CANDIDATE"
    MARK_HUMAN_REVIEW = "MARK_HUMAN_REVIEW"
    APPROVE_FINAL_SUBMISSION = "APPROVE_FINAL_SUBMISSION"
    REJECT_SUBMISSION_APPROVAL = "REJECT_SUBMISSION_APPROVAL"
    PAUSE_QUEUE = "PAUSE_QUEUE"
    RECONCILE_EXTERNAL_STATE = "RECONCILE_EXTERNAL_STATE"
    # B6 (`B6_EXPANDED.md` §4 row 8). All three are human-only under §18: no agent,
    # scheduler or config flag may issue them.
    APPROVE_DRAFT_RULES = "APPROVE_DRAFT_RULES"
    REFRESH_CATALOGUE_SNAPSHOT = "REFRESH_CATALOGUE_SNAPSHOT"
    OVERRIDE_FIELD_SHORTLIST = "OVERRIDE_FIELD_SHORTLIST"


@dataclass(frozen=True)
class CommandEnvelope:
    command_id: str
    accepted: bool
    entity_id: str | None = None
    before_state: str | None = None
    after_state: str | None = None
    audit_event_id: str | None = None
    message: str = ""
    error_code: str | None = None
    citation: str | None = None


@dataclass(frozen=True)
class CommandSpec:
    name: CommandName
    target_entity: str
    preconditions: tuple[str, ...] = ()
    allowed_states: tuple[str, ...] = ()
    after_state: str | None = None
    reversible: bool = True
    irreversible: bool = False
    requires_human_confirmation: bool = False
    ai_may_propose: bool = True
    never_auto_retry: bool = False
    compliance_constraints: tuple[str, ...] = ()
    #: True when the command does not transition the target in place but starts a
    #: fresh aggregate (a retry job, a revived version). Those are exempt from the
    #: ``after_state`` transition-table check because the terminal state stays terminal.
    creates_new_entity: bool = False


COMMAND_SPECS: dict[str, CommandSpec] = {
    "CREATE_PROGRAM": CommandSpec(CommandName.CREATE_PROGRAM, "program", ("permission",), ("", "NONE"), "DRAFT"),
    "CREATE_HYPOTHESIS": CommandSpec(CommandName.CREATE_HYPOTHESIS, "program", ("program_exists",), ("DRAFT",), "DRAFT"),
    "START_RESEARCH": CommandSpec(CommandName.START_RESEARCH, "hypothesis", ("valid_hypothesis", "policy_passes"), ("DRAFT", "PAUSED"), "SCOUTING", compliance_constraints=("human_authored_hypothesis",)),
    "FREEZE_PREREGISTRATION": CommandSpec(CommandName.FREEZE_PREREGISTRATION, "preregistration", ("validation_passed",), ("DRAFT",), "FROZEN", reversible=False, irreversible=True, compliance_constraints=("test_period_frozen",)),
    "GENERATE_TEMPLATES": CommandSpec(CommandName.GENERATE_TEMPLATES, "hypothesis", ("preregistration_frozen",), ("PLAN_READY",), "TEMPLATE_REVIEW"),
    "APPROVE_TEMPLATE_SET": CommandSpec(CommandName.APPROVE_TEMPLATE_SET, "hypothesis", ("g0_passed",), ("TEMPLATE_REVIEW",), "READY_FOR_SIMULATION", reversible=False),
    "REJECT_TEMPLATE_SET": CommandSpec(CommandName.REJECT_TEMPLATE_SET, "hypothesis", ("template_review",), ("TEMPLATE_REVIEW",), "TEMPLATE_REVIEW"),
    "START_CAMPAIGN": CommandSpec(CommandName.START_CAMPAIGN, "hypothesis", ("approved_candidates", "budget_available"), ("READY_FOR_SIMULATION",), "RUNNING", compliance_constraints=("sweep_bounded",)),
    "PAUSE_HYPOTHESIS": CommandSpec(CommandName.PAUSE_HYPOTHESIS, "hypothesis", ("active_work",), ("SCOUTING", "RUNNING", "ANALYZING", "ALIVE"), "PAUSED"),
    "RESUME_HYPOTHESIS": CommandSpec(CommandName.RESUME_HYPOTHESIS, "hypothesis", ("paused",), ("PAUSED",), "RUNNING"),
    "STOP_HYPOTHESIS": CommandSpec(CommandName.STOP_HYPOTHESIS, "hypothesis", ("active_work",), ("SCOUTING", "RUNNING", "ANALYZING", "ALIVE"), "PAUSED", reversible=False),
    "KILL_HYPOTHESIS": CommandSpec(CommandName.KILL_HYPOTHESIS, "hypothesis", ("human_confirmation",), ("DRAFT", "SCOUTING", "PLAN_READY", "TEMPLATE_REVIEW", "READY_FOR_SIMULATION", "RUNNING", "ANALYZING", "SWEEP_PENDING", "PROMOTION_REVIEW", "ALIVE", "PAUSED", "FAILED"), "KILLED", reversible=False, requires_human_confirmation=True),
    "REVIVE_HYPOTHESIS": CommandSpec(CommandName.REVIVE_HYPOTHESIS, "hypothesis", ("killed", "written_reason", "fresh_budget"), ("KILLED",), "REVIVED_AS_NEW_VERSION", reversible=False, creates_new_entity=True),
    "AUTHORIZE_SWEEP": CommandSpec(CommandName.AUTHORIZE_SWEEP, "hypothesis", ("judge_recommendation", "budget_available"), ("SWEEP_PENDING",), "RUNNING", compliance_constraints=("sweep_bounded",)),
    "CANCEL_QUEUED_JOB": CommandSpec(CommandName.CANCEL_QUEUED_JOB, "simulation_job", ("queued_or_reserved",), ("QUEUED", "RESERVED"), "CANCELLED"),
    "RETRY_FAILED_JOB": CommandSpec(CommandName.RETRY_FAILED_JOB, "simulation_job", ("retryable_failure",), ("FAILED", "ERROR", "TIMEOUT", "FAIL"), "QUEUED", creates_new_entity=True),
    "RETRY_MODEL_REVIEW": CommandSpec(CommandName.RETRY_MODEL_REVIEW, "model_review", ("review_failed_or_unavailable",), ("FAILED", "UNAVAILABLE"), "QUEUED", creates_new_entity=True),
    "RUN_DEEP_REVIEW": CommandSpec(CommandName.RUN_DEEP_REVIEW, "evidence_packet", ("evidence_complete", "provider_available"), ("COMPLETE",), "QUEUED"),
    "PROMOTE_CANDIDATE": CommandSpec(CommandName.PROMOTE_CANDIDATE, "candidate", ("gate_conditions_satisfied",), ("CLEARED",), "PROMOTION_REVIEW"),
    "MARK_HUMAN_REVIEW": CommandSpec(CommandName.MARK_HUMAN_REVIEW, "entity", ("unresolved_evidence",), (), "HUMAN_REVIEW"),
    "APPROVE_FINAL_SUBMISSION": CommandSpec(CommandName.APPROVE_FINAL_SUBMISSION, "submission_candidate", ("all_checks_visible", "human_identity",), ("NEEDS HUMAN REVIEW",), "APPROVED", reversible=False, requires_human_confirmation=True, ai_may_propose=False, compliance_constraints=("submission_is_human",)),
    "REJECT_SUBMISSION_APPROVAL": CommandSpec(CommandName.REJECT_SUBMISSION_APPROVAL, "submission_candidate", ("candidate_review",), ("NEEDS HUMAN REVIEW",), "REJECTED", reversible=False),
    "PAUSE_QUEUE": CommandSpec(CommandName.PAUSE_QUEUE, "queue", ("operator_permission",), ("RUNNING",), "PAUSED"),
    "RECONCILE_EXTERNAL_STATE": CommandSpec(CommandName.RECONCILE_EXTERNAL_STATE, "simulation_job", ("unknown_external_state",), ("UNKNOWN_EXTERNAL_STATE",), "RECONCILED", reversible=False, never_auto_retry=True),
    # -- B6's three (`B6_EXPANDED.md` §4 row 8, §18) -------------------------------
    # ``ai_may_propose=False`` is the machine-readable half of §18: the funnel may draft a
    # rule bundle, refresh nothing, and shortlist whatever the stages say, but the act of
    # *authorising* any of those three is reserved to a named human. The enforcement is
    # duplicated in ``validate`` below and, for rule approval, a third time by SQLite
    # triggers in ``core/fields/field_store.py`` — three independent refusals, because a
    # single guard is one refactor away from being no guard.
    "APPROVE_DRAFT_RULES": CommandSpec(CommandName.APPROVE_DRAFT_RULES, "draft_rule_set", ("human_identity", "bundle_hash"), ("DRAFT",), "APPROVED", reversible=False, irreversible=True, requires_human_confirmation=True, ai_may_propose=False, compliance_constraints=("rule_approval_is_human",)),
    "REFRESH_CATALOGUE_SNAPSHOT": CommandSpec(CommandName.REFRESH_CATALOGUE_SNAPSHOT, "catalogue_snapshot", ("human_identity", "scope"), (), None, requires_human_confirmation=True, ai_may_propose=False, creates_new_entity=True, compliance_constraints=("read_only_catalogue_request",)),
    # An override records a *new fact about a finished run*, so ``after_state`` is None:
    # §8.2 makes ``COMPLETE`` and ``PARTIAL`` terminal, and ``trg_run_no_reopen`` refuses
    # an UPDATE to a terminal run independently. A command claiming an ``OVERRIDDEN``
    # after-state would be promising a transition the database will not perform.
    "OVERRIDE_FIELD_SHORTLIST": CommandSpec(CommandName.OVERRIDE_FIELD_SHORTLIST, "funnel_run", ("human_identity", "written_reason"), ("COMPLETE", "PARTIAL"), None, reversible=False, irreversible=True, requires_human_confirmation=True, ai_may_propose=False, compliance_constraints=("override_is_recorded",)),
}


#: The B6 commands that only a named human may issue (`B6_EXPANDED.md` §18).
B6_HUMAN_ONLY_COMMANDS = (
    "APPROVE_DRAFT_RULES", "REFRESH_CATALOGUE_SNAPSHOT", "OVERRIDE_FIELD_SHORTLIST",
)

#: Names that automation calls itself. A payload claiming ``actor_type="HUMAN"`` with one of
#: these as its actor id is automation wearing a label, and §18 refuses it. The list is the
#: same one ``core/fields/field_store.py`` enforces in SQL, kept in both places deliberately:
#: importing B6's copy here would make a B2 contract depend on a B6 module.
_SYSTEM_ACTOR_NAMES = frozenset({
    "agent", "ai", "assistant", "automation", "b6", "bot", "claude", "codex", "cron",
    "daemon", "gpt", "llm", "model", "scheduler", "service", "system", "worker",
})


@dataclass(frozen=True)
class CommandVerdict:
    allowed: bool
    status: str
    reason: str = ""
    error_code: str | None = None
    citation: str | None = None
    spec: CommandSpec | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.allowed


def _refused(reason: str, *, code: str = "PRECONDITION_FAILED", citation: str | None = None, spec: CommandSpec | None = None, **details: Any) -> CommandVerdict:
    return CommandVerdict(False, "REFUSED", reason, code, citation, spec, details)


def validate(name: str, payload: dict[str, Any] | None = None, entity_state: str | None = None) -> CommandVerdict:
    payload = payload or {}
    key = name.value if isinstance(name, CommandName) else str(name)
    spec = COMMAND_SPECS.get(key)
    if spec is None:
        return _refused(f"unknown command: {key}", code="UNKNOWN_COMMAND")
    if not isinstance(payload, dict):
        return _refused("command payload must be an object", spec=spec)
    entity_type = payload.get("entity_type")
    if entity_type and spec.target_entity != "entity" and entity_type != spec.target_entity:
        return _refused(f"wrong entity type: expected {spec.target_entity}", spec=spec)
    if entity_state is not None and spec.allowed_states and entity_state not in spec.allowed_states:
        return _refused(f"illegal transition from {entity_state}", spec=spec, before_state=entity_state)
    missing = tuple(pre for pre in spec.preconditions if not payload.get(pre))
    if missing:
        return _refused("missing preconditions", spec=spec, missing=missing)
    if key == "APPROVE_FINAL_SUBMISSION" and str(payload.get("actor_type", "AI")).upper() != "HUMAN":
        # Deny by default: an omitted actor is treated as automation. Only an
        # explicit human actor may pass this gate (`2.md:3499`).
        return _refused("final submission is human-only; automation may not propose it", code="COMPLIANCE_REFUSED", citation="2.md:3499", spec=spec)
    if key == "FREEZE_PREREGISTRATION" and str(payload.get("actor_type", "")).upper() != "HUMAN":
        return _refused("statistical authorization is human-only", code="COMPLIANCE_REFUSED", citation="B5.md:human-boundary", spec=spec)
    if key == "START_RESEARCH" and payload.get("authored_by", "human") != "human":
        return _refused("hypothesis must be human-authored", code="COMPLIANCE_REFUSED", citation="2.md:3499", spec=spec)
    if key in B6_HUMAN_ONLY_COMMANDS:
        actor_type = str(payload.get("actor_type", "")).upper()
        actor_id = str(payload.get("actor_id", payload.get("human_id", ""))).strip()
        if actor_type != "HUMAN":
            # Deny by default, exactly as ``APPROVE_FINAL_SUBMISSION`` does: an omitted
            # actor is automation until it says otherwise (§18).
            return _refused(f"{key} is human-only", code="APPROVAL_REQUIRES_HUMAN", citation="B6.md:12", spec=spec)
        if not actor_id or actor_id.lower() in _SYSTEM_ACTOR_NAMES:
            # A human actor with no name, or with automation's name, is not a human. §18's
            # audit row has to identify *someone*.
            return _refused(f"{key} requires a named human actor", code="APPROVAL_REQUIRES_HUMAN", citation="B6.md:12", spec=spec)
    if key == "APPROVE_DRAFT_RULES" and not str(payload.get("bundle_hash", "")).strip():
        # F-17: an approval that does not name the bundle it approves cannot be checked
        # against the bundle the human was shown.
        return _refused("rule approval must name the bundle it approves", code="RULE_BUNDLE_MISMATCH", citation="B6.md:12", spec=spec)
    if key in {"START_CAMPAIGN", "AUTHORIZE_SWEEP"}:
        variants = payload.get("variants", payload.get("variant_count", 0))
        if variants and isinstance(variants, int):
            policy = CompliancePolicyGate().sweep_bounded(variants, round_number=payload.get("round_number", 1), total_for_version=payload.get("total_for_version"))
            if policy.status == REFUSED:
                return _refused(policy.reason, code="COMPLIANCE_REFUSED", citation=policy.citation, spec=spec)
    return CommandVerdict(True, "VALID", spec=spec, details={"target_entity": spec.target_entity})


def command_envelope(name: str, payload: dict[str, Any] | None = None, entity_state: str | None = None, *, command_id: str = "preview", entity_id: str | None = None) -> CommandEnvelope:
    verdict = validate(name, payload, entity_state)
    if not verdict:
        return CommandEnvelope(command_id, False, entity_id, entity_state, None, None, verdict.reason, verdict.error_code, verdict.citation)
    spec = verdict.spec
    return CommandEnvelope(command_id, False, entity_id, entity_state, spec.after_state if spec else None, None, "Awaiting human confirmation", "AWAITING_HUMAN_CONFIRMATION")


COMMANDS = tuple(COMMAND_SPECS)
