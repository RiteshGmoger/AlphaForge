from dataclasses import replace

from generation_two.gui.alphaforge_ui.components import ApprovalConfirmationModal
from generation_two.gui.alphaforge_ui.contracts import GlobalState, SystemHealthDTO
from generation_two.gui.alphaforge_ui.fixtures import FixtureEventEmitter, FixtureReadModelProvider
from generation_two.gui.alphaforge_ui.part2 import HYPOTHESIS_STATES
from generation_two.gui.alphaforge_ui.part4 import controls_for_simulation_state
from generation_two.gui.alphaforge_ui.part5 import council_counts, metric_rows_with_evidence
from generation_two.gui.alphaforge_ui.part6 import (
    APPROVAL_FIELDS, BRANCH_STATES, DESTRUCTIVE_COMMANDS, PART6_INERT_COMMANDS,
    PROVIDER_STATES, SUBMISSION_CHECK_ORDER, approval_binding, approval_matches,
    build_inert_command, chat_command_requires_confirmation, command_precondition, component_state,
    pyramid_credit_multiplier, security_violations, submission_checks_are_ordered,
    validate_grounded_chat_answer,
)
from generation_two.gui.alphaforge_ui.shell import ROUTES


def test_submission_board_uses_documented_order_and_visible_evidence():
    board = FixtureReadModelProvider().submission_board()
    assert submission_checks_are_ordered(board)
    assert tuple(row["name"] for row in board.checks_in_order) == SUBMISSION_CHECK_ORDER
    assert [row["order"] for row in board.checks_in_order] == list(range(1, 9))
    assert all(row["result"] in {"PASS", "FAIL", "UNKNOWN", "NOT APPLICABLE", "REQUIRES CONFIGURATION"} for row in board.checks_in_order)
    assert all(row["threshold_source"] and row["rule_version"] and row["evidence"] and row["explanation"] for row in board.checks_in_order)


def test_approval_binds_all_seven_fields_and_changed_candidate_invalidates_it():
    board = FixtureReadModelProvider().submission_board()
    binding = approval_binding(board, user_identity="fixture-user", timestamp="2026-08-22T00:00:00+00:00")
    assert tuple(binding) == APPROVAL_FIELDS
    assert tuple(ApprovalConfirmationModal.REQUIRED_FIELDS) == APPROVAL_FIELDS
    assert approval_matches(binding, board)
    assert not approval_matches(binding, replace(board, expression_hash="modified-expression-hash"))
    assert not approval_matches(binding, replace(board, configuration_hash="modified-config-hash"))
    assert not approval_matches(binding, replace(board, evidence_packet_hash="modified-evidence-hash"))


def test_submission_has_no_auto_path_and_worldquant_submit_command_is_absent():
    provider = FixtureReadModelProvider()
    board = provider.submission_board()
    assert board.approval_state == "NOT REQUESTED"
    assert board.human_review_state == "NEEDS HUMAN REVIEW"
    assert "SUBMIT" not in PART6_INERT_COMMANDS.values()
    assert "WORLDQUANT" not in " ".join(PART6_INERT_COMMANDS.values())


def test_chat_grounding_rejects_missing_or_out_of_packet_citations():
    answer = FixtureReadModelProvider().chat_read_model().answers[0]
    valid = validate_grounded_chat_answer(answer, [answer["evidence_packet_id"]])
    assert valid["status"] == "ANSWERED"
    assert validate_grounded_chat_answer({**answer, "citations": []}, [answer["evidence_packet_id"]])["status"] == "INVALID_GROUNDED_RESPONSE"
    assert validate_grounded_chat_answer({**answer, "citations": ["outside-packet"]}, [answer["evidence_packet_id"]])["status"] == "INVALID_GROUNDED_RESPONSE"


def test_chat_state_change_requires_typed_confirmation_and_cannot_be_arbitrary():
    proposal = FixtureReadModelProvider().chat_read_model().proposed_commands[0]
    assert chat_command_requires_confirmation(proposal)
    assert proposal["command"] in PART6_INERT_COMMANDS.values()
    assert proposal["status"] == "BACKEND REQUIRED"
    assert chat_command_requires_confirmation({"command": "shell:rm", "requires_confirmation": False}) is False


