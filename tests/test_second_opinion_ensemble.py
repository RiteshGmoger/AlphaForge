import json
from datetime import datetime, timezone

import pytest

from core.ensemble import EnsembleStatus, SecondOpinionEnsemble
from core.model_routing import LLMRouter


class DeepSeek:
    model = "deepseek-test"
    def __init__(self, response): self.response = response
    def complete(self, **kwargs): return self.response


class Ollama:
    model = "ollama-test"
    def __init__(self, response): self.response = response
    def generate(self, *args, **kwargs): return self.response


def response(verdict, confidence):
    return json.dumps({"verdict": verdict, "confidence": confidence, "reasoning": verdict, "evidence": [verdict]})


NOW = datetime(2026, 8, 20, 23, tzinfo=timezone.utc)


def test_known_disagreement_requires_human_review():
    result = SecondOpinionEnsemble(deepseek=DeepSeek(response("plausible", .8)), ollama=Ollama(response("implausible", .7))).review("value mean reversion", now=NOW)
    assert result.status == EnsembleStatus.DISAGREEMENT_REQUIRES_HUMAN_REVIEW
    assert result.requires_human_review
    assert len(result.opinions) == 2


def test_agreement_does_not_auto_decide():
    result = SecondOpinionEnsemble(deepseek=DeepSeek(response("plausible", .8)), ollama=Ollama(response("plausible", .82))).review("value mean reversion", now=NOW)
    assert result.status == EnsembleStatus.AGREEMENT
    assert not result.requires_human_review
    assert not hasattr(result, "decision")


def test_provider_failure_is_explicit():
    result = SecondOpinionEnsemble(deepseek=DeepSeek("not-json"), ollama=Ollama(response("uncertain", .4))).review("hypothesis", now=NOW)
    assert result.status == EnsembleStatus.PROVIDER_ERROR
    assert result.opinions[0].error


def test_malformed_contract_is_not_silently_accepted():
    result = SecondOpinionEnsemble(deepseek=DeepSeek(response("plausible", 2)), ollama=Ollama(response("plausible", .5))).review("hypothesis", now=NOW)
    assert result.status == EnsembleStatus.PROVIDER_ERROR


def test_router_snapshot_is_taken_from_real_53_boundary():
    result = SecondOpinionEnsemble(deepseek=DeepSeek(response("uncertain", .5)), ollama=Ollama(response("uncertain", .5)), router=LLMRouter()).review("hypothesis", now=NOW)
    assert "valid_tiers" in result.routing_snapshot


def test_empty_hypothesis_rejected():
    ensemble = SecondOpinionEnsemble(deepseek=DeepSeek(response("uncertain", .5)), ollama=Ollama(response("uncertain", .5)))
    with pytest.raises(ValueError):
        ensemble.review("   ")
