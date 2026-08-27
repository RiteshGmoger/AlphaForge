"""B5 section 13 tests 21-27: the question is interpretability, never truth."""
import inspect
import sqlite3

import pytest

from core.governance import (
    AttemptLedger,
    BudgetGate,
    EvidenceLabel,
    ExperimentStatistician,
    validate_label,
)
from core.governance import experiment_statistician as statistician_module


def _family(tmp_path, *, attempts=0, budget=100, outcome="SUBMITTED",
            path="REMOTE_API"):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=10_000)
    gate.register_family("f", program_id="p", trial_budget=budget)
    for index in range(attempts):
        gate.record_attempt(
            "f", outcome=outcome, simulation_path=path, config_hash=str(index)
        )
    ledger = AttemptLedger(tmp_path / "g.db")
    return gate, ledger, ExperimentStatistician(ledger, gate)


def test_one_trial_is_not_interpretable(tmp_path):
    """13.21 -- a Deflated Sharpe over a single trial deflates nothing."""
    gate, ledger, statistician = _family(tmp_path, attempts=1)
    verdict = statistician.evaluate("f", pnl_observation_count=1200)
    assert verdict.dsr_computable is False
    assert verdict.interpretable is False
    assert any("DSR" in reason for reason in verdict.reasons)
    assert verdict.label == "Insufficient evidence"


def test_short_pnl_history_cannot_support_pbo(tmp_path):
    """13.22 -- CSCV needs enough observations to partition at all."""
    gate, ledger, statistician = _family(tmp_path, attempts=6)
    verdict = statistician.evaluate("f", pnl_observation_count=2)
    assert verdict.pbo_computable is False
    assert verdict.interpretable is False
    assert any("PBO" in reason for reason in verdict.reasons)
    # An odd count cannot be split into equal partitions either.
    assert statistician.evaluate("f", pnl_observation_count=1001).pbo_computable is False
    assert statistician.evaluate("f", pnl_observation_count=1000).pbo_computable is True


def test_missing_losers_make_the_family_uninterpretable(tmp_path):
    """13.23 -- a correction computed on survivors only is not a correction."""
    gate, ledger, statistician = _family(tmp_path, attempts=6)
    assert statistician.evaluate(
        "f", pnl_observation_count=1200, losers_complete=False
    ).interpretable is False
    # It is also derived, so a caller cannot obtain interpretability by silence.
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        connection.execute(
            "INSERT INTO gov_budget_reservation("
            "reservation_id,family_id,program_id,trials,remaining,state,path,"
            "created_at) VALUES('lost','f','p',20,0,'CONSUMED','REMOTE_API',"
            "'2026-08-01T00:00:00+00:00')"
        )
        connection.commit()
    finally:
        connection.close()
    derived = statistician.evaluate("f", pnl_observation_count=1200)
    assert derived.losers_complete is False and derived.interpretable is False
    assert any("losing attempts" in reason for reason in derived.reasons)


def test_a_varied_confirmation_window_is_not_interpretable(tmp_path):
    """13.24 -- evidence from a moved goalpost is not evidence."""
    gate, ledger, statistician = _family(tmp_path, attempts=6)
    verdict = statistician.evaluate(
        "f", pnl_observation_count=1200, confirmation_intact=False
    )
    assert verdict.interpretable is False
    assert "confirmation period was varied" in verdict.reasons


def test_a_family_over_its_budget_is_not_interpretable(tmp_path):
    """13.25 -- past the preregistered budget the FWER claim no longer holds."""
    gate, ledger, statistician = _family(tmp_path, attempts=6, budget=6)
    assert statistician.evaluate("f", pnl_observation_count=1200).interpretable is True
    # Simulate an authorisation revised downward after the spend: the guard must
    # notice the family is now past its limit rather than trusting the count.
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        connection.execute(
            "UPDATE gov_budget_allocation SET allocated=4 WHERE family_id='f'"
        )
        connection.commit()
    finally:
        connection.close()
    verdict = statistician.evaluate("f", pnl_observation_count=1200)
    assert verdict.interpretable is False
    assert "family exceeded its authorized budget" in verdict.reasons
    assert verdict.budget_state.consumed == 6 and verdict.budget_state.allocated == 4


