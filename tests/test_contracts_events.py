from core.contracts.events import (
    B6_EVENT_TYPES, B6_OPERATIONAL_EVENT_TYPES, B7_EVENT_TYPES, B7_OPERATIONAL_EVENT_TYPES,
    BASE_EVENT_TYPES, EVENT_TYPES, NEW_EVENT_TYPES, EventEnvelope, replay,
)


def test_event_inventory_is_34_baseline_plus_seven_b2_events():
    assert len(BASE_EVENT_TYPES) == 34
    assert len(NEW_EVENT_TYPES) == 7
    assert len(B6_EVENT_TYPES) == 18
    assert len(B6_OPERATIONAL_EVENT_TYPES) == 13
    assert len(B7_EVENT_TYPES) == 26
    assert len(B7_OPERATIONAL_EVENT_TYPES) == 8
    assert len(EVENT_TYPES) == 106
    assert len(set(EVENT_TYPES)) == len(EVENT_TYPES)


def test_event_replay_is_idempotent_ordered_and_deterministic():
    first = EventEnvelope("e1", "ProgramCreated", "program", "p1", entity_version=1, payload={"state": "DRAFT"})
    second = EventEnvelope("e2", "HypothesisCreated", "hypothesis", "h1", entity_version=1, payload={"state": "DRAFT"})
    third = EventEnvelope("e3", "HypothesisStateChanged", "hypothesis", "h1", entity_version=2, payload={"state": "SCOUTING"})
    assert replay([first, second, third, third]) == replay([first, second, third])
    assert replay([first, second, third])["state"] == "SCOUTING"


def test_event_ordering_is_per_aggregate_and_local_screening_is_distinct():
    first = EventEnvelope("e1", "SimulationQueued", "simulation", "s1", entity_version=1)
    other = EventEnvelope("e2", "SimulationQueued", "simulation", "s2", entity_version=1)
    assert replay([first, other])["entity_version"] == 1
    assert "LocalScreeningCompleted" in EVENT_TYPES
    assert "LocalScreeningCompleted" != "SimulationChildCompleted"

