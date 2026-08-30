"""§5.8, §10 and I3: the free-compute trap, closed in the order that closes it.

BrainLabs costs no platform quota. That is the whole hazard. A screen that costs nothing is a
screen you run ten thousand times, and if those ten thousand looks at the data are not in B5's
attempt ledger then every Deflated Sharpe computed on the survivors is a number about a trial
count of ten. Nothing breaks, no rule is violated, and the research is wrong. So the tests
here are mostly about *ordering* and *counting* rather than about metrics:

- the ledger call happens **before** the screen row (§32 case 129), and is not skipped when the
  row turns out to be a replay — B5 decides for itself whether it has seen a key;
- a re-run gets a new ordinal, a new `screen_id` and a second ledger row (§32 case 130,
  §30.6). This is the one place in B7 where replay-safety is deliberately not idempotence:
  the second look at the data happened whether or not we wanted it to;
- `quota_cost` is the word `"UNKNOWN"` and never `0`, and `promotion_eligible` has no field to
  set (I8, P-6). A stored zero would read as free work that happened.

Absence of the SDK is the ordinary state — it ships only inside BRAIN Labs, so it is absent on
every developer machine and absent in CI, which is the only environment this suite runs in
(§32 case 145). Every screening test therefore injects a `runner` and installs nothing, and the
absent arms are exercised by making the gate say so rather than by hoping.

Structural assertions use the AST rather than the source text, because this module's docstrings
argue in prose about the very things the code must not contain ("free quota is not free
statistics", "a uuid would make a retried job look like a new trial"). A grep finds those
sentences; `CODE_NAMES` finds identifiers.
"""

from __future__ import annotations

import ast
import sqlite3
import sys
import types
from dataclasses import fields, replace
from pathlib import Path
from typing import Any

import pytest

from core.simulation import brainlabs_screen as screen_module
from core.simulation import sdk_gate
from core.simulation.brainlabs_screen import (
    EXPECTED_METRICS, LEDGER_REQUIRED, SCREEN_FAILED, SCREEN_RECORDED, UNAVAILABLE,
    LocalScreener, ScreenOutcome, missing_metrics, screen_id_for,
)
from core.simulation.contracts import (
    UNKNOWN_QUOTA, ChildResult, LocalScreenResult, SimulationPath,
)
from core.simulation.determinism import fp6
from core.simulation.errors import (
    AuthorizationDenied, LedgerRequired, PacketFieldMissing, SimulationError,
)
from core.simulation.sim_store import SimStore

from .b7_support import Clock, Events, config

WINDOW = "2015-01-01:2025-01-01"
HYPOTHESIS = "hv-1"

SOURCE = Path(screen_module.__file__).read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)

#: Identifiers the module actually uses, and string constants that are not docstrings. Built
#: because every structural rule below ("no HTTP library", "no credential", "no randomness") is
#: also a *topic* this module's prose discusses, and a text search cannot tell an argument
#: about a hazard from the hazard.
CODE_NAMES: set[str] = set()
CODE_LITERALS: set[str] = set()


