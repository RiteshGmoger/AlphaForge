"""The empirical decay prior: loaded on request, reported either way, never invented.

`FamilyHistorian` has accepted ``calibration_prior=`` since B5 and nothing in this repository
ever passed one, so a **binding** council seat multiplied every candidate's Sharpe by exactly
``1.0`` while the corpus the discount was designed around sat parsed and tested next door. These
tests hold the seam that closed that gap to three promises:

1. **Nothing is invented.** An absent, unreadable or median-less corpus applies no discount and
   says which of those it was. No hard-coded median, no fallback figure, no substituted number.
2. **The choice is visible.** `calibration_note` names the factor *and* its source on every run,
   including when the source is ``none`` — because the same candidate clears a different rung
   depending on which multiplier the binding seat held.
3. **Asking and not getting is a refusal.** An operator who requested a stricter discount and
   silently ran without it would read a grade computed under rules they did not choose, and the
   looser number is the one that flatters the candidate.
"""

from __future__ import annotations

import io
import json
import types
from contextlib import redirect_stderr, redirect_stdout

import pytest

from core.governance.calibration_seed import parse_real_alphas, seed_calibration
from core.governance.family_historian import FamilyHistorian, empirical_decay
from core.runtime import __main__ as cli
from core.runtime.calibration import (
    CALIBRATION_STATES,
    CORPUS_RELATIVE,
    CalibrationReport,
    calibration_note,
    load_calibration,
)
from core.runtime.council_plan import historian_worker
from core.runtime.wiring import PACKAGE_ROOT, build_runtime

CORPUS = PACKAGE_ROOT / CORPUS_RELATIVE

#: The one figure this corpus actually supports, measured rather than asserted from memory: the
#: export carries the platform's ``OS/IS Ratio`` column as a header with no numbers, so
#: `os_is_ratio_median` is `None` and the within-IS proxy is what is left.
EXPECTED_SOURCE = "empirical annual-Sharpe decay median"


class _Ledger:
    """B5's `AttemptLedger` reduced to the two reads `FamilyHistorian.adjust` performs."""

    def __init__(self, paths: dict[str, int]) -> None:
        self.paths = dict(paths)

    def by_path(self, family_id: str) -> dict[str, int]:
        del family_id
        return dict(self.paths)

    def count(self, family_id: str) -> int:
        del family_id
        return sum(self.paths.values())


# -- the five states -----------------------------------------------------------------------


def test_the_default_reads_no_file_and_names_the_flag_that_would():
    """``requested=False`` is what every caller that has not been told otherwise passes, so it
    must not touch the disk: a composition root that stat'd a documentation file on every boot
    would make an unrelated missing document look like a runtime fault."""
    report = load_calibration()

    assert report.state == "NOT_REQUESTED"
    assert report.source == ""  # no path was even computed
    assert report.prior is None
    assert report.decay_factor == 1.0
    assert report.decay_source == "none"
    assert report.applied is False
    assert "--empirical-decay" in report.detail


def test_the_default_does_not_call_the_parser_at_all(monkeypatch):
    """The stronger form of the promise above, held against the function rather than the result."""

    def _must_not_parse(*args, **options):
        raise AssertionError("the default path parsed a corpus")

    monkeypatch.setattr("core.governance.calibration_seed.parse_real_alphas", _must_not_parse)

    assert load_calibration().state == "NOT_REQUESTED"


@pytest.mark.skipif(not CORPUS.is_file(), reason="the packaged corpus is not in this checkout")
def test_the_real_corpus_yields_a_discount_below_one_and_says_where_it_came_from():
    """The measured path. The factor is not hard-coded here either — it is compared against what
    `empirical_decay` returns from the same prior, so this test cannot drift from the seat."""
    report = load_calibration(requested=True)
    expected_factor, expected_source = empirical_decay(
        seed_calibration(parse_real_alphas(CORPUS), source=str(CORPUS))
    )

    assert report.state == "APPLIED"
    assert report.applied is True
    assert report.decay_factor == expected_factor
    assert report.decay_source == expected_source == EXPECTED_SOURCE
    assert 0.0 < report.decay_factor < 1.0
    assert report.record_count > 0
    assert report.records_with_series > 0
    assert report.source == str(CORPUS)
    assert report.prior is not None


