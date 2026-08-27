import json
from datetime import datetime,timezone
import pytest
from core.explainer import ExplanationUnavailableError,PaperSeedRetriever,RAGGroundedExplainer
from core.papers import PaperIngestor
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage
NOW=datetime(2026,8,21,tzinfo=timezone.utc)
class Model:
 provider="fixture"; model="rag-test"
 def __init__(self,response): self.response=response
 def complete(self,*,system_prompt,user_prompt): return self.response
def setup(tmp_path):
 storage=TrialRecordStorage(tmp_path/"memory.db"); writer=MemoryBankWriter(storage); query=MemoryBankQueryAPI(storage)
 trial=writer.log_trial({"expression_text":"rank(momentum)","hypothesis_text":"Momentum predicts equity returns.","datasets_used":["prices"],"operators_used":["rank"],"metrics":{"sharpe":1.2},"final_decision":"kept"})
 seeds=PaperIngestor().ingest_text("We find that momentum predicts cross-sectional equity returns. Value is associated with expected returns.",extracted_at=NOW).seeds
 return storage,writer,query,trial,seeds
def payload(citation): return json.dumps({"rationale":"The retrieved paper reports a momentum-return association.","mechanisms":["underreaction is tentative"],"observed_facts":["The stored expression is rank(momentum)."],"interpretations":["This may be consistent with the retrieved paper claim."],"limitations":["Association is not causal proof."],"citations":[citation]})
def test_every_rationale_cites_actual_retrieved_snippet(tmp_path):
 storage,writer,query,trial,seeds=setup(tmp_path); citation=seeds[0].seed_id
 verdict=RAGGroundedExplainer(query,writer,Model(payload(citation)),PaperSeedRetriever(seeds)).explain(trial)
 retrieved={x["snippet_id"] for x in verdict.verdict_payload["retrieved_snippets"]}
 assert set(verdict.verdict_payload["citations"])<=retrieved and citation in retrieved
 assert query.get_by_id(trial).explainer_verdict["verdict_payload"]["citations"]==[citation]; storage.close()
def test_hallucinated_citation_rejected_and_not_persisted(tmp_path):
 storage,writer,query,trial,seeds=setup(tmp_path)
 with pytest.raises(ExplanationUnavailableError,match="not retrieved"): RAGGroundedExplainer(query,writer,Model(payload("paper-seed:fake")),PaperSeedRetriever(seeds)).explain(trial)
 assert query.get_by_id(trial).explainer_verdict is None; storage.close()
def test_missing_citation_rejected(tmp_path):
 storage,writer,query,trial,seeds=setup(tmp_path); bad=json.loads(payload(seeds[0].seed_id)); bad["citations"]=[]
 with pytest.raises(ExplanationUnavailableError,match="non-empty"): RAGGroundedExplainer(query,writer,Model(json.dumps(bad)),PaperSeedRetriever(seeds)).explain(trial)
 storage.close()
def test_no_relevant_snippet_fails_closed(tmp_path):
 storage,writer,query,trial,_=setup(tmp_path); unrelated=PaperIngestor().ingest_text("Bond liquidity is associated with a market premium.",extracted_at=NOW).seeds
 with pytest.raises(ExplanationUnavailableError,match="no relevant"): RAGGroundedExplainer(query,writer,Model("{}"),PaperSeedRetriever(unrelated)).explain(trial)
 storage.close()
def test_preserves_29_survivor_boundary(tmp_path):
 storage,writer,query,_,seeds=setup(tmp_path); rejected=writer.log_trial({"expression_text":"rank(momentum)","hypothesis_text":"Momentum predicts returns.","final_decision":"rejected"})
 with pytest.raises(ValueError,match="not a canonical survivor"): RAGGroundedExplainer(query,writer,Model(payload(seeds[0].seed_id)),PaperSeedRetriever(seeds)).explain(rejected)
 storage.close()