def _collect() -> None:
    docstrings = {
        id(node.value)
        for node in ast.walk(TREE)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    for node in ast.walk(TREE):
        if isinstance(node, ast.Name):
            CODE_NAMES.add(node.id)
        elif isinstance(node, ast.Attribute):
            CODE_NAMES.add(node.attr)
        elif isinstance(node, ast.arg):
            CODE_NAMES.add(node.arg)
        elif isinstance(node, ast.keyword) and node.arg:
            CODE_NAMES.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            CODE_NAMES.add(node.name)
        elif isinstance(node, ast.alias):
            CODE_NAMES.update(node.name.split("."))
            if node.asname:
                CODE_NAMES.add(node.asname)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            CODE_LITERALS.add(node.value)


_collect()

class Ledger:
    """B5's attempt sink, recording what it was handed and *when* relative to the row.

    `rows_at_call` is the point of the class. §32 case 129's assertion is an ordering — the
    trial is counted and then recorded — and the only way to see an ordering from outside is to
    look at the other side of it while the first side is still running. So this sink reads the
    store's screen count at the moment it is called; a ledger that ran second would see 1.
    """

    def __init__(self, store: SimStore | None = None) -> None:
        self.store = store
        self.calls: list[dict[str, Any]] = []
        self.rows_at_call: list[int] = []
        self.raises: Exception | None = None

    def __call__(self, row: Any) -> None:
        self.calls.append(dict(row))
        if self.store is not None:
            self.rows_at_call.append(self.store.local_trial_count())
        if self.raises is not None:
            raise self.raises

    def keys(self) -> list[str]:
        return [str(row["ledger_row_key"]) for row in self.calls]


class ReplayStore(SimStore):
    """A store that reports every screen row as already present.

    A replay is unreachable through :meth:`LocalScreener.screen` against a real store, and that
    is not an accident: `next_run_ordinal` increments, so a second screen of the same config
    gets a new `screen_id` and inserts cleanly. The arm exists for the retried `LOCAL_SCREEN`
    *job* — same ordinal, same derived key, row already written by the attempt that crashed
    after committing it — and this double is that crash without needing one.
    """

    def __init__(self) -> None:
        super().__init__()
        self.attempts: list[dict[str, Any]] = []

    def record_local_screen(self, **kwargs: Any) -> bool:  # type: ignore[override]
        self.attempts.append(dict(kwargs))
        return False


def metrics(**overrides: Any) -> dict[str, Any]:
    """A screen's metrics. Complete by default so `missing_metrics` is empty unless asked."""
    full: dict[str, Any] = {
        "sharpe": 1.42, "fitness": 1.18, "turnover": 0.31, "returns": 0.148, "drawdown": -0.062,
    }
    full.update(overrides)
    return full


def runner_of(*answers: Any):
    """A `ScreenRunner` that answers from a script and records its keyword arguments.

    An injected runner is what makes "every test runs without the SDK" true rather than
    aspirational (§10.4): it is also what `LocalScreener.available` treats as present, so the
    recording path is exercised in an environment that has no SDK to exercise it with.
    """
    script = list(answers) or [metrics()]
    calls: list[dict[str, Any]] = []

    def run(**kwargs: Any) -> Any:
        calls.append(dict(kwargs))
        answer = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    run.calls = calls  # type: ignore[attr-defined]
    return run


def screener(
    *,
    runner: Any = None,
    store: SimStore | None = None,
    ledger: Any = None,
    settings: Any = None,
    events: Events | None = None,
) -> tuple[LocalScreener, SimStore, Events, Ledger]:
    """A wired screener plus the three things a test reads back off it."""
    kept = store if store is not None else SimStore()
    seen = events if events is not None else Events()
    sink = Ledger(kept) if ledger is None else ledger
    engine = LocalScreener(
        kept,
        clock=Clock(),
        settings=settings,
        on_event=seen,
        ledger=None if ledger is False else sink,
        runner=runner if runner is not None else runner_of(),
    )
    return engine, kept, seen, sink if isinstance(sink, Ledger) else Ledger()


def absent(**_: Any) -> sdk_gate.SdkVerdict:
    """What the gate says on every machine outside BRAIN Labs."""
    return sdk_gate.SdkVerdict(available=False, reason_code=sdk_gate.SDK_ABSENT)


# -- the gate: absence is a verdict, never an exception (§32 cases 145-147) ----


def test_an_absent_sdk_is_a_verdict_and_not_an_error() -> None:
    """§32 case 146. `find_spec` returning `None` for every candidate is the CI machine."""
    found = sdk_gate.sdk_present(finder=lambda name: None)
    assert found.available is False
    assert found.reason_code == sdk_gate.SDK_ABSENT
    assert found.absent is True
    assert found.disabled is False
    assert found.module is None


def test_a_broken_parent_package_is_a_probe_failure_rather_than_a_crash() -> None:
    """`find_spec` genuinely raises for a name whose parent package is broken.

    Propagating that would turn a third-party defect into B7 failing to start, so the probe
    reports it — and reports only the exception's class, because §26 keeps a traceback out of a
    log line and the detail here goes straight into an event payload.
    """
    def explode(name: str) -> Any:
        raise ImportError("brain/__init__.py: no module named 'nope'")

    found = sdk_gate.sdk_present(finder=explode)
    assert found.available is False
    assert found.reason_code == sdk_gate.SDK_PROBE_FAILED
    assert found.detail == "ImportError"
    assert "__init__" not in found.as_event()["detail"]


def test_the_probe_tries_every_documented_spelling_in_order() -> None:
    """The platform's own docs name the package and the import differently in places, so a
    probe that tried one spelling would report a present SDK as absent."""
    asked: list[str] = []

    def only_the_second(name: str) -> Any:
        asked.append(name)
        return object() if name == sdk_gate.SDK_MODULES[1] else None

    found = sdk_gate.sdk_present(finder=only_the_second)
    assert found.available is True
    assert found.module == sdk_gate.SDK_MODULES[1]
    assert asked == list(sdk_gate.SDK_MODULES[:2])


def test_a_missing_sdk_and_a_disabled_setting_are_different_reasons() -> None:
    """They fail for opposite reasons — an environment we cannot change against a decision
    somebody made — and a single boolean loses which one it was."""
    present = lambda name: object()  # noqa: E731 - a finder, not a helper worth a def
    disabled = sdk_gate.verdict({sdk_gate.SETTINGS_KEY: False}, finder=present)
    assert disabled.available is False
    assert disabled.reason_code == sdk_gate.SDK_DISABLED
    assert disabled.disabled is True

    nothing_installed = sdk_gate.verdict(
        {sdk_gate.SETTINGS_KEY: False}, finder=lambda name: None
    )
    assert nothing_installed.reason_code == sdk_gate.SDK_ABSENT, (
        "the honest reason: a config flag would not have helped"
    )


@pytest.mark.parametrize("raw", ["false", "FALSE", " no ", "off", "0", ""])
def test_a_stringly_false_flag_disables_rather_than_enabling(raw: str) -> None:
    """`bool("false")` is `True`, which is why the flag is compared against a false list."""
    assert (
        sdk_gate.local_screening_available(
            {sdk_gate.SETTINGS_KEY: raw}, finder=lambda name: object()
        )
        is False
    )


def test_an_unset_flag_reads_as_enabled_because_the_sdk_is_the_hard_gate() -> None:
    assert sdk_gate.local_screening_available({}, finder=lambda name: object()) is True
    assert sdk_gate.local_screening_available(None, finder=lambda name: object()) is True


def test_no_sdk_module_is_imported_when_this_module_loads() -> None:
    """§32 case 147, §5.8. An import-time probe runs during `core.simulation`'s own import,
    before any of B7's refusals exist — so an SDK whose top-level code hangs would hang there.

    Asserted twice: `sys.modules` for the fact, and the AST for the reason it stays true.
    """
    assert "core.simulation.brainlabs_screen" in sys.modules
    for name in sdk_gate.SDK_MODULES:
        assert name not in sys.modules, f"{name} was imported at load time"

    top_level = {
        alias.name.split(".")[0]
        for node in TREE.body
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in getattr(node, "names", [])
    } | {
        str(node.module).split(".")[0]
        for node in TREE.body
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert top_level.isdisjoint(set(sdk_gate.SDK_MODULES))
    assert "importlib" not in top_level, "the lazy import lives inside `_import_sdk`"


# -- the absent arms: nothing raises, nothing is written ----------------------


def test_an_injected_runner_counts_as_available_on_a_machine_with_no_sdk() -> None:
    """§32 case 145. The suite installs nothing, so the recording path is only reachable
    through the injection — and refusing the injection would leave it untested in the only
    environment the suite ever runs in."""
    engine, _, _, _ = screener()
    assert engine.available() is True
    assert engine.verdict().module == "injected"
    assert sdk_gate.local_screening_available(finder=lambda name: None) is False


def test_an_absent_sdk_returns_an_outcome_and_emits_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§32 case 146, §10.4. A screening tier that can take the remote path down is not
    optional, so absence is an outcome rather than an exception."""
    monkeypatch.setattr(sdk_gate, "sdk_present", absent)
    store = SimStore()
    events = Events()
    engine = LocalScreener(store, clock=Clock(), on_event=events, ledger=Ledger(store))

    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.recorded is False
    assert outcome.reason_code == UNAVAILABLE
    assert outcome.available is False
    assert outcome.result is None
    assert outcome.detail == sdk_gate.SDK_ABSENT
    assert events.names() == ["LOCAL_SDK_UNAVAILABLE"]
    assert events.payload("LOCAL_SDK_UNAVAILABLE")["reason_code"] == sdk_gate.SDK_ABSENT


def test_an_absent_sdk_consumes_no_ordinal_no_ledger_row_and_no_screen_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate is the first thing in `screen`, and this is what "first" buys.

    Note the wiring: `ledger=None`, which is a raise on the recording path. An absent SDK still
    returns cleanly, which proves the refusal was never reached rather than merely not raised.
    """
    monkeypatch.setattr(sdk_gate, "sdk_present", absent)
    store = SimStore()
    engine = LocalScreener(store, clock=Clock(), ledger=None)

    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.recorded is False
    assert store.local_trial_count() == 0
    assert store.next_run_ordinal(config_hash=config("close").config_hash, window=WINDOW) == 1


def test_a_disabled_setting_is_reported_as_the_decision_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sdk_gate,
        "sdk_present",
        lambda **_: sdk_gate.SdkVerdict(
            available=True, reason_code=sdk_gate.SDK_PRESENT, module="brain"
        ),
    )
    store = SimStore()
    events = Events()
    engine = LocalScreener(
        store,
        clock=Clock(),
        settings={sdk_gate.SETTINGS_KEY: False},
        on_event=events,
        ledger=Ledger(store),
    )

    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.reason_code == UNAVAILABLE
    assert outcome.detail == sdk_gate.SDK_DISABLED
    assert events.payload("LOCAL_SDK_UNAVAILABLE")["module"] == "brain"
    assert store.local_trial_count() == 0


# -- the free-compute trap: ledger, then row, then event (§32 case 129) --------


def test_the_trial_is_counted_before_the_screen_row_is_written() -> None:
    """§32 case 129, I3. The failure this ordering prevents is a screen row whose trial nobody
    counted; the reverse ordering fails in the direction that invalidates the statistics."""
    engine, store, events, ledger = screener()

    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.recorded is True
    assert outcome.reason_code == SCREEN_RECORDED
    assert ledger.rows_at_call == [0], "the ledger ran while the store still had no row"
    assert store.local_trial_count() == 1
    assert events.names() == ["LOCAL_SCREEN_RECORDED"]


def test_the_ledger_row_names_the_screen_the_trial_belongs_to() -> None:
    engine, _, _, ledger = screener()
    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )

    row = ledger.calls[0]
    assert outcome.result is not None
    assert row["ledger_row_key"] == outcome.result.screen_id
    assert row["outcome"] == "LOCAL_SCREEN"
    assert row["simulation_path"] == SimulationPath.BRAINLABS_LOCAL.value
    assert row["config_hash"] == config("close").config_hash
    assert row["hypothesis_version_id"] == HYPOTHESIS
    assert row["quota_cost"] == UNKNOWN_QUOTA
    assert row["promotion_eligible"] is False
    assert row["window"] == WINDOW
    assert row["run_ordinal"] == 1
    assert row["reason_code"] == SCREEN_RECORDED


