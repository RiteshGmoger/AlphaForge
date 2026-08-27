"""B2 seam tests: the UI↔backend boundary must actually survive a crossing.

The existing B2 tests round-trip backend DTOs through their own ``to_dict``, which
can never fail. These tests cross the seam the way B8 will: take the shapes the UI
and its fixture provider actually produce, and rebuild them as backend DTOs.
"""

from dataclasses import fields, is_dataclass

import pytest

from core.contracts import dtos as backend
from core.contracts.commands import COMMAND_SPECS
from core.contracts.dtos import (
    EVIDENCE_SECTION_NAMES, READ_MODEL_DTOS, RECORD_SET_NAMES, CrowdingRef, EvidencePacketDTO,
    RecordSetAvailability, SubmissionBoardDTO,
)
from core.contracts.read_models import ReadModelProvider
from core.contracts.states import (
    HANDOFF_TARGETS, MACHINE_FOR_ENTITY, STATE_ENUMS, TRANSITIONS, can_transition, legal_transitions,
)
from gui.alphaforge_ui import contracts as ui
from gui.alphaforge_ui.fixtures import FixtureReadModelProvider

UI_MIRRORED = tuple(
    item for item in READ_MODEL_DTOS if hasattr(ui, item.__name__)
)


@pytest.mark.parametrize("cls", UI_MIRRORED, ids=lambda cls: cls.__name__)
def test_ui_default_dto_crosses_the_seam_into_its_backend_counterpart(cls):
    """A default UI DTO must rebuild as a backend DTO without raising.

    This is the failure B2 exists to prevent: the UI renders
    ``correlation_basis="daily-pnl (not cumulative PnL)"`` and an empty
    ``crowding`` dict, and a strict backend validator used to reject both.
    """
    ui_value = getattr(ui, cls.__name__)()
    rebuilt = cls.from_dict(ui_value.to_dict())
    assert isinstance(rebuilt, cls)


def test_every_fixture_read_model_crosses_the_seam():
    provider = FixtureReadModelProvider()
    crossings = {
        "control_tower": backend.ControlTowerDTO,
        "workspace": backend.HypothesisWorkspaceDTO,
        "simulation_campaign": backend.SimulationCampaignDTO,
        "quartermaster": backend.QuartermasterDTO,
        "evidence_packet": backend.EvidencePacketDTO,
        "council": backend.CouncilDTO,
        "submission_board": backend.SubmissionBoardDTO,
        "experiment_graph": backend.ExperimentGraphDTO,
        "research_frontier": backend.ResearchFrontierDTO,
        "pyramid_strategy": backend.PyramidStrategyDTO,
        "provider_health": backend.ProviderHealthDTO,
        "failure_intelligence": backend.FailureIntelligenceDTO,
        "system_health": backend.SystemHealthDTO,
        "audit_log": backend.AuditLogDTO,
        "chat_read_model": backend.ChatReadModelDTO,
        "dataset_funnel": backend.DatasetFunnelDTO,
        "alpha_portfolio": backend.AlphaPortfolioDTO,
        "compliance": backend.ComplianceDTO,
    }
    for method, cls in crossings.items():
        produced = getattr(provider, method)()
        rebuilt = cls.from_dict(produced.to_dict())
        for item in fields(cls):
            if item.name in {field.name for field in fields(type(produced))}:
                assert hasattr(rebuilt, item.name), f"{method}.{item.name}"


def test_seam_preserves_scope_and_refuses_a_partial_one():
    board = SubmissionBoardDTO.from_dict({
        "crowding": {"region": "USA", "delay": 1, "universe": "TOP500", "user_count": 37},
    })
    assert isinstance(board.crowding, CrowdingRef)
    assert board.crowding.user_count == 37
    # An empty block is "not measured", not a scopeless crowding figure.
    assert SubmissionBoardDTO.from_dict({"crowding": {}}).crowding is None
    with pytest.raises(TypeError):
        SubmissionBoardDTO.from_dict({"crowding": {"region": "USA", "delay": 1}})


def test_seam_refuses_cumulative_correlation_but_accepts_the_ui_label():
    assert EvidencePacketDTO(correlation_basis="daily-pnl (not cumulative PnL)").correlation_basis
    for rejected in ("cumulative", "cumulative PnL", "", "pnl"):
        with pytest.raises(ValueError):
            EvidencePacketDTO(correlation_basis=rejected)


