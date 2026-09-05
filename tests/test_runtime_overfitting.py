"""Whether the automated path corrects for multiple testing, measured on a real run.

`docs/REVIEW_PASSES.md` role 6, findings RQ-1 to RQ-3. The state this module exists to pin:

**RQ-1.** `controller._gates` passed `deflated_sharpe=None` on every run, so `gates.engine._g2`
reported `NOT_EVALUATED` with "DSR not computable" on every run — while the binding
`experiment_statistician` seat, reading the same packet's own `sample_count` on the same run,
reported `dsr_computable=True`. Two parts of one run disagreed about one statistic and the part
that said no decided the verdict. It was a wiring gap: the Sharpe, the daily series and the trial
count were all already in hand. `core.runtime.overfitting.deflate` computes it now, and the first
test here recomputes the figure independently from the stored packet rather than trusting the
number the run reported.

**RQ-2.** The PBO's absence used to read as "PBO not computable" with nothing having tried. The
run now measures CSCV's three preconditions and names the one that fails.

**RQ-3.** The figure itself is still not computed, and that is deliberate. At two strategies the
statistic is three-valued and a tie counts as overfit —
`test_the_two_strategy_statistic_condemns_a_tie` measures it — so wiring CSCV over one round's two
variants would fail candidates on a coin flip. Which set selection ran over, and at what partition
count, is a research decision left to a human.

No display, no provider, no network. The end-to-end tests drive `tests/test_runtime_integration`'s
own rig, so what they assert about "the automated path" is the path the rest of that module tests.
"""

from __future__ import annotations

import ast
import inspect
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

import pytest

from core.defender.dsr_calculator import DSRCalculator
from core.defender.pbo_calculator import PBOCalculator
from core.evidence.correlation_basis import facts_for
from core.gates.engine import (
    MINIMUM_TRIALS_FOR_DEFLATION,
    PBO_REJECT_ABOVE,
    evaluate_gates,
    gate_input_hash,
)
from core.governance.experiment_statistician import ExperimentStatistician
from core.runtime import overfitting
from core.runtime.metrics_adapter import evidence_from_packet, metrics_from_packet
from core.runtime.overfitting import (
    MINIMUM_CSCV_STRATEGIES,
    MINIMUM_DSR_OBSERVATIONS,
    OVERFITTING_REASONS,
    PBO_PARTITION_COUNT,
    REASON_SENTENCES,
    WARNING_PREFIX,
    CSCVReadiness,
    DeflationMeasurement,
    cscv_readiness,
    daily_series,
    deflate,
)
from core.simulation.contracts import DailyPnLSeries

from tests.fixtures import b8_packets

from .test_runtime_integration import SUMMARY_FIGURES, drive, rig

#: Eight observations, because eight is the smallest count that is both above the Deflated
#: Sharpe's three-observation floor and divisible by the declared CSCV partition count. The
#: fixture's own series is five, which is neither — that is the point of RQ-2's reason code.
EIGHT = (12500.0, 11980.5, 13240.25, 13010.0, 14105.75, 13500.0, 12900.0, 15010.5)
DATES_EIGHT = (
    "2019-01-02", "2019-01-03", "2019-01-04", "2019-01-07", "2019-01-08",
    "2019-01-09", "2019-01-10", "2019-01-11",
)


def _series_fact(values: Sequence[float], dates: Sequence[str]) -> dict[str, Any]:
    """The `facts` entries a real packet carries, built by `correlation_basis`' own writer.

    Going through `facts_for` rather than hand-writing the blob is what makes these tests test the
    shape the pipeline actually stores: `as_fact` is the writer and `correlation_input` is the
    reader, and a hand-written third version would pass while the pipeline's own pair drifted.
    """
    series = DailyPnLSeries(
        alpha_id="alpha-overfitting",
        basis="daily-pnl",
        dates=tuple(str(item) for item in dates),
        values=tuple(float(item) for item in values),
        window_start=dates[0] if dates else None,
        window_end=dates[-1] if dates else None,
    )
    return facts_for(series)


def _packet(
    values: Sequence[float] = EIGHT,
    dates: Sequence[str] = DATES_EIGHT,
    *,
    config_hash: str | None = None,
    facts: dict[str, Any] | None = None,
) -> Any:
    """A real `EvidencePacket` carrying a daily series, and nothing stubbed.

    `config_hash` has to be replaced rather than passed, because `b8_packets.packet` pins one — and
    the replacement clears `packet_hash` so `EvidencePacket.__post_init__` recomputes the digest
    instead of comparing the new packet against the old one's hash and raising.
    """
    blob = dict(facts if facts is not None else _series_fact(values, dates))
    blob.setdefault("child_status", "COMPLETE")
    built = b8_packets.packet(
        packet_id=f"packet-overfitting-{config_hash or 'one'}",
        refs=b8_packets.refs_with(),
        facts=blob,
        sample_count=len(values),
        window=(dates[0] if dates else None, dates[-1] if dates else None),
    )
    if config_hash is None:
        return built
    return replace(built, config_hash=config_hash, packet_hash="")