def test_provider_health_exposes_only_fingerprints_and_allowed_states():
    dto = FixtureReadModelProvider().provider_health()
    assert dto.providers
    assert all(row["state"] in PROVIDER_STATES for row in dto.providers)
    assert all("credential_fingerprint" in row and row["credential_fingerprint"] for row in dto.providers)
    assert not security_violations(dto.to_dict())
    text = str(dto.to_dict()).lower()
    assert "api_key" not in text and "password" not in text and "private_key" not in text


def test_ui_security_rejects_secret_fields_and_arbitrary_urls():
    assert security_violations({"api_key": "secret"})
    assert security_violations({"target": "https://attacker.example"})
    provider = FixtureReadModelProvider()
    for name, dto in provider.all_models().items():
        assert not security_violations(dto.to_dict()), name


def test_destructive_command_preview_has_typed_envelope_and_audit_event():
    for command in DESTRUCTIVE_COMMANDS:
        envelope, audit = build_inert_command(command, entity_id="fixture-entity", before_state="BEFORE", after_state="AFTER")
        assert envelope.accepted is False
        assert envelope.error_code == "BACKEND_REQUIRED"
        assert envelope.audit_event_id == audit["event_id"]
        assert audit["event_type"] == "AuditRecorded"
        assert audit["command"] == command
        assert audit["accepted"] is False


def test_command_preconditions_are_checked_before_preview():
    assert command_precondition("KILL_HYPOTHESIS", "ALIVE")[0] is True
    assert command_precondition("KILL_HYPOTHESIS", "DRAFT")[0] is False
    assert command_precondition("REVIVE_HYPOTHESIS", "KILLED")[0] is True
    assert command_precondition("APPROVE_FINAL_SUBMISSION", "NOT REQUESTED")[0] is True
    assert command_precondition("NOT_A_COMMAND", "ANY")[0] is False


def test_pyramid_progress_multiplier_and_more_than_two_category_zero_credit():
    dto = FixtureReadModelProvider().pyramid_strategy()
    assert all("multiplier" in row and "submitted" in row and "required" in row and "completion" in row for row in dto.rows)
    assert pyramid_credit_multiplier(1.8, ["Analyst", "Fundamental"]) == 1.8
    assert pyramid_credit_multiplier(1.8, ["Analyst", "Fundamental", "Sentiment"]) == 0.0
    blocked = next(row for row in dto.rows if row["state"] == "BLOCKED")
    assert blocked["multiplier"] == 0 and ">2 dataset categories" in blocked["rule_note"]


def test_experiment_graph_and_frontier_render_every_required_branch_state():
    provider = FixtureReadModelProvider()
    graph = provider.experiment_graph()
    assert {node["type"] for node in graph.nodes} >= {"ResearchProgram", "Hypothesis", "HypothesisVersion", "TemplateFamily", "TemplateCandidate", "SimulationBatch", "EvidencePacket", "GateDecision"}
    states = {branch["state"] for branch in provider.research_frontier().branches}
    assert {"STRONG", "PROMISING", "UNEXPLORED", "WEAK", "DEAD"}.issubset(states)
    assert set(BRANCH_STATES) >= states


def test_failure_intelligence_keeps_infrastructure_and_research_failures_distinct():
    failures = FixtureReadModelProvider().failure_intelligence().failures
    assert {row["category"] for row in failures} >= {"Syntax", "Provider", "Statistical insufficiency"}
    provider_failure = next(row for row in failures if row["category"] == "Provider")
    statistical = next(row for row in failures if row["category"] == "Statistical insufficiency")
    assert provider_failure["entity"] != statistical["entity"]
    assert provider_failure["evidence"] != statistical["evidence"]


def test_empty_or_invalid_system_health_is_unknown_not_healthy():
    assert component_state({}) == "UNKNOWN"
    assert component_state({"state": "MAGIC"}) == "UNKNOWN"
    assert SystemHealthDTO().components == []
    assert all(component_state(row) in {"HEALTHY", "DEGRADED", "BLOCKED", "UNKNOWN"} for row in FixtureReadModelProvider().system_health().components)