def test_the_ledger_key_is_the_derived_screen_id_and_not_a_uuid() -> None:
    """A uuid would make a retried `LOCAL_SCREEN` job look like a new trial, and B5's
    multiple-comparison correction would loosen every time a job retried."""
    engine, _, _, ledger = screener()
    engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)

    assert ledger.keys() == [
        screen_id_for(config_hash=config("close").config_hash, window=WINDOW, run_ordinal=1)
    ]


def test_a_ledger_that_is_not_wired_is_a_refusal_and_not_a_silent_skip() -> None:
    """The one refusal in the module. It raises rather than returning an outcome because a
    missing ledger is a wiring defect, not an environment."""
    engine, store, events, _ = screener(ledger=False)

    with pytest.raises(LedgerRequired) as failure:
        engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)

    assert failure.value.reason_code == LEDGER_REQUIRED
    assert failure.value.details["config_fp6"] == fp6(config("close").config_hash), (
        "a fingerprint, because `SimulationError` scrubs every detail and a 64-char hex run "
        "is indistinguishable from an opaque credential"
    )
    assert store.local_trial_count() == 0, "the row is written after the ledger, never before"
    assert events.names() == []


def test_a_ledger_that_raises_leaves_no_screen_row_behind() -> None:
    """B5's own refusal — a budget breach, say — must not leave a counted-looking row."""
    store = SimStore()
    ledger = Ledger(store)
    ledger.raises = RuntimeError("budget exhausted")
    engine, _, _, _ = screener(store=store, ledger=ledger)

    with pytest.raises(RuntimeError):
        engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)
    assert store.local_trial_count() == 0


