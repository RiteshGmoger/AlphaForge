from pathlib import Path
from core.defender import DSRCalculator
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage

def test_known_dsr_and_audit_inputs():
    pnl=[-1.0, 0.5, 1.2, -0.2, 0.8, 0.4, -0.1, 0.9, 0.3, 0.7]
    result=DSRCalculator.calculate(1.0,pnl,10)
    assert abs(result.dsr - 0.6568450652410771) < 1e-12
    assert result.comparable_trial_count == 10
    assert result.observations == len(pnl)

def test_more_trials_reduce_dsr():
    pnl=[-1.0,0.5,1.2,-0.2,0.8,0.4,-0.1,0.9,0.3,0.7]
    assert DSRCalculator.calculate(1.0,pnl,100).dsr < DSRCalculator.calculate(1.0,pnl,2).dsr

def test_real_query_count_and_subcheck_contract(tmp_path: Path):
    storage=TrialRecordStorage(tmp_path/'trials.db'); writer=MemoryBankWriter(storage=storage)
    for i in range(4): writer.log_trial({'expression_text':f'e{i}'})
    check=DSRCalculator(MemoryBankQueryAPI(storage=storage))
    output=check.evaluate({'sharpe':1.0,'pnl':[1,2,1,2,1,2]})
    assert output.check_name == 'dsr_calculator'
    assert output.details['comparable_trial_count'] == 4
    assert output.details['sharpe'] == 1.0


def test_edge_cases_are_rejected():
    import pytest
    with pytest.raises(ValueError, match="at least 3"):
        DSRCalculator.calculate(1.0, [1.0, 2.0], 2)
    with pytest.raises(ValueError, match="variance"):
        DSRCalculator.calculate(1.0, [1.0, 1.0, 1.0], 2)
    with pytest.raises(ValueError, match="at least 1"):
        DSRCalculator.calculate(1.0, [1.0, 2.0, 3.0], 0)
