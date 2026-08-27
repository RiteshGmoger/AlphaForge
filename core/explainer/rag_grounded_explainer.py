"""8.3 paper-snippet grounding upgrade for the existing 2.9 Explainer."""
from __future__ import annotations
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional
from ..critic.critic_ai import AgentVerdictEnvelope
from ..explainer.explainer_ai import ExplanationUnavailableError, ExplainerAI
from ..papers.paper_ingestion import PaperSeed

@dataclass(frozen=True)
class RetrievedSnippet:
    snippet_id: str
    source_id: str
    page: int
    location: str
    excerpt: str
    topic_terms: tuple[str, ...]
    relevance_score: int
    def to_dict(self) -> dict[str, Any]: return asdict(self)

class PaperSeedRetriever:
    def __init__(self, seeds: Iterable[PaperSeed], *, max_results: int = 5) -> None:
        if max_results <= 0: raise ValueError("max_results must be positive")
        self.seeds = tuple(seeds); self.max_results = max_results
    def retrieve(self, query: str) -> tuple[RetrievedSnippet, ...]:
        terms = _tokens(query); ranked = []
        for seed in self.seeds:
            seed_terms = _tokens(seed.source_excerpt) | {term.lower() for term in seed.topic_terms}
            score = len(terms & seed_terms)
            if score > 0:
                ranked.append((score, seed.seed_id, RetrievedSnippet(seed.seed_id, seed.source_id, seed.page, seed.location, seed.source_excerpt, seed.topic_terms, score)))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        return tuple(item[2] for item in ranked[: self.max_results])

class RAGGroundedExplainer:
    _SYSTEM_PROMPT = ("You are the paper-grounding extension of AlphaForge Explainer 2.9. Use only supplied Trial Record evidence and retrieved paper snippets. Do not approve/reject the alpha or claim causality. Return JSON only with rationale, mechanisms, observed_facts, interpretations, limitations, citations. citations must be a non-empty array containing only supplied snippet_id values.")
    def __init__(self, query_api: Any, writer: Any, model: Any, retriever: PaperSeedRetriever, *, agent_version: str = "8.3.0") -> None:
        self.query_api=query_api; self.writer=writer; self.model=model; self.retriever=retriever; self.agent_version=agent_version
    def explain(self, trial_id: str) -> AgentVerdictEnvelope:
        record=self.query_api.get_by_id(trial_id)
        if record is None: raise KeyError(f"no Trial Record with trial_id={trial_id!r}")
        if record.final_decision not in ExplainerAI._SURVIVOR_DECISIONS: raise ValueError(f"trial {trial_id!r} is not a canonical survivor; final_decision={record.final_decision!r}")
        evidence={"trial_id":record.trial_id,"expression":record.expression_text,"hypothesis":record.hypothesis_text,"metrics":record.metrics,"region":record.region,"universe":record.universe,"datasets_used":record.datasets_used,"operators_used":record.operators_used,"defender_verdict":record.defender_verdict}
        query=" ".join(str(value) for value in (record.hypothesis_text,record.expression_text,*record.datasets_used,*record.operators_used) if value)
        snippets=self.retriever.retrieve(query)
        if not snippets: raise ExplanationUnavailableError("paper-grounded explanation unavailable: no relevant 8.4 snippets retrieved")
        prompt=json.dumps({"candidate_evidence":evidence,"retrieved_snippets":[s.to_dict() for s in snippets]},sort_keys=True,ensure_ascii=True)
        try:
            raw=self.model.complete(system_prompt=self._SYSTEM_PROMPT,user_prompt=prompt); payload=self._parse(raw,snippets); ExplainerAI._validate_grounding(payload,evidence)
        except Exception as exc: raise ExplanationUnavailableError(f"paper-grounded explanation unavailable: {exc}") from exc
        envelope=AgentVerdictEnvelope("explainer_ai",self.agent_version,trial_id,"advisory",0.0,0.0,payload["rationale"],f"{self.model.provider}:{self.model.model}",prompt,datetime.now(timezone.utc).isoformat(),{**payload,"advisory_only":True,"evidence":evidence,"retrieved_snippets":[s.to_dict() for s in snippets],"grounding_source":"8.4 PaperSeedRetriever"})
        self.writer.log_trial({"explainer_verdict":envelope.to_dict()},trial_id=trial_id); return envelope
    @staticmethod
    def _parse(raw: str, snippets: tuple[RetrievedSnippet,...]) -> dict[str,Any]:
        try: data=json.loads(raw)
        except (TypeError,json.JSONDecodeError) as exc: raise ValueError("model response is not valid JSON") from exc
        if not isinstance(data,dict): raise ValueError("model response must be an object")
        citations=data.pop("citations",None); base=ExplainerAI._parse_response(json.dumps(data))
        if not isinstance(citations,list) or not citations or not all(isinstance(item,str) for item in citations): raise ValueError("response requires non-empty snippet citations")
        allowed={s.snippet_id for s in snippets}; unknown=sorted(set(citations)-allowed)
        if unknown: raise ValueError(f"response cited snippets that were not retrieved: {unknown}")
        base["citations"]=list(dict.fromkeys(citations)); return base

def _tokens(value: str) -> set[str]: return {token for token in "".join(ch.lower() if ch.isalnum() else " " for ch in value).split() if len(token)>=3}