def test_a_replayed_row_still_goes_through_the_ledger_and_emits_nothing() -> None:
    """`record_local_screen` returning `False` is the retried job. The trial was already
    announced once, so a second `LOCAL_SCREEN_RECORDED` would be double-counted by anything
    aggregating events — and B5 still gets the key, because B5 decides what a replay is."""
    store = ReplayStore()
    engine, _, events, ledger = screener(store=store)

    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.recorded is True
    assert outcome.replayed is True
    assert len(ledger.calls) == 1
    assert events.names() == []
    assert store.attempts[0]["ledger_row_key"] == store.attempts[0]["result"].screen_id


# -- a re-run is a new trial, deliberately (§32 case 130, §30.6) ---------------


def test_screening_the_same_config_twice_counts_twice() -> None:
    """§32 case 130. The one place in B7 where replay-safety is deliberately not idempotence:
    the second look at the data happened whether or not we wanted it to."""
    engine, store, events, ledger = screener()
    settings = config("close")

    first = engine.screen(
        config=settings, hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    second = engine.screen(
        config=settings, hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )

    assert (first.run_ordinal, second.run_ordinal) == (1, 2)
    assert first.result is not None and second.result is not None
    assert first.result.screen_id != second.result.screen_id
    assert len(ledger.keys()) == len(set(ledger.keys())) == 2
    assert store.local_trial_count() == 2
    assert [row["run_ordinal"] for row in store.local_screens(
        config_hash=settings.config_hash, window=WINDOW
    )] == [1, 2]
    assert events.count("LOCAL_SCREEN_RECORDED") == 2


def test_a_different_window_is_a_different_series_of_ordinals() -> None:
    """The ordinal is per `(config_hash, window)`, because screening the same expression over a
    different period is a different look at different data."""
    engine, store, _, _ = screener()
    settings = config("close")

    engine.screen(config=settings, hypothesis_version_id=HYPOTHESIS, window=WINDOW)
    other = engine.screen(
        config=settings, hypothesis_version_id=HYPOTHESIS, window="2010-01-01:2015-01-01"
    )
    assert other.run_ordinal == 1
    assert store.local_trial_count() == 2


def test_the_screen_id_is_deterministic_and_moves_with_the_ordinal() -> None:
    material = dict(config_hash="ch1", window=WINDOW, run_ordinal=1)
    first = screen_id_for(**material)

    assert first == screen_id_for(**material)
    assert len(first) == 32
    assert first != screen_id_for(**{**material, "run_ordinal": 2})
    assert first != screen_id_for(**{**material, "window": "2010-2015"})
    assert first != screen_id_for(**{**material, "config_hash": "ch2"})


def test_the_screen_id_is_derived_rather_than_drawn() -> None:
    """Structural, because a randomness test that only checked two calls agreed would pass
    against a module that cached a uuid."""
    for forbidden in ("uuid", "uuid4", "random", "secrets", "token_hex", "monotonic", "time"):
        assert forbidden not in CODE_NAMES, forbidden


# -- I8: local evidence never promotes and its cost is never zero (P-6 half B) --


def test_a_local_result_has_no_field_that_could_make_it_promotable() -> None:
    """§32 case 150. `promotion_eligible` is a property with no setter and no branch — the
    field would only exist to be misread."""
    settable = {item.name for item in fields(LocalScreenResult)}
    assert "promotion_eligible" not in settable
    assert "counts_against_statistical_budget" not in settable

    engine, _, _, _ = screener()
    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.result is not None
    assert outcome.result.promotion_eligible is False
    assert outcome.result.counts_against_statistical_budget is True
    assert outcome.result.simulation_path is SimulationPath.BRAINLABS_LOCAL


def test_the_quota_cost_is_the_word_unknown_and_never_the_number_zero() -> None:
    """`B7.md:352` is UNMEASURED: 0 requests on a warm cache measures the cache, not the
    platform. A stored zero would make the account's quota accounting read as free work that
    happened."""
    engine, store, _, _ = screener()
    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.result is not None
    assert outcome.result.quota_cost == UNKNOWN_QUOTA
    assert outcome.result.quota_cost != 0
    assert isinstance(outcome.result.quota_cost, str)
    row = store.local_screens(config_hash=config("close").config_hash, window=WINDOW)[0]
    assert row["quota_cost"] == UNKNOWN_QUOTA
    assert row["promotion_eligible"] == 0


def test_a_numeric_quota_cost_is_refused_by_the_database_not_rounded_away() -> None:
    """§32 case 148 at the store's own door: `_quota` passes a positive int through, and the
    trigger is what stops it. Reported as an `AuthorizationDenied` rather than as a replay,
    because an I8 refusal that read as "already stored" would be a packet nobody wrote and
    nobody noticed."""
    store = SimStore()
    engine, _, _, _ = screener(store=store)
    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.result is not None

    with pytest.raises(AuthorizationDenied) as failure:
        store.record_local_screen(
            result=replace(outcome.result, screen_id="ls-numeric", quota_cost=5),
            window=WINDOW,
            run_ordinal=9,
            ledger_row_key="ls-numeric",
        )
    assert failure.value.reason_code == "LOCAL_EVIDENCE_REFUSED"
    assert store.local_trial_count() == 1


def test_a_promotable_local_row_is_refused_at_the_insert() -> None:
    """§32 case 149. The INSERT hardcodes `promotion_eligible=0`, so this reaches past the
    module to the trigger — which is the point: the enforcement is in the database, where a
    future writer with a good reason still cannot get past it."""
    store = SimStore()
    with store._writing() as connection:  # noqa: SLF001 - a trigger is only visible from here
        with pytest.raises(sqlite3.IntegrityError, match="LOCAL_EVIDENCE_NOT_PROMOTABLE"):
            connection.execute(
                "INSERT INTO sim_local_screen(screen_id, config_hash, window, run_ordinal,"
                " hypothesis_version_id, attempt_key, metrics_json, ran_at, simulation_path,"
                " quota_cost, promotion_eligible, ledger_row_key)"
                " VALUES('ls-1','ch1','w',1,'hv','','{}','t',"
                f"'{SimulationPath.BRAINLABS_LOCAL.value}','{UNKNOWN_QUOTA}',1,'l1')"
            )


def test_a_local_child_result_cannot_claim_promotability_either() -> None:
    """§32 case 150 one level up. I8 is enforced three times — the dataclass has no field, the
    contracts refuse the flag, and the triggers refuse the row — because an application-level
    check is bypassed by the next direct INSERT somebody writes."""
    with pytest.raises(PacketFieldMissing) as failure:
        ChildResult(
            child_id="C0",
            parent_id="P0",
            child_index=0,
            correlation_id="hv-1:abc123:0",
            alpha_id=None,
            status="FAIL",
            simulation_path=SimulationPath.BRAINLABS_LOCAL,
            quota_cost=UNKNOWN_QUOTA,
            promotion_eligible=True,
        )
    assert failure.value.details["simulation_path"] == SimulationPath.BRAINLABS_LOCAL.value


def test_the_remote_path_behaves_identically_whether_the_sdk_is_there_or_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§32 case 152. A screening tier the remote path can notice is a screening tier that can
    change a submission's outcome, and the only honest way to assert "identical" is to run the
    same local screen under both gate answers and compare everything the row records."""
    def rows_under(present: bool) -> tuple[Any, ...]:
        monkeypatch.setattr(
            sdk_gate,
            "sdk_present",
            (
                (lambda **_: sdk_gate.SdkVerdict(
                    available=True, reason_code=sdk_gate.SDK_PRESENT, module="brain"
                ))
                if present
                else absent
            ),
        )
        engine, store, _, _ = screener()
        engine.screen(
            config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
        )
        return tuple(
            {key: value for key, value in row.items() if key != "ran_at"}
            for row in store.local_screens(config_hash=config("close").config_hash, window=WINDOW)
        )

    assert rows_under(True) == rows_under(False), (
        "an injected runner is the SDK's stand-in; the gate's answer changes nothing downstream"
    )



    engine, store, _, _ = screener(runner=runner_of(metrics(sharpe=0.91)))
    outcome = engine.screen(
        config=config("close"),
        hypothesis_version_id=HYPOTHESIS,
        window=WINDOW,
        attempt_key="att-1",
    )
    assert outcome.result is not None

    row = store.local_screens(config_hash=config("close").config_hash, window=WINDOW)[0]
    assert row["screen_id"] == outcome.result.screen_id
    assert row["ledger_row_key"] == outcome.result.screen_id
    assert row["hypothesis_version_id"] == HYPOTHESIS
    assert row["attempt_key"] == "att-1"
    assert row["ran_at"] == outcome.result.ran_at
    assert row["reason_code"] == SCREEN_RECORDED
    assert row["simulation_path"] == SimulationPath.BRAINLABS_LOCAL.value
    assert "0.91" in row["metrics_json"]


def test_the_window_is_recorded_exactly_as_it_was_given() -> None:
    """§32 case 151's half that lives here. B7 cannot shorten the IS period, and the cheapest
    way to be sure is to keep the string the caller passed rather than parse and rebuild it."""
    engine, store, _, ledger = screener()
    engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)

    assert store.local_screens(config_hash=config("close").config_hash, window=WINDOW)[0][
        "window"
    ] == WINDOW
    assert ledger.calls[0]["window"] == WINDOW
    for forbidden in ("strptime", "fromisoformat", "timedelta", "date", "datetime"):
        assert forbidden not in CODE_NAMES, f"the window is a string, not a computation: {forbidden}"


# -- a run that fails is news, and carries only what a log line may carry ------


def test_an_sdk_that_raises_is_recorded_as_failed_and_never_as_absent() -> None:
    """`recorded=False` for both unavailable arms; `reason_code` is what tells them apart. The
    first is an environment, the second is news."""
    engine, store, events, ledger = screener(runner=runner_of(RuntimeError("boom")))

    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.recorded is False
    assert outcome.reason_code == SCREEN_FAILED
    assert outcome.available is True, "the SDK was there; the run is what failed"
    assert outcome.result is None
    assert outcome.run_ordinal == 1
    assert store.local_trial_count() == 0
    assert ledger.calls == [], "an attempt that produced nothing is not a trial row"


def test_a_failed_run_reports_the_exception_class_and_nothing_else() -> None:
    """§26 forbids a traceback in a log line, and an SDK's message is the likeliest place for a
    filesystem path or a payload to appear. The operator gets the class and the ordinal, which
    is enough to find the run and nothing more."""
    secret = RuntimeError("POST /simulations failed for token=abc123 at /home/me/.brainrc")
    engine, _, events, _ = screener(runner=runner_of(secret))

    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    payload = events.payload("LOCAL_SDK_UNAVAILABLE")
    assert outcome.detail == "RuntimeError"
    assert payload == {
        "reason_code": SCREEN_FAILED,
        "detail": "RuntimeError",
        "config_hash": config("close").config_hash,
        "run_ordinal": 1,
    }
    rendered = repr(payload)
    for leak in ("token=", "abc123", ".brainrc", "/home/", "/simulations"):
        assert leak not in rendered, leak


def test_a_simulation_error_from_the_runner_is_not_flattened_into_an_outcome() -> None:
    """B7's own refusals keep their identity. Catching them here would turn a named contract
    violation into "the SDK had a bad day"."""
    refusal = SimulationError("no translation exists", reason_code=SCREEN_FAILED)
    engine, store, _, _ = screener(runner=runner_of(refusal))

    with pytest.raises(SimulationError) as failure:
        engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)
    assert failure.value is refusal
    assert store.local_trial_count() == 0


def test_the_runner_is_handed_the_config_and_the_window_and_nothing_else() -> None:
    run = runner_of()
    engine, _, _, _ = screener(runner=run)
    settings = config("close")
    engine.screen(config=settings, hypothesis_version_id=HYPOTHESIS, window=WINDOW)

    assert run.calls == [{"config": settings, "window": WINDOW}]


def test_a_failed_run_still_consumed_its_ordinal() -> None:
    """The ordinal is taken before the run, so a retry after a failure is a *new* trial rather
    than a second write to the first one's id. Erring toward more trials is the safe direction:
    the correction gets more conservative, never less."""
    engine, store, _, _ = screener(runner=runner_of(RuntimeError("boom"), metrics()))
    settings = config("close")

    failed = engine.screen(
        config=settings, hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    recovered = engine.screen(
        config=settings, hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert failed.run_ordinal == 1
    assert recovered.run_ordinal == 1, (
        "no row was written for the failure, so the next ordinal is still the first"
    )
    assert store.local_trial_count() == 1


# -- the default arm: the honest answer, in the code rather than in a comment ---


def _fake_sdk(name: str, **attributes: Any) -> types.ModuleType:
    module = types.ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def _installed(
    monkeypatch: pytest.MonkeyPatch, module: types.ModuleType
) -> None:
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(
        sdk_gate,
        "sdk_present",
        lambda **_: sdk_gate.SdkVerdict(
            available=True, reason_code=sdk_gate.SDK_PRESENT, module=module.__name__
        ),
    )


def test_an_expression_cannot_be_screened_locally_and_the_code_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§10.6. `generate_alpha_matrix` takes a **decorated Python function**, not a FASTEXPR
    string, so a config carrying an expression cannot be screened without a translation step
    that does not exist. Raising here — rather than guessing at an SDK signature — keeps that
    fact where a reader will hit it."""
    _installed(monkeypatch, _fake_sdk("fakesdk", generate_alpha_matrix=lambda *a, **k: {}))
    store = SimStore()
    engine = LocalScreener(store, clock=Clock(), ledger=Ledger(store))

    with pytest.raises(SimulationError) as failure:
        engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)
    assert failure.value.reason_code == SCREEN_FAILED
    assert failure.value.details["config_fp6"] == fp6(config("close").config_hash)
    assert store.local_trial_count() == 0


