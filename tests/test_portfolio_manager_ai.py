from core.defender import DefenderVerdict
from core.portfolio import PortfolioManagerAI


def defender(score):
    return DefenderVerdict("trial-1", score, "existing Defender reasoning", None, (), timestamp="2026-08-18T00:00:00+00:00")


def fleet(novelty, *, pair_count=3, members=None, nearest="fleet-1"):
    return {"probability_of_real": novelty, "evaluated_pair_count": pair_count, "fleet_member_ids": members or ["fleet-1", "fleet-2"], "nearest_trial_id": nearest, "reasoning": "real 3.2 evidence"}


def test_redundant_candidate_scores_low_even_with_strong_defender():
    result = PortfolioManagerAI().evaluate(defender(.95), fleet(.05))
    assert result.classification == "LOW MARGINAL VALUE"
    assert result.marginal_value_score < .4
    assert result.advisory


def test_novel_candidate_scores_high():
    result = PortfolioManagerAI().evaluate(defender(.8), fleet(.95))
    assert result.classification == "HIGH MARGINAL VALUE"
    assert result.marginal_value_score > .7


def test_weaker_defender_novel_reflects_both_inputs():
    result = PortfolioManagerAI().evaluate(defender(.3), fleet(.95))
    assert .3 < result.marginal_value_score < .7
    assert "Defender" in result.reasoning and "non-redundancy" in result.reasoning


def test_insufficient_correlation_is_not_novel():
    result = PortfolioManagerAI().evaluate(defender(.95), fleet(.95, pair_count=0))
    assert result.classification == "INSUFFICIENT EVIDENCE"
    assert result.marginal_value_score is None


def test_upstream_failures_and_invalid_defender_are_explicit():
    failed = PortfolioManagerAI().evaluate(defender(.8), {"failure": "tracker offline"})
    invalid = PortfolioManagerAI().evaluate({"target_trial_id": "x"}, fleet(.9))
    assert failed.evidence_sufficient is False and failed.classification == "INSUFFICIENT EVIDENCE"
    assert invalid.evidence_sufficient is False and invalid.classification == "INSUFFICIENT EVIDENCE"
