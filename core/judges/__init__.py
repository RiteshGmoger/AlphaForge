"""B8's judges: the severity hierarchy, the trial and hypothesis judges, and the journal.

The package is deliberately split so the deterministic half imports nothing from the model
half. `severity.py` is on §3.2's purity list and can be imported with the model chain
poisoned out of `sys.modules`; the judges that consult a model live beside it and depend on
it, never the reverse.

Everything re-exported here is pure: the severity hierarchy, the decision contracts, the two
judges and the refusals. None of them opens a database, reads a clock or reaches a provider, so
§3.2's "importable with the model chain poisoned out of `sys.modules`" holds for the whole surface.

`decision_journal` is **not** re-exported, and the omission is the same one `core/council` makes
about `council_ledger`: it is the only module in this package that writes to a store, and a caller
that persists a decision names it in its own import line, where a reviewer sees it. `from
..judges import decide` would put a writer one autocomplete away from every judge.
"""

from __future__ import annotations

from .contracts import (
    ACTIONS,
    CONSERVATISM,
    FORWARD_ACTIONS,
    TRIAL_VERDICTS,
    Decision,
    HypothesisAction,
    HypothesisDecision,
    TrialJudgement,
    TrialVerdict,
    decision_id,
    more_conservative,
)
from .errors import (
    CannotOverrideDeterministic,
    DecisionUnjournalled,
    JudgeError,
    SignalUnclassified,
    VerdictNotAveraged,
)
from .hypothesis_judge import (
    CANDIDATES_PER_VERSION,
    MINIMUM_TRIALS_FOR_CONFIRMATION,
    ROUNDS_WITHOUT_REAUTHORISATION,
    HypothesisHistory,
    hypothesis_decision,
    judge_hypothesis,
)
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
from .trial_judge import (
    ARBITRATION_STATUSES,
    Arbitration,
    arbitration_verdict,
    combine_verdicts,
    judge_trial,
    trial_decision,
    trial_verdict,
)

__all__ = [
    "ACTIONS",
    "ALERT_SEVERITY_MAP",
    "ARBITRATION_STATUSES",
    "Arbitration",
    "CANDIDATES_PER_VERSION",
    "CONSERVATISM",
    "CannotOverrideDeterministic",
    "Decision",
    "DecisionUnjournalled",
    "FORWARD_ACTIONS",
    "HypothesisAction",
    "HypothesisDecision",
    "HypothesisHistory",
    "JudgeError",
    "MINIMUM_TRIALS_FOR_CONFIRMATION",
    "NEVER_RATE_LIMITED",
    "ROUNDS_WITHOUT_REAUTHORISATION",
    "SEVERITY_RANK",
    "SEVERITY_RULES",
    "Severity",
    "Signal",
    "SignalUnclassified",
    "TRIAL_VERDICTS",
    "ThresholdSource",
    "TrialJudgement",
    "TrialVerdict",
    "VerdictNotAveraged",
    "alert_severity",
    "arbitration_verdict",
    "classify_severity",
    "combine_verdicts",
    "decision_id",
    "hypothesis_decision",
    "judge_hypothesis",
    "judge_trial",
    "more_conservative",
    "severity_for",
    "trial_decision",
    "trial_verdict",
    "worst",
]
