"""Module 2.4 -- Probability of Backtest Overfitting via CSCV."""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

try:
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.trial_record_storage import TrialRecord
except ImportError:
    from ...memory_bank.query_api import MemoryBankQueryAPI
    from ...storage.trial_record_storage import TrialRecord
from .contracts import SubCheckResult


@dataclass(frozen=True)
class PBOResult:
    """Auditable raw CSCV result; no policy threshold is applied."""

    pbo: float
    fold_count: int
    partition_count: int
    strategy_count: int
    observation_count: int
    target_trial_id: str | None
    aligned_dates: tuple[str, ...]
    logits: tuple[float, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "pbo": self.pbo,
            "fold_count": self.fold_count,
            "partition_count": self.partition_count,
            "strategy_count": self.strategy_count,
            "observation_count": self.observation_count,
            "target_trial_id": self.target_trial_id,
            "aligned_dates": self.aligned_dates,
            "logits": self.logits,
        }


def _sharpe(values: Sequence[float]) -> float:
    if len(values) < 2:
        raise ValueError("each CSCV sample must contain at least 2 observations")
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    if variance == 0.0:
        if mean > 0.0:
            return math.inf
        if mean < 0.0:
            return -math.inf
        return 0.0
    return mean / math.sqrt(variance)


def _average_rank(values: Sequence[float], selected_index: int) -> float:
    """Return selected strategy's ascending rank, averaging ties."""
    selected = values[selected_index]
    lower = sum(value < selected for value in values)
    equal = sum(value == selected for value in values)
    return lower + (equal + 1.0) / 2.0


class PBOCalculator:
    """Compute CSCV PBO from aligned full daily PnL histories."""

    check_name = "pbo_cscv_calculator"

    def __init__(self, query_api: MemoryBankQueryAPI, *, partition_count: int) -> None:
        self.query_api = query_api
        self._validate_partition_count(partition_count)
        self.partition_count = partition_count

    @staticmethod
    def _validate_partition_count(partition_count: int) -> None:
        if partition_count < 2 or partition_count % 2:
            raise ValueError("partition_count must be an even integer of at least 2")

    @staticmethod
    def calculate(
        pnl_by_strategy: Mapping[str, Sequence[float]],
        *,
        partition_count: int,
        target_trial_id: str | None = None,
        aligned_dates: Sequence[str] = (),
    ) -> PBOResult:
        PBOCalculator._validate_partition_count(partition_count)
        if len(pnl_by_strategy) < 2:
            raise ValueError("CSCV requires at least two candidate strategies")
        strategy_ids = tuple(pnl_by_strategy)
        series = tuple(tuple(float(value) for value in pnl_by_strategy[key]) for key in strategy_ids)
        observation_count = len(series[0])
        if observation_count < partition_count * 2:
            raise ValueError("CSCV requires at least two observations per partition")
        if observation_count % partition_count:
            raise ValueError("aligned observation count must be divisible by partition_count")
        if any(len(values) != observation_count for values in series):
            raise ValueError("all strategy PnL series must be aligned and equal length")
        if any(not math.isfinite(value) for values in series for value in values):
            raise ValueError("PnL series must contain only finite values")

        block_size = observation_count // partition_count
        blocks = tuple(
            tuple(range(index * block_size, (index + 1) * block_size))
            for index in range(partition_count)
        )
        logits: list[float] = []
        for in_sample_blocks in itertools.combinations(range(partition_count), partition_count // 2):
            in_set = set(in_sample_blocks)
            in_indices = tuple(i for block in in_sample_blocks for i in blocks[block])
            out_indices = tuple(i for block in range(partition_count) if block not in in_set for i in blocks[block])
            in_scores = tuple(_sharpe([values[i] for i in in_indices]) for values in series)
            selected_index = max(range(len(series)), key=lambda index: (in_scores[index], -index))
            out_scores = tuple(_sharpe([values[i] for i in out_indices]) for values in series)
            rank = _average_rank(out_scores, selected_index)
            relative_rank = rank / (len(series) + 1.0)
            logits.append(math.log(relative_rank / (1.0 - relative_rank)))

        pbo = sum(logit <= 0.0 for logit in logits) / len(logits)
        return PBOResult(
            pbo=pbo,
            fold_count=len(logits),
            partition_count=partition_count,
            strategy_count=len(series),
            observation_count=observation_count,
            target_trial_id=target_trial_id,
            aligned_dates=tuple(aligned_dates),
            logits=tuple(logits),
        )

    def _comparable_records(self, target: TrialRecord) -> list[TrialRecord]:
        records = self.query_api.query(region=target.region, universe=target.universe)
        return [record for record in records if record.pnl_series]

    def evaluate(self, simulation_result: Any) -> SubCheckResult:
        data = simulation_result if isinstance(simulation_result, Mapping) else vars(simulation_result)
        target_trial_id = data.get("target_trial_id") or data.get("trial_id")
        if not target_trial_id:
            raise ValueError("simulation_result must provide target_trial_id or trial_id")
        target = self.query_api.get_by_id(str(target_trial_id))
        if target is None:
            raise ValueError(f"unknown target trial_id: {target_trial_id}")
        if not target.pnl_series:
            raise ValueError("target Trial Record has no full daily pnl_series")
        records = self._comparable_records(target)
        common_dates = set(target.pnl_series)
        for record in records:
            common_dates.intersection_update(record.pnl_series)
        aligned_dates = tuple(sorted(common_dates))
        if not aligned_dates:
            raise ValueError("comparable trials have no common daily PnL dates")
        pnl_by_strategy = {
            record.trial_id: tuple(record.pnl_series[date] for date in aligned_dates)
            for record in records
        }
        result = self.calculate(
            pnl_by_strategy,
            partition_count=self.partition_count,
            target_trial_id=str(target_trial_id),
            aligned_dates=aligned_dates,
        )
        return SubCheckResult(
            check_name=self.check_name,
            probability_of_real=1.0 - result.pbo,
            reasoning=f"Raw CSCV PBO: {result.pbo:.6f} across {result.fold_count} folds.",
            details=result.to_dict(),
        )
