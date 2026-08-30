"""B8's gate chain: §32 cases 115-124, E-7…E-9, N-16…N-18, and §5.3's dangerous line.

The file is organised around the one sentence in §5.3 that names its own failure mode: "G2
with fewer than N trials returns `NOT_EVALUATED`, not `PASS` … the most dangerous single
wrong line in B8, because it converts 'we have not checked' into 'we have checked and it is
fine'." E-7 asks for N-1, N and N+1, so the boundary is tested on all three sides and N
itself is read from B5's arithmetic rather than written here.

Everything else follows from three properties of the chain:

**Prerequisite, not gap.** No frozen preregistration raises `PreregRequired` (N-16). A
`NOT_EVALUATED` would say "this check could have run"; the truth is that there is no
recorded hypothesis for a verdict to be about, and B5 exists to make that unskippable.

**Order is enforced, not trusted.** Evaluating out of sequence or twice raises
`GateOrderViolation`, because G2's strictness is only sound after a sweep and a chain that
tolerated reordering would let a caller obtain strictness before the trials existed.

**Five rows, always.** A blocked chain still reports every gate, and the reasons distinguish
"masked by an earlier failure" from "not reached". Both are absences; they are not the same
absence.
"""

from __future__ import annotations

import pytest

from core.gates import (
    GATE_ORDER,
    MINIMUM_TRIALS_FOR_DEFLATION,
    PBO_REJECT_ABOVE,
    Evidence,
    GateChain,
    GateName,
    GateOrderViolation,
    GateVerdict,
    LadderVerdict,
    Metrics,
    PreregRequired,
    WeightVerdict,
    evaluate_gates,
    gate_input_hash,
    is_not_evaluated,
)
from core.gates.not_evaluated import INSUFFICIENT_TRIALS
from core.worldquant.thresholds import (
    FITNESS_MIN,
    PROD_CORR_MAX,
    SHARPE_MIN,
    WEIGHT_LIMIT_IS_SUBMISSION,
    WEIGHT_LIMIT_OS_MANDATORY,
)

N = MINIMUM_TRIALS_FOR_DEFLATION


def metrics(**overrides: object) -> Metrics:
    base = {
        "sharpe": SHARPE_MIN[1] * 1.5,
        "fitness": FITNESS_MIN[1] * 1.5,
        "turnover": 0.15,
        "correlation": 0.2,
        "max_weight": 0.04,
        "weight_concentrated": False,
        "delay1_sharpe": SHARPE_MIN[1] * 0.5,
        "subuniverse_sharpe": SHARPE_MIN[1] * 4,
        "illiquid_after_cost_sharpe": 0.5,
        "rank_sharpe_2y": SHARPE_MIN[1],
        "superuniverse_sharpe": SHARPE_MIN[1] * 1.4,
    }
    base.update(overrides)
    return Metrics(**base)  # type: ignore[arg-type]


def evidence(**overrides: object) -> Evidence:
    """A candidate whose evidence is complete enough for every gate to reach a verdict."""
    base = {
        "candidate_id": "cand-1",
        "packet_hash": "sha256:" + "a" * 64,
        "preregistration_id": "prereg-1",
        "preregistration_frozen": True,
        "metrics": metrics(),
        "region": "USA",
        "delay": 1,
        "universe": "ILLIQUID_MINVOL1M",
        "available_record_sets": ("IS", "OS"),
        "syntax_valid": True,
        "vector_reduction_present": True,
        "deflated_sharpe": 1.2,
        "probability_of_backtest_overfitting": 0.2,
        "cross_region_consistent": True,
        "fleet_correlation": 0.1,
        "crowding": 42.0,
    }
    base.update(overrides)
    return Evidence(**base)  # type: ignore[arg-type]


# =============================================================================
# The prerequisite — §32 case 116, N-16
# =============================================================================

def test_no_preregistration_raises_rather_than_returning_not_evaluated():
    """N-16, §9.2. A missing experiment is not a missing measurement."""
    with pytest.raises(PreregRequired) as caught:
        evaluate_gates("cand-1", evidence(preregistration_id=None), N)
    assert caught.value.reason_code == "PREREG_REQUIRED"
    assert "candidate_id" in caught.value.ui_error()


def test_an_unfrozen_preregistration_is_also_refused():
    """A draft hypothesis can still change, so a verdict against it binds nothing."""
    with pytest.raises(PreregRequired):
        evaluate_gates("cand-1", evidence(preregistration_frozen=False), N)


def test_prereg_refusal_carries_no_traceback_to_the_ui():
    """SEC-09's shape: the UI gets a reason code and identifiers, never internals."""
    with pytest.raises(PreregRequired) as caught:
        evaluate_gates("cand-1", evidence(preregistration_id=None), N)
    rendered = caught.value.ui_error()
    assert set(rendered) >= {"reason_code", "message"}
    assert "Traceback" not in rendered["message"]