def test_event_ids_are_unique_for_repeated_events_and_replay_payload_is_stable():
    emitter = FixtureEventEmitter()
    first = emitter.emit("AuditRecorded", state=GlobalState.LIVE, payload={"x": 1})
    second = emitter.emit("AuditRecorded", state=GlobalState.LIVE, payload={"x": 1})
    assert first.event_id != second.event_id
    assert first.payload == second.payload


def test_all_part6_routes_are_implemented_and_workspace_connections_exist():
    route_keys = {route.key for route in ROUTES}
    required = {"experiment_graph", "research_frontier", "pyramid_strategy", "submission_board", "chat", "provider_health", "failure_intelligence", "system_health", "audit_log", "settings", "policies", "model_routing", "permissions"}
    assert required.issubset(route_keys)
    assert "legacy_workflow" in route_keys


def test_full_25_acceptance_criteria_have_direct_evidence():
    provider = FixtureReadModelProvider()
    tower = provider.control_tower()
    campaign = provider.simulation_campaign()
    pending = provider.simulation_campaign("campaign-parent-complete-children-pending")
    quartermaster = provider.quartermaster()
    board = provider.submission_board()
    council = council_counts(provider.council().seats)
    governance = provider.governance()
    workspace = provider.workspace()
    assert len(tower.active_hypotheses) >= 2  # 1
    assert {"KILLED", "FAILED", "PAUSED"}.issubset(set(HYPOTHESIS_STATES)) and controls_for_simulation_state("UNKNOWN_EXTERNAL_STATE") == ("Reconcile external state", "Human review only")  # 2
    assert campaign.parent_count == 1 and campaign.child_count == 4  # 3
    assert pending.batches[0]["state"] == "COMPLETE" and pending.state == "RUNNING"  # 4
    assert quartermaster.platform_capacity and quartermaster.project_capacity and quartermaster.safety_floor  # 5
    assert quartermaster.rate_limit_headers["source"] and quartermaster.rate_limit_headers["captured_at"]  # 6
    assert all(item["evidence"]["packet_hash"] for item in metric_rows_with_evidence(provider.result_rows()))  # 7
    assert "probability_of_real" not in str(provider.all_models()).lower()  # 8
    assert council["completed"] and council["failed"] and council["unavailable"]  # 9
    assert provider.council().human_review_required is True  # 10
    assert "Retry failed job" not in controls_for_simulation_state("UNKNOWN_EXTERNAL_STATE")  # 11
    assert board.human_review_state == "NEEDS HUMAN REVIEW"  # 12
    assert approval_matches(approval_binding(board, user_identity="fixture", timestamp="now"), board)  # 13
    assert governance["failed_attempts"] and governance["rejected_attempts"]  # 14
    assert workspace.preregistration["test_period_state"] == "FROZEN"  # 15
    assert provider.pyramid_strategy().rows and provider.research_frontier().branches  # 16
    assert all(row["decision_reason"] for row in provider.dataset_catalogue())  # 17
    assert provider.template_lab()["families"] and provider.template_lab()["candidates"]  # 18
    assert chat_command_requires_confirmation(provider.chat_read_model().proposed_commands[0])  # 19
    assert any(component_state(row) == "UNKNOWN" for row in provider.system_health().components)  # 20
    assert "legacy_workflow" in {route.key for route in ROUTES}  # 21
    assert all(hasattr(dto, "to_dict") for dto in provider.all_models().values())  # 22
    assert FixtureEventEmitter().emit("AuditRecorded").event_id  # 23
    assert all(build_inert_command(command, entity_id="x", before_state="a", after_state="b")[1]["event_type"] == "AuditRecorded" for command in DESTRUCTIVE_COMMANDS)  # 24
    assert "SUBMIT" not in PART6_INERT_COMMANDS.values() and "Start campaign" not in PART6_INERT_COMMANDS  # 25
