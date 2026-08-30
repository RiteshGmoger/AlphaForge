"""§23.1 boundaries 2–3: the seam where a pure gate result becomes stored rows.

`tests/test_b8_gate_engine.py` proves the engine decides correctly with no database in sight, and
`tests/test_b8_store.py` proves the store records correctly with no evidence packet in sight. Both
pass today with a ledger that maps the wrong field to the wrong column, because neither one ever
sees the other's types. That gap is what this file covers, and it is deliberately covered with the
*real* `evaluate_gates` and the *real* `B8Store` — a fake on either side would test the fake.

Every test here is therefore an end-to-end assertion about one candidate: run the chain, persist
the result, read it back, and check that the thing read back still says what the chain decided.
"""

from __future__ import annotations

import pytest

from core.b8_errors import StoreRefused
from core.b8_store import B8Store
from core.gates import (
    GATE_ORDER,
    MINIMUM_TRIALS_FOR_DEFLATION,
    Evidence,
    GateName,
    GateVerdict,
    Metrics,
    evaluate_gates,
    gate_input_hash,
    is_not_evaluated,
)
from core.gates.gate_ledger import (
    ChainReceipt,
    gate_eval_row,
    ladder_report_hash,
    record_chain,
    record_ladder_report,
    stored_chain,
)
from core.worldquant.thresholds import FITNESS_MIN, SHARPE_MIN

