from pathlib import Path
from core.defender import DefenderAI, SubCheckResult
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage
class C:
 def __init__(self,n,s): self.check_name=n; self.s=s; self.called=False
 def evaluate(self,x): self.called=True; return SubCheckResult(self.check_name,self.s,f'{self.check_name} reason',f'{self.check_name} suggestion',{'x':1})
def test_defender(tmp_path):
 st=TrialRecordStorage(tmp_path/'x.db'); w=MemoryBankWriter(storage=st); q=MemoryBankQueryAPI(storage=st); tid=w.log_trial({'expression_text':'x'}); cs=[C(str(i),i/10) for i in range(1,7)]; v=DefenderAI(cs,w).evaluate({'sharpe':1},target_trial_id=tid); assert abs(v.probability_of_real - .35) < 1e-12; assert all(c.called for c in cs); assert len(v.subcheck_results)==6; assert q.get_by_id(tid).defender_verdict['target_trial_id']==tid
