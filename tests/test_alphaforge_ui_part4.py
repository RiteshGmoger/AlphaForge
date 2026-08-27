from generation_two.gui.alphaforge_ui.fixtures import FixtureReadModelProvider
from generation_two.gui.alphaforge_ui.part4 import (
    CHILD_STATES,
    PART4_INERT_COMMANDS,
    SIMULATION_STATES,
    campaign_counts,
    campaign_state_from_children,
    controls_for_simulation_state,
    quartermaster_capacity_summary,
)


def test_multisim_is_one_parent_with_independent_partial_children():
    campaign = FixtureReadModelProvider().simulation_campaign()
    assert campaign.parent_count == 1
    assert campaign.child_count == 4
    assert len(campaign.batches) == 1
    children = campaign.batches[0]["children"]
    assert [child["status"] for child in children] == ["COMPLETE", "COMPLETE", "ERROR", "TIMEOUT"]
    assert campaign.state == "PARTIAL"
    assert campaign_state_from_children(children, "COMPLETE") == "PARTIAL"
    assert campaign_counts(campaign) == {"COMPLETE": 2, "ERROR": 1, "TIMEOUT": 1}


def test_parent_complete_does_not_claim_child_evidence_complete():
    campaign = FixtureReadModelProvider().simulation_campaign("campaign-parent-complete-children-pending")
    batch = campaign.batches[0]
    assert batch["state"] == "COMPLETE"
    assert batch["children"] == []
    assert batch["expected_child_count"] == 2
    assert batch["children_fetch_state"] == "PARENT COMPLETE — CHILD IDS NOT YET FETCHED"
    assert campaign.state == "RUNNING"
    assert campaign.counts_by_state == {"CHILDREN_PENDING": 2}


def test_quartermaster_separates_slots_rate_limit_and_safety_floor():
    provider = FixtureReadModelProvider()
    dto = provider.quartermaster()
    summary = quartermaster_capacity_summary(dto)
    assert summary["platform_max_parents"] == 8
    assert summary["project_parent_ceiling"] == 6
    assert summary["available_parents"] == 4
    assert summary["rate_remaining"] == "UNKNOWN"
    assert summary["rate_source"] == "FIXTURE HEADER SNAPSHOT — OPEN-5 UNRESOLVED"
    assert summary["rate_captured_at"] == provider.last_updated
    assert "90%" in summary["safety_floor"]


def test_control_tower_consumes_the_same_quartermaster_fixture():
    provider = FixtureReadModelProvider()
    tower = provider.control_tower()
    quartermaster = provider.quartermaster()
    assert tower.simulation_capacity["active_parents"] == quartermaster.active_parents
    assert tower.simulation_capacity["reserved_parents"] == quartermaster.reserved_parents
    assert tower.quota_state["source"] == quartermaster.rate_limit_headers["source"]
    assert tower.quota_state["captured_at"] == quartermaster.rate_limit_headers["captured_at"]


def test_all_simulation_interaction_states_are_explicit():
    assert len(SIMULATION_STATES) == 11
    assert set(SIMULATION_STATES).issubset(set(CHILD_STATES) | {"FAILED"})
    for state in SIMULATION_STATES:
        assert controls_for_simulation_state(state)
    assert controls_for_simulation_state("SUBMITTING") == ("Cooperative stop",)
    assert "Retry failed job" not in controls_for_simulation_state("UNKNOWN_EXTERNAL_STATE")
    assert controls_for_simulation_state("UNKNOWN_EXTERNAL_STATE") == ("Reconcile external state", "Human review only")


def test_unknown_external_state_is_quarantined_and_never_blind_retried():
    provider = FixtureReadModelProvider()
    campaign = provider.simulation_campaign("campaign-unknown")
    child = campaign.batches[0]["children"][0]
    assert campaign.state == "UNKNOWN"
    assert child["status"] == "UNKNOWN_EXTERNAL_STATE"
    assert campaign.unknown_count == 1
    assert campaign.quota_accepted == 0
    assert all("BLIND RETRY" in item["action"] or item["action"] == "RETRY READ ONLY" for item in provider.quartermaster().reconciliation_items)


def test_all_required_part4_commands_remain_inert():
    expected = {
        "START_CAMPAIGN", "CANCEL_QUEUED_JOB", "RETRY_FAILED_JOB",
        "PAUSE_QUEUE", "RECONCILE_EXTERNAL_STATE",
    }
    assert expected.issubset(set(PART4_INERT_COMMANDS.values()))