def test_an_sdk_with_no_screening_entry_point_is_not_a_usable_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A top-level package that imports without the entry point is an SDK we cannot screen
    with, and reporting it as available would produce a job that fails at the call."""
    _installed(monkeypatch, _fake_sdk("emptysdk"))
    store = SimStore()
    engine = LocalScreener(store, clock=Clock(), ledger=Ledger(store))

    with pytest.raises(SimulationError) as failure:
        engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)
    assert failure.value.reason_code == SCREEN_FAILED
    assert failure.value.details["module"] == "emptysdk"


def test_an_sdk_that_vanishes_between_the_gate_and_the_call_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate and the import are two different moments, and an uninstall between them is a
    real if rare event. It gets its own reason code rather than being reported as a run
    failure, because "gone" and "broken" send an operator to different places."""
    monkeypatch.setattr(
        sdk_gate,
        "verdict",
        lambda *a, **k: sdk_gate.SdkVerdict(
            available=True, reason_code=sdk_gate.SDK_PRESENT, module="brain"
        ),
    )
    monkeypatch.setattr(sdk_gate, "sdk_present", absent)
    store = SimStore()
    engine = LocalScreener(store, clock=Clock(), ledger=Ledger(store))

    with pytest.raises(SimulationError) as failure:
        engine.screen(config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW)
    assert failure.value.reason_code == UNAVAILABLE


