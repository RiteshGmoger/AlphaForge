"""B5's refusal vocabulary as enum members, with the rule each one comes from.

`B5_EXPANDED.md` §6.3 says of the interpretability gate: "Refusal conditions, each producing a
**distinct enum reason**", and §8.3's table maps a family budget's state to a `remedy`. Neither
existed. `ExperimentStatistician.evaluate` returned English sentences — "losing attempts are
missing from the ledger" — and `Refusal` carried `reason_code` and `remedy` as *class defaults*
that no call site ever set, so every refusal in the repository claimed `BUDGET_EXHAUSTED` and
`REQUEST_REAUTHORISATION` no matter what had actually happened.

That is not a cosmetic gap. A sentence cannot be grouped, branched on, or replayed, which is why
B6 has `core/fields/reason_codes.py` and a §40 grep test forbidding free-text codes. B5 is the
part that decides whether evidence may be interpreted at all, and it was the one part whose
refusals a caller could not read. The concrete cost: a *program*-scoped refusal told the operator
to re-authorise the *family*, which cannot clear it — the family in that case still has every
trial it was given.

Both surfaces keep their sentence. The sentence is what a human reads and the code is what a
caller branches on; replacing one with the other would trade a real audience for a hypothetical
one. `InterpretabilityVerdict.reasons` is unchanged and `reason_codes` sits beside it, because two
binding council seats already read `reasons` (`core/runtime/council_plan.py`) and a seat that
stops seeing its input votes `INCOMPLETE_EVIDENCE`.
"""
from __future__ import annotations

from enum import Enum

__all__ = [
    "INTERPRETABILITY_REASON_SENTENCES",
    "InterpretabilityReason",
    "Remedy",
    "RefusalReason",
]


class RefusalReason(str, Enum):
    """Why `BudgetGate.reserve` refused. One member per distinguishable cause.

    `BUDGET_EXHAUSTED` keeps its spelling and stays the *family*-scoped code: it is what §10's
    `BudgetRefused` event has always meant and what `tests/test_budget_gate.py` pins. The others
    are the causes that were previously reported under that name and are not it.
    """

    #: The family's own allocation is spent. `REQUEST_REAUTHORISATION` is the remedy and a named
    #: human is the only one who may grant it (`REAUTHORISE_FAMILY_BUDGET`).
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"

    #: The *program* ceiling binds while the family still has trials. Re-authorising this family
    #: cannot clear it, which is the whole reason this is a separate code: `_reserve_locked` is the
    #: only cross-family bound in the repository, and an operator told to re-authorise a family
    #: that is not the constraint will raise the wrong ceiling and be refused again.
    PROGRAM_BUDGET_EXHAUSTED = "PROGRAM_BUDGET_EXHAUSTED"

    #: §8.3: "`CORRUPT` exists because `available < 0` must be loud. A system that clamps a
    #: negative budget to zero has lost the ability to tell you it was wrong." A remainder below
    #: zero means the ledger and the allocation disagree; more budget would be granted on top of
    #: an arithmetic error, so the remedy is `NONE` and a human clears it.
    BUDGET_STATE_CORRUPT = "BUDGET_STATE_CORRUPT"


class Remedy(str, Enum):
    """§8.3's remedy column. What would actually let the refused work proceed.

    Three values because there are three genuinely different answers, and the default that used to
    be sent for all of them was the one that is wrong for two.
    """

    #: A named human re-authorises the family (§8.3 `EXHAUSTED`).
    REQUEST_REAUTHORISATION = "REQUEST_REAUTHORISATION"

    #: A named human forks the frozen preregistration into a fresh family (§8.3 `CLOSED`).
    FORK_FAMILY = "FORK_FAMILY"

    #: Nothing the caller can do. §8.3 gives `remedy=NONE` to `UNALLOCATED` and to `CORRUPT`, for
    #: opposite reasons: nothing is allocated yet, or what is allocated cannot be trusted.
    NONE = "NONE"


