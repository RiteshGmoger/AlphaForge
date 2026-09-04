"""The sweep rotation does not wrap, and a wrapped round is not paid for twice.

One defect, from two directions. `Controller._round` used to pick its dimension with
``dimensions[round_index % len(dimensions)]``. Every input to `enumerate_sweep` is frozen by the
time a round runs — the dimension, the preregistration record, the base config — so the modulo
guaranteed that round *n* and round *n + len(dimensions)* enumerated a byte-identical variant set.

B8's sweep ledger already knew: `record_sweep` returns the *existing* round with ``written=False``
when a set has been recorded for this version before, which is the mechanism that lets a crashed run
re-enter its own round instead of consuming a second one. `RoundOutcome.sweep_written` even carried
the flag into the `ROUND` event. Nothing read it. So a run with more rounds than dimensions posted
the same configs again, reserved a fresh slice of the family's B5 budget under a fresh
`wiring.budget_reference` — a different ``attempt_ordinal``, therefore a different idempotency key,
therefore a real charge — and then reported `NO_PACKETS`, which reads as the platform failing to
answer rather than as the loop re-asking for work it already had.

The rig is `tests/test_runtime_integration`'s: real stores, real queue, real funnel, real gates, real
council, with only the two credentialed seams scripted. The numbers below are therefore the numbers a
run produces, not a model of one.
"""

from __future__ import annotations

from typing import Any

from tests.test_runtime_integration import drive, rig


def _swept(current: Any) -> list[str]:
    """The dimension each authorised round actually enumerated, in order."""
    return [
        str(payload.get("dimension"))
        for name, payload in current.events
        if name == "SWEEP_ROUND"
    ]


def _reservations(current: Any) -> list[int]:
    """Trials held per `TRIALS_RESERVED`, which is emitted once per round before any POST."""
    return [
        int(payload.get("trials") or 0)
        for name, payload in current.events
        if name == "TRIALS_RESERVED"
    ]


def test_one_dimension_and_three_rounds_stops_at_grid_exhausted(tmp_path):
    """Three rounds were allowed, one was declared, and the run stops saying so.

    `max_rounds` is a ceiling on rounds, never a quota to be filled. The declaration here names one
    sweepable dimension, so exactly one round of *declared* work exists; asking for three does not
    create two more experiments, and the stop reason names the declaration rather than the platform.
    """
    current = rig(tmp_path, summary_row=True)

    result = drive(current, request_overrides={"max_rounds": 3, "trial_budget": 40})

    assert result.rounds_run == 1
    assert result.max_rounds == 3
    assert "GRID_EXHAUSTED" in result.stop_reasons
    assert _swept(current) == ["decay"]
    # The old failure mode said the platform sent nothing back. It had sent everything back — twice
    # over — and the round that reported this had asked for a set already in the ledger.
    assert "NO_PACKETS" not in result.stop_reasons
    assert "MAX_ROUNDS" not in result.stop_reasons
    assert any(
        "all of them have been swept" in warning and "new preregistration" in warning
        for warning in result.warnings
    ), result.warnings


def test_the_wrapped_rounds_no_longer_charge_the_family_budget(tmp_path):
    """Two variants were declared, two trials are held, and no third reservation is made.

    This is the accounting half. I3 counts every attempt including the losers, which is what makes
    DSR and FWER computable — and a reservation for a variant set that was never a new attempt is a
    number in that ledger with no experiment behind it. Before the fix this run held six trials to
    perform two.
    """
    current = rig(tmp_path, summary_row=True)

    result = drive(current, request_overrides={"max_rounds": 3, "trial_budget": 40})

    assert _reservations(current) == [2]
    assert result.trials.budget_total == 40
    assert result.trials.budget_remaining == 38
    assert result.trials.remote == 2
    assert result.trials.exhausted is False


def test_a_second_declared_dimension_still_gets_its_own_round(tmp_path):
    """The rotation still advances; it only refuses to come back round.

    The guard is `round_index >= len(dimensions)`, not "one round per run". A declaration naming two
    dimensions gets two rounds, in the researcher's own declaration order, and the third round —
    the one that would have re-swept `decay` — is the one that stops.
    """
    current = rig(tmp_path, summary_row=True)

    result = drive(
        current,
        request_overrides={
            "max_rounds": 3,
            "trial_budget": 40,
            "sweep_grid": {"decay": [0, 4], "truncation": [0.08, 0.1]},
        },
    )

    swept = _swept(current)
    assert swept == ["decay", "truncation"]
    assert len(set(swept)) == len(swept)
    assert result.rounds_run == 2
    assert "GRID_EXHAUSTED" in result.stop_reasons
