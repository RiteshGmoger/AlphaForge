from __future__ import annotations

from core.cost_roi import CostROIDataLayer
from core.llm_client import DeepSeekChatClient
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import LLMUsageEvent, TrialRecordStorage


def setup(tmp_path):
    storage = TrialRecordStorage(tmp_path / "memory.db")
    writer = MemoryBankWriter(storage)
    query = MemoryBankQueryAPI(storage)
    return storage, writer, query, CostROIDataLayer(query)


def trial(writer, decision):
    return writer.log_trial(
        {
            "expression_text": "rank(close)",
            "final_decision": decision,
        }
    )


def event(event_id, trial_id, cost, *, role="explainer_ai", tokens=100):
    return LLMUsageEvent(
        event_id=event_id,
        trial_id=trial_id,
        role=role,
        provider="deepseek",
        model="deepseek-chat",
        tier="reasoning",
        prompt_tokens=tokens // 2,
        completion_tokens=tokens // 2,
        total_tokens=tokens,
        monetary_cost=cost,
        timestamp="2026-08-18T10:00:00+00:00",
    )


def test_basic_cost_per_survivor_uses_attributable_spend(tmp_path):
    storage, writer, query, layer = setup(tmp_path)
    a = trial(writer, "kept")
    b = trial(writer, "rejected")
    c = trial(writer, "submitted")
    writer.log_llm_usage(event("a", a, 2.0))
    writer.log_llm_usage(event("b", b, 3.0))
    writer.log_llm_usage(event("c", c, 5.0))

    result = layer.build()

    assert result.total_monetary_cost == 10.0
    assert result.survivor_count == 2
    assert result.spend_on_survivors_cost == 7.0
    assert result.cost_per_survivor == 3.5
    assert result.acceptance_data_available is False
    assert result.cost_per_accepted_alpha is None
    assert result.total_tokens == 300
    assert query.get_by_id(a).final_decision == "kept"
    storage.close()


def test_zero_survivors_never_returns_fake_zero_cost(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    rejected = trial(writer, "rejected")
    writer.log_llm_usage(event("r", rejected, 4.0))
    result = layer.build()
    assert result.survivor_count == 0
    assert result.cost_per_survivor is None
    storage.close()


def test_acceptance_metric_is_unavailable_without_real_accepted_state(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    submitted = trial(writer, "submitted")
    writer.log_llm_usage(event("s", submitted, 4.0))
    result = layer.build()
    assert result.accepted_count == 0
    assert result.acceptance_data_available is False
    assert result.cost_per_accepted_alpha is None
    storage.close()


def test_unlinked_spend_is_reported_separately(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    writer.log_llm_usage(event("unlinked", None, 9.0))
    result = layer.build()
    assert result.total_monetary_cost == 9.0
    assert result.unlinked_events == 1
    assert result.linked_events == 0
    assert result.survivor_count == 0
    assert result.cost_per_survivor is None
    storage.close()


def test_missing_cost_preserves_tokens_and_marks_money_unavailable(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    kept = trial(writer, "kept")
    writer.log_llm_usage(event("missing-cost", kept, None, tokens=240))
    result = layer.build()
    assert result.total_tokens == 240
    assert result.events_missing_tokens == 0
    assert result.total_monetary_cost is None
    assert result.events_missing_cost == 1
    assert result.spend_on_survivors_cost is None
    assert result.cost_per_survivor is None
    storage.close()


def test_missing_tokens_are_not_silently_zero_filled(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    kept = trial(writer, "kept")
    writer.log_llm_usage(
        LLMUsageEvent(
            event_id="missing-tokens",
            trial_id=kept,
            role="critic_ai",
            provider="ollama",
            model="local",
            tier="local",
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            monetary_cost=None,
            timestamp="2026-08-18T10:00:00+00:00",
        )
    )
    result = layer.build()
    assert result.total_tokens is None
    assert result.events_missing_tokens == 1
    storage.close()


def test_role_model_tier_breakdown_and_duplicate_protection(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    kept = trial(writer, "kept")
    usage = event("same-event", kept, 2.0, role="critic_ai", tokens=50)
    writer.log_llm_usage(usage)
    writer.log_llm_usage(usage)
    result = layer.build()
    assert result.total_events == 1
    assert result.breakdown[0]["role"] == "critic_ai"
    assert result.breakdown[0]["tier"] == "reasoning"
    assert result.breakdown[0]["event_count"] == 1
    storage.close()


def test_explicit_window_excludes_events_outside_range(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    kept = trial(writer, "kept")
    writer.log_llm_usage(event("early", kept, 2.0))
    writer.log_llm_usage(
        LLMUsageEvent(
            event_id="late",
            trial_id=kept,
            role="explainer_ai",
            provider="deepseek",
            model="deepseek-chat",
            tier="reasoning",
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            monetary_cost=3.0,
            timestamp="2026-08-19T10:00:00+00:00",
        )
    )
    result = layer.build(
        start="2026-08-18T00:00:00+00:00",
        end="2026-08-18T23:59:59+00:00",
    )
    assert result.total_events == 1
    assert result.total_monetary_cost == 2.0
    storage.close()


class UsageResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {
            "id": "gateway-request-1",
            "choices": [{"message": {"content": "model output"}}],
            "usage": {
                "prompt_tokens": 40,
                "completion_tokens": 10,
                "total_tokens": 50,
            },
        }


class UsageSession:
    def post(self, *args, **kwargs):
        return UsageResponse()


def test_real_deepseek_client_usage_flows_into_real_data_layer(tmp_path):
    storage, writer, _, layer = setup(tmp_path)
    kept = trial(writer, "kept")
    client = DeepSeekChatClient(
        api_key="test-key",
        session=UsageSession(),
        usage_writer=writer,
    )
    assert client.complete(
        system_prompt="system",
        user_prompt="prompt",
        role="explainer_ai",
        trial_id=kept,
        tier="reasoning",
    ) == "model output"
    result = layer.build()
    assert result.total_events == 1
    assert result.total_tokens == 50
    assert result.events_missing_cost == 1
    assert result.total_monetary_cost is None
    assert result.breakdown[0]["provider"] == "deepseek"
    storage.close()
