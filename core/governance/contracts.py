"""B5 governance commands and its own append-only event vocabulary.

These names are validated on write by ``BudgetGate._emit`` and
``PreregistrationStore._emit``, so the vocabulary is enforced rather than
declarative. It is kept separate from the B2 inventory on purpose: B2's counts
are asserted by its own tests, and widening that tuple would silently change a
frozen contract surface.
"""
from dataclasses import dataclass
from enum import Enum

#: Actors that may never authorise a governance command. I4 requires a human to
#: author the hypothesis and click submit; an automation that can freeze its own
#: preregistration has removed the only thing preregistration is for.
SYSTEM_ACTORS = frozenset(
    {"system", "automation", "agent", "scheduler", "deterministic", "bot", "cron"}
)


class GovernanceCommand(str, Enum):
    FREEZE_PREREGISTRATION = "FREEZE_PREREGISTRATION"
    FORK_PREREGISTRATION = "FORK_PREREGISTRATION"
    REAUTHORISE_FAMILY_BUDGET = "REAUTHORISE_FAMILY_BUDGET"


B5_EVENT_TYPES = (
    "PreregistrationDrafted", "PreregistrationFrozen", "PreregistrationForked",
    "BudgetAllocated", "BudgetConsumed", "BudgetReservationExpired",
    "BudgetRefused", "BudgetExhausted", "ProgramBudgetExhausted",
    "BudgetReauthorised", "BudgetStateCorrupt", "ConfirmationViolationBlocked",
    "InterpretabilityAssessed", "FamilyAdjustmentComputed", "CalibrationSeeded",
    "LedgerSourcesDisagree",
)


def require_human_actor(actor: str | None) -> str:
    """Return a validated human actor identity or refuse."""
    value = str(actor).strip() if actor is not None else ""
    head = value.lower().split(":", 1)[0]
    if not value or value.lower() in SYSTEM_ACTORS or head in SYSTEM_ACTORS:
        raise ValueError("B5 authorization commands require a human actor")
    return value


@dataclass(frozen=True)
class HumanCommand:
    name: GovernanceCommand
    actor: str

    def __post_init__(self) -> None:
        require_human_actor(self.actor)