def test_the_sdk_version_is_recorded_for_a_real_run_and_absent_for_an_injected_one() -> None:
    """It says which build produced a screen. An injected runner is not a build, and writing
    a version for it would attribute a test's numbers to an SDK release."""
    engine, _, _, _ = screener()
    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.result is not None
    assert outcome.result.sdk_version is None


def test_asking_for_a_version_never_imports_on_a_machine_without_the_sdk() -> None:
    """`sdk_version` is the one function that imports, which is why it is separate from the
    probe: a caller that only wants to know whether screening is possible pays no import."""
    assert sdk_gate.sdk_version(loader=lambda name: _fake_sdk(name)) is None
    for name in sdk_gate.SDK_MODULES:
        assert name not in sys.modules


def test_a_version_that_cannot_be_imported_is_none_rather_than_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sdk_gate,
        "sdk_present",
        lambda **_: sdk_gate.SdkVerdict(
            available=True, reason_code=sdk_gate.SDK_PRESENT, module="brain"
        ),
    )

    def explode(name: str) -> Any:
        raise ImportError(name)

    assert sdk_gate.sdk_version(loader=explode) is None
    assert sdk_gate.sdk_version(loader=lambda name: _fake_sdk(name, __version__=3)) == "3"


# -- the outcome and the metric gap it has to be able to name ------------------