@pytest.mark.skipif(not CORPUS.is_file(), reason="the packaged corpus is not in this checkout")
def test_the_limitations_travel_with_the_number_and_say_it_is_a_proxy():
    """§11.2: a prior shown without the sentence that says it is a proxy is a fabricated
    measurement. The corpus's own limitations are passed through unedited and untruncated."""
    report = load_calibration(requested=True)
    prior = seed_calibration(parse_real_alphas(CORPUS), source=str(CORPUS))

    assert report.limitations == tuple(str(item) for item in prior.limitations)
    assert report.limitations  # a bare number with nothing beside it would pass every other test
    joined = " ".join(report.limitations).lower()
    assert "proxy" in joined
    assert "os/is" in joined


def test_a_missing_corpus_is_a_named_state_and_not_a_median():
    """`core/tracking/decay.py` states the rule for this same prior: a module that fell back to a
    hard-coded median when the file was missing *"would produce a number indistinguishable from a
    measured one"*."""
    report = load_calibration(requested=True, source="/nonexistent/decay-corpus.md")

    assert report.state == "SOURCE_ABSENT"
    assert report.decay_factor == 1.0
    assert report.decay_source == "none"
    assert report.applied is False
    assert report.prior is None
    assert "/nonexistent/decay-corpus.md" in report.source


def test_a_corpus_that_parses_to_no_median_is_the_parser_working_and_not_a_fault(tmp_path):
    """`NO_USABLE_FIGURE` is distinct from `UNREADABLE` on purpose: the first needs nothing done
    about it — a missing platform value stayed missing, which is what the parser is for."""
    corpus = tmp_path / "prose.md"
    corpus.write_text("no table, no ratios, just words about alphas\n", encoding="utf-8")

    report = load_calibration(requested=True, source=corpus)

    assert report.state == "NO_USABLE_FIGURE"
    assert report.decay_factor == 1.0
    assert report.decay_source == "none"
    assert report.applied is False
    assert report.prior is not None  # it parsed; it simply carries no median


def test_a_parser_failure_is_a_state_carrying_the_exception_and_not_a_crash(tmp_path, monkeypatch):
    """A composition root that raised here would take down a boot over a documentation file."""
    corpus = tmp_path / "corpus.md"
    corpus.write_text("anything\n", encoding="utf-8")

    def _explode(path):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr("core.governance.calibration_seed.parse_real_alphas", _explode)

    report = load_calibration(requested=True, source=corpus)

    assert report.state == "UNREADABLE"
    assert report.decay_factor == 1.0
    assert report.applied is False
    assert report.prior is None
    assert "UnicodeDecodeError" in report.detail


def test_every_state_the_module_declares_is_reachable_and_an_invented_one_is_refused():
    """The five are a closed set because each has a different next action; a sixth spelled by hand
    at a call site would be a state nothing knows how to explain."""
    assert set(CALIBRATION_STATES) == {
        "APPLIED", "NOT_REQUESTED", "SOURCE_ABSENT", "UNREADABLE", "NO_USABLE_FIGURE",
    }
    for state in CALIBRATION_STATES:
        assert CalibrationReport(state=state).state == state
    with pytest.raises(ValueError):
        CalibrationReport(state="PROBABLY_FINE")


# -- what `applied` means ------------------------------------------------------------------


def test_a_factor_of_exactly_one_is_not_a_discount_even_in_the_applied_state():
    """A prior that parsed and yielded ``1.0`` multiplies nothing. Calling that "applied" would
    tell a reviewer a discount is in force when the arithmetic is an identity."""
    identity = CalibrationReport(state="APPLIED", decay_factor=1.0, prior=object())
    real = CalibrationReport(state="APPLIED", decay_factor=0.9, prior=object())
    priorless = CalibrationReport(state="APPLIED", decay_factor=0.9, prior=None)

    assert identity.applied is False
    assert priorless.applied is False  # nothing to hand the seat
    assert real.applied is True


def test_the_flat_form_carries_no_prior_is_json_serialisable_and_keeps_the_limitations():
    """This object lands in an event payload and a status line, and the prior holds the whole
    parsed distribution — but dropping the limitations to shorten it would drop the sentence that
    says the figure is a proxy."""
    report = CalibrationReport(
        state="APPLIED",
        source="corpus.md",
        record_count=57,
        records_with_series=57,
        decay_factor=0.9,
        decay_source=EXPECTED_SOURCE,
        limitations=("it is a proxy", "and read-only"),
        detail="d",
        prior={"do not serialise me": True},
    )
    flat = report.to_dict()

    assert set(flat) == {
        "state", "source", "record_count", "records_with_series", "decay_factor",
        "decay_source", "applied", "limitations", "detail",
    }
    assert "prior" not in flat
    assert flat["limitations"] == ["it is a proxy", "and read-only"]
    assert flat["applied"] is True
    assert json.loads(json.dumps(flat)) == flat


