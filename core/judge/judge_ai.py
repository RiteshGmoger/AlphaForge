"""Module 2.15: evidence-grounded arbitration of agent disagreement.

The Judge is a deterministic policy over existing Critic, Defender, and
Skeptic outputs. It never recomputes Defender statistics and never changes
the Trial Record's final decision. An optional existing ChatModel may supply
explanatory prose, but only after strict evidence-ID validation; the model
cannot choose the verdict or introduce unsupported evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from ..llm_client import ChatModel
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI


@dataclass(frozen=True)
class JudgeConfig:
    defender_strong_threshold: float = 0.70
    defender_weak_threshold: float = 0.35
    skeptic_counter_change_threshold: float = 0.50

    def __post_init__(self) -> None:
        if not 0.0 <= self.defender_weak_threshold < self.defender_strong_threshold <= 1.0:
            raise ValueError("Defender thresholds must satisfy 0 <= weak < strong <= 1")
        if self.skeptic_counter_change_threshold < 0.0:
            raise ValueError("skeptic_counter_change_threshold must be non-negative")


@dataclass(frozen=True)
class JudgeResult:
    trial_id: str
    final_verdict: str
    status: str
    disagreement_summary: tuple[str, ...]
    evidence_hierarchy: tuple[str, ...]
    defender_numbers: Mapping[str, Any]
    evidence_references: tuple[str, ...]
    reasoning: str
    uncertainty: tuple[str, ...] = ()
    model_explanation: Optional[str] = None
    persisted: bool = False
    generated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "trial_id": self.trial_id,
            "final_verdict": self.final_verdict,
            "status": self.status,
            "disagreement_summary": list(self.disagreement_summary),
            "evidence_hierarchy": list(self.evidence_hierarchy),
            "defender_numbers": dict(self.defender_numbers),
            "evidence_references": list(self.evidence_references),
            "reasoning": self.reasoning,
            "uncertainty": list(self.uncertainty),
            "model_explanation": self.model_explanation,
            "persisted": self.persisted,
            "generated_at": self.generated_at,
        }


class JudgeAI:
    """Arbitrate one real or supplied set of agent verdicts.

    ``judge_trial`` reads the three verdict fields through 1.3 and persists
    only the dedicated ``judge_verdict`` field through 1.2. ``arbitrate`` is
    useful for deterministic development fixtures and does not persist unless
    explicitly requested with a writer and trial ID.
    """

    EVIDENCE_HIERARCHY = (
        "Defender hard numerical measurements",
        "Concrete Skeptic perturbation evidence",
        "Concrete Critic findings",
        "Written agent reasoning",
    )

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        writer: Optional[MemoryBankWriter] = None,
        *,
        model: Optional[ChatModel] = None,
        provider_stack: Optional[Any] = None,
        config: Optional[JudgeConfig] = None,
        db_path: str = "generation_two_memory_bank.db",
    ) -> None:
        self.query_api = query_api or MemoryBankQueryAPI(db_path=db_path)
        self.writer = writer
        self.model = model
        # Optional prose only. Absent both, the Judge stays fully deterministic;
        # present, the explanation follows DeepSeek -> Ollama like every other
        # LLM caller. Neither can change the policy verdict.
        self.provider_stack = provider_stack
        self.config = config or JudgeConfig()

    def judge_trial(self, trial_id: str, *, persist: bool = True) -> JudgeResult:
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"no Trial Record with trial_id={trial_id!r}")
        result = self.arbitrate(
            trial_id=trial_id,
            critic=record.critic_verdict,
            defender=record.defender_verdict,
            skeptic=record.skeptic_verdict,
            persist=False,
        )
        if persist and result.status != "INVALID_MODEL_RESPONSE":
            if self.writer is None:
                raise RuntimeError("a MemoryBankWriter is required to persist Judge results")
            payload = result.to_dict()
            payload["persisted"] = True
            self.writer.log_trial({"judge_verdict": payload}, trial_id=trial_id)
            result = self._replace(result, persisted=True)
        return result

    def arbitrate(
        self,
        *,
        trial_id: str,
        critic: Optional[Mapping[str, Any]],
        defender: Optional[Mapping[str, Any]],
        skeptic: Optional[Mapping[str, Any]],
        persist: bool = False,
    ) -> JudgeResult:
        """Return an evidence-grounded result without majority voting."""
        now = _evidence_timestamp(critic, defender, skeptic)
        references = self._references(trial_id, critic, defender, skeptic)
        disagreements = self._disagreements(critic, defender, skeptic)
        numbers = self._defender_numbers(defender)
        uncertainty: list[str] = []

        if not isinstance(defender, Mapping):
            return self._result(trial_id, "UNRESOLVED", "INSUFFICIENT_EVIDENCE", disagreements,
                                numbers, references, "Defender numerical evidence is unavailable.",
                                ("Defender output is missing or malformed.",), now)

        probability = _number(defender.get("probability_of_real"))
        if probability is None:
            return self._result(trial_id, "UNRESOLVED", "INSUFFICIENT_EVIDENCE", disagreements,
                                numbers, references, "Defender probability_of_real is missing or malformed.",
                                ("No canonical Defender aggregate is available.",), now)

        defender_state = (
            "strong" if probability >= self.config.defender_strong_threshold
            else "weak" if probability <= self.config.defender_weak_threshold
            else "intermediate"
        )
        skeptic_state, skeptic_counter = self._skeptic_state(skeptic)
        critic_state = self._critic_state(critic)

        if defender_state == "weak":
            verdict = "REJECT"
            reasoning = f"Defender hard evidence is weak ({probability:.3f}); arbitration rejects despite agent prose."
        elif skeptic_counter:
            verdict = "REJECT"
            reasoning = "Concrete Skeptic perturbation evidence materially counters the Defender case."
        elif defender_state == "strong" and critic_state == "fail":
            verdict = "UNRESOLVED"
            uncertainty.append("Critic rejected the candidate while Defender numerical evidence was strong; the Critic finding requires human review.")
            reasoning = "Strong Defender evidence prevents a direct rejection, but the concrete Critic conflict prevents KEEP."
        elif defender_state == "strong" and (skeptic_state in {"robust", "missing"}):
            verdict = "KEEP"
            reasoning = f"Defender hard evidence is strong ({probability:.3f}) and no concrete higher-priority counter-evidence was found."
        else:
            verdict = "UNRESOLVED"
            uncertainty.append("Evidence is intermediate or incomplete; no forced decision is justified.")
            reasoning = f"Defender evidence is {defender_state} ({probability:.3f}); available agent evidence does not resolve the conflict."

        if critic_state == "missing":
            uncertainty.append("Critic verdict is unavailable.")
        if skeptic_state == "insufficient":
            uncertainty.append("Skeptic reported insufficient evidence.")
        if skeptic_state == "missing":
            uncertainty.append("Skeptic verdict is unavailable.")
        if disagreements:
            reasoning += " Disagreement: " + "; ".join(disagreements) + "."

        explanation = None
        status = "ARBITRATED"
        if self.model is not None or self.provider_stack is not None:
            explanation, model_error = self._model_explanation(
                trial_id, verdict, reasoning, references, critic, defender, skeptic
            )
            if model_error:
                return self._result(trial_id, verdict, "INVALID_MODEL_RESPONSE", disagreements,
                                    numbers, references, reasoning, tuple(uncertainty + [model_error]), now)

        return self._result(trial_id, verdict, status, disagreements, numbers, references,
                            reasoning, tuple(uncertainty), now, explanation)

    def _model_explanation(self, trial_id: str, verdict: str, reasoning: str,
                           references: tuple[str, ...], critic: Any, defender: Any,
                           skeptic: Any) -> tuple[Optional[str], Optional[str]]:
        packet = {
            "trial_id": trial_id,
            "policy_verdict": verdict,
            "policy_reasoning": reasoning,
            "evidence_ids": list(references),
            "critic": _compact(critic),
            "defender": _compact(defender),
            "skeptic": _compact(skeptic),
        }
        system_prompt = (
            "You explain a deterministic Judge arbitration. Do not change the policy_verdict. "
            "Return JSON only: {\"explanation\": string, \"citations\": [evidence_id]}. "
            "Cite only supplied evidence IDs."
        )
        user_prompt = json.dumps(packet, sort_keys=True)
        try:
            if self.model is not None:
                raw = self.model.complete(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=0.0,
                    max_tokens=500,
                    json_response=True,
                    role="judge_ai",
                    trial_id=trial_id,
                )
            else:
                raw = self.provider_stack.route(
                    role="judge_ai",
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=0.0,
                    max_tokens=500,
                    json_response=True,
                    trial_id=trial_id,
                ).text
            payload = json.loads(raw)
            if not isinstance(payload, dict) or not isinstance(payload.get("explanation"), str):
                return None, "Judge model response is missing a string explanation."
            citations = payload.get("citations")
            if not isinstance(citations, list) or not citations or not all(isinstance(item, str) for item in citations):
                return None, "Judge model response must contain non-empty string citations."
            unknown = sorted(set(citations) - set(references))
            if unknown:
                return None, f"Judge model cited unsupported evidence IDs: {unknown}."
            return payload["explanation"].strip(), None
        except Exception as exc:
            return None, f"Judge model response was invalid: {exc}"

    def _result(self, trial_id: str, verdict: str, status: str, disagreements: list[str],
                numbers: dict[str, Any], references: tuple[str, ...], reasoning: str,
                uncertainty: tuple[str, ...], generated_at: str,
                explanation: Optional[str] = None) -> JudgeResult:
        return JudgeResult(trial_id, verdict, status, tuple(disagreements), self.EVIDENCE_HIERARCHY,
                           numbers, references, reasoning, uncertainty, explanation, False, generated_at)

    @staticmethod
    def _replace(result: JudgeResult, **changes: Any) -> JudgeResult:
        values = result.to_dict()
        values.update(changes)
        values["disagreement_summary"] = tuple(values["disagreement_summary"])
        values["evidence_hierarchy"] = tuple(values["evidence_hierarchy"])
        values["evidence_references"] = tuple(values["evidence_references"])
        values["uncertainty"] = tuple(values["uncertainty"])
        return JudgeResult(**values)

    @staticmethod
    def _critic_state(critic: Any) -> str:
        if not isinstance(critic, Mapping):
            return "missing"
        verdict = str(critic.get("verdict", "")).lower()
        return "pass" if verdict in {"pass", "keep", "kept"} else "fail" if verdict in {"fail", "reject", "rejected"} else "unknown"

    def _skeptic_state(self, skeptic: Any) -> tuple[str, bool]:
        if not isinstance(skeptic, Mapping):
            return "missing", False
        verdict = str(skeptic.get("verdict", "")).lower()
        payload = skeptic.get("verdict_payload") if isinstance(skeptic.get("verdict_payload"), Mapping) else {}
        perturbations = payload.get("perturbations", []) if isinstance(payload, Mapping) else []
        counter = verdict in {"sensitive", "suspected_issue"}
        if isinstance(perturbations, list):
            for item in perturbations:
                if not isinstance(item, Mapping):
                    continue
                if item.get("result") == "sensitive" or bool(item.get("sign_flip")):
                    change = _number(item.get("relative_change")) or 0.0
                    counter = counter or change >= self.config.skeptic_counter_change_threshold
        if counter:
            return "counter", True
        if verdict in {"robust_under_tests", "robust"}:
            return "robust", False
        if verdict == "insufficient_evidence":
            return "insufficient", False
        return "unknown", False

    @staticmethod
    def _defender_numbers(defender: Any) -> dict[str, Any]:
        if not isinstance(defender, Mapping):
            return {}
        out: dict[str, Any] = {}
        for key in ("probability_of_real", "dsr", "pbo", "correlation", "cross_region", "regime", "complexity_penalty"):
            if key in defender and isinstance(defender[key], (int, float)) and not isinstance(defender[key], bool):
                out[key] = defender[key]
        subchecks = defender.get("subcheck_results")
        if isinstance(subchecks, (list, tuple)):
            out["subcheck_results"] = [item for item in subchecks if isinstance(item, Mapping)]
            out["subcheck_details"] = {
                str(item["check_name"]): _compact(item.get("details", {}))
                for item in subchecks
                if isinstance(item, Mapping) and item.get("check_name")
            }
        return out

    @staticmethod
    def _references(trial_id: str, critic: Any, defender: Any, skeptic: Any) -> tuple[str, ...]:
        refs: list[str] = []
        if isinstance(critic, Mapping):
            refs.append(f"critic:{trial_id}")
        if isinstance(defender, Mapping):
            refs.append(f"defender:{trial_id}")
            for item in defender.get("subcheck_results", ()) if isinstance(defender.get("subcheck_results"), (list, tuple)) else ():
                if isinstance(item, Mapping) and item.get("check_name"):
                    refs.append(f"defender:{trial_id}:{item['check_name']}")
        if isinstance(skeptic, Mapping):
            refs.append(f"skeptic:{trial_id}")
            payload = skeptic.get("verdict_payload")
            if isinstance(payload, Mapping) and isinstance(payload.get("perturbations"), list):
                for item in payload["perturbations"]:
                    if isinstance(item, Mapping) and item.get("perturbation_name"):
                        refs.append(f"skeptic:{trial_id}:{item['perturbation_name']}")
        return tuple(dict.fromkeys(refs))

    def _disagreements(self, critic: Any, defender: Any, skeptic: Any) -> list[str]:
        items: list[str] = []
        c = JudgeAI._critic_state(critic)
        s = str(skeptic.get("verdict", "missing")) if isinstance(skeptic, Mapping) else "missing"
        if c not in {"missing", "unknown"} and isinstance(defender, Mapping):
            probability = _number(defender.get("probability_of_real"))
            if probability is not None:
                d = "strong" if probability >= 0.70 else "weak" if probability <= 0.35 else "intermediate"
                if (c == "pass" and d == "weak") or (c == "fail" and d == "strong"):
                    items.append(f"Critic={c} conflicts with Defender={d} ({probability:.3f})")
        skeptic_state, skeptic_counter = self._skeptic_state(skeptic)
        if isinstance(defender, Mapping) and isinstance(skeptic, Mapping):
            probability = _number(defender.get("probability_of_real"))
            if probability is not None and probability >= self.config.defender_strong_threshold and skeptic_counter:
                items.append(f"Defender strong ({probability:.3f}) conflicts with Skeptic={s}")
        return items


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _compact(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _compact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_compact(v) for v in value]
    return value


def _evidence_timestamp(*values: Any) -> str:
    """Use an upstream timestamp so identical evidence produces identical output."""
    for value in values:
        if isinstance(value, Mapping) and isinstance(value.get("timestamp"), str):
            return value["timestamp"]
    return ""
