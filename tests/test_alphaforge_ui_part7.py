from generation_two.gui.alphaforge_ui.contracts import GlobalState
from generation_two.gui.alphaforge_ui.fixtures import FixtureReadModelProvider
from generation_two.gui.alphaforge_ui.part7 import adaptive_shrink, auth_controls, dataset_path_status, submission_ladder, tag_checklist_validation


def test_part7_fixture_contracts_are_truthful_and_connected():
    provider = FixtureReadModelProvider()
    assert provider.dataset_funnel().message.startswith("CATALOGUE")
    assert len(provider.evidence_packet().record_sets) == 19
    assert len(provider.submission_board().ladder_checks) == 9
    assert provider.alpha_portfolio().expert_gates[-1]["current"] == -0.56
    assert any(item["severity"] == "CRITICAL" for item in provider.compliance().rules)


def test_part7_ladder_and_security_helpers():
    ladder = submission_ladder([{"order": 1, "result": "PASSED"}, {"order": 2, "result": "FAILED"}, {"order": 3, "result": "PASSED"}])
    assert [row["result"] for row in ladder] == ["PASSED", "FAILED", "NOT_EVALUATED"]
    assert adaptive_shrink(remaining="UNKNOWN", reserve=2)["state"] == "UNKNOWN"
    assert tag_checklist_validation(["dataset category selected", "universe selected", "delay selected", "human rationale entered"], "x" * 100)["valid"]
    assert auth_controls(GlobalState.AUTH_INTERACTION_REQUIRED.value)["monitoring_enabled"] is True
    assert auth_controls(GlobalState.AUTH_INTERACTION_REQUIRED.value)["new_work_enabled"] is False
    assert dataset_path_status(None, False)["message"] == "CATALOGUE NOT AVAILABLE — path not configured"


def test_part7_routes_are_fixture_only():
    provider = FixtureReadModelProvider()
    assert provider.alpha_portfolio().mock_marker == "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"
    assert provider.compliance().mock_marker == "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"
