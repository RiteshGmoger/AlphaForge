"""AlphaForge Part 1 UI foundation.

This package is intentionally fixture-backed.  It defines the UI contracts and
shell without connecting to the control plane, WorldQuant, SQLite, or model
providers.
"""

from .contracts import (
    GlobalState,
    ControlTowerDTO,
    HypothesisWorkspaceDTO,
    SimulationCampaignDTO,
    QuartermasterDTO,
    EvidencePacketDTO,
    CouncilDTO,
    SubmissionBoardDTO,
    ExperimentGraphDTO,
    ResearchFrontierDTO,
    PyramidStrategyDTO,
    ProviderHealthDTO,
    FailureIntelligenceDTO,
    SystemHealthDTO,
    AuditLogDTO,
    ChatReadModelDTO,
    DatasetFieldDTO, DatasetFunnelDTO, AlphaPortfolioDTO, ComplianceDTO,
    EventEnvelope,
    CommandEnvelope,
    EVENT_TYPES,
)
from .fixtures import FixtureReadModelProvider, FixtureEventEmitter
from .provider_adapter import LiveReadModelProvider
from .shell import AlphaForgeShell, ROUTES

__all__ = [
    "GlobalState", "ControlTowerDTO", "HypothesisWorkspaceDTO",
    "SimulationCampaignDTO", "QuartermasterDTO", "EvidencePacketDTO",
    "CouncilDTO", "SubmissionBoardDTO", "EventEnvelope", "CommandEnvelope",
    "ExperimentGraphDTO", "ResearchFrontierDTO", "PyramidStrategyDTO",
    "ProviderHealthDTO", "FailureIntelligenceDTO", "SystemHealthDTO",
    "AuditLogDTO", "ChatReadModelDTO", "DatasetFieldDTO", "DatasetFunnelDTO", "AlphaPortfolioDTO", "ComplianceDTO",
    "EVENT_TYPES", "FixtureReadModelProvider", "FixtureEventEmitter", "LiveReadModelProvider",
    "AlphaForgeShell", "ROUTES",
]