# =============================================================================
# G2 and the trial count — §32 case 115, E-7, N-15, §5.3
# =============================================================================

@pytest.mark.parametrize("trial_count", [0, N - 1])
def test_g2_below_n_trials_is_not_evaluated_not_a_pass(trial_count):
    """Case 115, §5.3. The most dangerous single wrong line in B8."""
    chain = evaluate_gates("cand-1", evidence(), trial_count)
    verdict = chain.verdict(GateName.G2)
    assert is_not_evaluated(verdict)
    assert verdict.reason == INSUFFICIENT_TRIALS
    assert verdict is not GateVerdict.PASS
    assert chain.passed is False


def test_g2_at_exactly_n_trials_evaluates():
    """E-7. The boundary is inclusive: N trials is enough to deflate against."""
    chain = evaluate_gates("cand-1", evidence(), N)
    assert chain.verdict(GateName.G2) is GateVerdict.PASS


def test_g2_above_n_trials_evaluates():
    chain = evaluate_gates("cand-1", evidence(), N + 1)
    assert chain.verdict(GateName.G2) is GateVerdict.PASS


def test_n_is_read_from_b5s_arithmetic_not_chosen_in_b8():
    """B8 does not get to pick how many trials a Deflated Sharpe needs; the statistic does."""
    source = (
        __import__("pathlib").Path(__file__).resolve().parents[1]
        / "core" / "governance" / "experiment_statistician.py"
    ).read_text(encoding="utf-8")
    assert f"total >= {N}" in source


def test_g2_records_the_trial_count_it_refused_on():
    """A refusal that does not say how many trials it saw cannot be re-checked later."""
    chain = evaluate_gates("cand-1", evidence(), 1)
    row = chain[GateName.G2]
    assert row.trial_count == 1
    assert row.prerequisite and str(N) in row.prerequisite


@pytest.mark.parametrize("dsr,expected", [(0.0, GateVerdict.FAIL), (0.01, GateVerdict.PASS)])
def test_deflated_sharpe_of_exactly_zero_fails(dsr, expected):
    """E-8. Zero says the edge does not survive its own trial count."""
    chain = evaluate_gates("cand-1", evidence(deflated_sharpe=dsr), N)
    assert chain.verdict(GateName.G2) is expected


@pytest.mark.parametrize(
    "pbo,expected",
    [
        (PBO_REJECT_ABOVE, GateVerdict.PASS),          # E-9: exactly 0.5 is not the trigger
        (PBO_REJECT_ABOVE + 0.0001, GateVerdict.FAIL),
        (PBO_REJECT_ABOVE - 0.0001, GateVerdict.PASS),
    ],
)
def test_pbo_trigger_is_strictly_above_one_half(pbo, expected):
    """E-9, tested on both sides. A `>=` here would reject a candidate the statistic does not."""
    chain = evaluate_gates("cand-1", evidence(probability_of_backtest_overfitting=pbo), N)
    assert chain.verdict(GateName.G2) is expected


def test_uncomputable_dsr_is_not_evaluated_not_a_pass():
    """A statistic nobody could compute has not been passed."""
    chain = evaluate_gates("cand-1", evidence(deflated_sharpe=None), N)
    assert is_not_evaluated(chain.verdict(GateName.G2))


def test_a_definite_failure_outranks_a_gap_inside_one_gate():
    """`FAIL` → `NOT_EVALUATED` → `PASS`: a failure is knowledge, a gap is not."""
    chain = evaluate_gates(
        "cand-1",
        evidence(deflated_sharpe=-1.0, probability_of_backtest_overfitting=None),
        N,
    )
    assert chain.verdict(GateName.G2) is GateVerdict.FAIL


# =============================================================================
# G0 — the hard block
# =============================================================================

def test_g0_hard_rule_violation_blocks_everything_after_it():
    """§5.3. Nothing downstream runs on a G0 failure, and the rows say why."""
    chain = evaluate_gates("cand-1", evidence(hard_rule_violations=("no_lookahead",)), N)
    assert chain.verdict(GateName.G0) is GateVerdict.FAIL
    assert chain.blocked_at is GateName.G0
    for gate in (GateName.G1, GateName.G2, GateName.G3, GateName.G4):
        verdict = chain.verdict(gate)
        assert is_not_evaluated(verdict)
        assert "G0" in (verdict.prerequisite or "")
    assert "no_lookahead" in " ".join(chain[GateName.G0].reasons)


def test_unchecked_syntax_is_not_evaluated_not_a_pass():
    """G0 decides whether anything runs at all, so "we did not look" must not open it."""
    chain = evaluate_gates("cand-1", evidence(syntax_valid=None), N)
    assert is_not_evaluated(chain.verdict(GateName.G0))
    assert chain.passed is False


