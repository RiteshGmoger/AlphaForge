from generation_two.gui.alphaforge_ui.contracts import EVENT_TYPES, EventEnvelope, GlobalState
from generation_two.gui.alphaforge_ui.fixtures import FixtureEventEmitter, FixtureReadModelProvider
from generation_two.gui.alphaforge_ui.shell import ROUTES


def test_fixture_dtos_round_trip_and_are_marked_mock():
    for name, dto in FixtureReadModelProvider().all_models().items():
        assert type(dto).from_dict(dto.to_dict()).to_dict() == dto.to_dict(), name
        assert dto.mock_marker == "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"


def test_all_event_names_and_global_states_are_reachable():
    assert len(EVENT_TYPES) == 34  # Section 34 enumerates 34 names; Part 1 summary says 35.
    for event_type in EVENT_TYPES:
        assert EventEnvelope("id", event_type, "fixture", "fixture").event_type == event_type
    seen = []
    emitter = FixtureEventEmitter()
    emitter.subscribe(lambda event: seen.append(event.payload["state"]))
    for state in GlobalState:
        emitter.emit_state(state)
    assert seen == [state.value for state in GlobalState]


def test_navigation_registry_is_complete_and_unique():
    keys = [route.key for route in ROUTES]
    assert len(keys) == len(set(keys))
    assert {route.group for route in ROUTES if route.group} >= {"RESEARCH", "SIMULATIONS", "EVIDENCE", "STRATEGY", "OPERATIONS", "KNOWLEDGE", "SETTINGS"}
    assert "legacy_workflow" in keys
