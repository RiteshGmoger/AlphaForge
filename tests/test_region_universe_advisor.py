from __future__ import annotations

from pathlib import Path

from core.crowding import CrowdingEstimator, StructuralCandidate
from core.region_advisor import RegionUniverseAdvisor, RegionUniverseConfig
from memory_bank.intelligence_ledger import DatasetOperatorLedger
from memory_bank.query_api import MemoryBankQueryAPI
from memory_bank.ingest_api import MemoryBankWriter
from storage.trial_record_storage import TrialRecordStorage


def _framework(tmp_path: Path):
    storage = TrialRecordStorage(str(tmp_path / "advisor.db"))
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    ledger = DatasetOperatorLedger(query_api=query)
    return storage, writer, query, ledger


def _trial(writer: MemoryBankWriter, trial_id: str, region: str, universe: str, decision: str, expression: str = "rank(close)") -> str:
    return writer.log_trial(
        {
            "trial_id": trial_id,
            "expression_text": expression,
            "region": region,
            "universe": universe,
            "final_decision": decision,
        }
    )


def test_known_best_region_ranks_first(tmp_path: Path):
    storage, writer, _, ledger = _framework(tmp_path)
    for i in range(20):
        _trial(writer, f"eur-{i}", "EUR", "TOP3000", "kept" if i < 14 else "rejected")
    for i in range(20):
        _trial(writer, f"usa-{i}", "USA", "TOP3000", "kept" if i < 6 else "rejected")
    result = RegionUniverseAdvisor(ledger).recommend()
    assert result.recommendations[0].region == "EUR"
    assert result.recommendations[0].state == "RECOMMENDED"
    assert result.recommendations[1].state == "LOWER_PRIORITY"
    storage.close()


def test_sample_size_beats_tiny_raw_hit_rate(tmp_path: Path):
    storage, writer, _, ledger = _framework(tmp_path)
    for i in range(3):
        _trial(writer, f"tiny-{i}", "ASI", "TOP3000", "kept" if i < 2 else "rejected")
    for i in range(100):
        _trial(writer, f"large-{i}", "USA", "TOP3000", "kept" if i < 45 else "rejected")
    result = RegionUniverseAdvisor(ledger).recommend()
    assert result.recommendations[0].region == "USA"
    storage.close()


def test_crowding_is_secondary_adjustment(tmp_path: Path):
    storage, writer, query, ledger = _framework(tmp_path)
    for i in range(30):
        _trial(writer, f"eur-{i}", "EUR", "TOP3000", "kept" if i < 20 else "rejected", "rank(close)")
        _trial(writer, f"usa-{i}", "USA", "TOP3000", "kept" if i < 20 else "rejected", "divide(book_value, market_cap)")
    crowding_estimator = CrowdingEstimator(query_api=query)
    crowded = crowding_estimator.evaluate(
        candidate_id="eur-candidate",
        expression="rank(close)",
        population=[StructuralCandidate("existing", "rank(close)")],
    )
    distinct = crowding_estimator.evaluate(
        candidate_id="usa-candidate",
        expression="divide(book_value, market_cap)",
        population=[StructuralCandidate("existing", "rank(close)")],
    )
    result = RegionUniverseAdvisor(ledger).recommend({("EUR", "TOP3000"): crowded, ("USA", "TOP3000"): distinct})
    eur = next(item for item in result.recommendations if item.region == "EUR")
    usa = next(item for item in result.recommendations if item.region == "USA")
    assert eur.crowding_score is not None
    assert usa.crowding_score is not None
    assert eur.recommendation_score < usa.recommendation_score
    storage.close()


def test_insufficient_evidence_is_explicit(tmp_path: Path):
    storage, writer, _, ledger = _framework(tmp_path)
    _trial(writer, "one", "CHN", "TOP2000", "kept")
    result = RegionUniverseAdvisor(ledger, RegionUniverseConfig(minimum_trials=3)).recommend()
    assert result.status == "INSUFFICIENT_EVIDENCE"
    assert result.recommendations[0].state == "INSUFFICIENT_EVIDENCE"
    assert result.recommendations[0].recommendation_score is None
    storage.close()


def test_all_failed_scope_is_not_labeled_recommended(tmp_path: Path):
    storage, writer, _, ledger = _framework(tmp_path)
    for i in range(5):
        _trial(writer, f"failed-{i}", "IND", "TOP500", "rejected")
    result = RegionUniverseAdvisor(ledger).recommend()
    assert result.recommendations[0].state == "LOWER_PRIORITY"
    assert result.recommendations[0].recommendation_score == 0.0
    storage.close()


def test_pending_and_unscoped_trials_are_not_positive_evidence(tmp_path: Path):
    storage, writer, _, ledger = _framework(tmp_path)
    _trial(writer, "kept", "EUR", "TOP3000", "kept")
    writer.log_trial({"trial_id": "pending", "expression_text": "rank(close)", "region": "USA", "universe": "TOP3000"})
    writer.log_trial({"trial_id": "unscoped", "expression_text": "rank(close)", "final_decision": "kept"})
    result = RegionUniverseAdvisor(ledger, RegionUniverseConfig(minimum_trials=1)).recommend()
    assert result.trials_excluded_pending == 1
    assert result.unscoped_decided_trials == 1
    assert all(item.region != "USA" for item in result.recommendations)
    storage.close()


def test_deterministic_and_read_only(tmp_path: Path):
    storage, writer, query, ledger = _framework(tmp_path)
    for i in range(6):
        _trial(writer, f"a-{i}", "EUR", "TOP3000", "kept" if i % 2 else "rejected")
        _trial(writer, f"b-{i}", "USA", "TOP3000", "kept" if i % 2 else "rejected")
    before = [(record.trial_id, record.final_decision) for record in query.query()]
    advisor = RegionUniverseAdvisor(ledger)
    first = advisor.recommend().to_dict()
    second = advisor.recommend().to_dict()
    after = [(record.trial_id, record.final_decision) for record in query.query()]
    assert first == second
    assert before == after
    storage.close()
