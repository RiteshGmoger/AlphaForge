from core.contracts.commands import (
    B6_HUMAN_ONLY_COMMANDS, COMMAND_SPECS, COMMANDS, validate,
)


def test_authoritative_command_count_and_preconditions():
    # B2 prose says 28, but its normative list contains 24 commands; UI §32 and
    # the command matrix agree on 24. B6 appends three human-only commands
    # (`B6_EXPANDED.md` §4 row 8), so the matrix is 27.
    assert len(COMMANDS) == 27
    assert all(spec.preconditions for spec in COMMAND_SPECS.values())
    assert len(B6_HUMAN_ONLY_COMMANDS) == 3
    assert set(B6_HUMAN_ONLY_COMMANDS) <= set(COMMANDS)


def test_b6_commands_are_human_only_and_named():
    for name in B6_HUMAN_ONLY_COMMANDS:
        spec = COMMAND_SPECS[name]
        assert spec.requires_human_confirmation and not spec.ai_may_propose
    payload = {
        "human_identity": True, "bundle_hash": "abc", "scope": "USA/TOP3000/1/EQUITY",
        "written_reason": "documented", "actor_id": "ritesh",
    }
    # An omitted actor is automation; an automation name wearing "HUMAN" is still automation.
    for name in B6_HUMAN_ONLY_COMMANDS:
        state = COMMAND_SPECS[name].allowed_states[0] if COMMAND_SPECS[name].allowed_states else None
        assert validate(name, dict(payload), state).error_code == "APPROVAL_REQUIRES_HUMAN"
        impostor = dict(payload, actor_type="HUMAN", actor_id="scheduler")
        assert validate(name, impostor, state).error_code == "APPROVAL_REQUIRES_HUMAN"
        assert validate(name, dict(payload, actor_type="HUMAN"), state)


def test_rule_approval_must_name_its_bundle():
    verdict = validate(
        "APPROVE_DRAFT_RULES",
        {"human_identity": True, "bundle_hash": " ", "actor_type": "HUMAN", "actor_id": "ritesh"},
        "DRAFT",
    )
    assert not verdict
    assert verdict.error_code == "RULE_BUNDLE_MISMATCH"


def test_hard_command_flags():
    assert COMMAND_SPECS["APPROVE_FINAL_SUBMISSION"].requires_human_confirmation
    assert not COMMAND_SPECS["APPROVE_FINAL_SUBMISSION"].ai_may_propose
    assert COMMAND_SPECS["RECONCILE_EXTERNAL_STATE"].never_auto_retry
    assert COMMAND_SPECS["FREEZE_PREREGISTRATION"].irreversible


def test_validation_rejects_unknown_entity_and_illegal_state():
    assert validate("NOPE").error_code == "UNKNOWN_COMMAND"
    assert not validate("START_CAMPAIGN", {"entity_type": "candidate"}, "READY_FOR_SIMULATION")
    assert not validate("START_CAMPAIGN", {"entity_type": "hypothesis", "approved_candidates": True, "budget_available": True}, "DRAFT")


def test_compliance_refusal_carries_authoritative_citation():
    verdict = validate("START_RESEARCH", {"valid_hypothesis": True, "policy_passes": True, "authored_by": "ai"}, "DRAFT")
    assert not verdict
    assert verdict.error_code == "COMPLIANCE_REFUSED"
    assert verdict.citation == "2.md:3499"