class InterpretabilityReason(str, Enum):
    """§6.3's ten refusal conditions for `ExperimentStatistician`.

    Spelled exactly as §6.3 spells them, so the name in a verdict is the name a reader greps for
    in the specification. Two of them exist only because of §1.4: when a threshold is *unknown*
    the correct answer is `interpretable=False` with a reason that says "unknown", never a default
    that pretends to knowledge — so "we measured too few trials" and "nobody configured the
    minimum" are separate members rather than one.
    """

    #: Fewer recorded trials than the deflated-Sharpe minimum needs.
    TRIALS_BELOW_DSR_MINIMUM = "TRIALS_BELOW_DSR_MINIMUM"

    #: §1.4 — the DSR minimum itself was never configured. Distinct from having too few trials.
    DSR_MINIMUM_UNCONFIGURED = "DSR_MINIMUM_UNCONFIGURED"

    #: Too few aligned observations to partition for CSCV.
    PNL_TOO_SHORT_FOR_CSCV = "PNL_TOO_SHORT_FOR_CSCV"

    #: §1.4 — the PBO threshold is unknown, as opposed to measured and passed.
    PBO_MINIMUM_UNKNOWN = "PBO_MINIMUM_UNKNOWN"

    #: The confirmation window moved. B5's whole reason for existing: an alpha tested against many
    #: test periods with the best one kept is not evidence.
    CONFIRMATION_VARIED = "CONFIRMATION_VARIED"

    #: The ledger is missing losing attempts, so any best-of-N discount is computed from a
    #: numerator without its denominator.
    LOSERS_MISSING = "LOSERS_MISSING"

    #: The family spent more than it was allocated. Reported here as well as by the gate, because
    #: a verdict that reads as interpretable over an over-budget family is the one a reviewer would
    #: otherwise believe.
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"

    #: Attempts sit on an unclassified simulation path, so `by_path` cannot attribute them.
    UNATTRIBUTED_ATTEMPTS_PRESENT = "UNATTRIBUTED_ATTEMPTS_PRESENT"

    #: No per-trial alpha is configured for the family, so FWER cannot be stated.
    ALPHA_UNCONFIGURED = "ALPHA_UNCONFIGURED"

    #: Two ledger sources disagree about the same family's count. Also §10's `LedgerSourcesDisagree`
    #: event; the verdict names it too, because the event is written where the disagreement is
    #: detected and the verdict is what a seat reads.
    LEDGER_SOURCES_DISAGREE = "LEDGER_SOURCES_DISAGREE"


#: The sentence that goes with each code, so the pairing lives in one place rather than at each
#: `append`. `evaluate` writes both: the code for a caller, the sentence for a person. Keyed by the
#: enum so a member added without a sentence is a `KeyError` on the first refusal rather than a
#: verdict with an empty explanation.
INTERPRETABILITY_REASON_SENTENCES: dict[InterpretabilityReason, str] = {
    InterpretabilityReason.TRIALS_BELOW_DSR_MINIMUM: (
        "DSR requires at least two recorded trials and three PnL observations"
    ),
    InterpretabilityReason.DSR_MINIMUM_UNCONFIGURED: (
        "the deflated-Sharpe minimum is not configured, so DSR cannot be judged"
    ),
    InterpretabilityReason.PNL_TOO_SHORT_FOR_CSCV: (
        "PBO/CSCV lacks sufficient aligned strategies or observations"
    ),
    InterpretabilityReason.PBO_MINIMUM_UNKNOWN: (
        "the PBO threshold is unknown, so a PBO figure cannot be called passing"
    ),
    InterpretabilityReason.CONFIRMATION_VARIED: "confirmation period was varied",
    InterpretabilityReason.LOSERS_MISSING: "losing attempts are missing from the ledger",
    InterpretabilityReason.BUDGET_EXHAUSTED: "family exceeded its authorized budget",
    InterpretabilityReason.UNATTRIBUTED_ATTEMPTS_PRESENT: (
        "some attempts sit on an unclassified simulation path"
    ),
    InterpretabilityReason.ALPHA_UNCONFIGURED: (
        "no per-trial alpha is configured for this family, so FWER is unstated"
    ),
    InterpretabilityReason.LEDGER_SOURCES_DISAGREE: (
        "two ledger sources disagree about this family's attempt count"
    ),
}
