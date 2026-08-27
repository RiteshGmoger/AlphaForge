from core.contracts.states import (
    HANDOFF_TARGETS, STATE_ENUMS, TRANSITIONS, can_transition, legal_transitions,
)


def test_all_eight_state_machines_have_transition_tables():
    assert set(TRANSITIONS) == {
        "hypothesis", "simulation", "post_submission", "preregistration", "reservation",
        "gate", "provider", "global",
        # B6's four (`B6_EXPANDED.md` §8).
        "catalogue_snapshot", "funnel_run", "category_usage", "draft_rule_set",
    }


def test_every_machine_names_only_its_own_states():
    for machine, table in TRANSITIONS.items():
        names = {state.value for state in STATE_ENUMS[machine]} | HANDOFF_TARGETS
        assert set(table) <= names, machine
        for source, targets in table.items():
            assert set(targets) <= names, (machine, source)


def test_b6_terminal_states_and_hysteresis():
    for terminal in ("COMPLETE", "PARTIAL", "DRIFTED", "UNAVAILABLE"):
        assert legal_transitions("catalogue_snapshot", terminal) == ()
    for terminal in ("COMPLETE", "PARTIAL", "FAILED", "ABANDONED"):
        assert legal_transitions("funnel_run", terminal) == ()
    assert legal_transitions("draft_rule_set", "APPROVED") == ()
    assert not can_transition("draft_rule_set", "APPROVED", "DRAFT")
    # A disabled category recovers only to AVAILABLE — never to a partial AT_RISK — and
    # UNKNOWN is never an alias for AVAILABLE.
    assert set(legal_transitions("category_usage", "OVERUSED_DISABLED")) == {"AVAILABLE", "UNKNOWN"}
    assert not can_transition("category_usage", "OVERUSED_DISABLED", "AT_RISK")
    assert can_transition("category_usage", "AVAILABLE", "OVERUSED_DISABLED")


def test_terminal_and_safety_transitions():
    assert legal_transitions("hypothesis", "KILLED") == ("REVIVED_AS_NEW_VERSION",)
    assert not can_transition("hypothesis", "KILLED", "RUNNING")
    assert legal_transitions("preregistration", "FROZEN") == ()
    assert set(legal_transitions("simulation", "UNKNOWN_EXTERNAL_STATE")) == {"RECONCILED", "QUARANTINED"}
    assert legal_transitions("gate", "NOT_EVALUATED") == ()

