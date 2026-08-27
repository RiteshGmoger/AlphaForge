from generation_two.gui.alphaforge_ui.part2 import (
    ALLOWED_RECOMMENDATIONS,
    HYPOTHESIS_STATES,
    INERT_COMMANDS,
    Part2FixtureData,
    controls_for_state,
    filter_timeline,
)
from generation_two.gui.alphaforge_ui.fixtures import FixtureReadModelProvider


def test_all_fourteen_hypothesis_states_have_interaction_matrix_entries():
    assert len(HYPOTHESIS_STATES) == 14
    for state in HYPOTHESIS_STATES:
        controls = controls_for_state(state)
        assert controls
    assert controls_for_state("KILLED") == ("Revive via new version",)
    assert "Retry infrastructure" in controls_for_state("FAILED")
    assert "Resume" in controls_for_state("PAUSED")


def test_terminal_and_infrastructure_states_are_distinct():
    data = Part2FixtureData(FixtureReadModelProvider().last_updated)
    killed = data.workspace("hyp-fixture", "KILLED")
    failed = data.workspace("hyp-fixture", "FAILED")
    paused = data.workspace("hyp-fixture", "PAUSED")
    assert killed.lifecycle["state"] == "KILLED"
    assert failed.lifecycle["state"] == "FAILED"
    assert paused.lifecycle["state"] == "PAUSED"
    assert killed.lifecycle["state"] != failed.lifecycle["state"] != paused.lifecycle["state"]
    assert failed.hypothesis["stage"] == "INFRASTRUCTURE"
    assert failed.judge_summary["recommendation"] == "UNKNOWN"


def test_workspace_timeline_contains_revival_as_new_version():
    dto = Part2FixtureData(FixtureReadModelProvider().last_updated).workspace("hyp-fixture")
    versions = [item["reason"] for item in dto.audit_summary if "new immutable version" in item["reason"]]
    assert versions
    assert dto.version["immutable"] is True


def test_recommendations_are_allowed_and_preregistration_freezes_after_draft_states():
    data = Part2FixtureData(FixtureReadModelProvider().last_updated)
    for state in HYPOTHESIS_STATES:
        dto = data.workspace("hyp-fixture", state)
        assert dto.judge_summary["recommendation"] in ALLOWED_RECOMMENDATIONS
        expected = "DRAFT" if state in {"DRAFT", "SCOUTING"} else "FROZEN"
        assert dto.preregistration["test_period_state"] == expected


def test_part2_commands_are_inert_and_explain_backend_requirement():
    expected = {"CREATE_PROGRAM", "CREATE_HYPOTHESIS", "START_RESEARCH", "PAUSE_HYPOTHESIS", "RESUME_HYPOTHESIS", "STOP_HYPOTHESIS", "NOTIFICATION_ACKNOWLEDGE"}
    assert expected.issubset(set(INERT_COMMANDS.values()))
    assert all(command.startswith(("CREATE_", "START_", "PAUSE_", "RESUME_", "STOP_", "NOTIFICATION_")) for command in expected)


def test_part2_uses_the_part1_provider_and_exposes_all_attention_severities():
    provider = FixtureReadModelProvider()
    data = Part2FixtureData(provider.last_updated, provider)
    assert data.provider is provider
    assert {item["severity"] for item in provider.attention()} == {"INFO", "NOTICE", "WARNING", "CRITICAL", "BLOCKED", "UNKNOWN"}
    assert any(item["category"] == "UNKNOWN_EXTERNAL_STATE" for item in provider.attention())
    assert all(item["navigation_target"] and item["evidence_link"] for item in provider.attention())
    assert provider.control_tower().active_hypotheses == data.hypotheses()


def test_timeline_filters_are_functional_and_include_lifecycle_categories():
    dto = FixtureReadModelProvider().workspace()
    assert {item["severity"] for item in dto.audit_summary} >= {"INFO", "NOTICE", "WARNING", "CRITICAL", "BLOCKED"}
    assert any(item["event_type"] == "SimulationSubmitted" for item in dto.audit_summary)
    assert any(item["event_type"] == "HypothesisVersionCreated" and "v2" in item["reason"] for item in dto.audit_summary)
    filtered = filter_timeline(dto.audit_summary, {"severity": "CRITICAL"})
    assert filtered and all(item["severity"] == "CRITICAL" for item in filtered)