def test_the_prior_stays_out_of_repr_and_equality():
    """Two reports of the same state are the same report. The live prior is an implementation
    detail of the object, and a `repr` carrying a parsed distribution ends up in a log line."""
    left = CalibrationReport(state="APPLIED", decay_factor=0.9, prior=object())
    right = CalibrationReport(state="APPLIED", decay_factor=0.9, prior=object())

    assert left == right
    assert "prior" not in repr(left)


@pytest.mark.parametrize(
    "report",
    [
        CalibrationReport(state="NOT_REQUESTED"),
        CalibrationReport(state="SOURCE_ABSENT", source="x"),
        CalibrationReport(state="APPLIED", decay_factor=0.9, decay_source=EXPECTED_SOURCE,
                          record_count=57, prior=object()),
    ],
)
def test_the_note_always_names_the_source_of_the_number_including_none(report):
    """A reviewer reading an adjusted Sharpe has to be able to tell a family-size penalty from a
    family-size penalty *times an empirical proxy*, and the two produce different numbers."""
    line = calibration_note(report)

    assert report.state in line
    assert report.decay_source in line
    assert f"{report.decay_factor:.4f}" in line


# -- the seam: composition root → binding seat ---------------------------------------------


def test_a_built_runtime_defaults_to_no_prior_and_still_carries_a_report(tmp_path):
    """Off by default is the governance decision, and the report exists anyway — "which prior was
    in force" has to be answerable by a status panel without re-deriving it."""
    runtime = build_runtime(root=tmp_path, register=False)

    assert runtime.calibration.state == "NOT_REQUESTED"
    assert runtime.calibration.prior is None
    assert runtime.calibration.applied is False


@pytest.mark.skipif(not CORPUS.is_file(), reason="the packaged corpus is not in this checkout")
def test_asking_for_the_prior_at_composition_reaches_the_runtime(tmp_path):
    """And the corpus is anchored at the package, not at ``root``: a runtime pointed at a
    temporary directory for its databases still reads the checked-in document rather than
    reporting `SOURCE_ABSENT` about a file that exists."""
    runtime = build_runtime(root=tmp_path, register=False, empirical_decay=True)

    assert runtime.calibration.state == "APPLIED"
    assert runtime.calibration.applied is True
    assert runtime.calibration.prior is not None
    assert runtime.calibration.source == str(CORPUS)


def test_a_named_corpus_is_used_instead_of_the_packaged_one(tmp_path):
    corpus = tmp_path / "elsewhere.md"
    corpus.write_text("prose only\n", encoding="utf-8")

    runtime = build_runtime(
        root=tmp_path, register=False, empirical_decay=True, calibration_source=corpus
    )

    assert runtime.calibration.source == str(corpus)
    assert runtime.calibration.state == "NO_USABLE_FIGURE"


@pytest.mark.skipif(not CORPUS.is_file(), reason="the packaged corpus is not in this checkout")
def test_the_prior_actually_changes_what_the_binding_seat_reports():
    """The defect this whole module exists to fix, stated as arithmetic. Without a prior the seat
    reports ``decay_source="none"`` and multiplies by 1.0; with one the adjusted Sharpe is
    strictly lower, which is how a discount can cost a candidate a rung."""
    prior = load_calibration(requested=True).prior
    ledger = _Ledger({"REMOTE_API": 200})

    without = FamilyHistorian(ledger).adjust("fam-1", best_observed_sharpe=2.0)
    with_prior = FamilyHistorian(ledger, calibration_prior=prior).adjust(
        "fam-1", best_observed_sharpe=2.0
    )

    assert without.decay_factor == 1.0
    assert without.decay_source == "none"
    assert with_prior.decay_source == EXPECTED_SOURCE
    assert with_prior.decay_factor == pytest.approx(load_calibration(requested=True).decay_factor)
    assert with_prior.selection_adjusted_sharpe < without.selection_adjusted_sharpe
    assert with_prior.discount_applied > without.discount_applied
    # The family-size penalty is untouched: only the multiplier moved.
    assert with_prior.family_size == without.family_size
    assert with_prior.selection_adjusted_sharpe == pytest.approx(
        without.selection_adjusted_sharpe * with_prior.decay_factor
    )


