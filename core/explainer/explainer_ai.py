"""Module 2.9: advisory, evidence-grounded economic explanation."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Mapping

from ..critic.critic_ai import AgentVerdictEnvelope
from ..llm_client import ChatModel
from ..model_routing import LLMRouter, LOCAL
from ..provider_policy import ProviderStack
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from ollama import OllamaManager


class ExplanationUnavailableError(RuntimeError):
    """Raised when a valid grounded explanation cannot be produced."""


class ExplainerAI:
    """Explain an existing survivor without changing its validation decision."""

    _SURVIVOR_DECISIONS = frozenset({"kept", "submitted"})
    _SYSTEM_PROMPT = (
        "You are an economic-rationale explainer for quantitative alpha research. "
        "Explain only from supplied evidence. Separate observed facts from tentative "
        "economic interpretations. Do not calculate statistics, approve/reject the alpha, "
        "or claim causality. Return one JSON object with keys rationale, mechanisms, "
        "observed_facts, interpretations, and limitations. "
        "All except rationale are arrays of strings. Use an empty mechanisms list and say "
        "evidence is insufficient when no defensible mechanism is grounded."
    )

    def __init__(
        self,
        query_api: MemoryBankQueryAPI,
        writer: MemoryBankWriter,
        model: ChatModel | None = None,
        router: LLMRouter | None = None,
        local_model: OllamaManager | None = None,
        *,
        agent_version: str = "2.9.0",
    ) -> None:
        self.query_api = query_api
        self.writer = writer
        self.model = model
        self.local_model = local_model or (None if model is not None else OllamaManager())
        self.router = router or LLMRouter()
        # DeepSeek primary, Ollama secondary -- the stack owns the ordering and
        # the usage rows so this agent does not duplicate either.
        self.provider_stack = (
            None
            if model is not None
            else ProviderStack(
                ollama=self.local_model, router=self.router, usage_writer=writer
            )
        )
        self.reasoning_model = (
            None if self.provider_stack is None else self.provider_stack.deepseek
        )
        self.agent_version = agent_version

    def explain(self, trial_id: str) -> AgentVerdictEnvelope:
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"no Trial Record with trial_id={trial_id!r}")
        if record.final_decision not in self._SURVIVOR_DECISIONS:
            raise ValueError(
                f"trial {trial_id!r} is not a canonical survivor; "
                f"final_decision={record.final_decision!r}"
            )

        evidence = {
            "trial_id": record.trial_id,
            "expression": record.expression_text,
            "hypothesis": record.hypothesis_text,
            "metrics": record.metrics,
            "region": record.region,
            "universe": record.universe,
            "datasets_used": record.datasets_used,
            "operators_used": record.operators_used,
            "defender_verdict": record.defender_verdict,
        }
        prompt = self._build_prompt(evidence)
        try:
            if self.model is not None:
                raw = self.model.complete(
                    system_prompt=self._SYSTEM_PROMPT, user_prompt=prompt
                )
                model_name = f"{self.model.provider}:{self.model.model}"
            else:
                routed = self.provider_stack.route(
                    role="explainer_ai",
                    system_prompt=self._SYSTEM_PROMPT,
                    user_prompt=prompt,
                    temperature=0.2,
                    max_tokens=900,
                    json_response=True,
                    trial_id=trial_id,
                )
                raw = routed.text
                answering = (
                    self.local_model
                    if routed.selected_tier == LOCAL
                    else self.reasoning_model
                )
                model_name = (
                    f"{routed.selected_tier}:"
                    f"{getattr(answering, 'model', 'configured')}"
                )
            payload = self._parse_response(raw)
            self._validate_grounding(payload, evidence)
        except Exception as exc:
            raise ExplanationUnavailableError(
                f"economic explanation unavailable: {exc}"
            ) from exc

        envelope = AgentVerdictEnvelope(
            agent_name="explainer_ai",
            agent_version=self.agent_version,
            target_trial_id=trial_id,
            verdict="advisory",
            score=0.0,
            confidence=0.0,
            reasoning=payload["rationale"],
            model=model_name,
            prompt=prompt,
            timestamp=datetime.now(timezone.utc).isoformat(),
            verdict_payload={
                **payload,
                "advisory_only": True,
                "evidence": evidence,
            },
        )
        self.writer.log_trial(
            {"explainer_verdict": envelope.to_dict()}, trial_id=trial_id
        )
        return envelope

    @staticmethod
    def _build_prompt(evidence: Mapping[str, Any]) -> str:
        return "Explain this survivor using only the following evidence:\n" + json.dumps(
            evidence, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )

    @staticmethod
    def _parse_response(raw: str) -> dict[str, Any]:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("model returned an empty explanation")
        text = raw.strip()
        if text.startswith("```"):
            text = "\n".join(
                line
                for line in text.splitlines()
                if not line.strip().startswith("```")
            ).strip()
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("model response is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("model response must be a JSON object")
        allowed = {
            "rationale",
            "mechanisms",
            "observed_facts",
            "interpretations",
            "limitations",
        }
        unexpected = sorted(set(payload) - allowed)
        if unexpected:
            raise ValueError(f"model response contains unexpected fields: {unexpected}")

        rationale = payload.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            raise ValueError("model response requires a non-empty rationale")
        normalized: dict[str, Any] = {"rationale": rationale.strip()}
        for field in (
            "mechanisms",
            "observed_facts",
            "interpretations",
            "limitations",
        ):
            value = payload.get(field)
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item.strip() for item in value
            ):
                raise ValueError(
                    f"model response requires {field} to be an array of non-empty strings"
                )
            normalized[field] = [item.strip() for item in value]
        if not normalized["observed_facts"]:
            raise ValueError("model response must preserve at least one observed fact")
        if not normalized["limitations"]:
            raise ValueError("model response must state at least one limitation")
        return normalized

    @staticmethod
    def _validate_grounding(
        payload: Mapping[str, Any], evidence: Mapping[str, Any]
    ) -> None:
        observed = " ".join(payload["observed_facts"]).lower()
        anchors = [
            evidence.get("expression"),
            evidence.get("hypothesis"),
            *evidence.get("metrics", {}).keys(),
            *evidence.get("datasets_used", []),
            *evidence.get("operators_used", []),
        ]
        usable = [
            str(anchor).strip().lower()
            for anchor in anchors
            if anchor is not None and str(anchor).strip()
        ]
        if not any(anchor in observed for anchor in usable):
            raise ValueError(
                "model observed_facts do not reference supplied candidate evidence"
            )
