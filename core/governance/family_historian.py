"""Family-scope best-of-N selection adjustment.

A survivor of 10,000 local screens is not comparable to a survivor of 200 remote
trials, and the discount has to reflect the whole family rather than the winner's
own pipeline depth. The estimator itself is B2.8's, reused rather than rewritten.
"""
from __future__ import annotations
from dataclasses import dataclass

from core.defender.complexity_penalty import PipelineComplexityPenalty

from .attempt_ledger import classify_path


@dataclass(frozen=True)
class FamilyAdjustment:
    family_id: str
    family_size: int
    family_size_remote: int
    family_size_local: int
    best_observed_sharpe: float
    selection_adjusted_sharpe: float
    discount_applied: float
    method: str
    narration: str | None = None
    family_size_unclassified: int = 0
    decay_factor: float = 1.0
    decay_source: str = "none"


def empirical_decay(prior) -> tuple[float, str]:
    """The decay multiplier a `CalibrationPrior` supports, and which of its figures supplied it.

    Public and module-level so a composition root can report the factor it is about to hand this
    seat *without* recomputing the choice beside it. Two implementations of "which median wins"
    would be two answers to a question with one correct answer, and the one a reviewer reads would
    be whichever module they happened to open.

    Order is deliberate. `os_is_ratio_median` is the platform's own out-of-sample ratio and is
    preferred whenever the corpus exposes it. `annual_sharpe_decay_median` is a within-IS
    later/earlier proxy — `calibration_seed.annual_sharpe_decay` says so in its own docstring —
    and is used only because the export carries the OS/IS column as a header with no numbers.
    Neither is invented: an absent figure falls through to ``(1.0, "none")``, which applies no
    discount at all rather than a guessed one.

    Clamped to ``[0, 1]``: a "decay" above 1.0 would *raise* a reported Sharpe, and a selection
    adjustment that can flatter a candidate is not an adjustment.
    """
    if prior is None:
        return 1.0, "none"
    for attribute, source in (
        ("os_is_ratio_median", "empirical OS/IS median"),
        ("annual_sharpe_decay_median", "empirical annual-Sharpe decay median"),
    ):
        value = getattr(prior, attribute, None)
        if value is not None:
            return max(0.0, min(1.0, float(value))), source
    return 1.0, "none"


class FamilyHistorian:
    def __init__(self, attempt_ledger, *, reference_count: int = 100, calibration_prior=None):
        self.attempt_ledger = attempt_ledger
        self.reference_count = reference_count
        self.calibration_prior = calibration_prior

    def adjust(
        self, family_id: str, *, best_observed_sharpe: float, narration: str | None = None
    ) -> FamilyAdjustment:
        paths = self.attempt_ledger.by_path(family_id)
        size = self.attempt_ledger.count(family_id)
        if size < 1:
            raise ValueError("family has no recorded attempts")
        remote = local = unclassified = 0
        for path, count in paths.items():
            kind = classify_path(path)
            if kind == "remote":
                remote += count
            elif kind == "local":
                local += count
            else:
                unclassified += count
        penalty = PipelineComplexityPenalty.penalty_for_count(
            size, reference_count=self.reference_count
        )
        decay, decay_source = self._decay()
        # ``narration`` is advisory only: it is never read below this line, so a
        # narrative cannot move the number a reviewer sees.
        adjusted = float(best_observed_sharpe) * (1.0 - penalty) * decay
        return FamilyAdjustment(
            family_id, int(size), remote, local, float(best_observed_sharpe), adjusted,
            float(best_observed_sharpe) - adjusted,
            "PipelineComplexityPenalty.penalty_for_count: "
            "log(n)/(log(n)+log(reference_count)); optional empirical decay",
            narration, unclassified, decay, decay_source,
        )

    def _decay(self) -> tuple[float, str]:
        """This seat's decay multiplier. Delegated so there is one implementation of the choice."""
        return empirical_decay(self.calibration_prior)
