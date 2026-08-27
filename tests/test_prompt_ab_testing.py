import pytest

from core.experiments import PromptABTesting, VariantObservation
from evolution.self_optimizer import SelfOptimizer
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.prompt_memory import PromptMemory
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def test_known_better_and_no_difference(tmp_path):
    storage = TrialRecordStorage(tmp_path / "ab.db"); query = MemoryBankQueryAPI(storage); memory = PromptMemory(query)
    framework = PromptABTesting(memory, SelfOptimizer())
    result = framework.compare({"A": tuple(VariantObservation(str(i), 1) for i in range(30)), "B": tuple(VariantObservation(str(i), 0) for i in range(30))}, practical_delta=.1)
    assert result.winner == "A" and result.status == "WINNER_SUPPORTED"
    tied = framework.compare({"A": tuple(VariantObservation(str(i), 1) for i in range(10)), "B": tuple(VariantObservation(str(i), 1) for i in range(10))})
    assert tied.status == "NO_CLEAR_WINNER"
    storage.close()


def test_small_sample_and_practical_delta_are_distinguished(tmp_path):
    storage = TrialRecordStorage(tmp_path / "ab.db"); framework = PromptABTesting(PromptMemory(MemoryBankQueryAPI(storage)))
    small = framework.compare({"A": (VariantObservation("1", 1),), "B": (VariantObservation("1", 0),)})
    assert small.status == "NO_CLEAR_WINNER" and small.comparisons[0].p_value is None
    tiny = framework.compare({"A": tuple(VariantObservation(str(i), 1) for i in range(100)), "B": tuple(VariantObservation(str(i), .99) for i in range(100))}, practical_delta=.05)
    assert tiny.status == "NO_CLEAR_WINNER" and tiny.comparisons[0].statistically_supported
    assert not tiny.comparisons[0].practically_meaningful
    storage.close()


def test_paired_multiple_variants_duplicates_and_prompt_memory_integration(tmp_path):
    storage = TrialRecordStorage(tmp_path / "ab.db"); writer = MemoryBankWriter(storage); query = MemoryBankQueryAPI(storage)
    for i, decision in enumerate(["kept", "kept", "rejected", "kept"]):
        writer.log_trial({"expression_text": f"x{i}", "prompt_config_version": "vA", "final_decision": decision})
    for i, decision in enumerate(["rejected", "rejected", "rejected", "kept"]):
        writer.log_trial({"expression_text": f"y{i}", "prompt_config_version": "vB", "final_decision": decision})
    framework = PromptABTesting(PromptMemory(query))
    historical = framework.compare_prompt_versions(["vA", "vB"], practical_delta=.1)
    assert historical.variant_evidence["vA"]["n"] == 4
    paired = framework.compare({"A": tuple(VariantObservation(str(i), v) for i, v in enumerate([1, 1, 0, 1])), "B": tuple(VariantObservation(str(i), v) for i, v in enumerate([0, 0, 0, 1]))}, paired=True, practical_delta=.1)
    assert paired.comparisons[0].method == "paired_mean_difference"
    storage.close()


def test_continuous_metric_uses_mean_comparison_and_duplicate_ids_are_not_counted_twice(tmp_path):
    storage = TrialRecordStorage(tmp_path / "ab.db")
    framework = PromptABTesting(PromptMemory(MemoryBankQueryAPI(storage)))
    result = framework.compare(
        {
            "A": (VariantObservation("2", 1.1), VariantObservation("1", 1.1), VariantObservation("1", 1.1)),
            "B": tuple(VariantObservation(str(i), 0.0) for i in range(2)),
        },
        practical_delta=0.1,
    )
    comparison = result.comparisons[0]
    assert comparison.method == "welch_mean_normal_approximation"
    assert result.variant_evidence["A"]["n"] == 2
    assert comparison.statistically_supported
    storage.close()


def test_multiple_variants_use_corrected_pairwise_evidence_and_are_deterministic(tmp_path):
    storage = TrialRecordStorage(tmp_path / "ab.db")
    framework = PromptABTesting(PromptMemory(MemoryBankQueryAPI(storage)))
    variants = {
        "C": tuple(VariantObservation(str(i), float(i < 12)) for i in range(30)),
        "A": tuple(VariantObservation(str(i), float(i < 18)) for i in range(30)),
        "B": tuple(VariantObservation(str(i), float(i < 15)) for i in range(30)),
    }
    first = framework.compare(variants, practical_delta=0.1)
    second = framework.compare(variants, practical_delta=0.1)
    assert first.experiment_id == second.experiment_id
    assert len(first.comparisons) == 3
    assert first.alpha == 0.05
    assert first.winner is None  # Bonferroni-adjusted evidence is not enough for these small gaps.
    storage.close()


def test_invalid_and_conflicting_duplicate_observations_are_explicit(tmp_path):
    storage = TrialRecordStorage(tmp_path / "ab.db")
    framework = PromptABTesting(PromptMemory(MemoryBankQueryAPI(storage)))
    with pytest.raises(ValueError):
        framework.compare({"A": (VariantObservation("x", "bad"),), "B": ()})
    with pytest.raises(ValueError):
        framework.compare({"A": (VariantObservation("x", 1), VariantObservation("x", 0)), "B": ()})
    storage.close()
