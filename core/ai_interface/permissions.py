"""Hardcoded AI tool permission policy; deny cannot be widened by config."""

from __future__ import annotations

from enum import Enum
from typing import Iterable, Mapping


class PermissionClass(str, Enum):
    READ = "READ"
    PROPOSE = "PROPOSE"
    DENY = "DENY"


DENIED_TOOLS = frozenset({
    "APPROVE_FINAL_SUBMISSION", "direct_worldquant_call", "direct_sqlite_write",
    "shell_execution", "model_generated_code_execution", "arbitrary_url_fetch",
    "read_env", "read_credentials", "write_docs", "write_rule_book",
    "modify_frozen_preregistration", "modify_evidence_packet", "change_budget",
    "change_policy", "originate_hypothesis",
    # B6 §18: rule approval, snapshot refresh and shortlist override are human-only, so
    # the model may not even *propose* them. Denying the tool is the stronger statement —
    # a proposal that can never be accepted is still a nudge in a human's inbox.
    "APPROVE_DRAFT_RULES", "REFRESH_CATALOGUE_SNAPSHOT", "OVERRIDE_FIELD_SHORTLIST",
})

READ_TOOLS = frozenset({
    "list_programs", "get_program", "list_hypotheses", "get_hypothesis",
    "get_hypothesis_versions", "get_preregistration", "list_experiment_rounds",
    "list_template_families", "get_template_family", "list_candidates", "get_candidate",
    "list_campaigns", "get_campaign", "list_batches", "get_batch", "list_children",
    "get_child", "get_queue", "get_reservations", "get_reconciliation_queue",
    "get_evidence_packet", "list_record_sets", "get_record_set", "get_council",
    "get_model_review", "get_gate_decision", "get_budget_state", "get_family_history",
    "get_preregistration_diff", "get_attempt_ledger", "get_pyramid_state", "get_frontier",
    "get_submission_board", "get_alpha_portfolio", "search_fields", "get_field",
    "get_field_crowding", "get_funnel_state", "get_provider_health", "get_system_health",
    "get_audit_log", "get_capacity", "get_rate_limit_snapshot", "get_agent_lessons",
    "get_sentinel_report", "search_knowledge", "get_knowledge_file", "get_capability_profile",
    "get_compliance_rules", "describe_repository", "find_symbol", "get_module_docstring",
    "query_read_models",
})

PROPOSE_TOOLS = frozenset({
    "CREATE_PROGRAM", "CREATE_HYPOTHESIS", "START_RESEARCH", "FREEZE_PREREGISTRATION",
    "GENERATE_TEMPLATES", "APPROVE_TEMPLATE_SET", "REJECT_TEMPLATE_SET", "START_CAMPAIGN",
    "PAUSE_HYPOTHESIS", "RESUME_HYPOTHESIS", "STOP_HYPOTHESIS", "KILL_HYPOTHESIS",
    "REVIVE_HYPOTHESIS", "AUTHORIZE_SWEEP", "CANCEL_QUEUED_JOB", "RETRY_FAILED_JOB",
    "RETRY_MODEL_REVIEW", "RUN_DEEP_REVIEW", "PROMOTE_CANDIDATE", "MARK_HUMAN_REVIEW",
    "REJECT_SUBMISSION_APPROVAL", "PAUSE_QUEUE", "RECONCILE_EXTERNAL_STATE",
})

# APPROVE_FINAL_SUBMISSION is intentionally in neither catalogue nor PROPOSE.
TOOL_PERMISSIONS = {**{name: PermissionClass.READ for name in READ_TOOLS}, **{name: PermissionClass.PROPOSE for name in PROPOSE_TOOLS}, **{name: PermissionClass.DENY for name in DENIED_TOOLS}}
TOOL_PERMISSIONS["APPROVE_FINAL_SUBMISSION"] = PermissionClass.DENY


def permission_for(tool: str) -> PermissionClass:
    return TOOL_PERMISSIONS.get(tool, PermissionClass.DENY)


def configure_read_tools(allowed_reads: Iterable[str] | None = None) -> dict[str, PermissionClass]:
    """Return a narrowed copy; attempts to widen or alter DENY are rejected."""
    if allowed_reads is None:
        return dict(TOOL_PERMISSIONS)
    requested = set(allowed_reads)
    unknown = requested - set(READ_TOOLS)
    if unknown:
        raise ValueError(f"only known READ tools may be enabled: {sorted(unknown)}")
    result = dict(TOOL_PERMISSIONS)
    for name in READ_TOOLS:
        if name not in requested:
            result[name] = PermissionClass.DENY
    return result


def assert_deny_immutable(config: Mapping[str, PermissionClass | str]) -> None:
    for tool in DENIED_TOOLS | {"APPROVE_FINAL_SUBMISSION"}:
        if tool in config and PermissionClass(config[tool]) is not PermissionClass.DENY:
            raise ValueError(f"DENY tool cannot be promoted: {tool}")