def test_missing_vector_reduction_fails_g0():
    chain = evaluate_gates("cand-1", evidence(vector_reduction_present=False), N)
    assert chain.verdict(GateName.G0) is GateVerdict.FAIL


# =============================================================================
# G1 — reject only on a clear failure
# =============================================================================

def test_g1_routes_thin_evidence_to_a_sweep_rather_than_rejecting():
    """§3/§5.3. One mediocre sample is not a verdict; `SWEEP` says so without pretending."""
    chain = evaluate_gates("cand-1", evidence(), 1)
    assert chain.verdict(GateName.G1) is GateVerdict.SWEEP
    assert chain.blocked_at is None
    assert any("sweep" in reason for reason in chain[GateName.G1].reasons)


def test_g1_rejects_a_negative_sharpe_as_a_clear_failure():
    chain = evaluate_gates("cand-1", evidence(metrics=metrics(sharpe=-0.5)), N)
    assert chain.verdict(GateName.G1) is GateVerdict.FAIL
    assert chain.blocked_at is GateName.G1


def test_g1_with_no_result_yet_is_not_evaluated():
    chain = evaluate_gates("cand-1", evidence(metrics=metrics(sharpe=None)), N)
    assert is_not_evaluated(chain.verdict(GateName.G1))


def test_sweep_is_not_a_pass():
    """`SWEEP` sits between rejection and clearance and must not be mistaken for either."""
    chain = evaluate_gates("cand-1", evidence(), 1)
    assert chain.verdict(GateName.G1) is not GateVerdict.PASS
    assert chain.passed is False


# =============================================================================
# G3 — survivors, and the threshold nobody has measured
# =============================================================================

def test_g3_fails_on_fleet_correlation_above_the_production_limit():
    chain = evaluate_gates("cand-1", evidence(fleet_correlation=PROD_CORR_MAX + 0.01), N)
    assert chain.verdict(GateName.G3) is GateVerdict.FAIL


def test_g3_at_exactly_the_production_limit_passes():
    """B0 writes the limit as a maximum, so the limit itself is allowed."""
    chain = evaluate_gates("cand-1", evidence(fleet_correlation=PROD_CORR_MAX), N)
    assert chain.verdict(GateName.G3) is GateVerdict.PASS


def test_crowding_is_reported_but_never_fails_a_gate():
    """U-16. Nobody has measured the alpha count at which a signal stops working."""
    chain = evaluate_gates("cand-1", evidence(crowding=999999.0), N)
    assert chain.verdict(GateName.G3) is GateVerdict.PASS
    assert any("UNMEASURED" in reason for reason in chain[GateName.G3].reasons)


def test_unmeasured_fleet_correlation_is_not_evaluated():
    chain = evaluate_gates("cand-1", evidence(fleet_correlation=None), N)
    assert is_not_evaluated(chain.verdict(GateName.G3))


def test_unknown_coverage_is_not_evaluated_not_low_coverage():
    """§11. B6's `COVERAGE_UNKNOWN` is a different fact from "coverage is poor"."""
    chain = evaluate_gates("cand-1", evidence(coverage_unknown=True), N)
    assert is_not_evaluated(chain.verdict(GateName.G3))


# =============================================================================
# G4 — the platform's own order, the weight band, and I8
# =============================================================================

def test_g4_runs_the_ladder_and_attaches_the_report():
    chain = evaluate_gates("cand-1", evidence(), N)
    assert chain.ladder is not None
    assert len(chain.ladder.steps) == 9
    assert chain.robustness is not None
    assert chain.subuniverse is not None


def test_g4_fails_with_the_platforms_verbatim_remedy_in_the_reason():
    """The reason a human reads is the platform's sentence, not a paraphrase."""
    chain = evaluate_gates("cand-1", evidence(metrics=metrics(max_weight=0.5)), N)
    assert chain.verdict(GateName.G4) is GateVerdict.FAIL
    reasons = " ".join(chain[GateName.G4].reasons)
    assert "Maximum weight on an instrument is greater than 10%" in reasons


def test_warn_os_passes_g4_but_says_so_out_loud():
    """§4.2. The band that would silently waste a submission must not be silent."""
    chain = evaluate_gates(
        "cand-1", evidence(metrics=metrics(max_weight=WEIGHT_LIMIT_OS_MANDATORY)), N
    )
    assert chain.verdict(GateName.G4) is GateVerdict.PASS
    assert chain.ladder is not None
    assert chain.ladder.weight_band is WeightVerdict.WARN_OS
    assert any("WARN_OS" in reason for reason in chain[GateName.G4].reasons)


def test_weight_at_the_is_limit_fails_g4():
    """E-14. Exactly 10% is a submission failure, not a warning."""
    chain = evaluate_gates(
        "cand-1", evidence(metrics=metrics(max_weight=WEIGHT_LIMIT_IS_SUBMISSION)), N
    )
    assert chain.verdict(GateName.G4) is GateVerdict.FAIL


