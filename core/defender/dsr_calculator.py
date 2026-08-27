"""Module 2.3 -- Deflated Sharpe Ratio calculator.

Implements the standard Bailey--Lopez de Prado DSR using the observed
trial Sharpe, the expected maximum Sharpe implied by the comparable-trial
count, and finite-sample PnL moments. This module reads trial history only
through MemoryBankQueryAPI (1.3); it does not maintain a trial log.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any, Mapping, Sequence

try:
    from memory_bank.query_api import MemoryBankQueryAPI
except ImportError:
    from ...memory_bank.query_api import MemoryBankQueryAPI
from .contracts import SubCheckResult

_EULER_GAMMA = 0.5772156649015329

@dataclass(frozen=True)
class DSRResult:
    dsr: float
    sharpe: float
    comparable_trial_count: int
    observations: int
    skewness: float
    excess_kurtosis: float
    expected_max_sharpe: float
    sharpe_standard_error: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "dsr": self.dsr, "sharpe": self.sharpe,
            "comparable_trial_count": self.comparable_trial_count,
            "observations": self.observations, "skewness": self.skewness,
            "excess_kurtosis": self.excess_kurtosis,
            "expected_max_sharpe": self.expected_max_sharpe,
            "sharpe_standard_error": self.sharpe_standard_error,
        }

class DSRCalculator:
    check_name = "dsr_calculator"

    def __init__(self, query_api: MemoryBankQueryAPI) -> None:
        self.query_api = query_api

    def comparable_trial_count(self) -> int:
        """Count all records visible through the real 1.3 query surface."""
        return len(self.query_api.query())

    @staticmethod
    def calculate(sharpe: float, pnl: Sequence[float], comparable_trial_count: int) -> DSRResult:
        if not math.isfinite(sharpe):
            raise ValueError("sharpe must be finite")
        if comparable_trial_count < 1:
            raise ValueError("comparable_trial_count must be at least 1")
        values = [float(x) for x in pnl]
        if len(values) < 3:
            raise ValueError("at least 3 PnL observations are required")
        if any(not math.isfinite(x) for x in values):
            raise ValueError("pnl must contain only finite values")
        n = len(values)
        mean = sum(values) / n
        m2 = sum((x - mean) ** 2 for x in values) / n
        if m2 <= 0.0:
            raise ValueError("PnL variance must be positive")
        m3 = sum((x - mean) ** 3 for x in values) / n
        m4 = sum((x - mean) ** 4 for x in values) / n
        skew = m3 / (m2 ** 1.5)
        excess_kurtosis = m4 / (m2 * m2) - 3.0
        normal = NormalDist()
        n_trials = float(comparable_trial_count)
        q1 = normal.inv_cdf(1.0 - 1.0 / n_trials) if n_trials > 1 else 0.0
        q2 = normal.inv_cdf(1.0 - 1.0 / (n_trials * math.e)) if n_trials > 1 else 0.0
        variance_term = 1.0 - skew * sharpe + ((excess_kurtosis + 3.0) - 1.0) * sharpe * sharpe / 4.0
        if variance_term <= 0.0 or not math.isfinite(variance_term):
            raise ValueError("invalid Sharpe variance from Sharpe and PnL moments")
        sharpe_standard_error = math.sqrt(variance_term / (n - 1.0))
        expected_max = sharpe_standard_error * ((1.0 - _EULER_GAMMA) * q1 + _EULER_GAMMA * q2)
        dsr = normal.cdf((sharpe - expected_max) / sharpe_standard_error)
        return DSRResult(dsr, sharpe, comparable_trial_count, n, skew, excess_kurtosis, expected_max, sharpe_standard_error)

    def evaluate(self, simulation_result: Any) -> SubCheckResult:
        data: Mapping[str, Any] = simulation_result if isinstance(simulation_result, Mapping) else vars(simulation_result)
        # Prefer the exact daily series. A scalar summary PnL is not a
        # substitute and must fail explicitly instead of being iterated.
        pnl = data.get("pnl_series")
        if pnl is None:
            pnl = data.get("pnl")
        if isinstance(pnl, Mapping):
            pnl = list(pnl.values())
        if pnl is None or isinstance(pnl, (str, bytes)) or not hasattr(pnl, "__iter__"):
            raise ValueError("simulation_result must provide an iterable pnl_series (or pnl)")
        values = [float(x) for x in pnl]
        sharpe = data.get("sharpe")
        if sharpe is None:
            mean = sum(values) / len(values)
            variance = sum((x - mean) ** 2 for x in values) / (len(values) - 1)
            if variance <= 0.0:
                raise ValueError("cannot infer Sharpe from zero-variance PnL")
            sharpe = mean / math.sqrt(variance)
        count = self.comparable_trial_count()
        result = self.calculate(float(sharpe), values, count)
        return SubCheckResult(self.check_name, result.dsr, f"Deflated Sharpe probability: {result.dsr:.6f}.", details=result.to_dict())
