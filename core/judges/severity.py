"""§5.7/§9.2 — the severity hierarchy. Deterministic, orderable, and model-free.

Two design constraints shape everything here.

**A model may not move a severity.** §4.2 allows `judge_ai.py` a new severity *entry
point* but not a new severity *hierarchy*, and §3.1 forbids a model overriding a
deterministic verdict. So the mapping from signals to a level is a table and a ``max``,
both in this file, both testable without a provider. A model's contribution is at most a
sentence of explanation attached to a level it did not choose.

**The order is total and explicit.** `Severity` is compared through an integer rank rather
than through member order, because "worst wins" is the reduction used in five places
(sentinel report, gate chain, council quorum, alerts, the UI badge) and an implicit
ordering that depends on declaration order is one refactor away from inverting.

`NotEvaluated` is **not** a severity. A check that never ran has no severity — it has an
absence — and giving it one would place it somewhere in this order, which is the mistake
`core/gates/not_evaluated.py` refuses by raising on ``<``. Signals with no measurement are
carried with ``threshold_source=UNMEASURED`` so a reader can tell "we measured this and it
is fine" from "we have no way to measure this yet" (§0.2).

Pure: no clock, no network, no provider, no randomness, no model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Mapping

__all__ = [
    "ALERT_SEVERITY_MAP",
    "NEVER_RATE_LIMITED",
    "SEVERITY_RANK",
    "Severity",
    "Signal",
    "ThresholdSource",
    "alert_severity",
    "classify_severity",
    "worst",
]


class Severity(str, Enum):
    """§6.5's five levels.

    `CLEAR` is a level and not the absence of one: "we looked and found nothing" is a
    finding a human can act on, and an empty report is indistinguishable from a sweeper
    that never ran.

    `ELEVATED` sits between `SEVERE` and `ROUTINE` for the case B8 hits constantly — a
    threshold that is `UNMEASURED`, where the measurement is plausible but nobody has
    confirmed the bound. Collapsing it into `SEVERE` would train an operator to ignore
    `SEVERE`, which is the failure mode that makes a monitoring system worse than none.
    """

    FATAL = "FATAL"
    SEVERE = "SEVERE"
    ELEVATED = "ELEVATED"
    ROUTINE = "ROUTINE"
    CLEAR = "CLEAR"


#: Explicit ranks, worst highest. Declared as data so a test can assert the whole order in
#: one comparison instead of trusting five pairwise ones.
SEVERITY_RANK: Mapping[Severity, int] = {
    Severity.CLEAR: 0,
    Severity.ROUTINE: 1,
    Severity.ELEVATED: 2,
    Severity.SEVERE: 3,
    Severity.FATAL: 4,
}


class ThresholdSource(str, Enum):
    """Where the number a finding was compared against came from (§6.5).

    This field is the honest half of the Sentinel. Most of B8's operational thresholds are
    `UNMEASURED` — §1.4's U-2 says the per-gateway request rate is unknown and must not be
    probed — and a finding that hid that would present a guess with the authority of a
    measurement.
    """

    MEASURED = "MEASURED"
    UNMEASURED = "UNMEASURED"
    POLICY = "POLICY"


@dataclass(frozen=True)
class Signal:
    """One observation offered to the classifier.

    ``severity`` is the level this *kind* of signal carries, from `SEVERITY_RULES` or from
    the caller that measured it. The classifier reduces; it does not re-derive, because a
    second derivation of the same level is a second place for the two to disagree.
    """

    kind: str
    severity: Severity
    detail: str = ""
    measured: float | None = None
    threshold: float | None = None
    threshold_source: ThresholdSource = ThresholdSource.POLICY
    target: str | None = None
    context: Mapping[str, str] = field(default_factory=dict)


#: B8's own severity policy for the signal kinds it raises, with the reason each level was
#: chosen. `POLICY` throughout: these are not platform facts, they are this system's view
#: of its own health, and labelling them `MEASURED` would be a false citation.
SEVERITY_RULES: Mapping[str, Severity] = {
    # Determinism drift means the platform's mandatory `Bias`/`Checkpoint` tests would
    # fail, so every downstream verdict is about a run that cannot be reproduced (I6).
    "DETERMINISM_DRIFT": Severity.FATAL,
    # A credential in a surface is I7 broken. Nothing else in the system matters until it
    # is out, and §4.2 forbids rate-limiting a FATAL away.
    "CREDENTIAL_LEAK": Severity.FATAL,
    # A write reachable from the Sentinel breaks the read-only guarantee §40.2 check C
    # asserts; the monitor could then be the cause of what it reports.
    "SENTINEL_WRITE_REACHABLE": Severity.FATAL,
    # DSR at or below zero says the family's edge does not survive its own trial count.
    "DSR_NON_POSITIVE": Severity.SEVERE,
    # An `UNKNOWN` external state that has aged past its window (D-5). B7 has no expiry,
    # so age is the only signal that separates "still resolving" from "stranded".
    "UNKNOWN_STATE_AGED": Severity.SEVERE,
    # Progress timestamps stopped moving. Measured on timestamps, never on queue state,
    # because D-1 means queue state can be wrong without anything noticing.
    "PROGRESS_STALLED": Severity.SEVERE,
    "STORAGE_EXHAUSTED": Severity.SEVERE,
    # A replay that reproduces different read models means `apply` is impure, which means every
    # historical number this system has shown is unreliable — F-31 and E-46 both say `FATAL`, and
    # §24 step 7 blocks command enabling on it. It sat at `SEVERE` until B8's read models were
    # built, which would have let §4.2's rate limiter dedupe away the one finding that invalidates
    # every screen at once.
    "REPLAY_MISMATCH": Severity.FATAL,
    "PBO_ABOVE_HALF": Severity.ELEVATED,
    "APPROVAL_INVALIDATED": Severity.ELEVATED,
    "RATE_LIMIT_PRESSURE": Severity.ELEVATED,
    "PROVIDER_UNAVAILABLE": Severity.ELEVATED,
    "READ_MODEL_STALE": Severity.ROUTINE,
    "KEY_COOLED_DOWN": Severity.ROUTINE,
    "BASELINE_SET": Severity.ROUTINE,
}

#: Kinds that `alert_system.py` may never suppress, dedupe away or rate-limit (§4.2).
NEVER_RATE_LIMITED: frozenset[str] = frozenset(
    kind for kind, level in SEVERITY_RULES.items() if level is Severity.FATAL
)

#: The seam onto the pre-existing alert vocabulary (`core/alerts/alert_system.py` uses
#: ``info``/``warning``/``critical``). Mapped rather than unified: rewriting the older
#: vocabulary would touch a module §4.1 wants unchanged, and three levels cannot represent
#: five without losing the `ELEVATED`/`SEVERE` distinction that the extra levels exist for.
ALERT_SEVERITY_MAP: Mapping[Severity, str] = {
    Severity.FATAL: "critical",
    Severity.SEVERE: "critical",
    Severity.ELEVATED: "warning",
    Severity.ROUTINE: "info",
    Severity.CLEAR: "info",
}


def alert_severity(severity: Severity) -> str:
    """The older module's word for ``severity``. Lossy downward, never upward."""
    return ALERT_SEVERITY_MAP[Severity(severity)]


