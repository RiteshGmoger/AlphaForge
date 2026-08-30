"""B8's post-submission tracking: six observed states, OS pre-checks, and B5's decay prior.

Import order in this file is shallow-to-deep: `errors` depends on nothing in B8, `contracts`
depends on it plus B1's state and OS-test tuples and the store's `LIFECYCLE_TRANSITIONS`, and the
three working modules depend on `contracts`. Nothing re-exported here imports a provider, an HTTP
client or a clock.

Three things this package can do, and the shape each one takes:

- `observe` turns one platform observation into an appended edge, refusing an edge §8.4 does not
  have and refusing one that names no evidence. `build_timeline` keeps every repeat, so E-37's
  double decommission/reinstate is four rows and reads as four.
- `build_battery` pre-checks B1's six mandatory OS tests and calls them pre-checks. Two of the six
  are always `NotEvaluated` because nothing local measures them, and the report has no `passed`.
- `compare` measures OS decay against B5's empirical prior and reports *no comparison* when the
  prior is absent, rather than a number with a source that does not exist.

**The rule this package exists to hold is one sentence from §8.4:** "A state is only entered on
**observed evidence**. An alpha whose status has not been read is `UNKNOWN`, not 'presumably
`ACTIVE`'. Time passing is not an observation." `LifecycleState.UNKNOWN` is therefore a member and
an answer, `staleness_note` returns text rather than a state, and there is no function anywhere
here that takes a duration and returns a lifecycle state.

`tracking_ledger` is the only module in this package that writes, and it is deliberately **not**
re-exported, following `submission_ledger`, `gate_ledger`, `council_ledger`, `decision_journal`,
`sweep_ledger` and `strategy_ledger`. `from core.tracking import record_observation` raises
`ImportError` on purpose: a caller that appends a lifecycle row imports
`core.tracking.tracking_ledger` and says so in its import line, where a reviewer can see it.
"""

from __future__ import annotations

from .contracts import (
    DECAY_CITATION,
    DECOMMISSION_CAUSES,
    LIFECYCLE_CITATION,
    MANDATORY_OS_TESTS,
    OPTIONAL_OS_TESTS,
    OS_BATTERY_CITATION,
    OS_MEMORY_LIMIT_GB,
    UNOBSERVABLE_OS_TESTS,
    DecayComparison,
    EvidenceKind,
    LifecycleState,
    OSBatteryReport,
    OSPreCheck,
    Timeline,
    Transition,
)
from .decay import compare, observed_ratio, percentile_of, prior_note, require_comparison
from .errors import (
    DecayPriorMissing,
    OSResultNotLocal,
    TrackingError,
    TransitionIllegal,
    TransitionUnobserved,
)
from .os_battery import (
    build_battery,
    precheck_correlation,
    precheck_is_sharpe,
    precheck_memory,
    precheck_unobservable,
    precheck_weight,
    refuse_an_os_result,
)
from .post_submission import (
    build_timeline,
    concentration_argument,
    decommission_note,
    is_legal,
    legal_transitions,
    observe,
    remaining_path,
    staleness_note,
    state_of,
)

__all__ = [
    "DECAY_CITATION",
    "DECOMMISSION_CAUSES",
    "LIFECYCLE_CITATION",
    "MANDATORY_OS_TESTS",
    "OPTIONAL_OS_TESTS",
    "OS_BATTERY_CITATION",
    "OS_MEMORY_LIMIT_GB",
    "UNOBSERVABLE_OS_TESTS",
    "DecayComparison",
    "DecayPriorMissing",
    "EvidenceKind",
    "LifecycleState",
    "OSBatteryReport",
    "OSPreCheck",
    "OSResultNotLocal",
    "Timeline",
    "TrackingError",
    "Transition",
    "TransitionIllegal",
    "TransitionUnobserved",
    "build_battery",
    "build_timeline",
    "compare",
    "concentration_argument",
    "decommission_note",
    "is_legal",
    "legal_transitions",
    "observe",
    "observed_ratio",
    "percentile_of",
    "precheck_correlation",
    "precheck_is_sharpe",
    "precheck_memory",
    "precheck_unobservable",
    "precheck_weight",
    "prior_note",
    "refuse_an_os_result",
    "remaining_path",
    "require_comparison",
    "staleness_note",
    "state_of",
]