def test_the_module_level_choice_is_the_one_the_seat_makes():
    """Two implementations of "which median wins" would be two answers to a question with one
    correct answer, and the one a reviewer reads would be whichever module they opened."""
    both = types.SimpleNamespace(os_is_ratio_median=0.5, annual_sharpe_decay_median=0.9)
    proxy_only = types.SimpleNamespace(os_is_ratio_median=None, annual_sharpe_decay_median=0.9)
    neither = types.SimpleNamespace(os_is_ratio_median=None, annual_sharpe_decay_median=None)

    assert empirical_decay(both) == (0.5, "empirical OS/IS median")
    assert empirical_decay(proxy_only) == (0.9, EXPECTED_SOURCE)
    assert empirical_decay(neither) == (1.0, "none")
    assert empirical_decay(None) == (1.0, "none")
    # A "decay" above 1.0 would raise a reported Sharpe, and an adjustment that can flatter a
    # candidate is not an adjustment.
    assert empirical_decay(types.SimpleNamespace(os_is_ratio_median=1.7))[0] == 1.0
    assert empirical_decay(types.SimpleNamespace(os_is_ratio_median=-3.0))[0] == 0.0
    # And the seat delegates rather than re-deciding.
    assert FamilyHistorian(_Ledger({"LOCAL": 1}), calibration_prior=proxy_only)._decay() == (
        0.9,
        EXPECTED_SOURCE,
    )


def test_the_controller_reads_the_prior_off_the_runtime_and_parses_nothing_itself():
    """`Controller._calibration_prior` is deliberately a getter. A controller that opened the
    corpus would be a second place the choice is made, and the seat would depend on which of the
    two ran first."""
    from core.runtime.controller import Controller

    sentinel = object()
    controller = object.__new__(Controller)
    controller.runtime = types.SimpleNamespace(
        calibration=CalibrationReport(state="APPLIED", decay_factor=0.9, prior=sentinel)
    )
    assert controller._calibration_prior() is sentinel

    controller.runtime = types.SimpleNamespace(calibration=CalibrationReport(state="NOT_REQUESTED"))
    assert controller._calibration_prior() is None

    controller.runtime = types.SimpleNamespace()  # a hand-built runtime with no field at all
    assert controller._calibration_prior() is None


def test_the_council_seat_names_the_factor_and_its_source_in_its_findings():
    """Two runs over the same candidate report different adjusted Sharpes depending on whether a
    prior was loaded. The seat's findings have to say which one produced the number."""
    adjustment = types.SimpleNamespace(
        family_size=200,
        family_size_remote=200,
        best_observed_sharpe=2.0,
        selection_adjusted_sharpe=1.2,
        discount_applied=0.8,
        method="PipelineComplexityPenalty.penalty_for_count",
        narration=None,
        decay_factor=0.9032,
        decay_source=EXPECTED_SOURCE,
    )
    ladder = types.SimpleNamespace(clears_at=None, delay=1, sharpe_base=1.25)

    opinion = historian_worker(adjustment, ladder)(packet=None, packet_hash="h")
    findings = "\n".join(opinion.findings)

    assert "decay_factor: 0.9032" in findings
    assert f"decay_source: {EXPECTED_SOURCE}" in findings


def test_the_seat_says_none_rather_than_omitting_the_line_when_no_prior_was_loaded():
    """The absence of a discount is a fact about the number, not the absence of a fact."""
    adjustment = types.SimpleNamespace(
        family_size=1,
        family_size_remote=0,
        best_observed_sharpe=2.0,
        selection_adjusted_sharpe=2.0,
        discount_applied=0.0,
        method="m",
        narration=None,
        decay_factor=1.0,
        decay_source="none",
    )

    opinion = historian_worker(adjustment, types.SimpleNamespace(clears_at="GOOD"))(
        packet=None, packet_hash="h"
    )
    findings = "\n".join(opinion.findings)

    assert "decay_factor: 1.0" in findings
    assert "decay_source: none" in findings


# -- the command line ----------------------------------------------------------------------


