"""B8's gate chain, IS-status ladder, remedy router and the third state.

Import order in this file is deliberate and shallow-to-deep: `not_evaluated` and `errors`
depend on nothing in B8, `contracts` depends on those two plus B0/B1/B2's tables, and the
evaluators depend on `contracts`. Nothing in this package imports the model chain, a
provider, a clock or an HTTP client — §3.2 lists five of these modules on its purity list
and test 130 walks the transitive imports of `remedy_router` to prove it.

The package deliberately does **not** re-export a `submit`, an `approve` or anything that
acts. §9's closing line — "There is no `submit()` in B8. Not disabled, not gated, not
behind a flag. Absent." — is a property of what these modules contain, and the cheapest
way to keep it true is to have nothing to remove.

`gate_ledger` lives in this package and is deliberately **not** re-exported here. It is the
only module under `core/gates/` that writes, and keeping it off the package surface means
`from core.gates import *` stays pure by construction: a caller that wants to persist a chain
imports `core.gates.gate_ledger` and says so in its import line, where a reviewer can see it.
"""

from __future__ import annotations

from .contracts import (
    GATE_ORDER,
    LADDER_GRADE_LABELS,
    LADDER_NAMES,
    LADDER_REMEDIES,
    Evidence,
    GateChainResult,
    GateEval,
    GateName,
    GateVerdict,
    LadderFailure,
    LadderReport,
    LadderStep,
    LadderVerdict,
    Metrics,
    Remedy,
    RobustnessCheck,
    RobustnessReport,
    SubUniverseAgreement,
    SubUniverseResult,
    WeightVerdict,
    band_for,
    grade_label,
    ladder_condition,
    ladder_name,
    ladder_remedy,
)
from .engine import (
    MINIMUM_TRIALS_FOR_DEFLATION,
    PBO_REJECT_ABOVE,
    GateChain,
    evaluate_gates,
    gate_input_hash,
)
from .errors import (
    GateError,
    GateOrderViolation,
    LadderStepUnknown,
    MetricNotANumber,
    PreregRequired,
    RemedyUnmapped,
)
from .is_ladder import condition_active, evaluate_ladder, graded_requirements
from .not_evaluated import (
    INSUFFICIENT_TRIALS,
    NOT_EVALUATED,
    NotEvaluated,
    NotEvaluatedIsNotABool,
    NotEvaluatedIsNotOrdered,
    insufficient_trials,
    is_not_evaluated,
    not_evaluated,
)
from .remedy_router import REMEDY_TABLE, route, route_remedy, route_report
from .robustness import evaluate_robustness, rank_sharpe_check, superuniverse_check
from .subuniverse import compute_subuniverse, known_ratio

__all__ = [
    "GATE_ORDER",
    "INSUFFICIENT_TRIALS",
    "LADDER_GRADE_LABELS",
    "LADDER_NAMES",
    "LADDER_REMEDIES",
    "MINIMUM_TRIALS_FOR_DEFLATION",
    "NOT_EVALUATED",
    "PBO_REJECT_ABOVE",
    "REMEDY_TABLE",
    "Evidence",
    "GateChain",
    "GateChainResult",
    "GateError",
    "GateEval",
    "GateName",
    "GateOrderViolation",
    "GateVerdict",
    "LadderFailure",
    "LadderReport",
    "LadderStep",
    "LadderStepUnknown",
    "LadderVerdict",
    "MetricNotANumber",
    "Metrics",
    "NotEvaluated",
    "NotEvaluatedIsNotABool",
    "NotEvaluatedIsNotOrdered",
    "PreregRequired",
    "Remedy",
    "RemedyUnmapped",
    "RobustnessCheck",
    "RobustnessReport",
    "SubUniverseAgreement",
    "SubUniverseResult",
    "WeightVerdict",
    "band_for",
    "compute_subuniverse",
    "condition_active",
    "evaluate_gates",
    "evaluate_ladder",
    "evaluate_robustness",
    "gate_input_hash",
    "grade_label",
    "graded_requirements",
    "insufficient_trials",
    "is_not_evaluated",
    "known_ratio",
    "ladder_condition",
    "ladder_name",
    "ladder_remedy",
    "not_evaluated",
    "rank_sharpe_check",
    "route",
    "route_remedy",
    "route_report",
    "superuniverse_check",
]
