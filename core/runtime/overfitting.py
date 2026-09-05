"""The multiple-testing correction, computed from what a run already stored.

`core.runtime.controller._gates` passed `deflated_sharpe=None` and
`probability_of_backtest_overfitting=None` on every run, so `core.gates.engine._g2` reported
`NOT_EVALUATED` with "DSR not computable" on every run — while, on the same run, the binding
`experiment_statistician` seat read the packet's own `sample_count` and reported
`dsr_computable=True`. Two parts of one run disagreed about whether the same statistic was
computable, and the part that said no was the part that decided the verdict.

The disagreement was right about the data and wrong about the wiring. Everything the Deflated
Sharpe needs is already on the automated path:

* the **Sharpe** — `metrics_adapter.metrics_from_packet` maps it from the platform's own
  whole-period `yearly-stats` row;
* the **daily PnL series** — `core.evidence.correlation_basis.as_fact` writes every observation
  into ``facts["daily_pnl"]`` of every packet, dates included;
* the **comparable trial count** — `metrics_adapter.trial_count_for` reads B5's own consumed
  total, and `_gates` already computes it to hand to `evaluate_gates`.

So :func:`deflate` computes it. It reads the Sharpe through the same declared adapter the gate
ladder reads, because the number being deflated has to *be* the number being graded; a second
route to "the Sharpe" is a second answer, and the two would drift.

**The PBO is a different question and this module does not answer it.** `PBOCalculator.calculate`
is equally pure and equally callable, and the reason nothing calls it is not the arithmetic:

* CSCV's statistic is a property of the *set* of configurations selection ran over, and which set
  that is — this round's variants, or the family's whole history — is a research decision nobody
  in this repository has made;
* at two strategies the statistic is three-valued. Measured, on two eight-observation series at
  the declared partition count: two identical series give ``pbo=1.0`` on logits of exactly ``0.0``
  (the test is ``logit <= 0``, so a tie counts as overfit), and two different ones gave ``1.0``
  as well. `engine.PBO_REJECT_ABOVE` is ``0.5``, so either would have failed G2 outright.

A statistic that fails a candidate on a tie between two variants is not a correction, so
:func:`cscv_readiness` measures the three preconditions and names the one that is missing —
`OVERFITTING_REASONS` instead of a bare "PBO not computable" — and leaves the figure `None`.
Choosing the comparison set and the partition count is `docs/REVIEW_PASSES.md` RQ-3, open for a
human.

Pure: no clock, no network, no provider, no randomness, no model, no store. Every entry point
takes packets and returns a measurement or a reason code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from ..defender.dsr_calculator import DSRCalculator
from ..evidence.correlation_basis import SERIES_FACT_KEY, correlation_input
from ..simulation.errors import CorrelationBasisError, MalformedResponse

__all__ = [
    "MINIMUM_CSCV_STRATEGIES",
    "MINIMUM_DSR_OBSERVATIONS",
    "OVERFITTING_REASONS",
    "PBO_PARTITION_COUNT",
    "REASON_SENTENCES",
    "WARNING_PREFIX",
    "CSCVReadiness",
    "DeflationMeasurement",
    "cscv_readiness",
    "daily_series",
    "deflate",
]

#: What `DSRCalculator.calculate` itself refuses below — ``"at least 3 PnL observations are
#: required"`` — and the same figure `ExperimentStatistician.evaluate` tests
#: ``pnl_observation_count`` against for `dsr_computable`. Declared here so the two readings of
#: one threshold are one number, and asserted equal to the calculator's own refusal by test.
MINIMUM_DSR_OBSERVATIONS = 3

#: The CSCV partition count this repository declares. `ExperimentStatistician.__init__` and
#: `research_pipeline.build_defender` both default to ``2``, and `PBOCalculator` refuses anything
#: odd or below two. Not re-chosen here: a second default would be a second policy.
PBO_PARTITION_COUNT = 2

#: `PBOCalculator.calculate`'s own floor — ``"CSCV requires at least two candidate strategies"``.
MINIMUM_CSCV_STRATEGIES = 2

#: Every reason a figure comes back `None`, as a closed set. Same move as
#: `metrics_adapter.ADAPTER_REASONS` and for the same reason: "it is `NOT_EVALUATED`" is not
#: something a controller or a human can act on, and these eight call for different next steps.
OVERFITTING_REASONS: tuple[str, ...] = (
    "NO_DAILY_PNL",  # the packet carries no daily_pnl fact at all
    "BASIS_NOT_DAILY",  # the series is cumulative, or its basis was never recorded (§9.8)
    "DAILY_PNL_MALFORMED",  # the fact is not the shape correlation_basis.as_fact writes
    "NON_FINITE_OBSERVATION",  # a NaN or an infinity in the series
    "SHARPE_NOT_MAPPED",  # no whole-period Sharpe to deflate; see metrics_adapter
    "TOO_FEW_OBSERVATIONS",  # fewer than MINIMUM_DSR_OBSERVATIONS
    "ZERO_VARIANCE",  # a flat series; the DSR divides by its own standard error
    "DSR_ARITHMETIC_REFUSED",  # the calculator refused these moments; its message is carried
    "TOO_FEW_CANDIDATES",  # fewer than MINIMUM_CSCV_STRATEGIES series to compare
    "NO_ALIGNED_DATES",  # the candidates share no common observation date
    "PNL_TOO_SHORT_FOR_CSCV",  # aligned count under 2×p, or not divisible by p
)

#: Prefix for the sentence a measurement contributes to `Evidence.warnings`. `gate_input_hash`
#: digests the whole `Evidence`, so a verdict reached without a DSR and one reached with it get
#: different hashes even when both reduce to `NOT_EVALUATED` — which is the point: the two are
#: different states of knowledge and must not be confusable later.
WARNING_PREFIX = "overfitting"

#: The sentence each reason contributes. Written for the human who reads a candidate report, so
#: each one names the missing input rather than restating the code.
REASON_SENTENCES: Mapping[str, str] = {
    "NO_DAILY_PNL": "the packet carries no daily PnL series, so no Sharpe can be deflated",
    "BASIS_NOT_DAILY": (
        "the packet's PnL series is not on the daily-pnl basis, and a cumulative series carries a"
        " trend that makes every figure computed from it wrong in a predictable direction (§9.8)"
    ),
    "DAILY_PNL_MALFORMED": "the packet's daily PnL fact is not a dated series",
    "NON_FINITE_OBSERVATION": "the daily PnL series contains a non-finite observation",
    "SHARPE_NOT_MAPPED": "no whole-period Sharpe was mapped from the platform's yearly-stats",
    "TOO_FEW_OBSERVATIONS": (
        f"fewer than {MINIMUM_DSR_OBSERVATIONS} daily PnL observations, which is below the"
        " Deflated Sharpe's own minimum"
    ),
    "ZERO_VARIANCE": "the daily PnL series has no variance, so its Sharpe has no standard error",
    "DSR_ARITHMETIC_REFUSED": "the Deflated Sharpe calculator refused these moments",
    "TOO_FEW_CANDIDATES": (
        f"fewer than {MINIMUM_CSCV_STRATEGIES} candidates carry a daily PnL series, and CSCV"
        " compares configurations against each other"
    ),
    "NO_ALIGNED_DATES": "the candidates share no common observation date, so CSCV cannot align them",
    "PNL_TOO_SHORT_FOR_CSCV": (
        f"the aligned observation count does not partition into {PBO_PARTITION_COUNT} equal"
        " CSCV blocks of at least two"
    ),
}


@dataclass(frozen=True, slots=True)
class DeflationMeasurement:
    """The Deflated Sharpe for one packet, or the reason there is none.

    Exactly one of :attr:`deflated_sharpe` and :attr:`reason` is set. That is the whole contract:
    a caller cannot read a figure without having been told it exists, and cannot be told nothing
    without being told why — which is the difference between this and the `None` the controller
    used to pass.

    :attr:`detail` carries `DSRResult.to_dict` when the figure exists, so the skewness, the excess
    kurtosis, the expected maximum Sharpe and the standard error travel with the number. A DSR
    without its moments is unauditable: the same 0.99 means something different at 5 observations
    and at 500.
    """

    deflated_sharpe: float | None
    reason: str | None
    sharpe: float | None
    observations: int
    trial_count: int
    detail: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (self.deflated_sharpe is None) == (self.reason is None):
            raise ValueError("a deflation is a figure or a reason, never both and never neither")
        if self.reason is not None and self.reason not in OVERFITTING_REASONS:
            raise ValueError(f"undeclared reason code: {self.reason}")

    @property
    def note(self) -> str:
        """The sentence this measurement contributes to `Evidence.warnings`.

        Prefixed, because `metrics_adapter.evidence_from_packet` already dedupes and prefixes
        everything it carries (``missing-evidence:``, ``metric-conflict:``) and a bare sentence in
        that tuple would read as if the packet had raised it.
        """
        if self.reason is None:
            return (
                f"{WARNING_PREFIX}:deflated Sharpe {self.deflated_sharpe:.6f} from"
                f" {self.observations} daily observations against {self.trial_count} trial(s)"
            )
        return f"{WARNING_PREFIX}:no deflated Sharpe — {REASON_SENTENCES[self.reason]}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "deflated_sharpe": self.deflated_sharpe,
            "reason": self.reason,
            "sharpe": self.sharpe,
            "observations": self.observations,
            "trial_count": self.trial_count,
            "detail": dict(self.detail),
        }


@dataclass(frozen=True, slots=True)
class CSCVReadiness:
    """Whether a CSCV PBO *could* be computed over a round's candidates, and what is missing.

    This type deliberately carries no ``pbo`` field. Measuring readiness and computing the
    statistic are different acts, and only the first one is a wiring question: see this module's
    header for the two-strategy measurement that makes the second a research decision.
    """

    computable: bool
    reason: str | None
    strategy_count: int
    aligned_observations: int
    partition_count: int = PBO_PARTITION_COUNT
    #: Reason code per candidate id for the series this readiness check could not read at all.
    unreadable: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.computable == (self.reason is not None):
            raise ValueError("a readiness is computable or has a reason, never both and never neither")
        if self.reason is not None and self.reason not in OVERFITTING_REASONS:
            raise ValueError(f"undeclared reason code: {self.reason}")

    @property
    def note(self) -> str:
        """The sentence this readiness contributes to `Evidence.warnings`.

        The computable case still produces a note, and says so plainly: the preconditions hold and
        the figure was not computed anyway, because the comparison set is `docs/REVIEW_PASSES.md`
        RQ-3 and belongs to a human. A silent `None` there would read as "nothing to measure".
        """
        if self.reason is None:
            return (
                f"{WARNING_PREFIX}:CSCV is computable over {self.strategy_count} candidates and"
                f" {self.aligned_observations} aligned observations, and was not computed: the"
                " comparison set and the partition count are an unmade research decision"
                " (REVIEW_PASSES RQ-3)"
            )
        return f"{WARNING_PREFIX}:no PBO — {REASON_SENTENCES[self.reason]}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "computable": self.computable,
            "reason": self.reason,
            "strategy_count": self.strategy_count,
            "aligned_observations": self.aligned_observations,
            "partition_count": self.partition_count,
            "unreadable": dict(sorted(self.unreadable.items())),
        }


def daily_series(packet: Any) -> tuple[tuple[str, ...], tuple[float, ...]] | str:
    """A packet's dated daily PnL series, or an :data:`OVERFITTING_REASONS` code.

    Read through §9.8's own `correlation_input` rather than out of the fact blob directly, and that
    is the load-bearing choice in this function. `correlation_input` refuses a cumulative series, an
    unstated basis, and a `sample_count` that disagrees with the series — three refusals that all
    matter more here than they do for correlation, because a Deflated Sharpe computed on a
    cumulative curve is a number in the right range for the wrong quantity. Re-parsing the blob
    here would be a second reader of one shape, and the second reader is the one that forgets.

    Non-finite values are checked here rather than left to the calculator. `_as_float` accepts
    ``float("nan")`` — it refuses `None` and non-numbers — and a NaN reaches `DSRCalculator` as
    ``"pnl must contain only finite values"``, which names the calculator's rule instead of the
    packet's problem.
    """
    facts = getattr(packet, "facts", None)
    if not isinstance(facts, Mapping) or facts.get(SERIES_FACT_KEY) is None:
        return "NO_DAILY_PNL"
    try:
        series = correlation_input(packet)
    except CorrelationBasisError:
        return "BASIS_NOT_DAILY"
    except MalformedResponse:
        return "DAILY_PNL_MALFORMED"
    if any(not math.isfinite(value) for value in series.values):
        return "NON_FINITE_OBSERVATION"
    return tuple(series.dates), tuple(float(value) for value in series.values)


def deflate(packet: Any, *, sharpe: float | None, trial_count: int) -> DeflationMeasurement:
    """The Deflated Sharpe for one packet, from the three inputs the run already has.

    ``sharpe`` is the caller's, and it must be the one the gate ladder grades — read it through
    `metrics_adapter.metrics_from_packet` and pass it in, rather than letting this module find a
    Sharpe of its own. Two routes to "the Sharpe" is two answers, and deflating the one nobody
    graded would produce a G2 verdict about a number G1 never saw.

    ``trial_count`` is the same figure `evaluate_gates` is given: B5's own consumed total for the
    family, read by `metrics_adapter.trial_count_for`. Its docstring is the authority on why there
    is no fallback zero — a zero turns the multiple-comparison correction off — and this function
    inherits that: a count below one is `DSRCalculator`'s own refusal and comes back as
    ``DSR_ARITHMETIC_REFUSED`` rather than as a substituted one.

    Every refusal is a reason code and never an exception, because a packet that cannot be deflated
    is an ordinary state of the world — the platform sends what it likes — and the caller's job is
    to record the reason on the evidence, not to stop the run.
    """
    count = int(trial_count)
    read = daily_series(packet)
    if isinstance(read, str):
        return DeflationMeasurement(None, read, None, 0, count)
    _, values = read
    if sharpe is None or not isinstance(sharpe, (int, float)) or isinstance(sharpe, bool):
        return DeflationMeasurement(None, "SHARPE_NOT_MAPPED", None, len(values), count)
    figure = float(sharpe)
    if not math.isfinite(figure):
        return DeflationMeasurement(None, "SHARPE_NOT_MAPPED", None, len(values), count)
    if len(values) < MINIMUM_DSR_OBSERVATIONS:
        return DeflationMeasurement(None, "TOO_FEW_OBSERVATIONS", figure, len(values), count)
    mean = sum(values) / len(values)
    if sum((value - mean) ** 2 for value in values) <= 0.0:
        return DeflationMeasurement(None, "ZERO_VARIANCE", figure, len(values), count)
    try:
        result = DSRCalculator.calculate(figure, values, count)
    except ValueError:
        # The calculator's own refusals: a non-finite Sharpe, a trial count below one, or a
        # Sharpe-variance term that is not positive for these moments. Its message is not carried
        # into the reason because `SimulationError.scrub` is not applied to it and a calculator
        # message is not written for a human reading a candidate report.
        return DeflationMeasurement(None, "DSR_ARITHMETIC_REFUSED", figure, len(values), count)
    return DeflationMeasurement(
        result.dsr, None, figure, result.observations, result.comparable_trial_count, result.to_dict()
    )


def cscv_readiness(
    packets: Iterable[Any], *, partition_count: int = PBO_PARTITION_COUNT
) -> CSCVReadiness:
    """Which of CSCV's three preconditions the round's candidates fail, measured.

    The three are `PBOCalculator.calculate`'s own, and they are checked here in the same order it
    checks them: at least two strategies, an aligned observation count of at least twice the
    partition count, and an aligned count divisible by it. `ExperimentStatistician.evaluate`
    already states the same arithmetic for `pbo_computable`, which is why the third failure reuses
    its declared code, ``PNL_TOO_SHORT_FOR_CSCV`` — one condition should not have two names.

    Alignment is by **date intersection**, not by position. `PBOCalculator.calculate` aligns
    positionally and trusts its caller to have done this; `PBOCalculator.evaluate` does the
    intersection itself before calling it. Two candidates whose windows differ by a single holiday
    would otherwise be compared day-against-the-wrong-day, and CSCV's whole output is a ranking of
    in-sample against out-of-sample halves of exactly those days.

    Nothing is trimmed to make the arithmetic work. Dropping the oldest observations, or the
    newest, until the count divides is a choice about which part of the record to ignore, and this
    function is not entitled to make it — see the header, and RQ-3.
    """
    readable: dict[str, tuple[tuple[str, ...], tuple[float, ...]]] = {}
    unreadable: dict[str, str] = {}
    for packet in packets:
        name = str(getattr(packet, "config_hash", "") or getattr(packet, "child_id", "") or "?")
        read = daily_series(packet)
        if isinstance(read, str):
            unreadable[name] = read
            continue
        readable[name] = read
    if len(readable) < MINIMUM_CSCV_STRATEGIES:
        return CSCVReadiness(
            False, "TOO_FEW_CANDIDATES", len(readable), 0, partition_count, unreadable
        )
    common: set[str] | None = None
    for dates, _ in readable.values():
        common = set(dates) if common is None else (common & set(dates))
    aligned = len(common or ())
    if not aligned:
        return CSCVReadiness(
            False, "NO_ALIGNED_DATES", len(readable), 0, partition_count, unreadable
        )
    if aligned < partition_count * 2 or aligned % partition_count:
        return CSCVReadiness(
            False, "PNL_TOO_SHORT_FOR_CSCV", len(readable), aligned, partition_count, unreadable
        )
    return CSCVReadiness(True, None, len(readable), aligned, partition_count, unreadable)