def test_naming_a_corpus_without_asking_for_the_prior_is_refused_before_anything_boots():
    """`build_runtime` reads no corpus without the request flag, so this combination would print a
    path nobody opened next to ``decay_source="none"``."""
    stderr = io.StringIO()
    with redirect_stderr(stderr):
        code = cli.main([
            "--research", "an idea", "--author", "Ritesh G. Moger", "--expression", "rank(close)",
            "--calibration-source", "/tmp/whatever.md",
        ])

    assert code == cli.USAGE_EXIT
    assert "--empirical-decay" in stderr.getvalue()


def test_asking_for_a_discount_that_is_not_in_force_is_refused_rather_than_downgraded(monkeypatch):
    """The same rule as ``--connect`` with no session. An operator who asked for a stricter binding
    seat and silently got the looser one would read a grade computed under rules they did not
    choose — and the looser number is the flattering one."""
    runtime = types.SimpleNamespace(
        b8=None,
        attempts=None,
        report=None,
        calibration=CalibrationReport(state="SOURCE_ABSENT", source="/gone.md", detail="not there"),
    )
    monkeypatch.setattr(cli, "boot", lambda **options: (runtime, types.SimpleNamespace()))

    def _must_not_run(*args, **options):
        raise AssertionError("a run started without the discount it was asked for")

    monkeypatch.setattr(cli, "run", _must_not_run)

    stderr = io.StringIO()
    with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
        code = cli.main([
            "--research", "an idea", "--author", "Ritesh G. Moger", "--expression", "rank(close)",
            "--empirical-decay",
        ])

    assert code == cli.REFUSED_EXIT
    printed = stderr.getvalue()
    assert "SOURCE_ABSENT" in printed
    assert "Nothing substitutes a median here" in printed


def test_the_note_reaches_the_shell_on_stderr_so_json_stays_parseable(monkeypatch):
    """Reported always, and never on stdout: ``--json`` has to stay one document, and the fact that
    most changes what a grade means must not be left to be inferred."""
    report = CalibrationReport(
        state="APPLIED",
        decay_factor=0.9032,
        decay_source=EXPECTED_SOURCE,
        record_count=57,
        limitations=("it is a within-IS proxy",),
        prior=object(),
    )
    runtime = types.SimpleNamespace(b8=None, attempts=None, report=None, calibration=report)
    result = _terminal_result()
    monkeypatch.setattr(cli, "boot", lambda **options: (runtime, types.SimpleNamespace()))
    monkeypatch.setattr(cli, "run", lambda *args, **options: result)

    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = cli.main([
            "--research", "an idea", "--author", "Ritesh G. Moger", "--expression", "rank(close)",
            "--empirical-decay", "--json",
        ])

    assert code == cli.EXIT_CODES["INCONCLUSIVE"]  # the run's own verdict, not the note's
    printed = stderr.getvalue()
    assert "empirical decay: APPLIED" in printed
    assert "limitation: it is a within-IS proxy" in printed
    assert "empirical decay" not in stdout.getvalue()
    json.loads(stdout.getvalue())  # still one document


def test_a_run_that_never_asked_still_has_the_prior_named_on_stderr(monkeypatch):
    """`decay_source` is never blank, including on the ordinary path where it is ``none``."""
    runtime = types.SimpleNamespace(
        b8=None, attempts=None, report=None, calibration=load_calibration()
    )
    monkeypatch.setattr(cli, "boot", lambda **options: (runtime, types.SimpleNamespace()))
    monkeypatch.setattr(cli, "run", lambda *args, **options: _terminal_result())

    stderr = io.StringIO()
    with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
        cli.main([
            "--research", "an idea", "--author", "Ritesh G. Moger", "--expression", "rank(close)",
        ])

    assert "empirical decay: NOT_REQUESTED — factor 1.0000 from none" in stderr.getvalue()


def test_the_flags_are_declared_and_default_to_off():
    parsed = cli.build_parser().parse_args(
        ["--research", "x", "--author", "A", "--expression", "e"]
    )
    assert parsed.empirical_decay is False
    assert parsed.calibration_source is None

    asked = cli.build_parser().parse_args(
        ["--research", "x", "--author", "A", "--expression", "e", "--empirical-decay"]
    )
    assert asked.empirical_decay is True


def _terminal_result():
    """The smallest `RunResult` the renderer accepts, so these tests are about the note only."""
    from core.runtime.result import RunResult

    return RunResult(state="INCONCLUSIVE", reason="nothing to see", hypothesis_id="hyp-1")