# ---------------------------------------------------------------------------
# RQ-1: the run computes a Deflated Sharpe, and it is the graded Sharpe deflated.
# ---------------------------------------------------------------------------


def test_the_gate_receives_a_deflated_sharpe_recomputed_from_the_runs_own_packet(tmp_path: Path):
    """The end-to-end proof, and it does not trust the number the run reported.

    RQ-1's claim was that the DSR was computable from what a run already stored, so this test
    recomputes it from exactly that: the daily series out of the stored packet, the Sharpe out of
    the platform's whole-period row, and the trial count out of B5's ledger. If the run's figure
    and the independent one agree, the wiring reads the three inputs the finding said were there.

    A test that only asserted "a number is present" would pass on a fabricated one, which is the
    defect this whole area is about.
    """
    current = rig(tmp_path, summary_row=True)
    result = drive(current)
    events = [line for line in result.events if line.startswith("GATES")]
    assert events, result.events
    reported = {
        float(json.loads(line.split(" ", 1)[1])["deflated_sharpe"]) for line in events
    }
    assert len(reported) == 1, "one family, one trial count, one series: one figure"

    sim = current.runtime.simulations
    series: list[float] = []
    for row in sim.journal_rows_in_state("SENT", "RESOLVED"):
        for child in sim.children_for(str(row["parent_id"])):
            stored = sim.packet_for(str(child["child_id"]))
            if stored is None:
                continue
            series = [
                float(value)
                for value in json.loads(stored["facts_json"])["daily_pnl"]["values"]
            ]
            break
    trials = current.runtime.budget.state(result.family_id).consumed
    independent = DSRCalculator.calculate(SUMMARY_FIGURES["sharpe"], series, int(trials))
    assert reported == {independent.dsr}
    assert independent.observations == len(series) == 5
    assert int(trials) >= MINIMUM_TRIALS_FOR_DEFLATION, "below N, _g2 stops before the DSR"


def test_the_number_deflated_is_the_number_the_ladder_grades(tmp_path: Path):
    """One Sharpe, one route to it. Two routes would be two answers.

    `deflate` takes the Sharpe from its caller and `_gates` reads it through
    `metrics_from_packet` — the same declared adapter that builds the `Evidence` the ladder grades.
    A module that found a Sharpe of its own (a mean over the yearly rows, say, or one recomputed
    from the series) could deflate a number G1 never saw, and G2 would then be reporting on a
    different alpha than G1.
    """
    packet = _packet()
    graded = metrics_from_packet(packet, caller_metrics={"sharpe": 1.61})
    measured = deflate(packet, sharpe=graded.metrics.sharpe, trial_count=4)
    assert measured.sharpe == graded.metrics.sharpe == 1.61
    assert measured.detail["sharpe"] == 1.61


def test_a_run_with_no_whole_period_row_reports_the_missing_sharpe_and_not_a_bare_none(
    tmp_path: Path,
):
    """The reason a real run can still fail to produce the figure, driven end to end.

    `record_sets(summary_row=False)` is the fixture's default and the platform's own shape when
    only per-year rows come back: `metrics_adapter._summary_row` refuses with `NO_SUMMARY_ROW`
    rather than picking one year to stand for the period. So there is no Sharpe to deflate, and
    the point of this test is that the run says *that* — ``SHARPE_NOT_MAPPED`` — rather than
    repeating G2's old "DSR not computable", which was true of every run and therefore said
    nothing about any of them.
    """
    result = drive(rig(tmp_path, summary_row=False))
    events = [json.loads(line.split(" ", 1)[1]) for line in result.events if line.startswith("GATES")]
    assert events, result.events
    assert {event["deflated_sharpe"] for event in events} == {None}
    assert {event["dsr_reason"] for event in events} == {"SHARPE_NOT_MAPPED"}


def test_the_declared_observation_floor_is_the_calculators_own_refusal_boundary():
    """`MINIMUM_DSR_OBSERVATIONS` is measured against `DSRCalculator`, not trusted.

    The constant exists because three readings of one threshold — the calculator's refusal,
    `ExperimentStatistician.evaluate`'s `dsr_computable`, and this module's own guard — have to be
    one number. A hand-copied 3 would keep passing after a change to the calculator; this asserts
    the boundary by exercising both sides of it.
    """
    below = [1.0, -2.0]
    with pytest.raises(ValueError):
        DSRCalculator.calculate(1.5, below[: MINIMUM_DSR_OBSERVATIONS - 1], 2)
    at_floor = [1.0, -2.0, 3.5]
    assert len(at_floor) == MINIMUM_DSR_OBSERVATIONS
    assert DSRCalculator.calculate(1.5, at_floor, 2).observations == MINIMUM_DSR_OBSERVATIONS

    measured = deflate(
        _packet(values=tuple(below), dates=DATES_EIGHT[: len(below)]), sharpe=1.5, trial_count=2
    )
    assert measured.reason == "TOO_FEW_OBSERVATIONS"
    assert measured.deflated_sharpe is None
    assert measured.sharpe == 1.5, "the Sharpe was mapped; the series was the problem"


