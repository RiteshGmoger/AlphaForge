from pathlib import Path
import pytest
from evolution.advanced_bandits import HypothesisIdea, IdeaPriorityScorer, ThompsonSamplingBandit
from memory_bank.intelligence_ledger import DatasetOperatorLedger
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage


def _trial(index, dataset, operator, decision):
    return TrialRecord(trial_id=f't{index:03d}', created_at=f'2026-01-01T00:{index:02d}:00+00:00', expression_text=f'{operator}({dataset})', datasets_used=[dataset], operators_used=[operator], final_decision=decision)


@pytest.fixture
def scorer(tmp_path: Path):
    storage = TrialRecordStorage(tmp_path / 'memory.db')
    index = 0
    for dataset, operator, survived, died in (
        ('high_ds', 'high_op', 8, 2),
        ('mid_ds', 'mid_op', 5, 5),
        ('low_ds', 'low_op', 2, 8),
    ):
        for _ in range(survived):
            storage.create_trial(_trial(index, dataset, operator, 'kept')); index += 1
        for _ in range(died):
            storage.create_trial(_trial(index, dataset, operator, 'rejected')); index += 1
    yield IdeaPriorityScorer(DatasetOperatorLedger(MemoryBankQueryAPI(storage=storage)))
    storage.close()


def test_synthetic_known_ev_set_ranks_sensibly(scorer):
    ranked = scorer.rank_hypotheses([
        HypothesisIdea('low', 'low EV', ('low_ds',), ('low_op',)),
        HypothesisIdea('high', 'high EV', ('high_ds',), ('high_op',)),
        HypothesisIdea('mid', 'medium EV', ('mid_ds',), ('mid_op',)),
    ])
    assert [item.hypothesis_id for item in ranked] == ['high', 'mid', 'low']
    assert ranked[0].priority_score > ranked[1].priority_score > ranked[2].priority_score


def test_formula_uses_existing_beta_expected_value_and_ledger_counts(scorer):
    result = scorer.score_hypothesis(HypothesisIdea('high', 'h', ('high_ds',), ()))
    assert result.priority_score == pytest.approx((1 + 8) / (2 + 10))
    assert result.evidence_observations == 10
    assert 'not calibrated financial expected value' in result.reasoning


def test_equal_scores_are_deterministic_and_duplicates_rejected(scorer):
    ranked = scorer.rank_hypotheses([
        HypothesisIdea('b', 'same', ('mid_ds',), ()),
        HypothesisIdea('a', 'same', ('mid_ds',), ()),
    ])
    assert [item.hypothesis_id for item in ranked] == ['a', 'b']
    with pytest.raises(ValueError, match='unique'):
        scorer.rank_hypotheses([HypothesisIdea('a', 'x'), HypothesisIdea('a', 'y')])


def test_missing_evidence_is_explicit_and_ranks_last(scorer):
    missing = scorer.score_hypothesis(HypothesisIdea('new', 'new idea', ('unknown',), ('new_op',)))
    assert missing.priority_score is None
    assert missing.missing_datasets == ('unknown',)
    assert missing.missing_operators == ('new_op',)
    ranked = scorer.rank_hypotheses([
        HypothesisIdea('new', 'new'),
        HypothesisIdea('known', 'known', ('mid_ds',), ()),
    ])
    assert [item.hypothesis_id for item in ranked] == ['known', 'new']


def test_partial_evidence_scores_known_items_and_reports_missing(scorer):
    result = scorer.score_hypothesis(
        HypothesisIdea('partial', 'partly known', ('high_ds', 'unknown'), ('high_op',))
    )
    assert result.priority_score == pytest.approx((1 + 8) / (2 + 10))
    assert result.evidence_items == 2
    assert result.missing_datasets == ('unknown',)


def test_malformed_input_and_existing_bandit_behavior(scorer):
    with pytest.raises(ValueError, match='hypothesis_id'):
        scorer.score_hypothesis(HypothesisIdea('', 'text'))
    with pytest.raises(ValueError, match='non-empty strings'):
        scorer.score_hypothesis(HypothesisIdea('bad', 'text', ('',), ()))
    bandit = ThompsonSamplingBandit()
    bandit.update('arm', 1.0)
    assert bandit.get_arm_stats('arm')['expected_value'] == pytest.approx(2 / 3)
