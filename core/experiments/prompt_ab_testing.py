"""5.2 prompt/config comparison over supplied variants."""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, asdict
from typing import Any, Mapping, Optional, Sequence

from evolution.self_optimizer import SelfOptimizer
from memory_bank.prompt_memory import PromptMemory


@dataclass(frozen=True)
class PromptVariant:
    variant_id: str
    prompt_config_version: Optional[str] = None


@dataclass(frozen=True)
class VariantObservation:
    observation_id: str
    value: float


@dataclass(frozen=True)
class PairwiseComparison:
    left: str
    right: str
    method: str
    left_n: int
    right_n: int
    effect_size: float
    p_value: Optional[float]
    statistically_supported: bool
    practically_meaningful: bool
    reason: str


@dataclass(frozen=True)
class ComparisonResult:
    experiment_id: str
    metric: str
    method: str
    winner: Optional[str]
    status: str
    comparisons: tuple[PairwiseComparison, ...]
    variant_evidence: Mapping[str, Mapping[str, Any]]
    alpha: float
    practical_delta: float
    optimizer_parameters: Optional[Mapping[str, float]]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PromptABTesting:
    """Read-only experiment evaluator; never deploys a winning variant."""

    def __init__(self, prompt_memory: PromptMemory, self_optimizer: SelfOptimizer | None = None):
        self.prompt_memory = prompt_memory
        self.self_optimizer = self_optimizer

    def compare_prompt_versions(self, versions: Sequence[str], *, alpha: float = 0.05, practical_delta: float = 0.05) -> ComparisonResult:
        if len(versions) < 2:
            raise ValueError("at least two prompt versions are required")
        # 1.11 remains the source of the version history/ranking convention.
        self.prompt_memory.rank_prompts()
        records = self.prompt_memory.query_api.query(include_archived=True)
        grouped: dict[str, list[VariantObservation]] = {version: [] for version in versions}
        for record in records:
            version = record.prompt_config_version
            if version in grouped and record.final_decision in {"kept", "submitted", "rejected"}:
                grouped[version].append(VariantObservation(record.trial_id, 1.0 if record.final_decision in {"kept", "submitted"} else 0.0))
        return self.compare({version: tuple(values) for version, values in grouped.items()}, metric="survival_rate", alpha=alpha, practical_delta=practical_delta)

    def compare(self, variants: Mapping[str, Sequence[VariantObservation]], *, metric: str = "outcome", alpha: float = 0.05, practical_delta: float = 0.05, paired: bool = False) -> ComparisonResult:
        if len(variants) < 2:
            raise ValueError("at least two variants are required")
        if not 0 < alpha < 1 or practical_delta < 0:
            raise ValueError("alpha must be in (0,1) and practical_delta must be non-negative")
        normalized = {name: _validate_observations(name, values) for name, values in variants.items()}
        names = tuple(sorted(normalized))
        experiment_id = hashlib.sha256(repr((names, tuple((name, tuple((o.observation_id, o.value) for o in normalized[name])) for name in names), metric, alpha, practical_delta, paired)).encode()).hexdigest()[:20]
        comparisons = []
        pair_count = len(names) * (len(names) - 1) // 2
        corrected_alpha = alpha / pair_count
        for index, left in enumerate(names):
            for right in names[index + 1:]:
                comparisons.append(_compare_pair(left, normalized[left], right, normalized[right], corrected_alpha, practical_delta, paired))
        winner = None
        for candidate in names:
            wins = [c for c in comparisons if c.left == candidate or c.right == candidate]
            if wins and all(c.statistically_supported and c.practically_meaningful and ((c.left == candidate and c.effect_size > 0) or (c.right == candidate and c.effect_size < 0)) for c in wins):
                winner = candidate
                break
        status = "WINNER_SUPPORTED" if winner else "NO_CLEAR_WINNER"
        evidence = {name: {"n": len(values), "mean": sum(o.value for o in values) / len(values) if values else None, "observation_ids": [o.observation_id for o in values]} for name, values in normalized.items()}
        optimizer_parameters = self.self_optimizer.get_current_parameters() if self.self_optimizer is not None else None
        method = "paired_mean_difference" if paired else "independent_binary_or_welch_mean"
        return ComparisonResult(experiment_id, metric, method, winner, status, tuple(comparisons), evidence, alpha, practical_delta, optimizer_parameters, ("This comparison does not deploy or rewrite any prompt.", "Independent p-values use a normal approximation; continuous metrics use a Welch-style standard error and binary outcomes use a pooled proportion.", f"Multi-variant pairwise alpha is Bonferroni-adjusted to alpha / {pair_count}.", "Prompt versions without TrialRecord linkage are not included by compare_prompt_versions."))