def test_a_cumulative_series_is_never_deflated_however_well_shaped_it_is():
    """The one refusal that would otherwise produce a plausible number for the wrong quantity.

    §9.8's whole subject: the platform ships a cumulative `pnl` set beside the `daily-pnl` one,
    the wrong one decodes cleanly, and a Deflated Sharpe computed on a cumulative curve is in the
    right range and wrong in a predictable direction — a trend inflates the mean and the moments
    the DSR corrects with are the moments of a trend, not of a return series.

    The fact blob is hand-written here, and that is not laziness: `DailyPnLSeries` refuses a
    cumulative basis in its own `__post_init__`, so `_series_fact` *cannot* build this packet. The
    only way this shape reaches a packet is the way it would in production — written by something
    that did not go through the constructor — which is exactly the case `daily_series` has to
    catch. The values below are the running total of :data:`EIGHT`, so every count, every date and
    the `sample_count` all agree; nothing but the basis label is wrong.
    """
    running: list[float] = []
    for value in EIGHT:
        running.append(round((running[-1] if running else 0.0) + value, 6))
    blob = {
        "daily_pnl": {
            "basis": "pnl",
            "dates": list(DATES_EIGHT),
            "values": running,
            "window_start": DATES_EIGHT[0],
            "window_end": DATES_EIGHT[-1],
            "sample_count": len(running),
        },
        "correlation_basis": "pnl",
    }
    packet = _packet(facts=blob)
    assert deflate(packet, sharpe=2.41, trial_count=8).reason == "BASIS_NOT_DAILY"
    assert daily_series(packet) == "BASIS_NOT_DAILY"

    absent = dict(blob)
    absent["daily_pnl"] = {**blob["daily_pnl"], "basis": None}
    absent.pop("correlation_basis")
    assert daily_series(_packet(facts=absent)) == "BASIS_NOT_DAILY", (
        "an unstated basis is not an assertion that the basis is daily (§9.8)"
    )


def test_a_flat_series_is_refused_before_the_calculator_divides_by_its_standard_error():
    """Zero variance is named here rather than surfacing as the calculator's arithmetic refusal.

    A constant series is a real thing a platform returns — an alpha that never traded — and the
    DSR's standard error is built from that variance. `DSRCalculator` refuses it too, but as
    ``"pnl variance must be positive"``, which names the calculator's rule; ``ZERO_VARIANCE`` names
    the packet's problem, and the two reason codes lead a reader to different next steps.
    """
    flat = (7.5,) * len(DATES_EIGHT)
    measured = deflate(_packet(values=flat), sharpe=2.41, trial_count=8)
    assert measured.reason == "ZERO_VARIANCE"
    assert measured.observations == len(flat), "the series was read; it had no spread"
    assert isinstance(daily_series(_packet(values=flat)), tuple), (
        "the read itself succeeds — zero variance is a deflation refusal, not a read refusal"
    )


def test_a_non_finite_observation_is_named_by_the_packet_and_not_by_the_calculator():
    """`_as_float` accepts a NaN, so this module checks for one itself.

    `correlation_basis._as_float` refuses `None` and non-numbers but ``float("nan")`` passes it
    cleanly, and a NaN then reaches `DSRCalculator` as ``"pnl must contain only finite values"``.
    That message is about the calculator's contract; the run needs to record that *this packet's
    series* contained a non-finite value, because that is a platform-response defect and not an
    arithmetic one.
    """
    for spoiled in (float("nan"), float("inf"), float("-inf")):
        values = (*EIGHT[:-1], spoiled)
        assert daily_series(_packet(values=values)) == "NON_FINITE_OBSERVATION"
        measured = deflate(_packet(values=values), sharpe=2.41, trial_count=8)
        assert measured.reason == "NON_FINITE_OBSERVATION"
        assert measured.observations == 0, "nothing was read, so nothing is claimed about the count"


def test_a_packet_with_no_series_and_a_packet_with_a_malformed_one_are_different_reasons():
    """Two absences that need different fixes, so they must not share a code.

    ``NO_DAILY_PNL`` is a packet built before the series was fetched — the fix is upstream, in
    what the run asked the platform for. ``DAILY_PNL_MALFORMED`` is a series that *is* there and
    is not the shape `correlation_basis.as_fact` writes — the fix is in whatever wrote it. A single
    "no series" code would send a reader to the wrong one half the time.
    """
    assert daily_series(_packet(facts={})) == "NO_DAILY_PNL"
    assert deflate(_packet(facts={}), sharpe=2.41, trial_count=8).reason == "NO_DAILY_PNL"
    assert daily_series(object()) == "NO_DAILY_PNL", "a non-packet carries no facts mapping"

    for wrong in ({"daily_pnl": "2019-01-02,12500"}, {"daily_pnl": [12500.0, 11980.5]}):
        assert daily_series(_packet(facts=dict(wrong))) == "DAILY_PNL_MALFORMED"
    shapeless = {
        "daily_pnl": {"basis": "daily-pnl", "values": list(EIGHT)},
        "correlation_basis": "daily-pnl",
    }
    assert daily_series(_packet(facts=shapeless)) == "DAILY_PNL_MALFORMED", "dates are not optional"


