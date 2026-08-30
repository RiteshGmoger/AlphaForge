"""B2 contract exports: types and validation only, no behaviour and no I/O."""

from . import commands as commands
from . import dtos as dtos
from . import events as events
from . import identifiers as identifiers
from . import read_models as read_models
from . import states as states
from .commands import (
    COMMAND_SPECS, COMMANDS, CommandEnvelope, CommandName, CommandSpec, CommandVerdict,
    command_envelope, validate,
)
from .dtos import *  # noqa: F403  — re-exported via dtos.__all__
from .dtos import __all__ as _DTO_ALL
from .events import (
    B6_EVENT_TYPES, B6_OPERATIONAL_EVENT_TYPES, B8_EVENT_TYPES, ALL_EVENT_TYPES,
    BASE_EVENT_TYPES, EVENT_TYPES,
    NEW_EVENT_TYPES, EventEnvelope, apply, replay,
)
from .identifiers import (
    CampaignId, CandidateId, CommandId, EventId, HypothesisId, PacketId, ProgramId,
    canonical, short_fingerprint, stable_hash,
)
from .read_models import PaletteIndex, ReadModelProvider
from .states import *  # noqa: F403  — re-exported via states.__all__
from .states import __all__ as _STATE_ALL

__all__ = [
    "COMMANDS", "COMMAND_SPECS", "CommandEnvelope", "CommandName", "CommandSpec",
    "CommandVerdict", "command_envelope", "validate",
    "BASE_EVENT_TYPES", "EVENT_TYPES", "ALL_EVENT_TYPES", "NEW_EVENT_TYPES",
    "B6_EVENT_TYPES", "B8_EVENT_TYPES",
    "B6_OPERATIONAL_EVENT_TYPES", "EventEnvelope", "apply", "replay",
    "PaletteIndex", "ReadModelProvider",
    "ProgramId", "HypothesisId", "CandidateId", "CampaignId", "PacketId", "EventId", "CommandId",
    "canonical", "stable_hash", "short_fingerprint",
    *_DTO_ALL,
    *_STATE_ALL,
]