def worst(levels: Iterable[Severity]) -> Severity:
    """The highest-ranked level, or `CLEAR` when there are none.

    `CLEAR` for an empty input is safe *here* and only here: this function reduces levels
    that have already been decided. It is not a default for an unmeasured check — that is
    a `NotEvaluated`, which never reaches this function because it is not a `Severity`.
    """
    ranked = [Severity(level) for level in levels]
    if not ranked:
        return Severity.CLEAR
    return max(ranked, key=lambda level: SEVERITY_RANK[level])


def classify_severity(signals: Iterable[Signal | Mapping[str, object] | str]) -> Severity:
    """§9.2's entry point: worst-wins over ``signals`` (E-8, E-9).

    Accepts a `Signal`, a mapping with ``kind``/``severity``, or a bare kind string, so a
    caller that has only a kind cannot be tempted to invent a level to satisfy the type.
    An unknown kind is `ELEVATED` rather than `ROUTINE`: something raised a signal this
    module does not recognise, and the safe reading of an unrecognised alarm is that it
    might matter.
    """
    levels: list[Severity] = []
    for signal in signals:
        if isinstance(signal, Signal):
            levels.append(signal.severity)
        elif isinstance(signal, str):
            levels.append(SEVERITY_RULES.get(signal, Severity.ELEVATED))
        elif isinstance(signal, Mapping):
            explicit = signal.get("severity")
            if explicit is not None:
                levels.append(Severity(explicit))
            else:
                kind = str(signal.get("kind", ""))
                levels.append(SEVERITY_RULES.get(kind, Severity.ELEVATED))
        else:  # pragma: no cover - a caller passing something else is a bug, not a state
            raise TypeError(f"cannot classify {type(signal).__name__}")
    return worst(levels)


def severity_for(kind: str) -> Severity:
    """B8's policy level for a signal ``kind``. `ELEVATED` for anything unrecognised."""
    return SEVERITY_RULES.get(str(kind), Severity.ELEVATED)