def test_a_measurement_is_a_figure_or_a_reason_and_never_both_and_never_neither():
    """The type-level version of the defect: `None` with no reason was the whole RQ-1 bug.

    `_gates` used to pass `deflated_sharpe=None` and G2 reported "DSR not computable", and neither
    end held anything that said *why*. A dataclass that refuses to exist in that state means no
    future caller can reintroduce it by forgetting a branch — the refusal is at construction, where
    `DailyPnLSeries` puts its own (§9.8), rather than in a check some consumer has to remember.
    """
    with pytest.raises(ValueError, match="never both and never neither"):
        DeflationMeasurement(1.0, "ZERO_VARIANCE", 2.41, 8, 8)
    with pytest.raises(ValueError, match="never both and never neither"):
        DeflationMeasurement(None, None, 2.41, 8, 8)
    with pytest.raises(ValueError, match="never both and never neither"):
        CSCVReadiness(True, "TOO_FEW_CANDIDATES", 2, 8)
    with pytest.raises(ValueError, match="never both and never neither"):
        CSCVReadiness(False, None, 1, 0)


def test_an_undeclared_reason_code_is_refused_at_construction():
    """`OVERFITTING_REASONS` is a closed set, checked, not a comment listing the codes in use.

    Same move as `metrics_adapter.ADAPTER_REASONS`. An open set drifts into free text — three
    spellings of one condition, none of them greppable — and the reason codes are the part of this
    module a controller and a human both branch on.
    """
    with pytest.raises(ValueError, match="undeclared reason code"):
        DeflationMeasurement(None, "DSR_NOT_COMPUTABLE", 2.41, 8, 8)
    with pytest.raises(ValueError, match="undeclared reason code"):
        CSCVReadiness(False, "PBO_NOT_COMPUTABLE", 1, 0)
    assert len(set(OVERFITTING_REASONS)) == len(OVERFITTING_REASONS), "no duplicate codes"
    assert set(REASON_SENTENCES) == set(OVERFITTING_REASONS), (
        "every code has a human sentence, and no sentence names a code that cannot happen"
    )
    for reason in OVERFITTING_REASONS:
        note = DeflationMeasurement(None, reason, None, 0, 2).note
        assert note.startswith(f"{WARNING_PREFIX}:"), "an unprefixed sentence would read as the packet's"
        assert REASON_SENTENCES[reason] in note


# ---------------------------------------------------------------------------
# RQ-2: the PBO's absence names the precondition that failed.
# ---------------------------------------------------------------------------


def test_the_run_names_which_cscv_precondition_failed(tmp_path: Path):
    """RQ-2's end-to-end proof: "PBO not computable" became a measured reason on a real run.

    The rig's candidates carry five daily observations each. Five is above `MINIMUM_DSR_OBSERVATIONS`
    — which is why the DSR now computes on the same run — and is not divisible by
    `PBO_PARTITION_COUNT`, so CSCV's third precondition fails and nothing else does. The old state
    reported "PBO not computable" on every run whether or not anything had tried; this asserts the
    run now reports the same code `ExperimentStatistician` reports for the same arithmetic, so one
    condition does not have two names.
    """
    result = drive(rig(tmp_path, summary_row=True))
    events = [json.loads(line.split(" ", 1)[1]) for line in result.events if line.startswith("GATES")]
    assert events, result.events
    reasons = {event["cscv_reason"] for event in events}
    assert reasons == {"PNL_TOO_SHORT_FOR_CSCV"}, reasons
    assert {event["dsr_reason"] for event in events} == {None}, "the DSR computed on the same run"


def test_the_readiness_code_is_the_statisticians_own_code_for_the_same_arithmetic(tmp_path: Path):
    """One condition, one name, measured across the two modules that both state it.

    `ExperimentStatistician.evaluate` computes `pbo_computable` from the same three facts and fires
    `InterpretabilityReason.PNL_TOO_SHORT_FOR_CSCV` when it is false. `cscv_readiness` reuses that
    spelling rather than inventing a runtime-side one, because a reader who greps the code from a
    gate warning has to land on both places.
    """
    current = rig(tmp_path, summary_row=True)
    result = drive(current)
    verdict = ExperimentStatistician(current.runtime.attempts, current.runtime.budget).evaluate(
        result.family_id, pnl_observation_count=5
    )
    assert verdict.dsr_computable is True, "the seat said the DSR was computable all along"
    assert verdict.pbo_computable is False
    assert "PNL_TOO_SHORT_FOR_CSCV" in tuple(verdict.reason_codes)
    assert "PNL_TOO_SHORT_FOR_CSCV" in OVERFITTING_REASONS
    assert cscv_readiness(
        [_packet(values=EIGHT[:5], dates=DATES_EIGHT[:5], config_hash=name) for name in ("a", "b")]
    ).reason == "PNL_TOO_SHORT_FOR_CSCV", "the same five observations, the same code"


