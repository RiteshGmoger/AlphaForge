"""Typed B5 programmer-error and abort-path exceptions."""

class GovernanceError(RuntimeError):
    pass

class BudgetExhausted(GovernanceError):
    pass

class PreregistrationFrozen(GovernanceError):
    pass

class PreregistrationNotFrozen(GovernanceError):
    pass

class ConfirmationVaried(GovernanceError):
    pass

class TrialCountIncomplete(GovernanceError):
    pass

class AlphaUnset(GovernanceError):
    pass

class ReauthorisationRequired(GovernanceError):
    pass

class GovernanceNotConfigured(GovernanceError):
    """Raised when work would run with statistical governance switched off.

    Failing here is deliberate: silently proceeding would spend real trials that
    no ledger records, and an uncounted trial cannot be corrected for later.
    """
    pass
