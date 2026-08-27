"""Module 2.5 -- read-only cross-region transfer classification."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping

try:
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.backtest_storage import BacktestRecord, BacktestStorage
except ImportError:
    from ...memory_bank.query_api import MemoryBankQueryAPI
    from ...storage.backtest_storage import BacktestRecord, BacktestStorage
from .contracts import SubCheckResult

TARGET_REGIONS = ("EUR", "GLB", "IND")


@dataclass(frozen=True)
class RegionTransferEvidence:
    region: str
    classification: str
    success: bool | None
    sharpe: float | None
    fitness: float | None
    returns: float | None
    alpha_id: str | None


@dataclass(frozen=True)
class CrossRegionTransferResult:
    target_trial_id: str
    expression_text: str
    source_region: str
    classification: str
    transferred_region_count: int
    evaluated_region_count: int
    required_regions: tuple[str, ...]
    regional_evidence: tuple[RegionTransferEvidence, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CrossRegionTransferTester:
    """Read existing regional simulations; never submit new simulations."""

    check_name = "cross_region_transfer"

    def __init__(
        self,
        query_api: MemoryBankQueryAPI,
        backtest_storage: BacktestStorage,
    ) -> None:
        self.query_api = query_api
        self.backtest_storage = backtest_storage

    @staticmethod
    def classify(
        expression_text: str,
        regional_results: Mapping[str, BacktestRecord],
        *,
        target_trial_id: str,
        source_region: str = "USA",
    ) -> CrossRegionTransferResult:
        evidence: list[RegionTransferEvidence] = []
        for region in TARGET_REGIONS:
            result = regional_results.get(region)
            if result is None:
                evidence.append(RegionTransferEvidence(region, "missing", None, None, None, None, None))
                continue
            classification = "transferred" if result.success else "failed_transfer"
            evidence.append(RegionTransferEvidence(
                region=region,
                classification=classification,
                success=result.success,
                sharpe=result.sharpe,
                fitness=result.fitness,
                returns=result.returns,
                alpha_id=result.alpha_id or None,
            ))

        evaluated = [item for item in evidence if item.success is not None]
        transferred_count = sum(item.success is True for item in evaluated)
        if evaluated and transferred_count == len(TARGET_REGIONS):
            classification = "transfers"
        elif any(item.success is False for item in evaluated):
            classification = "does_not_transfer"
        else:
            classification = "insufficient_evidence"
        return CrossRegionTransferResult(
            target_trial_id=target_trial_id,
            expression_text=expression_text,
            source_region=source_region,
            classification=classification,
            transferred_region_count=transferred_count,
            evaluated_region_count=len(evaluated),
            required_regions=TARGET_REGIONS,
            regional_evidence=tuple(evidence),
        )

    def evaluate(self, simulation_result: Any) -> SubCheckResult:
        data = simulation_result if isinstance(simulation_result, Mapping) else vars(simulation_result)
        trial_id = data.get("target_trial_id") or data.get("trial_id")
        if not trial_id:
            raise ValueError("simulation_result must provide target_trial_id or trial_id")
        trial = self.query_api.get_by_id(str(trial_id))
        if trial is None:
            raise ValueError(f"unknown target trial_id: {trial_id}")
        if trial.region != "USA":
            raise ValueError("cross-region transfer currently requires a USA source Trial Record")

        # get_results() is the existing read API over persisted Simulator results.
        matches: dict[str, BacktestRecord] = {}
        for result in self.backtest_storage.get_results():
            if result.template == trial.expression_text and result.region in TARGET_REGIONS:
                matches.setdefault(result.region, result)  # results are newest-first
        result = self.classify(
            trial.expression_text,
            matches,
            target_trial_id=str(trial_id),
            source_region=trial.region,
        )
        if result.evaluated_region_count == 0:
            raise ValueError("no existing EUR/GLB/IND simulation results for this expression")
        probability = result.transferred_region_count / result.evaluated_region_count
        return SubCheckResult(
            check_name=self.check_name,
            probability_of_real=probability,
            reasoning=(
                f"Cross-region classification: {result.classification}; "
                f"{result.transferred_region_count}/{result.evaluated_region_count} "
                "available target-region simulations transferred."
            ),
            details=result.to_dict(),
        )