def test_the_declared_partition_count_is_the_one_the_repository_already_defaults_to():
    """`PBO_PARTITION_COUNT` is read off `ExperimentStatistician`, not chosen again here.

    A second default would be a second policy, and the two would disagree in exactly the case that
    matters: an observation count divisible by one and not the other, where the seat says computable
    and the runtime says too short. `inspect` reads the seat's own signature so a change there
    fails here rather than going unnoticed.
    """
    declared = inspect.signature(ExperimentStatistician.__init__).parameters["pbo_partition_count"]
    assert declared.default == PBO_PARTITION_COUNT
    assert CSCVReadiness(True, None, 2, 8).partition_count == PBO_PARTITION_COUNT
    with pytest.raises(ValueError):
        PBOCalculator.calculate({"a": [1.0] * 4, "b": [2.0] * 4}, partition_count=1)


@pytest.mark.parametrize("count", [2, 3, 4, 5, 6, 8])
def test_readiness_is_computable_exactly_when_the_calculator_does_not_refuse(count: int):
    """The equivalence that makes readiness worth measuring: it predicts the calculator exactly.

    A readiness check that were merely *correlated* with `PBOCalculator.calculate` would be worse
    than none — a caller told "computable" that then hits a `ValueError` has to handle both, and one
    of the two answers is dead code. So this runs both over every observation count from CSCV's own
    floor up to the fixture's eight and asserts they agree on each, rather than asserting the
    arithmetic a second time and hoping the two spellings match.
    """
    values, dates = EIGHT[:count], DATES_EIGHT[:count]
    packets = [_packet(values=values, dates=dates, config_hash=name) for name in ("a", "b")]
    readiness = cscv_readiness(packets)
    series = {name: list(values) for name in ("a", "b")}
    try:
        PBOCalculator.calculate(series, partition_count=PBO_PARTITION_COUNT)
    except ValueError:
        refused = True
    else:
        refused = False
    assert readiness.computable is not refused, (count, readiness.reason)
    if refused:
        assert readiness.reason == "PNL_TOO_SHORT_FOR_CSCV"
        assert readiness.aligned_observations == count, "the count is reported, not rounded"


def test_a_single_configuration_is_one_candidate_however_many_packets_it_has():
    """CSCV compares configurations, so two packets for one `config_hash` are one strategy.

    A round that retried one variant stores two packets, and counting them as two candidates would
    make CSCV's precondition pass on a comparison of a configuration against itself — which the
    tie measurement below shows scores as fully overfit. Keying by `config_hash` is what prevents
    the arithmetic from succeeding on a question nobody asked.
    """
    twice = [_packet(config_hash="same"), _packet(config_hash="same")]
    readiness = cscv_readiness(twice)
    assert readiness.computable is False
    assert readiness.reason == "TOO_FEW_CANDIDATES"
    assert readiness.strategy_count == 1 < MINIMUM_CSCV_STRATEGIES
    assert cscv_readiness([_packet(config_hash="one")]).reason == "TOO_FEW_CANDIDATES"
    assert cscv_readiness(()).strategy_count == 0
    with pytest.raises(ValueError, match="at least two candidate strategies"):
        PBOCalculator.calculate({"only": list(EIGHT)}, partition_count=PBO_PARTITION_COUNT)


def test_alignment_is_by_date_and_not_by_position():
    """One holiday's difference, and a positional comparison compares the wrong days.

    CSCV's entire output is a ranking of in-sample against out-of-sample halves of exactly the same
    days. `PBOCalculator.calculate` aligns positionally and trusts its caller to have intersected
    first — `PBOCalculator.evaluate` does the intersection itself before calling it — so a readiness
    check that counted positions would report eight aligned observations for two series that share
    only seven dates, and the caller it reassured would then compare day seven against day eight.

    Both series here are eight long. Only the dates differ, and only by one.
    """
    shifted = (*DATES_EIGHT[:7], "2019-01-14")
    packets = [
        _packet(config_hash="a"),
        _packet(values=EIGHT, dates=shifted, config_hash="b"),
    ]
    readiness = cscv_readiness(packets)
    assert readiness.strategy_count == 2
    assert readiness.aligned_observations == 7, "seven shared dates, not eight equal positions"
    assert readiness.computable is False
    assert readiness.reason == "PNL_TOO_SHORT_FOR_CSCV", "seven does not partition into two"


def test_candidates_that_share_no_date_are_a_different_reason_than_a_short_overlap():
    """Disjoint windows are not a short series, and the fix is not the same.

    ``PNL_TOO_SHORT_FOR_CSCV`` says "wait for more days". ``NO_ALIGNED_DATES`` says the two
    candidates were simulated over different periods, which is a configuration problem no amount of
    waiting fixes — and would silently become a positional comparison of unrelated days if the
    intersection were skipped.
    """
    later = ("2020-06-01", "2020-06-02", "2020-06-03", "2020-06-04",
             "2020-06-05", "2020-06-08", "2020-06-09", "2020-06-10")
    readiness = cscv_readiness(
        [_packet(config_hash="a"), _packet(values=EIGHT, dates=later, config_hash="b")]
    )
    assert readiness.reason == "NO_ALIGNED_DATES"
    assert readiness.aligned_observations == 0
    assert readiness.strategy_count == 2, "both were readable; they overlap nowhere"