def _validate_observations(name: str, values: Sequence[VariantObservation]) -> tuple[VariantObservation, ...]:
    seen: dict[str, float] = {}; result = []
    for value in values:
        if not isinstance(value, VariantObservation) or not value.observation_id:
            raise ValueError(f"invalid or duplicate observation for variant {name!r}")
        try:
            numeric = float(value.value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid or duplicate observation for variant {name!r}") from exc
        if not math.isfinite(numeric):
            raise ValueError(f"invalid or duplicate observation for variant {name!r}")
        if value.observation_id in seen:
            if seen[value.observation_id] != numeric:
                raise ValueError(f"conflicting duplicate observation for variant {name!r}")
            continue
        seen[value.observation_id] = numeric
        result.append(VariantObservation(value.observation_id, numeric))
    result.sort(key=lambda observation: observation.observation_id)
    return tuple(result)


def _compare_pair(left: str, a: Sequence[VariantObservation], right: str, b: Sequence[VariantObservation], alpha: float, practical_delta: float, paired: bool) -> PairwiseComparison:
    if paired:
        amap, bmap = dict((o.observation_id, o.value) for o in a), dict((o.observation_id, o.value) for o in b)
        ids = sorted(set(amap) & set(bmap)); differences = [amap[i] - bmap[i] for i in ids]
        if len(differences) < 2: return PairwiseComparison(left, right, "paired_mean_difference", len(a), len(b), 0.0, None, False, False, "insufficient matched paired observations")
        effect = sum(differences) / len(differences); variance = sum((d - effect) ** 2 for d in differences) / (len(differences) - 1)
        se = math.sqrt(variance / len(differences)); z = abs(effect / se) if se else (math.inf if effect else 0.0); p = math.erfc(z / math.sqrt(2))
        return PairwiseComparison(left, right, "paired_mean_difference", len(ids), len(ids), effect, p, p < alpha, abs(effect) >= practical_delta, "paired observations compared by mean within-unit difference")
    am, bm = _mean(a), _mean(b)
    effect = am - bm; na, nb = len(a), len(b)
    binary = all(o.value in (0.0, 1.0) for o in (*a, *b))
    method = "two_proportion_normal_approximation" if binary else "welch_mean_normal_approximation"
    if na < 2 or nb < 2:
        return PairwiseComparison(left, right, method, na, nb, effect, None, False, abs(effect) >= practical_delta, "insufficient observations for uncertainty estimate")
    if binary:
        pooled = (sum(o.value for o in a) + sum(o.value for o in b)) / (na + nb)
        variance = pooled * (1 - pooled) * (1 / na + 1 / nb)
        reason = "independent binary outcomes compared with a pooled-proportion normal approximation"
    else:
        variance_a = _sample_variance(a, am)
        variance_b = _sample_variance(b, bm)
        variance = variance_a / na + variance_b / nb
        reason = "independent continuous outcomes compared with a Welch-style mean-difference normal approximation"
    se = math.sqrt(max(variance, 0.0))
    z = abs(effect / se) if se else (math.inf if effect else 0.0)
    p = math.erfc(z / math.sqrt(2))
    return PairwiseComparison(left, right, method, na, nb, effect, p, p < alpha, abs(effect) >= practical_delta, reason)


def _mean(values: Sequence[VariantObservation]) -> float:
    return sum(o.value for o in values) / len(values) if values else 0.0


def _sample_variance(values: Sequence[VariantObservation], mean: float) -> float:
    if len(values) < 2:
        return 0.0
    return sum((o.value - mean) ** 2 for o in values) / (len(values) - 1)