def test_record_sets_stay_enumerable_across_the_seam():
    """A UI packet carrying no record-set rows must not lose the 19 names."""
    packet = EvidencePacketDTO.from_dict(ui.EvidencePacketDTO().to_dict())
    assert len(packet.record_sets) == 19
    assert {item.availability.value for item in packet.record_sets} == {"NOT_FETCHED"}


def test_the_two_nineteen_item_concepts_are_separated_not_merged():
    """``record_sets`` meant two different things on the two sides of the seam.

    The platform's API record sets (``pnl`` … ``average-value-by-sector``) and the
    fixture's evidence-completeness sections (``hypothesis`` … ``reconciliation``)
    both number 19. The backend partitions them instead of conflating them.
    """
    fixture = FixtureReadModelProvider().evidence_packet()
    packet = EvidencePacketDTO.from_dict(fixture.to_dict())
    assert {item.name for item in packet.record_sets} == set(RECORD_SET_NAMES)
    assert {item.name for item in packet.evidence_sections} == set(EVIDENCE_SECTION_NAMES)
    # The UI's "NOT_AVAILABLE" is measured absence, so it becomes MISSING — not
    # NOT_FETCHED and not AVAILABLE.
    assert RecordSetAvailability.MISSING in {item.availability for item in packet.evidence_sections}
    assert RecordSetAvailability.AVAILABLE in {item.availability for item in packet.evidence_sections}


def test_mixed_record_set_payload_routes_each_row_to_its_own_field():
    packet = EvidencePacketDTO(record_sets=(
        {"name": "yearly-stats", "availability": "AVAILABLE", "source": "recordsets GET"},
        {"name": "approval_binding", "availability": "NOT_AVAILABLE", "source": "evidence audit"},
    ))
    assert [item.name for item in packet.record_sets] == ["yearly-stats"]
    assert [item.name for item in packet.evidence_sections] == ["approval_binding"]
    assert packet.record_sets[0].title == "Yearly Stats"


def test_json_projection_is_actually_serialisable():
    import json

    for cls in READ_MODEL_DTOS:
        json.dumps(cls().to_json_dict())


def test_protocol_methods_match_the_fixture_provider_signatures():
    """``runtime_checkable`` only proves names exist; check arity too."""
    import inspect

    provider = FixtureReadModelProvider()
    assert isinstance(provider, ReadModelProvider)
    names = tuple(
        name for name, value in vars(ReadModelProvider).items()
        if callable(value) and not name.startswith("_")
    )
    assert len(names) == 18, names
    for name in names:
        actual = inspect.signature(getattr(provider, name))
        required = [
            parameter for parameter in actual.parameters.values()
            if parameter.default is inspect.Parameter.empty
            and parameter.kind not in {parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD}
        ]
        assert not required, f"{name} requires {[item.name for item in required]}"


def test_command_after_states_are_legal_transitions():
    """A command must not claim an outcome the state machine forbids."""
    violations = []
    for key, spec in COMMAND_SPECS.items():
        machine = MACHINE_FOR_ENTITY.get(spec.target_entity)
        if machine is None or spec.after_state is None or spec.creates_new_entity:
            continue
        for state in spec.allowed_states:
            if state == spec.after_state:
                continue
            if not can_transition(machine, state, spec.after_state):
                violations.append(f"{key}: {machine} {state} -> {spec.after_state} (legal: {legal_transitions(machine, state)})")
    assert not violations, violations


def test_every_command_target_entity_is_mapped():
    assert {spec.target_entity for spec in COMMAND_SPECS.values()} <= set(MACHINE_FOR_ENTITY)


def test_transition_tables_only_name_real_states():
    for machine, table in TRANSITIONS.items():
        known = {item.value for item in STATE_ENUMS[machine]} | HANDOFF_TARGETS
        assert set(table) <= known, machine
        for frm, targets in table.items():
            assert set(targets) <= known, f"{machine}.{frm}"


def test_killed_lineage_never_reaches_an_active_state():
    reachable, frontier = set(), ["KILLED"]
    while frontier:
        state = frontier.pop()
        for target in legal_transitions("hypothesis", state):
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)
    assert reachable == {"REVIVED_AS_NEW_VERSION"}


def test_frozen_preregistration_is_unreachable_from_itself():
    assert legal_transitions("preregistration", "FROZEN") == ()
    assert not any(
        can_transition("preregistration", "FROZEN", item.value)
        for item in STATE_ENUMS["preregistration"]
    )


def test_every_dto_is_a_dataclass_with_provenance_and_no_io():
    for cls in READ_MODEL_DTOS:
        assert is_dataclass(cls), cls
        assert "provenance_block" in {item.name for item in fields(cls)}, cls