def test_nothing_is_trimmed_to_make_the_partition_arithmetic_work():
    """Five aligned observations are reported as five, and refused — not quietly cut to four.

    Dropping the oldest observation, or the newest, until the count divides is a choice about which
    part of the record to ignore, and it changes the statistic: CSCV's blocks are contiguous, so
    which end is trimmed moves every fold. This module is not entitled to make that choice, and a
    readiness figure that had been trimmed would report a count no series in the round actually has.
    """
    five = cscv_readiness(
        [_packet(values=EIGHT[:5], dates=DATES_EIGHT[:5], config_hash=name) for name in ("a", "b")]
    )
    assert five.aligned_observations == 5
    assert five.computable is False
    assert five.to_dict()["aligned_observations"] == 5


# ---------------------------------------------------------------------------
# RQ-3: why the figure is left uncomputed, measured rather than argued.
# ---------------------------------------------------------------------------


def test_the_two_strategy_statistic_condemns_a_tie():
    """The measurement RQ-3 rests on: at two strategies CSCV fails a candidate on a coin flip.

    `PBOCalculator` ranks each strategy's out-of-sample performance against the others' and counts
    the folds whose logit is ``<= 0``. With two strategies there are three outcomes per fold — ahead,
    behind, or level — and level counts as overfit, so two *identical* series score ``pbo = 1.0`` on
    logits of exactly ``0.0``. Two different ones scored ``1.0`` here as well, on logits of
    ``-ln 2``, because with one rival the loser of every fold is the whole comparison.

    `engine.PBO_REJECT_ABOVE` is ``0.5`` and `_g2`'s test is a strict ``>``, so either result FAILs
    G2 outright. That is the reason `cscv_readiness` measures the preconditions and stops: wiring
    CSCV over one round's two variants would have rejected candidates on the shape of the comparison
    rather than on their overfitting. Choosing the comparison set and the partition count is a
    research decision for a human (`docs/REVIEW_PASSES.md` RQ-3), and this test is what makes that
    a recorded measurement instead of an opinion.
    """
    identical = PBOCalculator.calculate(
        {"a": list(EIGHT), "b": list(EIGHT)}, partition_count=PBO_PARTITION_COUNT
    )
    assert identical.pbo == 1.0
    assert identical.logits == (0.0, 0.0), "a tie, and the test is logit <= 0"
    assert identical.pbo > PBO_REJECT_ABOVE, "G2 would FAIL a configuration against itself"

    rival = tuple(round(value * 0.5 + 100.0, 4) for value in reversed(EIGHT))
    different = PBOCalculator.calculate(
        {"a": list(EIGHT), "b": list(rival)}, partition_count=PBO_PARTITION_COUNT
    )
    assert different.pbo == 1.0 > PBO_REJECT_ABOVE
    assert all(logit < 0.0 for logit in different.logits)

    assert cscv_readiness(
        [_packet(config_hash="a"), _packet(values=rival, config_hash="b")]
    ).computable is True, "the preconditions hold; the figure is withheld for the reason above"


def test_the_computable_readiness_still_says_the_figure_was_not_computed():
    """A silent `None` on the computable branch would read as "nothing to measure".

    It is the opposite: everything CSCV needs is present and the figure is deliberately absent. The
    note has to say so, and name the decision it is waiting on, or a human reading the candidate
    report cannot tell this state apart from the one where the series was too short.
    """
    readiness = cscv_readiness(
        [_packet(config_hash="a"), _packet(values=tuple(reversed(EIGHT)), config_hash="b")]
    )
    assert readiness.computable is True
    assert readiness.reason is None
    assert not hasattr(readiness, "pbo"), "measuring readiness is not computing the statistic"
    note = readiness.note
    assert note.startswith(f"{WARNING_PREFIX}:")
    assert "was not computed" in note
    assert "RQ-3" in note, "the note names the open decision, not just the absence"
    assert "2 candidates" in note and "8 aligned observations" in note


def test_a_candidate_whose_series_cannot_be_read_is_named_and_not_merely_dropped():
    """A readiness of two over three candidates has to say what happened to the third.

    Otherwise "computable over two candidates" is indistinguishable from a round that only ever had
    two, and the packet whose series was malformed leaves no trace anywhere. `unreadable` keys by
    candidate so the reason travels with the configuration it belongs to.
    """
    readiness = cscv_readiness(
        [
            _packet(config_hash="a"),
            _packet(values=tuple(reversed(EIGHT)), config_hash="b"),
            _packet(config_hash="c", facts={}),
        ]
    )
    assert readiness.computable is True
    assert readiness.strategy_count == 2
    assert readiness.unreadable == {"c": "NO_DAILY_PNL"}
    assert readiness.to_dict()["unreadable"] == {"c": "NO_DAILY_PNL"}