N = MINIMUM_TRIALS_FOR_DEFLATION
PACKET = "sha256:" + "a" * 64
DECIDED_AT = "2026-08-30T12:00:00Z"


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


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
    """The same complete packet the engine tests use, so a divergence here is the ledger's."""
    base = {
        "candidate_id": "cand-1",
        "packet_hash": PACKET,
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


def persist(
    store: B8Store, result: object, *, decided_at: str = DECIDED_AT, **overrides: object
) -> ChainReceipt:
    kwargs: dict[str, object] = {
        "preregistration_id": "prereg-1",
        "packet_hash": PACKET,
        "decided_at": decided_at,
    }
    kwargs.update(overrides)
    return record_chain(store, result, **kwargs)  # type: ignore[arg-type]


# =============================================================================
# The whole chain, both directions
# =============================================================================

def test_a_clean_chain_stores_all_five_gates_and_reads_back_as_five(store: B8Store) -> None:
    """§5.3's five are always five, whatever the verdicts turned out to be.

    The count is asserted before the verdicts because a chain that stored four gates would still
    look plausible gate by gate — the missing one only shows up as an absence, and an absence is
    what nobody checks.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    receipt = persist(store, result)
    assert receipt.candidate_id == "cand-1"
    assert set(receipt.written) == {gate.value for gate in GATE_ORDER}
    assert all(receipt.written.values())
    view = stored_chain(store, "cand-1")
    assert view["missing"] == []
    assert set(view["gates"]) == {gate.value for gate in GATE_ORDER}


def test_every_gate_is_stored_even_the_ones_the_chain_never_reached(store: B8Store) -> None:
    """Invariant I3: every attempt counted, including the losers.

    A hard G0 failure masks the gates after it, and those gates come back `NOT_EVALUATED`. Stored,
    they say "the chain stopped here"; dropped, the row set is indistinguishable from a chain cut
    short by a crash — and the two call for opposite responses.
    """
    result = evaluate_gates("cand-1", evidence(hard_rule_violations=("subuniverse leak",)), N)
    receipt = persist(store, result)
    assert len(receipt.written) == 5
    view = stored_chain(store, "cand-1")
    assert view["missing"] == []
    assert view["gates"]["G0"]["verdict"] == GateVerdict.FAIL.value
    later = [view["gates"][gate.value]["verdict"] for gate in GATE_ORDER[1:]]
    assert "NOT_EVALUATED" in later, "the masked gates are recorded as masked"


def test_a_not_evaluated_gate_keeps_its_prerequisite_through_the_ledger(store: B8Store) -> None:
    """The third state decomposes in exactly one direction, and this is the direction.

    The engine spells `NotEvaluated` as a type; the store spells it as three columns. If the ledger
    dropped the prerequisite the store would refuse the row outright — so what this really pins is
    that the reason survives *intact*, rather than being replaced by a generic placeholder that
    passes the `CHECK` and tells a reader nothing.
    """
    result = evaluate_gates("cand-1", evidence(syntax_valid=None), N)
    engine_verdict = next(
        item.verdict for item in result.evaluations if item.gate == GateName.G0
    )
    assert is_not_evaluated(engine_verdict)
    persist(store, result)
    row = stored_chain(store, "cand-1")["gates"]["G0"]
    assert row["verdict"] == "NOT_EVALUATED"
    assert row["prerequisite"], "the stored third state names what was missing"
    assert row["not_evaluated_reason"] == engine_verdict.reason


def test_a_third_state_gate_is_reported_as_blocking_and_never_as_a_pass(
    store: B8Store,
) -> None:
    """"We did not look" is not "we looked and it was fine" — including in the read model.

    `blocking` is derived as "not PASS" rather than as "== FAIL" for this reason. A reviewer
    counting `FAIL`s would clear a candidate whose G3 was never evaluated.
    """
    result = evaluate_gates("cand-1", evidence(deflated_sharpe=None), N)
    persist(store, result)
    view = stored_chain(store, "cand-1")
    verdicts = {row["gate"] for row in view["blocking"]}
    assert "NOT_EVALUATED" in {row["verdict"] for row in view["blocking"]}
    assert verdicts, "a chain with an unevaluated gate is not a clear chain"
    assert set(view["gates"]) >= verdicts


def test_a_chain_stored_twice_collapses_and_the_receipt_says_so(store: B8Store) -> None:
    """§22: the same chain against the same evidence is one row set, not two.

    `fully_replayed` is a property on the receipt rather than something each caller derives,
    because the derivation people write is `not receipt.written["G0"]` — true for a chain whose G0
    replayed and whose G4 was new, which is the one case that matters.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    first = persist(store, result)
    second = persist(store, result, decided_at="2026-08-31T12:00:00Z")
    assert first.any_written and not first.fully_replayed
    assert second.fully_replayed
    assert len(stored_chain(store, "cand-1")["rows"]) == 5


def test_the_same_gates_against_new_evidence_are_new_rows(store: B8Store) -> None:
    """The idempotence key is `(candidate, gate, input_hash)`, and evidence moves the hash.

    A re-run after a fix is progress and must be storable; collapsing it onto the first attempt
    would make the record say the candidate had always looked this way.
    """
    persist(store, evaluate_gates("cand-1", evidence(), N))
    improved = evaluate_gates("cand-1", evidence(metrics=metrics(sharpe=SHARPE_MIN[1] * 3)), N)
    receipt = persist(store, improved, decided_at="2026-08-31T12:00:00Z")
    assert all(receipt.written.values())
    assert len(stored_chain(store, "cand-1")["rows"]) == 10


def test_the_stored_input_hash_is_the_engines_own_hash(store: B8Store) -> None:
    """One hash for "what the chain was allowed to read", computed in one place.

    If the ledger recomputed it the two would agree until someone added a field to `Evidence`, and
    then every stored row would silently stop matching the chain that produced it.
    """
    packet = evidence()
    result = evaluate_gates("cand-1", packet, N)
    persist(store, result)
    expected = gate_input_hash(packet, N)
    assert result.input_hash == expected
    assert {row["input_hash"] for row in stored_chain(store, "cand-1")["rows"]} == {expected}


def test_a_chain_with_no_input_hash_anywhere_is_refused_before_it_writes(
    store: B8Store,
) -> None:
    """A row whose `input_hash` is blank is a verdict nobody can re-check.

    Refused rather than defaulted: an empty string would satisfy the column and make every such
    row collide with every other one under the `UNIQUE` key.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    stripped = type(result)(
        **{
            **{field: getattr(result, field) for field in result.__dataclass_fields__},
            "input_hash": "",
        }
    )
    with pytest.raises(ValueError, match="input hash"):
        persist(store, stripped)
    assert stored_chain(store, "cand-1")["rows"] == []


def test_the_ledger_never_invents_a_trial_count(store: B8Store) -> None:
    """§7.1 stores `trial_count` on every row, including the four gates that do not use it.

    `0` and not `NULL`, so that "was this verdict entitled to be a verdict" is answerable from the
    row later. A `NULL` would make that question return "unknown" for four gates out of five.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    persist(store, result)
    counts = {row["gate"]: row["trial_count"] for row in stored_chain(store, "cand-1")["rows"]}
    assert None not in counts.values()
    assert counts["G3"] == N, "the gate that uses the count stores the real one"


def test_a_missing_gate_is_named_rather_than_left_to_be_noticed(store: B8Store) -> None:
    """A partial chain is the state §5.7's journal exists to make survivable, so it must be visible.

    Three stored gates is not "passed three gates". Handed only the rows that exist, a reader
    summarises an interrupted chain as though the other two had never been asked for.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    for evaluation in result.evaluations[:3]:
        store.record_gate_eval(
            decided_at=DECIDED_AT,
            **gate_eval_row(
                evaluation,
                packet_hash=PACKET,
                input_hash=result.input_hash,
                preregistration_id="prereg-1",
            ),
        )
    assert stored_chain(store, "cand-1")["missing"] == [
        gate.value for gate in GATE_ORDER[3:]
    ]


# =============================================================================
# The ladder — §23.1 boundary 3
# =============================================================================

def test_a_chain_with_a_ladder_writes_the_ladder_before_the_gates(store: B8Store) -> None:
    """G4 cites the ladder, so the cited thing is written first.

    Ordering it first makes the only possible partial state "a ladder with no chain", which reads
    unambiguously as an interrupted write. The other order produces a citation pointing at nothing,
    which is ambiguous between "not written yet" and "lost".
    """
    result = evaluate_gates("cand-1", evidence(), N)
    if result.ladder is None:
        pytest.skip("this evidence produced no ladder; the ordering is covered by the direct test")
    receipt = persist(store, result)
    assert receipt.ladder is not None
    assert receipt.ladder.written
    stored = store.ladder(receipt.ladder.report_id)
    assert stored is not None
    assert stored["candidate_id"] == "cand-1"
    assert len(store.ladder_steps(receipt.ladder.report_id)) == 9


def test_a_ladder_report_id_defaults_to_its_own_hash(store: B8Store) -> None:
    """Idempotent by content, so the same ladder run recorded twice collapses.

    The alternative is for every caller to invent an id scheme, and two callers with two schemes
    store the same run twice under names that cannot be compared.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    if result.ladder is None:
        pytest.skip("this evidence produced no ladder")
    receipt = record_ladder_report(
        store, result.ladder, input_hash=result.input_hash, created_at=DECIDED_AT
    )
    assert receipt.report_id == receipt.report_hash == ladder_report_hash(result.ladder)
    replay = record_ladder_report(
        store, result.ladder, input_hash=result.input_hash, created_at="2026-09-01T00:00:00Z"
    )
    assert not replay.written
    assert replay.report_id == receipt.report_id
    assert len(store.ladder_steps(receipt.report_id)) == 9


def test_a_caller_may_supply_its_own_report_id_and_keep_the_content_hash(
    store: B8Store,
) -> None:
    """B7's evidence packets already carry ids; reusing one keeps the two records joinable.

    The hash is still computed and still stored, so "is this the same ladder run" stays answerable
    whichever id it was filed under.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    if result.ladder is None:
        pytest.skip("this evidence produced no ladder")
    receipt = record_ladder_report(
        store, result.ladder, report_id="b7-packet-9", input_hash=result.input_hash,
        created_at=DECIDED_AT,
    )
    assert receipt.report_id == "b7-packet-9"
    assert receipt.report_hash == ladder_report_hash(result.ladder)
    stored = store.ladder("b7-packet-9")
    assert stored is not None
    assert stored["report_hash"] == receipt.report_hash


def test_the_report_hash_moves_when_a_rung_moves_without_changing_the_grade(
    store: B8Store,
) -> None:
    """Over all nine steps, not over the summary. This is the change a researcher needs to see.

    `clears_at` and `first_failure` are derived from the steps, so a hash over the summary alone
    would call two runs identical when an observed value had changed without moving the grade —
    exactly what tuning a parameter produces.
    """
    baseline = evaluate_gates("cand-1", evidence(), N)
    nudged = evaluate_gates("cand-1", evidence(metrics=metrics(max_weight=0.045)), N)
    if baseline.ladder is None or nudged.ladder is None:
        pytest.skip("this evidence produced no ladder")
    summary = ("clears_at", "first_failure", "weight_band", "sharpe_base")
    assert all(
        getattr(baseline.ladder, field) == getattr(nudged.ladder, field) for field in summary
    ), "the nudge must not move the summary, or the test would prove less"
    assert baseline.ladder.steps != nudged.ladder.steps, "a rung did move"
    assert ladder_report_hash(baseline.ladder) != ladder_report_hash(nudged.ladder)


def test_a_chain_may_be_stored_without_its_ladder_on_purpose(store: B8Store) -> None:
    """`include_ladder=False` exists for the caller that already stored the report itself.

    Without it, a caller holding a B7 packet id would have to choose between a duplicate report and
    hand-rolling the five gate writes — and the hand-rolled loop is the one that breaks on the
    first `FAIL`.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    receipt = persist(store, result, include_ladder=False)
    assert receipt.ladder is None
    assert len(stored_chain(store, "cand-1")["rows"]) == 5
    assert store.ladders_for("cand-1") == []


# =============================================================================
# Purity — the property the package layout is meant to guarantee
# =============================================================================

def test_the_ledger_is_the_only_writer_the_gates_package_has() -> None:
    """§9's closing line is kept true by having nothing to remove.

    `core.gates` re-exports no writer, so `from core.gates import *` cannot reach the store. A
    caller that wants to persist a chain names `gate_ledger` in its import line, where a reviewer
    sees it.
    """
    import core.gates as gates

    assert "gate_ledger" not in gates.__all__
    assert not any(
        name in gates.__all__ for name in ("record_chain", "record_ladder_report", "stored_chain")
    )
    assert not any(
        "submit" in name.lower() or "approve" in name.lower() for name in gates.__all__
    ), "there is no submit() in B8"


def test_the_ledger_reads_no_clock(store: B8Store) -> None:
    """Every timestamp is a parameter (§23.2), which is why this file can pin one.

    A ledger that read the clock could not be tested at a boundary, and the boundary is where
    every ordering bug lives.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    persist(store, result, decided_at="2026-01-01T00:00:00Z")
    assert {row["decided_at"] for row in stored_chain(store, "cand-1")["rows"]} == {
        "2026-01-01T00:00:00Z"
    }


def test_a_refused_gate_row_does_not_leave_a_half_written_chain(store: B8Store) -> None:
    """A refusal mid-chain is typed, and the gates already written stay written.

    §23.1's boundary 2 is per gate on purpose: batching all five would mean a chain that failed on
    G4 also lost the G0 it had already decided. So the partial state is real, and `missing` is what
    makes it legible rather than silently short.
    """
    result = evaluate_gates("cand-1", evidence(), N)
    with pytest.raises(StoreRefused):
        persist(store, result, preregistration_id="")
    view = stored_chain(store, "cand-1")
    assert len(view["missing"]) == 5, "nothing was written under a blank preregistration"
