"""Deterministic interpretability gate for a family's accumulated evidence.

There is no model in this file and no combined "probability this alpha is real".
Six evidence channels are reported separately, because collapsing them into one
number invents a calibration nobody measured.

Every refusal carries both a sentence and a `§6.3` enum code. See
:mod:`core.governance.reason_codes` for why both.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Mapping

from .labels import EvidenceLabel
from .reason_codes import INTERPRETABILITY_REASON_SENTENCES, InterpretabilityReason


@dataclass(frozen=True)
class InterpretabilityVerdict:
    interpretable: bool
    reasons: tuple[str, ...]
    trials_in_family: int
    trials_including_losers: int
    paths: Mapping[str, int]
    dsr_computable: bool
    pbo_computable: bool
    effective_sample_size: int | None
    confirmation_intact: bool
    budget_state: Any
    label: str
    losers_complete: bool = True
    #: §6.3's enum reasons, in the same order as `reasons`. Last and defaulted so that every
    #: existing positional construction keeps working — two binding council seats read this object
    #: and a seat whose input changes shape reports a missing input instead of an opinion.
    reason_codes: tuple[str, ...] = ()


class ExperimentStatistician:
    """Answer only "is this evidence interpretable?" -- never "is it real?"."""

    def __init__(self, attempt_ledger, budget_gate, *, pbo_partition_count: int = 2):
        if pbo_partition_count < 2 or pbo_partition_count % 2:
            raise ValueError("pbo_partition_count must be even and >=2")
        self.attempt_ledger = attempt_ledger
        self.budget_gate = budget_gate
        self.pbo_partition_count = pbo_partition_count

    def evaluate(
        self,
        family_id: str,
        *,
        pnl_observation_count: int,
        strategy_count: int | None = None,
        losers_complete: bool | None = None,
        confirmation_intact: bool = True,
        effective_sample_size: int | None = None,
    ) -> InterpretabilityVerdict:
        including_losers = self.attempt_ledger.count(family_id)
        survivors = self.attempt_ledger.count(family_id, include_losers=False)
        paths = self.attempt_ledger.by_path(family_id)
        total = int(including_losers)
        strategies = strategy_count if strategy_count is not None else total
        dsr = total >= 2 and pnl_observation_count >= 3
        pbo = (
            strategies >= 2
            and pnl_observation_count >= self.pbo_partition_count * 2
            and pnl_observation_count % self.pbo_partition_count == 0
        )
        if losers_complete is None:
            losers_complete = self._derive_losers_complete(family_id)
        state = self.budget_gate.state(family_id)
        # Codes and sentences are built from one list so they cannot fall out of order. §6.3's
        # remaining four codes — `DSR_MINIMUM_UNCONFIGURED`, `PBO_MINIMUM_UNKNOWN`,
        # `ALPHA_UNCONFIGURED` and `LEDGER_SOURCES_DISAGREE` — are defined in `reason_codes` and
        # deliberately not fired here: each needs a threshold or a cross-source comparison this
        # repository does not yet compute, and inventing the condition would change whether real
        # evidence counts as interpretable. Recorded in `docs/DOC_CODE_RECONCILIATION.md`.
        found: list[InterpretabilityReason] = []
        if not dsr:
            found.append(InterpretabilityReason.TRIALS_BELOW_DSR_MINIMUM)
        if not pbo:
            found.append(InterpretabilityReason.PNL_TOO_SHORT_FOR_CSCV)
        if not losers_complete:
            found.append(InterpretabilityReason.LOSERS_MISSING)
        if not confirmation_intact:
            found.append(InterpretabilityReason.CONFIRMATION_VARIED)
        if state.consumed + state.reserved > state.allocated:
            found.append(InterpretabilityReason.BUDGET_EXHAUSTED)
        if getattr(including_losers, "unclassified", 0):
            found.append(InterpretabilityReason.UNATTRIBUTED_ATTEMPTS_PRESENT)
        reasons = tuple(INTERPRETABILITY_REASON_SENTENCES[item] for item in found)
        interpretable = not found
        label = (
            EvidenceLabel.ELIGIBLE_UNDER_CONFIGURED_RULES
            if interpretable
            else EvidenceLabel.INSUFFICIENT_EVIDENCE
        ).value
        return InterpretabilityVerdict(
            interpretable, reasons, int(survivors), total, paths, dsr, pbo,
            effective_sample_size, confirmation_intact, state, label,
            bool(losers_complete), tuple(item.value for item in found),
        )

    def _derive_losers_complete(self, family_id: str) -> bool:
        checker = getattr(self.attempt_ledger, "losers_complete", None)
        if checker is None:
            return True
        return bool(checker(family_id))


def independent_evidence_checks(
    *, fwer, dsr, pbo, out_of_sample, economic_plausibility, robustness
) -> dict[str, Any]:
    """Return six separate evidence channels; deliberately no combined probability.

    The absence of an aggregate key is the contract. A caller that wants one
    number has to invent it in the open, where a reviewer can see the invention.
    """
    return {
        "fwer_budget": fwer,
        "deflated_sharpe": dsr,
        "pbo_cscv": pbo,
        "out_of_sample": out_of_sample,
        "economic_plausibility": economic_plausibility,
        "robustness": robustness,
    }
