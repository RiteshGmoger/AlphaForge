from dataclasses import fields

import pytest

from core.contracts.dtos import (
    Availability,
    CrowdingRef,
    DTO,
    EvidencePacketDTO,
    QuotaCost,
    RECORD_SET_NAMES,
    SimulationCampaignDTO,
    SimulationPath,
    SubmissionBoardDTO,
    WeightVerdict,
)
from core.contracts.read_models import ReadModelProvider
from gui.alphaforge_ui import contracts as ui
from gui.alphaforge_ui.fixtures import FixtureReadModelProvider


DTO_NAMES = (
    "ControlTowerDTO", "HypothesisWorkspaceDTO", "SimulationCampaignDTO", "QuartermasterDTO",
    "EvidencePacketDTO", "CouncilDTO", "SubmissionBoardDTO", "DatasetFunnelDTO", "AlphaPortfolioDTO",
    "ComplianceDTO", "ExperimentGraphDTO", "ResearchFrontierDTO", "PyramidStrategyDTO",
    "ProviderHealthDTO", "FailureIntelligenceDTO", "SystemHealthDTO", "AuditLogDTO", "ChatReadModelDTO",
)


def _field_names(cls):
    return {item.name for item in fields(cls)}


def test_backend_dtos_cover_every_ui_dto_field_and_have_provenance():
    import core.contracts.dtos as backend

    for name in DTO_NAMES:
        assert _field_names(getattr(ui, name)) <= _field_names(getattr(backend, name)), name
        assert "provenance_block" in _field_names(getattr(backend, name)), name


def test_fixture_provider_satisfies_backend_protocol():
    assert isinstance(FixtureReadModelProvider(), ReadModelProvider)


@pytest.mark.parametrize("name", DTO_NAMES)
def test_backend_dto_round_trip_is_lossless(name):
    import core.contracts.dtos as backend

    cls = getattr(backend, name)
    value = cls()
    assert cls.from_dict(value.to_dict()).to_dict() == value.to_dict()


def test_brainlabs_local_evidence_is_unknown_cost_and_not_promotable():
    packet = EvidencePacketDTO(simulation_path=SimulationPath.BRAINLABS_LOCAL, quota_cost=QuotaCost.UNKNOWN, promotion_eligible=True)
    assert packet.quota_cost is QuotaCost.UNKNOWN
    assert packet.promotion_eligible is False
    with pytest.raises(ValueError):
        EvidencePacketDTO(simulation_path=SimulationPath.BRAINLABS_LOCAL, quota_cost=QuotaCost.NONE)
    with pytest.raises(ValueError):
        SimulationCampaignDTO(simulation_path=SimulationPath.BRAINLABS_LOCAL, quota_cost=QuotaCost.NONE)


def test_weight_band_and_record_sets_are_explicit():
    board = SubmissionBoardDTO(weight_observed=0.09)
    assert board.weight_limit_is_submission == 0.10
    assert board.weight_limit_os_mandatory == 0.08
    assert board.weight_verdict is WeightVerdict.WARN_OS
    assert len(EvidencePacketDTO().record_sets) == 19
    assert set(item.name for item in EvidencePacketDTO().record_sets) == set(RECORD_SET_NAMES)


def test_evidence_and_crowding_invariants_are_structural():
    with pytest.raises(ValueError):
        EvidencePacketDTO(correlation_basis="cumulative")
    with pytest.raises(ValueError):
        CrowdingRef(region="USA", delay=1, universe="")
    with pytest.raises(ValueError):
        CrowdingRef(region="USA", delay=1.0, universe="TOP500")
    assert Availability.UNKNOWN != Availability.ABSENT