def test_local_evidence_can_never_clear_g4():
    """I8. BrainLabs evidence may not promote, and G4 is the gate that would promote it."""
    chain = evaluate_gates("cand-1", evidence(local_only=True), N)
    verdict = chain.verdict(GateName.G4)
    assert is_not_evaluated(verdict)
    assert "BrainLabs" in verdict.reason
    assert chain.passed is False


def test_a_clean_candidate_passes_every_gate():
    """The positive control. Without it, every assertion above could be passing by accident."""
    chain = evaluate_gates("cand-1", evidence(), N)
    assert chain.passed is True, [
        (item.gate.value, str(item.verdict), item.reasons) for item in chain.evaluations
    ]
    assert chain.blocked_at is None
    assert chain.not_evaluated == ()


# =============================================================================
# Order and shape — §32 cases 117-121, N-16
# =============================================================================

def test_evaluating_a_gate_out_of_order_raises():
    """N-16. G2's strictness is only sound after a sweep has produced trials."""
    chain = GateChain(candidate_id="cand-1", evidence=evidence(), trial_count=N)
    with pytest.raises(GateOrderViolation):
        chain.evaluate(GateName.G2)
    chain.evaluate(GateName.G0)
    with pytest.raises(GateOrderViolation):
        chain.evaluate(GateName.G4)


def test_evaluating_the_same_gate_twice_raises():
    chain = GateChain(candidate_id="cand-1", evidence=evidence(), trial_count=N)
    chain.evaluate(GateName.G0)
    with pytest.raises(GateOrderViolation) as caught:
        chain.evaluate(GateName.G0)
    assert "already" in str(caught.value)


def test_an_abandoned_chain_still_reports_five_rows():
    """An absence is not a record; "not reached" is spelled differently from "masked"."""
    chain = GateChain(candidate_id="cand-1", evidence=evidence(), trial_count=N)
    chain.evaluate(GateName.G0)
    chain.evaluate(GateName.G1)
    result = chain.result()
    assert len(result.evaluations) == 5
    for gate in (GateName.G2, GateName.G3, GateName.G4):
        verdict = result.verdict(gate)
        assert is_not_evaluated(verdict)
        assert verdict.reason == "gate not reached"


def test_every_row_carries_the_packet_and_input_hashes():
    """Case 120/121. A verdict without its inputs recorded is an opinion."""
    ev = evidence()
    chain = evaluate_gates("cand-1", ev, N)
    expected = gate_input_hash(ev, N)
    for row in chain.evaluations:
        assert row.packet_hash == ev.packet_hash
        assert row.input_hash == expected
        assert row.trial_count == N
    assert chain.input_hash == expected


def test_the_input_hash_changes_with_the_trial_count():
    """The same evidence at one trial and at twelve entitles the chain to different verdicts."""
    ev = evidence()
    assert gate_input_hash(ev, 1) != gate_input_hash(ev, 12)


def test_the_input_hash_is_prefixed_and_stable():
    """§7's stored form, and the same digest twice for the same content."""
    ev = evidence()
    first = gate_input_hash(ev, N)
    assert first.startswith("sha256:")
    assert first == gate_input_hash(evidence(), N)


def test_the_chain_reports_all_five_gates_in_order():
    chain = evaluate_gates("cand-1", evidence(), N)
    assert tuple(item.gate for item in chain.evaluations) == GATE_ORDER


def test_a_masked_row_has_no_reasons_of_its_own():
    """A masked gate did not run, so any reason on it would be a fabricated observation."""
    chain = evaluate_gates("cand-1", evidence(hard_rule_violations=("x",)), N)
    assert chain[GateName.G3].reasons == ()


def test_ladder_is_only_computed_when_g4_is_reached():
    """§5.3. Three of G4's four inputs only exist after a sweep."""
    chain = GateChain(candidate_id="cand-1", evidence=evidence(), trial_count=N)
    chain.evaluate(GateName.G0)
    assert chain.ladder is None
    for gate in (GateName.G1, GateName.G2, GateName.G3, GateName.G4):
        chain.evaluate(gate)
    assert chain.ladder is not None


def test_the_same_chain_twice_gives_the_same_verdicts_and_hashes():
    """§0.1. A binding decision has to be reproducible, so the whole chain is compared."""
    first = evaluate_gates("cand-1", evidence(), N)
    second = evaluate_gates("cand-1", evidence(), N)
    assert [str(item.verdict) for item in first.evaluations] == [
        str(item.verdict) for item in second.evaluations
    ]
    assert first.input_hash == second.input_hash
    assert first.ladder is not None and second.ladder is not None
    assert first.ladder.clears_at == second.ladder.clears_at