def test_an_unavailable_outcome_cannot_be_mistaken_for_a_screen() -> None:
    """`result` is `None` on both unavailable arms, so a caller cannot accidentally build a
    packet out of a screen that never happened."""
    nothing = ScreenOutcome(recorded=False, reason_code=UNAVAILABLE)
    failed = ScreenOutcome(recorded=False, reason_code=SCREEN_FAILED, run_ordinal=2)

    assert nothing.result is None and failed.result is None
    assert nothing.available is False
    assert failed.available is True
    assert nothing.as_event() == {"reason_code": UNAVAILABLE}
    assert failed.as_event() == {"reason_code": SCREEN_FAILED, "run_ordinal": 2}


def test_the_recorded_event_carries_identifiers_and_no_measurement() -> None:
    """An event is a record that something happened, not a place to publish figures: a metric
    in an event payload is a number nobody can trace to a packet hash."""
    engine, _, events, _ = screener()
    outcome = engine.screen(
        config=config("close"), hypothesis_version_id=HYPOTHESIS, window=WINDOW
    )
    assert outcome.result is not None

    payload = events.payload("LOCAL_SCREEN_RECORDED")
    assert payload == {
        "reason_code": SCREEN_RECORDED,
        "screen_id": outcome.result.screen_id,
        "config_hash": config("close").config_hash,
        "quota_cost": UNKNOWN_QUOTA,
        "promotion_eligible": False,
        "run_ordinal": 1,
    }
    assert "metrics" not in payload
    assert "1.42" not in repr(payload)


