"""B5 statistical governance: preregistration, budgets, and evidence integrity."""

from .attempt_ledger import (
    BASE_LOSER_OUTCOMES,
    LOCAL_PATHS,
    LOSER_OUTCOMES,
    REMOTE_CHILD_LOSER_OUTCOMES,
    REMOTE_PATHS,
    UNRESOLVED_OUTCOMES,
    Attempt,
    AttemptLedger,
    TrialCount,
    classify_path,
)
from .budget_reservation import BudgetGate, BudgetState, ProgramBudgetState, Refusal, Reservation
from .calibration_seed import (
    CalibrationPrior,
    Distribution,
    RealAlphaRecord,
    annual_sharpe_decay,
    empirical_os_is_ratio,
    parse_real_alphas,
    seed_calibration,
    untrusted_seed_packet,
)
from .confirmation_firewall import ConfirmationFirewall, ConfirmationViolation
from .contracts import (
    B5_EVENT_TYPES,
    SYSTEM_ACTORS,
    GovernanceCommand,
    HumanCommand,
    require_human_actor,
)
from .errors import (
    AlphaUnset,
    BudgetExhausted,
    ConfirmationVaried,
    GovernanceError,
    GovernanceNotConfigured,
    PreregistrationFrozen,
    PreregistrationNotFrozen,
    ReauthorisationRequired,
    TrialCountIncomplete,
)
from .experiment_statistician import (
    ExperimentStatistician,
    InterpretabilityVerdict,
    independent_evidence_checks,
)
from .family_historian import FamilyAdjustment, FamilyHistorian, empirical_decay
from .labels import EvidenceLabel, validate_label
from .preregistration import FROZEN_FIELDS, PreregistrationRecord, PreregistrationStore
from .reason_codes import (
    INTERPRETABILITY_REASON_SENTENCES,
    InterpretabilityReason,
    RefusalReason,
    Remedy,
)

__all__ = [
    "Attempt", "AttemptLedger", "TrialCount", "classify_path",
    "LOSER_OUTCOMES", "REMOTE_PATHS", "LOCAL_PATHS",
    "BASE_LOSER_OUTCOMES", "REMOTE_CHILD_LOSER_OUTCOMES", "UNRESOLVED_OUTCOMES",
    "BudgetGate", "BudgetState", "ProgramBudgetState", "Refusal", "Reservation",
    "CalibrationPrior", "Distribution", "RealAlphaRecord", "annual_sharpe_decay",
    "empirical_os_is_ratio", "parse_real_alphas", "seed_calibration",
    "untrusted_seed_packet",
    "ConfirmationFirewall", "ConfirmationViolation",
    "ExperimentStatistician", "InterpretabilityVerdict", "independent_evidence_checks",
    "FamilyAdjustment", "FamilyHistorian", "empirical_decay",
    "EvidenceLabel", "validate_label",
    "InterpretabilityReason", "RefusalReason", "Remedy",
    "INTERPRETABILITY_REASON_SENTENCES",
    "FROZEN_FIELDS", "PreregistrationRecord", "PreregistrationStore",
    "B5_EVENT_TYPES", "SYSTEM_ACTORS", "GovernanceCommand", "HumanCommand",
    "require_human_actor",
    "GovernanceError", "GovernanceNotConfigured", "BudgetExhausted",
    "PreregistrationFrozen", "PreregistrationNotFrozen", "ConfirmationVaried",
    "TrialCountIncomplete", "AlphaUnset", "ReauthorisationRequired",
]
