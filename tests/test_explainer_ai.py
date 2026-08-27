from __future__ import annotations

import json

import pytest

from core.critic.critic_ai import AgentVerdictEnvelope
from core.explainer import ExplanationUnavailableError, ExplainerAI
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


class Model:
    provider = "fixture"
    model = "economic-stories-v1"

    def __init__(self, response: str | Exception):
        self.response = response
        self.prompts: list[str] = []

    def complete(self, *, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append(user_prompt)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def response(
    *,
    rationale: str,
    mechanism: str | None,
    observed: str,
    interpretation: str,
    limitation: str = "This is an economic hypothesis, not causal proof.",
) -> str:
    return json.dumps(
        {
            "rationale": rationale,
            "mechanisms": [] if mechanism is None else [mechanism],
            "observed_facts": [observed],
            "interpretations": [interpretation],
            "limitations": [limitation],
        }
    )


def services(tmp_path):
    storage = TrialRecordStorage(tmp_path / "memory.db")
    return storage, MemoryBankWriter(storage), MemoryBankQueryAPI(storage)


def survivor(writer, *, expression, hypothesis, metrics=None, decision="kept"):
    return writer.log_trial(
        {
            "expression_text": expression,
            "hypothesis_text": hypothesis,
            "metrics": metrics or {"sharpe": 1.4},
            "datasets_used": ["prices"],
            "operators_used": ["ts_rank"],
            "final_decision": decision,
            "defender_verdict": {"probability_of_real": 0.61},
        }
    )


@pytest.mark.parametrize(
    ("expression", "hypothesis", "mechanism", "keyword"),
    [
        (
            "ts_rank(close / ts_delay(close, 20), 20)",
            "Investors underreact to persistent price information.",
            "behavioral underreaction",
            "underreact",
        ),
        (
            "rank(book_value / market_cap)",
            "Cheap firms compensate investors for distress exposure.",
            "risk premium",
            "distress",
        ),
        (
            "rank(return_on_equity)",
            "Profitable firms exhibit persistent operating quality.",
            "fundamental persistence",
            "quality",
        ),
        (
            "-rank(spread * volume)",
            "Temporary liquidity pressure reverses after demanding immediacy.",
            "liquidity",
            "liquidity",
        ),
        (
            "rank(mystery_field)",
            "No clear mechanism is known.",
            None,
            "insufficient",
        ),
    ],
)
def test_five_grounded_alpha_stories(
    tmp_path, expression, hypothesis, mechanism, keyword
):
    storage, writer, query = services(tmp_path)
    trial_id = survivor(writer, expression=expression, hypothesis=hypothesis)
    rationale = (
        "Evidence is insufficient for a defensible economic mechanism."
        if mechanism is None
        else f"The supplied hypothesis is consistent with {keyword} effects."
    )
    model = Model(
        response(
            rationale=rationale,
            mechanism=mechanism,
            observed=f"The stored expression is {expression}.",
            interpretation=(
                "No mechanism can be supported from the supplied fields."
                if mechanism is None
                else f"This may reflect {keyword}; it is not established fact."
            ),
        )
    )

    verdict = ExplainerAI(query, writer, model).explain(trial_id)

    assert isinstance(verdict, AgentVerdictEnvelope)
    assert verdict.verdict == "advisory"
    assert verdict.verdict_payload["advisory_only"] is True
    assert keyword in (
        verdict.reasoning + " ".join(verdict.verdict_payload["interpretations"])
    ).lower()
    assert expression in model.prompts[0]
    assert hypothesis in model.prompts[0]
    persisted = query.get_by_id(trial_id)
    assert persisted.explainer_verdict["target_trial_id"] == trial_id
    assert persisted.final_decision == "kept"
    assert query.query() == [persisted]
    storage.close()


def test_different_candidate_evidence_produces_different_grounded_output(tmp_path):
    storage, writer, query = services(tmp_path)
    first = survivor(writer, expression="rank(value)", hypothesis="value premium")
    second = survivor(writer, expression="rank(momentum)", hypothesis="underreaction")
    first_model = Model(
        response(
            rationale="A tentative value rationale.",
            mechanism="risk premium",
            observed="The expression is rank(value).",
            interpretation="This may reflect compensated value risk.",
        )
    )
    second_model = Model(
        response(
            rationale="A tentative momentum rationale.",
            mechanism="behavioral underreaction",
            observed="The expression is rank(momentum).",
            interpretation="This may reflect delayed price response.",
        )
    )
    one = ExplainerAI(query, writer, first_model).explain(first)
    two = ExplainerAI(query, writer, second_model).explain(second)
    assert one.reasoning != two.reasoning
    assert one.verdict_payload["evidence"] != two.verdict_payload["evidence"]
    storage.close()


@pytest.mark.parametrize(
    "bad_response",
    [
        "",
        "not-json",
        "{}",
        json.dumps(
            {
                "rationale": "Generic story.",
                "mechanisms": ["behavior"],
                "observed_facts": ["Markets sometimes move."],
                "interpretations": ["Investors may react."],
                "limitations": ["Uncertain."],
            }
        ),
    ],
)
def test_invalid_or_ungrounded_model_output_is_not_persisted(tmp_path, bad_response):
    storage, writer, query = services(tmp_path)
    trial_id = survivor(writer, expression="rank(close)", hypothesis="price behavior")
    with pytest.raises(ExplanationUnavailableError):
        ExplainerAI(query, writer, Model(bad_response)).explain(trial_id)
    assert query.get_by_id(trial_id).explainer_verdict is None
    storage.close()


def test_model_failure_and_unavailable_gateway_are_explicit(tmp_path, monkeypatch):
    storage, writer, query = services(tmp_path)
    trial_id = survivor(writer, expression="rank(close)", hypothesis="price behavior")
    with pytest.raises(ExplanationUnavailableError, match="timeout"):
        ExplainerAI(query, writer, Model(TimeoutError("timeout"))).explain(trial_id)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ExplanationUnavailableError, match="not configured"):
        ExplainerAI(query, writer).explain(trial_id)
    assert query.get_by_id(trial_id).explainer_verdict is None
    storage.close()


@pytest.mark.parametrize("decision", [None, "rejected"])
def test_explainer_does_not_define_survivors(tmp_path, decision):
    storage, writer, query = services(tmp_path)
    trial_id = survivor(
        writer,
        expression="rank(close)",
        hypothesis="price behavior",
        decision=decision,
    )
    with pytest.raises(ValueError, match="not a canonical survivor"):
        ExplainerAI(query, writer, Model("{}")).explain(trial_id)
    assert query.get_by_id(trial_id).explainer_verdict is None
    storage.close()