def test_the_measurement_carries_the_moments_the_figure_depends_on():
    """A DSR without its moments is unauditable: the same 0.99 differs at 5 observations and 500.

    The deflation is a correction *for* skewness, excess kurtosis, the observation count and the
    number of trials — a figure stored without them cannot be rechecked, and rechecking it is the
    only defence against a wiring change that silently starts deflating the wrong Sharpe.
    """
    measured = deflate(_packet(), sharpe=2.41, trial_count=9)
    assert measured.reason is None and measured.deflated_sharpe is not None
    assert measured.observations == len(EIGHT)
    assert measured.trial_count == 9
    for key in ("sharpe", "skewness", "excess_kurtosis", "observations", "comparable_trial_count"):
        assert key in measured.detail, key
    independent = DSRCalculator.calculate(2.41, list(EIGHT), 9)
    assert measured.deflated_sharpe == independent.dsr
    assert measured.detail == independent.to_dict()
    assert measured.to_dict()["detail"] == dict(independent.to_dict())
    note = measured.note
    assert note.startswith(f"{WARNING_PREFIX}:")
    assert f"{len(EIGHT)} daily observations" in note and "9 trial(s)" in note


def test_the_trial_count_is_never_substituted_when_the_caller_passes_a_useless_one():
    """A zero trial count turns the multiple-comparison correction off, so it is not defaulted to one.

    `metrics_adapter.trial_count_for` has no fallback zero for the same reason in the other
    direction. Here the refusal is the calculator's own — a count below one — and it surfaces as
    ``DSR_ARITHMETIC_REFUSED`` rather than as a quietly corrected 1, which would report a deflation
    against a single trial for a family that had run hundreds.
    """
    for useless in (0, -3):
        measured = deflate(_packet(), sharpe=2.41, trial_count=useless)
        assert measured.reason == "DSR_ARITHMETIC_REFUSED"
        assert measured.trial_count == useless, "the count is recorded as given, not repaired"
    assert deflate(_packet(), sharpe=2.41, trial_count=1).reason is None


def test_a_sharpe_that_is_not_a_number_is_the_same_state_as_a_missing_one():
    """`None`, a bool, a NaN and a string are all "no Sharpe was mapped", and none of them deflate.

    A bool is excluded explicitly because `isinstance(True, int)` is true in Python and a
    ``sharpe=True`` would otherwise deflate a Sharpe of 1.0 — a real figure, computed from a flag.
    """
    for absent in (None, True, False, float("nan"), float("inf"), "2.41", object()):
        measured = deflate(_packet(), sharpe=absent, trial_count=8)  # type: ignore[arg-type]
        assert measured.reason == "SHARPE_NOT_MAPPED", absent
        assert measured.sharpe is None
        assert measured.observations == len(EIGHT), "the series read fine; the Sharpe did not arrive"


def test_a_verdict_reached_with_a_deflated_sharpe_hashes_differently_than_one_reached_without():
    """`NOT_EVALUATED` twice over is not the same state twice, and the input hash has to show it.

    G2 stays `NOT_EVALUATED` on the rig's runs either way, because the PBO and cross-region
    consistency are still genuine gaps and `_reduce` puts `NOT_EVALUATED` above `PASS`. That is
    exactly why this matters: without the hash moving, a run that measured the DSR and a run that
    never tried would be indistinguishable in the record, and RQ-1's fix would be unauditable after
    the fact. `gate_input_hash` digests the whole `Evidence`, warnings included, so both the figure
    and the reason sentence are inside it.
    """
    packet = _packet()
    common = dict(candidate_id=packet.config_hash, caller_metrics={"sharpe": 2.41})
    measured = deflate(packet, sharpe=2.41, trial_count=8)
    with_figure = evidence_from_packet(
        packet, **common, deflated_sharpe=measured.deflated_sharpe, warnings=(measured.note,)
    )
    without = evidence_from_packet(packet, **common, deflated_sharpe=None)
    assert gate_input_hash(with_figure.evidence, 8) != gate_input_hash(without.evidence, 8)
    assert measured.note in with_figure.evidence.warnings
    assert not any(item.startswith(WARNING_PREFIX) for item in without.evidence.warnings)

    reason_only = deflate(_packet(facts={}), sharpe=2.41, trial_count=8)
    unmeasured = evidence_from_packet(packet, **common, deflated_sharpe=None, warnings=(reason_only.note,))
    assert gate_input_hash(unmeasured.evidence, 8) != gate_input_hash(without.evidence, 8), (
        "a recorded reason is a different state of knowledge than a silent absence"
    )


