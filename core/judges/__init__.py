"""B8's judges: the severity hierarchy, the trial and hypothesis judges, and the journal.

The package is deliberately split so the deterministic half imports nothing from the model
half. `severity.py` is on §3.2's purity list and can be imported with the model chain
poisoned out of `sys.modules`; the judges that consult a model live beside it and depend on
it, never the reverse.

`__init__` re-exports only the pure surface for now. The model-facing judges register
themselves here as they land, so an importer of this package never acquires a provider
dependency by accident (A-6).
"""

from __future__ import annotations

from .severity import (
    ALERT_SEVERITY_MAP,
    NEVER_RATE_LIMITED,
    SEVERITY_RANK,
    SEVERITY_RULES,
    Severity,
    Signal,
    ThresholdSource,
    alert_severity,
    classify_severity,
    severity_for,
    worst,
)

__all__ = [
    "ALERT_SEVERITY_MAP",
    "NEVER_RATE_LIMITED",
    "SEVERITY_RANK",
    "SEVERITY_RULES",
    "Severity",
    "Signal",
    "ThresholdSource",
    "alert_severity",
    "classify_severity",
    "severity_for",
    "worst",
]