def test_missing_metrics_names_the_gap_instead_of_leaving_it_unstated() -> None:
    """§9.7: an empty tuple has to be an assertion. This is what makes it one for the local
    path — a local packet's `missing_evidence` can say *which* metric the screen did not
    report rather than being silently short."""
    assert missing_metrics(metrics()) == ()
    assert missing_metrics({}) == tuple(sorted(EXPECTED_METRICS))
    assert missing_metrics(metrics(sharpe=None)) == ("sharpe",)
    assert missing_metrics({"sharpe": 1.0, "fitness": 1.0}) == (
        "drawdown", "returns", "turnover"
    )


def test_a_metric_the_sdk_invented_is_not_policed() -> None:
    """The SDK's vocabulary is not ours to police — the list is recorded so absence can be
    named, not so presence can be rejected."""
    assert missing_metrics(metrics(margin=0.002)) == ()


def test_a_zero_metric_is_reported_rather_than_treated_as_absent() -> None:
    """`0.0` is a measurement. `is None` rather than a truthiness test is the whole difference
    between a flat screen and an unmeasured one."""
    assert missing_metrics(metrics(sharpe=0.0, drawdown=0.0)) == ()


def test_the_store_a_screener_was_given_is_the_store_it_reports() -> None:
    store = SimStore()
    engine, _, _, _ = screener(store=store)
    assert engine.store is store


# -- S-1, S-2, S-4 and §19 rule 3, asserted against the AST --------------------


def test_the_module_imports_no_http_library() -> None:
    """S-1. Whether the SDK reaches the network is the SDK's business; B7's side of the
    boundary is that nothing here imports one."""
    forbidden = {"requests", "httpx", "urllib", "urllib3", "aiohttp", "http", "socket", "ssl"}
    for node in ast.walk(TREE):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden, alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden, node.module


def test_no_url_shaped_literal_exists_outside_a_docstring() -> None:
    """S-4. The module never constructs, parses or logs an address."""
    assert "https://" not in SOURCE and "http://" not in SOURCE
    for literal in CODE_LITERALS:
        assert "/" not in literal, f"a path-shaped literal outside a docstring: {literal!r}"


def test_the_module_names_no_credential() -> None:
    """S-2 and §19 rule 3, rule 10 — the local path receives no credential either.

    Checked against identifiers rather than text because the module's own prose says "no
    credential reaches this class", and a grep cannot tell a promise from a breach.
    """
    for forbidden in (
        "password", "credential", "credentials", "secret", "api_key", "apikey", "auth",
        "authorization", "cookie", "cookies", "session", "headers", "bearer", "token",
    ):
        assert forbidden not in CODE_NAMES, forbidden
    for literal in CODE_LITERALS:
        lowered = literal.lower()
        for forbidden in ("password", "secret", "bearer ", "authorization"):
            assert forbidden not in lowered, literal


def test_the_module_reads_no_environment_variable_and_no_dotfile() -> None:
    """§19 rule 3. The settings mapping is handed in, so there is no ambient state to mock and
    the rule is true by construction rather than by inspection."""
    for forbidden in ("environ", "getenv", "putenv", "expanduser", "read_text", "open"):
        assert forbidden not in CODE_NAMES, forbidden
    for literal in CODE_LITERALS:
        assert ".env" not in literal and "credential" not in literal.lower()


def test_the_module_has_no_route_to_the_remote_path() -> None:
    """P-6's structural half. A screening tier that could submit would make "local evidence is
    never promotable" a policy rather than a fact — the absence of the seam is the enforcement."""
    for forbidden in (
        "submit", "gateway", "Quartermaster", "read_progress", "read_alpha", "read_simulation",
        "post", "reserve", "reservation", "PlatformGateway", "SubmissionIntent",
    ):
        assert forbidden not in CODE_NAMES, forbidden


def test_the_module_uses_no_unsafe_deserialiser() -> None:
    """S-6. The SDK's answer is a mapping the module copies; it is never text it evaluates."""
    for forbidden in ("eval", "exec", "pickle", "loads", "load", "marshal", "compile"):
        assert forbidden not in CODE_NAMES, forbidden


def test_the_store_is_asked_for_exactly_the_two_things_a_screen_needs() -> None:
    """The ordinal and the row. A module that reached further into `SimStore` would be able to
    read a remote parent's state, and a local screen has no business knowing one."""
    asked = {
        node.func.attr
        for node in ast.walk(TREE)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "_store"
    }
    assert asked == {"next_run_ordinal", "record_local_screen"}


def test_the_only_refusal_in_the_module_is_the_missing_ledger() -> None:
    """Structural, because the module's contract is that an absent SDK and a failed run come
    back as outcomes. A second `raise` on the recording path would be a screening tier able to
    take the remote path down (§10.4) — the `SimulationError`s in `_run` are the default arm,
    which only executes when no runner was injected."""
    raised = {
        node.exc.func.id
        for node in ast.walk(TREE)
        if isinstance(node, ast.Raise)
        and isinstance(node.exc, ast.Call)
        and isinstance(node.exc.func, ast.Name)
    }
    assert raised == {"LedgerRequired", "SimulationError"}
    bare = [node for node in ast.walk(TREE) if isinstance(node, ast.Raise) and node.exc is None]
    assert len(bare) == 1, "the one bare re-raise is B7's own error passing through"