def test_the_module_reaches_nothing_it_is_not_given():
    """Pure by inspection: no clock, no network, no provider, no randomness, no store, no model.

    The same check `metrics_adapter` carries, for the same reason: this module's output goes inside
    `gate_input_hash`, so anything it read that was not handed to it would make one candidate's
    verdict depend on when the verdict was rendered rather than on the evidence collected.
    """
    source = Path(overfitting.__file__).read_text()
    absolute: set[str] = set()
    relative: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            absolute.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            (relative if node.level else absolute).add(node.module or "")
    assert absolute == {"__future__", "dataclasses", "math", "typing"}, absolute
    assert relative == {
        "defender.dsr_calculator", "evidence.correlation_basis", "simulation.errors"
    }, relative


# ---------------------------------------------------------------------------
# What the wiring is worth: the statistic can now decide something.
# ---------------------------------------------------------------------------


def _g2_of(result: Any) -> Any:
    """G2's evaluation out of a chain result, by name rather than by position."""
    return next(item for item in result.evaluations if str(item.gate).endswith("G2"))


def test_a_non_positive_deflated_sharpe_now_fails_g2_where_it_used_to_be_unevaluated():
    """The measurement of what RQ-1's fix bought: the number is load-bearing, not decorative.

    While `_gates` passed `None`, no value of the Deflated Sharpe could affect any verdict — G2 was
    `NOT_EVALUATED` on every run for the same reason on every run. With the figure wired, a Sharpe
    that does not survive its own multiple-testing correction turns G2 into a **FAIL** (§E-8), which
    is the entire purpose of the statistic. If this test ever reads `NOT_EVALUATED`, the wiring has
    been undone and the deflation is back to being unable to decide anything.
    """
    packet = _packet()
    common = dict(
        candidate_id=packet.config_hash,
        caller_metrics={"sharpe": 2.41},
        preregistration_frozen=True,
    )
    negative = evidence_from_packet(packet, **common, deflated_sharpe=-0.31)
    outcome = _g2_of(evaluate_gates(str(packet.config_hash), negative.evidence, 8))
    assert str(outcome.verdict).endswith("FAIL"), outcome
    assert any("deflated Sharpe" in reason for reason in outcome.reasons), outcome.reasons

    zero = evidence_from_packet(packet, **common, deflated_sharpe=0.0)
    assert str(_g2_of(evaluate_gates(str(packet.config_hash), zero.evidence, 8)).verdict).endswith(
        "FAIL"
    ), "zero is not survival; the boundary is > 0"


def test_the_runs_own_deflated_sharpe_leaves_g2_unevaluated_and_the_reason_is_the_pbo(tmp_path: Path):
    """Why no verdict on the rig changed, stated as a measurement rather than as reassurance.

    The DSR now computes and is positive, so G2's first sub-check passes — and G2 stays
    `NOT_EVALUATED` because the PBO and cross-region consistency are still absent and `_reduce` puts
    `NOT_EVALUATED` above `PASS`. Recording that here means a future change that *does* move a
    verdict has to come past this test, instead of the unchanged verdicts being taken as evidence
    that the wiring did nothing.
    """
    current = rig(tmp_path, summary_row=True)
    result = drive(current)
    event = json.loads(
        next(line for line in result.events if line.startswith("GATES")).split(" ", 1)[1]
    )
    assert event["deflated_sharpe"] > 0.0 and math.isfinite(event["deflated_sharpe"])

    packet = _packet()
    positive = evidence_from_packet(
        packet,
        candidate_id=packet.config_hash,
        caller_metrics={"sharpe": 2.41},
        preregistration_frozen=True,
        deflated_sharpe=event["deflated_sharpe"],
    )
    outcome = _g2_of(evaluate_gates(str(packet.config_hash), positive.evidence, 8))
    assert str(outcome.verdict).endswith("NOT_EVALUATED")
    assert outcome.prerequisite in {"pbo", "cross_region_consistent"}, outcome.prerequisite
    assert not any("DSR" in reason for reason in outcome.reasons), outcome.reasons


def test_below_the_trial_floor_the_chain_stops_before_it_reads_the_figure():
    """`MINIMUM_TRIALS_FOR_DEFLATION` is a precondition of the correction, not of the wiring.

    One trial is no multiple-comparison problem, so `_g2` reports `insufficient_trials` and stops —
    with or without a figure in hand. Wiring the DSR does not change that, and a run at one trial
    reporting a deflation-based verdict would mean the floor had been bypassed.
    """
    packet = _packet()
    evidence = evidence_from_packet(
        packet,
        candidate_id=packet.config_hash,
        caller_metrics={"sharpe": 2.41},
        preregistration_frozen=True,
        deflated_sharpe=-0.9,
    )
    below = MINIMUM_TRIALS_FOR_DEFLATION - 1
    outcome = _g2_of(evaluate_gates(str(packet.config_hash), evidence.evidence, below))
    assert not str(outcome.verdict).endswith("FAIL"), "a negative DSR under the floor is not a FAIL"
    assert any("trial" in reason.lower() for reason in outcome.reasons) or outcome.prerequisite, (
        outcome
    )
    at_floor = _g2_of(
        evaluate_gates(str(packet.config_hash), evidence.evidence, MINIMUM_TRIALS_FOR_DEFLATION)
    )
    assert str(at_floor.verdict).endswith("FAIL"), "at the floor the same figure decides"


