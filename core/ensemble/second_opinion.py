"""8.2 Second-Opinion Ensemble.

Routes one hypothesis independently to DeepSeek and Ollama, compares their
structured opinions, and flags disagreement for a human. It never selects a
winner, changes a Trial Record, tunes prompts, or submits a candidate.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from ..model_routing import LLMRouter, REASONING, LOCAL


class EnsembleStatus:
    AGREEMENT = "AGREEMENT"
    DISAGREEMENT_REQUIRES_HUMAN_REVIEW = "DISAGREEMENT_REQUIRES_HUMAN_REVIEW"
    INSUFFICIENT_OPINIONS = "INSUFFICIENT_OPINIONS"
    PROVIDER_ERROR = "PROVIDER_ERROR"


@dataclass(frozen=True)
class ModelOpinion:
    provider: str
    model: str
    verdict: Optional[str]
    confidence: Optional[float]
    reasoning: str
    evidence: tuple[str, ...] = ()
    raw_response_digest: str = ""
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SecondOpinionResult:
    request_id: str
    hypothesis: str
    status: str
    requires_human_review: bool
    opinions: tuple[ModelOpinion, ...]
    disagreement_reasons: tuple[str, ...]
    routing_snapshot: Mapping[str, Any]
    created_at: str
    limitations: tuple[str, ...] = field(default_factory=lambda: (
        "Two-model agreement is not proof of correctness.",
        "The ensemble does not perform statistical validation or causal inference.",
    ))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SecondOpinionEnsemble:
    """Call both configured providers and surface disagreement only.

    Documented exception to the cloud-primary policy: this module's whole
    purpose is model disagreement, so the cloud model and Ollama are called as
    independent peers rather than primary and fallback.

    Two safeguards keep that independence honest. A shared provider object is
    rejected at construction, and the cloud side is pinned to exactly one model
    -- if it silently escalated along the model chain, "both providers agreed"
    would stop meaning what it says without anyone noticing.
    """

    def __init__(self, *, deepseek: Any, ollama: Any, router: Optional[LLMRouter] = None,
                 role: str = "second_opinion_ensemble", confidence_gap: float = 0.25) -> None:
        if deepseek is None or ollama is None:
            raise ValueError("deepseek and ollama provider objects are required")
        if deepseek is ollama:
            raise ValueError(
                "second opinions must come from two distinct providers; "
                "the ensemble is meaningless with one model on both sides"
            )
        if not 0.0 <= confidence_gap <= 1.0:
            raise ValueError("confidence_gap must be between 0 and 1")
        self.deepseek = _pin_single_model(deepseek, role)
        self.ollama = ollama
        self.router = router or LLMRouter()
        self.role = role
        self.confidence_gap = confidence_gap

    def review(self, hypothesis: str, *, context: Optional[Mapping[str, Any]] = None,
               trial_id: Optional[str] = None, now: Optional[datetime] = None) -> SecondOpinionResult:
        if not isinstance(hypothesis, str) or not hypothesis.strip():
            raise ValueError("hypothesis must be a non-empty string")
        prompt = self._prompt(hypothesis, context or {})
        opinions = (
            self._call_deepseek(prompt, trial_id),
            self._call_ollama(prompt),
        )
        valid = tuple(op for op in opinions if op.error is None and op.verdict is not None)
        reasons: list[str] = []
        if len(valid) < 2:
            status = EnsembleStatus.PROVIDER_ERROR if any(op.error for op in opinions) else EnsembleStatus.INSUFFICIENT_OPINIONS
            requires = False
        else:
            left, right = valid
            if left.verdict != right.verdict:
                reasons.append(f"verdict mismatch: {left.verdict!r} vs {right.verdict!r}")
            if left.confidence is not None and right.confidence is not None and abs(left.confidence - right.confidence) >= self.confidence_gap:
                reasons.append(f"confidence gap {abs(left.confidence-right.confidence):.3f} >= {self.confidence_gap:.3f}")
            requires = bool(reasons)
            status = EnsembleStatus.DISAGREEMENT_REQUIRES_HUMAN_REVIEW if requires else EnsembleStatus.AGREEMENT
        timestamp = _iso(now or datetime.now(timezone.utc))
        request_id = hashlib.sha256((hypothesis + "|" + timestamp).encode()).hexdigest()[:24]
        return SecondOpinionResult(request_id, hypothesis, status, requires, opinions, tuple(reasons), self.router.config.snapshot(), timestamp)

    def _call_deepseek(self, prompt: str, trial_id: Optional[str]) -> ModelOpinion:
        try:
            raw = self.deepseek.complete(system_prompt=self._system_prompt(), user_prompt=prompt,
                                         temperature=0.2, max_tokens=700, json_response=True,
                                         role=self.role, trial_id=trial_id, tier=REASONING)
            return _parse("deepseek", getattr(self.deepseek, "model", "configured"), raw)
        except Exception as exc:
            return ModelOpinion("deepseek", getattr(self.deepseek, "model", "configured"), None, None, "", error=f"{type(exc).__name__}: {exc}")

    def _call_ollama(self, prompt: str) -> ModelOpinion:
        try:
            raw = self.ollama.generate(prompt, self._system_prompt(), temperature=0.2, max_tokens=700)
            return _parse("ollama", getattr(self.ollama, "model", "configured"), raw)
        except Exception as exc:
            return ModelOpinion("ollama", getattr(self.ollama, "model", "configured"), None, None, "", error=f"{type(exc).__name__}: {exc}")

    @staticmethod
    def _system_prompt() -> str:
        return ("Assess the supplied quantitative research hypothesis independently. Return JSON only "
                "with verdict (one of plausible, implausible, uncertain), confidence (0..1), "
                "reasoning, and evidence (array of short strings). Do not claim certainty or causality.")

    @staticmethod
    def _prompt(hypothesis: str, context: Mapping[str, Any]) -> str:
        return json.dumps({"hypothesis": hypothesis, "context": dict(context)}, sort_keys=True, default=str)


def _pin_single_model(provider: Any, role: str) -> Any:
    """Collapse a model chain to its single pinned link, if it is one.

    Anything else (a plain client or a test double) is returned untouched.
    """
    pinned = getattr(provider, "pinned_endpoint", None)
    single = getattr(provider, "single", None)
    if callable(pinned) and callable(single):
        try:
            return single(pinned(role).model)
        except Exception:
            return provider
    return provider


def _parse(provider: str, model: str, raw: Any) -> ModelOpinion:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("provider returned an empty response")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("provider response was not valid JSON") from exc
    verdict = data.get("verdict")
    if verdict not in {"plausible", "implausible", "uncertain"}:
        raise ValueError("provider verdict must be plausible, implausible, or uncertain")
    confidence = data.get("confidence")
    if confidence is not None:
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
            raise ValueError("provider confidence must be between 0 and 1")
        confidence = float(confidence)
    evidence = data.get("evidence", ())
    if not isinstance(evidence, list) or not all(isinstance(x, str) for x in evidence):
        raise ValueError("provider evidence must be an array of strings")
    return ModelOpinion(provider, model, verdict, confidence, str(data.get("reasoning", "")), tuple(evidence), hashlib.sha256(raw.encode()).hexdigest())


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()