def test_a_healthy_family_is_interpretable_with_counts_populated(tmp_path):
    """13.26 -- the verdict carries its own evidence, not just a verdict."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=10_000)
    gate.register_family("f", program_id="p", trial_budget=100)
    for index in range(8):
        gate.record_attempt(
            "f", outcome="SUBMITTED", simulation_path="REMOTE_API",
            config_hash=f"r{index}",
        )
    for index in range(12):
        gate.record_attempt(
            "f", outcome="PRE_SCREEN_REJECTION", simulation_path="LOCAL_PIPELINE",
            config_hash=f"l{index}", reason="critic rejected the candidate",
        )
    ledger = AttemptLedger(tmp_path / "g.db")
    verdict = ExperimentStatistician(ledger, gate).evaluate(
        "f", pnl_observation_count=1200, effective_sample_size=740
    )
    assert verdict.interpretable is True and verdict.reasons == ()
    assert verdict.trials_including_losers == 20
    assert verdict.trials_in_family == 8, "survivors alone are not the trial count"
    assert verdict.paths == {"REMOTE_API": 8, "LOCAL_PIPELINE": 12}
    assert verdict.dsr_computable is True and verdict.pbo_computable is True
    assert verdict.effective_sample_size == 740
    assert verdict.confirmation_intact is True and verdict.losers_complete is True
    assert validate_label(verdict.label) is EvidenceLabel.ELIGIBLE_UNDER_CONFIGURED_RULES


def test_the_verdict_is_never_model_backed(tmp_path):
    """13.27 -- asserted by inspecting the call path, not by assurance."""
    source = inspect.getsource(statistician_module)
    for token in (
        "ollama", "openai", "llm", "gpt", "prompt", "chat(", "generate(",
        "random", "predict", "model.",
    ):
        assert token not in source.lower(), token
    # No module in the evaluate() call path reaches a model either.
    assert set(getattr(statistician_module, "__all__", ()) or ()) <= set(
        dir(statistician_module)
    )
    imported = {
        name
        for name, value in vars(statistician_module).items()
        if inspect.ismodule(value)
    }
    assert not {name for name in imported if "ollama" in name or "openai" in name}
    # And the verdict itself is a plain dataclass with no free-text explanation
    # channel that a model could later be wired into.
    gate, ledger, statistician = _family(tmp_path, attempts=4)
    verdict = statistician.evaluate("f", pnl_observation_count=1200)
    assert type(verdict).__module__ == statistician_module.__name__
    assert all(
        isinstance(value, (bool, int, str, tuple, dict, type(None)))
        or hasattr(value, "allocated")
        for value in vars(verdict).values()
    )


def test_the_same_inputs_always_produce_the_same_verdict(tmp_path):
    """I6 -- a gate that answers differently on a rerun is not a gate."""
    gate, ledger, statistician = _family(tmp_path, attempts=5)
    verdicts = [statistician.evaluate("f", pnl_observation_count=1200) for _ in range(5)]

    def stable(verdict):
        fields = {
            name: value for name, value in vars(verdict).items()
            if name != "budget_state"
        }
        # ``as_of`` is a read timestamp, not a decision input.
        fields["budget"] = (
            verdict.budget_state.allocated,
            verdict.budget_state.reserved,
            verdict.budget_state.consumed,
            verdict.budget_state.remaining,
        )
        return repr(sorted(fields.items(), key=lambda item: item[0]))

    assert len({stable(verdict) for verdict in verdicts}) == 1


def test_an_unclassified_path_blocks_interpretation(tmp_path):
    """A trial nobody can attribute to remote or local cannot be corrected for."""
    gate, ledger, statistician = _family(
        tmp_path, attempts=4, path="SOMETHING_NEW"
    )
    verdict = statistician.evaluate("f", pnl_observation_count=1200)
    assert verdict.interpretable is False
    assert any("unclassified" in reason for reason in verdict.reasons)


def test_an_odd_or_tiny_partition_count_is_refused(tmp_path):
    gate, ledger, _ = _family(tmp_path)
    for bad in (0, 1, 3, 5):
        with pytest.raises(ValueError):
            ExperimentStatistician(ledger, gate, pbo_partition_count=bad)
    assert ExperimentStatistician(ledger, gate, pbo_partition_count=16)


def test_only_permitted_labels_can_ever_be_emitted(tmp_path):
    """13.40 -- the label vocabulary is closed, and enforced at the boundary."""
    assert {label.value for label in EvidenceLabel} == {
        "Eligible under configured rules",
        "Strong evidence",
        "Needs human review",
        "Insufficient evidence",
        "Blocked",
        "Rejected",
    }
    for forbidden in ("Probably real", "85% confident", "Alpha", ""):
        with pytest.raises(ValueError):
            validate_label(forbidden)
    gate, ledger, statistician = _family(tmp_path, attempts=3)
    for kwargs in (
        {"pnl_observation_count": 1200},
        {"pnl_observation_count": 1},
        {"pnl_observation_count": 1200, "confirmation_intact": False},
    ):
        assert validate_label(statistician.evaluate("f", **kwargs).label)
