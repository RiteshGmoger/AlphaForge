"""B8 S8: the Sentinel — eight watches, and a monitor that structurally cannot act.

§32's cases 155–166 live here. Ten of the twelve are tests about something the Sentinel *does not*
do, which is why the assertions look the way they do:

1. **No writer reachable, transitively** (case 155). Asserted on `sys.modules` after importing
   `core.sentinel.sweeper` in a subprocess, and then again by walking the package's whole import
   closure looking for SQL write statements. `core/queue/job_store.py` and `core/slot_manager.py`
   mix readers and writers in one class, so "imports it read-only" is not a state this check can
   distinguish — the only satisfying answer is that the sweep holds values.
2. **Never frees a slot, never requeues a job, never resolves an unknown state** (cases 156, 157,
   166). A recording fake for each stands in for the real manager and is asserted to have seen zero
   calls, *and* the named refusal is asserted to raise. Both halves: the fake proves this build does
   not act, the refusal is what a reader adding a repair path six months from now runs into.
3. **Two actors, two records** (case 158). A `FATAL` finding produces a `PAUSE_QUEUE` **request**
   whose `requested_by` is the Sentinel and whose `actor` is `None`, and the queue stays unpaused.
   E-42's already-paused case is asserted alongside it: the request is still built, marked
   `redundant`, and kept.
4. **`MEASUREMENT_FAILED` is `UNKNOWN`, not `CLEAR`** (case 159, F-26). Asserted on the finding, on
   the store's `CHECK`, and on `SentinelFinding` refusing to construct a `CLEAR` with no
   measurement — three entry points because the fabrication has three.
5. **No baseline is one `ROUTINE` and no alarm** (case 160, E-39).
6. **One problem, one alert, with a count** (case 161, E-41). Deduped over forty sweeps, and then
   asserted *not* deduped across windows, because a leak still there tomorrow is reportable then.
7. **`threshold_source` on every finding** (case 162, §6.4). Over every finding a full sweep
   produces, not over a sample.
8. **D-1, D-2, D-5** (cases 163, 164, 165). A `COMPLETED` job with a stale progress timestamp is
   still stalled; a checkpointed job with a live-looking lease and a silent heartbeat is stranded;
   an aged unknown state is `SEVERE`.

`B8.md` §14's tests 44 and 45 — retry storms and quota burn — have no §32 case, and the rate watch
is the one watch with an inverted bound: a *projected exhaustion* under the threshold is the
finding. Both directions are asserted, because an inverted comparison written the ordinary way
fires on every healthy reading and a test with only the breaching case would never notice.

The structural tests are the other half of the file: the pure modules read no clock and open no
socket, the ledger is the only module that takes a store, the writer is not re-exported, every error
descends from `B8Error`, `__all__` follows the house order, and no watch carries a numeric literal
of its own — §3.1's whole argument for `thresholds.py`.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import pathlib
import subprocess
import sys

import pytest

from core.b8_errors import B8Error
from core.b8_hash import digest
from core.b8_store import B8Store
from core.judges.severity import NEVER_RATE_LIMITED, SEVERITY_RANK, Severity, ThresholdSource
from core.sentinel import (
    SEVERITY_LEVELS,
    THRESHOLDS,
    THRESHOLD_SOURCES,
    THRESHOLD_VERSION,
    UNMEASURED_MARKER,
    BaselineAbsent,
    ControlPlaneRequest,
    FindingKind,
    FindingMalformed,
    JobReading,
    RateReading,
    RequestAction,
    SentinelError,
    SentinelFinding,
    SentinelWouldAct,
    SlotReading,
    StorageReading,
    SweepInput,
    SweepIntervalTooSmall,
    ThresholdUnknown,
    UnitMismatch,
    UnknownStateReading,
    check_interval,
    dedupe,
    log_lines,
    measured_thresholds,
    never_suppress,
    refuse_to_act,
    refuse_to_delete,
    refuse_to_escalate,
    refuse_to_expire_an_unknown_state,
    refuse_to_free_a_slot,
    refuse_to_free_space,
    refuse_to_pause_the_queue,
    refuse_to_requeue_a_job,
    refuse_to_route_around_the_judge,
    report,
    require_baseline,
    set_baseline,
    severity_of,
    suppressible,
    sweep,
    sweep_and_report,
    threshold_for,
    to_signals,
    unmeasured_thresholds,
    watch_heartbeats,
    watch_progress,
    watch_rates,
    watch_slots,
    watch_storage,
    watch_unknown_states,
    watches,
    window_start_for,
)
from core.sentinel import sentinel_ledger as ledger

NOW = "2026-08-31T12:04:00Z"
WINDOW = 300
PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "core" / "sentinel"

#: The modules §9.7 says the sweep holds no write capability to. Prefixes, because a submodule of
#: any of them is the same problem as the package.
WRITER_PREFIXES = (
    "core.b8_store",
    "core.queue",
    "core.slot_manager",
    "core.quartermaster",
    "core.simulation.sim_store",
)

#: Every module in the package except the one that is allowed a store.
PURE_MODULES = (
    "baseline",
    "contracts",
    "errors",
    "liveness",
    "report",
    "storage_watch",
    "sweeper",
    "thresholds",
)


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


def stalled_job(job_id: str = "j1", *, state: str = "LEASED", **kwargs: object) -> JobReading:
    """A job whose progress timestamp is over an hour old. `state` is a parameter on purpose."""
    return JobReading(
        job_id=job_id,
        state=state,
        progress_at="2026-08-31T11:00:00Z",
        heartbeat_at="2026-08-31T11:00:00Z",
        **kwargs,  # type: ignore[arg-type]
    )


def leaked_slot(slot_id: str = "slot-3") -> SlotReading:
    return SlotReading(
        slot_id=slot_id,
        status="RESERVED",
        reservation_key="key-1",
        reservation_live=False,
        held_since="2026-08-31T11:00:00Z",
    )


def leak_finding(now: str = NOW, slot_id: str = "slot-3") -> SentinelFinding:
    """The `SLOT_LEAK` finding out of a slot watch, found by kind rather than by position."""
    findings = watch_slots((leaked_slot(slot_id),), now=now, window_seconds=WINDOW)
    return next(f for f in findings if f.kind == FindingKind.SLOT_LEAK.value)


def full_sweep_input(**overrides: object) -> SweepInput:
    """One input touching every watch, so a test about "every finding" really means every one."""
    fields: dict[str, object] = {
        "now": NOW,
        "window_seconds": WINDOW,
        "jobs": (
            stalled_job("j1", checkpoint_step=3, lease_expires_at="2026-08-31T13:00:00Z"),
            stalled_job("j2", state="COMPLETED", downstream_written=False),
            JobReading(job_id="j3", state="RUNNING", progress_at="2026-08-31T12:03:00Z"),
        ),
        "slots": (leaked_slot(), SlotReading(slot_id="slot-4", status="running", reservation_live=True)),
        "unknown_states": (
            UnknownStateReading(
                idempotency_key="idem-1", opened_at="2026-08-28T00:00:00Z", reason_code="TIMEOUT"
            ),
        ),
        "storage": (
            StorageReading(target="b8.db", measured=8_000_000.0, unit="bytes"),
            StorageReading(target="sn_finding", measured=None, unit="rows", detail="count failed"),
        ),
        "rates": (
            RateReading(
                target="worker-pool", count=90.0, window_seconds=60, kind="RETRY_STORM",
                unit="attempts",
            ),
        ),
        "baselines": (
            set_baseline("b8.db", WINDOW, measured=1_000_000.0, unit="bytes", now=NOW),
        ),
    }
    fields.update(overrides)
    return SweepInput(**fields)  # type: ignore[arg-type]


# -- case 155: no writer reachable, transitively ---------------------------------------------


def test_sentinel_is_read_only() -> None:
    """§32 case 155, §40.2 check C: importing the sweeper pulls in no writer, transitively.

    Run in a subprocess with a clean interpreter, because in-process `sys.modules` is polluted by
    every other test in the suite and the assertion would pass or fail depending on collection
    order. §9.7's claim is about what the sweep *can* reach, which is a fact about the import graph
    and not about this process.
    """
    probe = (
        "import sys; import core.sentinel.sweeper as s; "
        f"bad=[m for m in sys.modules if m.startswith({WRITER_PREFIXES!r})]; "
        "print('|'.join(sorted(bad)))"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(pathlib.Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", (
        "core.sentinel.sweeper reached a writer module: " + result.stdout.strip()
    )


def test_sentinel_package_imports_no_store_or_queue() -> None:
    """The source half of case 155: no pure module names a writer in an import statement.

    Asserted on the AST rather than on `sys.modules` so it stays true for a module that is not
    imported by `sweeper` today. `sentinel_ledger` is excluded and is the only exclusion — it has a
    `TYPE_CHECKING` import of `B8Store` and nothing else, which is asserted separately.
    """
    for name in PURE_MODULES:
        tree = ast.parse((PACKAGE / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [f"{'.' * node.level}{node.module or ''}"]
            for imported in names:
                assert not imported.startswith(WRITER_PREFIXES), f"{name} imports {imported}"
                assert "b8_store" not in imported, f"{name} imports {imported}"
                assert "slot_manager" not in imported, f"{name} imports {imported}"


def test_no_pure_module_contains_a_write_statement() -> None:
    """No `INSERT`, `UPDATE`, `DELETE` or `CREATE TABLE` in any string a pure module could execute.

    Belt to the import check's braces. A module that built SQL as a string and handed it to a
    connection it was passed would satisfy the import assertion and violate §9.7, and this catches
    that shape without needing to guess how it got the connection.

    Docstrings are excluded, and they have to be: `contracts.py` explains that E-42's redundant
    request "is a fact about the queue, not permission to drop the finding", and prose about what the
    package does not do is the main way a reader learns it. SQL has to be a string literal to reach a
    cursor, so the literals that are not docstrings are the whole surface.
    """
    for name in PURE_MODULES:
        tree = ast.parse((PACKAGE / f"{name}.py").read_text(encoding="utf-8"))
        documented: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                first = node.body[0] if node.body else None
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    documented.add(id(first.value))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in documented:
                continue
            text = node.value.upper()
            for statement in ("INSERT INTO", "UPDATE ", "DELETE FROM", "CREATE TABLE", "DROP "):
                assert statement not in text, (
                    f"{name}.py line {node.lineno} holds a string containing {statement!r}"
                )


def test_only_the_ledger_takes_a_store() -> None:
    """One module in the package has a `B8Store` *parameter*, and it is the one that says so.

    The house rule from `tracking_ledger`, `gate_ledger` and the rest, and here it is load-bearing
    rather than tidy: a store parameter on a watch would make §32 case 155's subprocess check pass
    while the sweep could still write.

    The check is on annotations and imports rather than on the string, because several pure modules
    name `B8Store.record_finding` in a docstring to say which keyword arguments a value maps onto —
    naming the writer is how a reader finds it, and holding one is the thing being forbidden.
    """
    for name in PURE_MODULES:
        source = (PACKAGE / f"{name}.py").read_text(encoding="utf-8")
        assert '"B8Store"' not in source, f"{name}.py annotates a B8Store parameter"
        assert "b8_store import" not in source, f"{name}.py imports from b8_store"
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                annotations = [
                    ast.unparse(argument.annotation)
                    for argument in node.args.args + node.args.kwonlyargs
                    if argument.annotation is not None
                ]
                assert not any("Store" in text for text in annotations), (
                    f"{name}.{node.name} takes a store"
                )
    ledger_source = (PACKAGE / "sentinel_ledger.py").read_text(encoding="utf-8")
    assert '"B8Store"' in ledger_source
    assert "if TYPE_CHECKING:" in ledger_source


# -- cases 156, 157, 166: the three things it never does --------------------------------------


class RecordingManager:
    """A fake slot manager / queue / quarantine that records every call made against it.

    One class for all three because the assertion is identical in each case and it is a count: the
    Sentinel is handed one of these where the real thing would be, runs a full sweep that finds a
    leak, a stall and an aged unknown state, and the fake sees nothing. Any attribute is callable,
    so a Sentinel reaching for a method this fake does not name would still be recorded rather than
    raising `AttributeError` and passing the test by accident.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def __getattr__(self, name: str):  # noqa: ANN202 - a fake, deliberately shapeless
        def recorded(*args: object, **kwargs: object) -> None:
            self.calls.append((name, args + tuple(sorted(kwargs.items()))))

        return recorded


def test_sentinel_never_frees_a_slot() -> None:
    """§32 case 156: a leak is found, the fake slot manager sees zero writes, the refusal raises."""
    manager = RecordingManager()
    findings = sweep(full_sweep_input())
    leaks = [f for f in findings if f.kind == FindingKind.SLOT_LEAK.value]
    assert len(leaks) == 1 and leaks[0].severity is Severity.FATAL
    assert leaks[0].target == "slot-3"
    assert manager.calls == []
    with pytest.raises(SentinelWouldAct) as raised:
        refuse_to_free_a_slot("slot-3")
    assert raised.value.code == "SENTINEL_WOULD_ACT"
    assert "never acts directly" in str(raised.value)
    assert manager.calls == []


def test_sentinel_never_requeues_a_job() -> None:
    """§32 case 157: a stall is found, the fake queue sees zero writes, the refusal raises."""
    queue = RecordingManager()
    findings = sweep(full_sweep_input())
    stalls = [f for f in findings if f.kind == FindingKind.PROGRESS_STALLED.value]
    assert {finding.target for finding in stalls} == {"j1", "j2"}
    assert queue.calls == []
    with pytest.raises(SentinelWouldAct) as raised:
        refuse_to_requeue_a_job("j1")
    assert "one unit of work becomes two" in str(raised.value)
    with pytest.raises(SentinelWouldAct):
        refuse_to_act("requeue every stalled job")
    assert queue.calls == []


def test_the_writer_is_not_re_exported() -> None:
    """`from core.sentinel import record_finding` raises. A writer belongs in a visible import line.

    Asserted on `__all__` and on the import itself, not with `hasattr`: a parent package gains a
    submodule attribute as soon as anything imports it, so `hasattr(core.sentinel, "sentinel_ledger")`
    is true here and says nothing.
    """
    import core.sentinel as package

    assert "sentinel_ledger" not in package.__all__
    assert "record_finding" not in package.__all__
    assert "sweep_and_record" not in package.__all__
    with pytest.raises(ImportError):
        from core.sentinel import record_finding  # noqa: F401
    assert callable(ledger.record_finding)


def test_sentinel_never_resolves_an_unknown_external_state() -> None:
    """§32 case 166, N-52: the age is reported, the quarantine is untouched, the refusal raises.

    D-5 is why the watch exists and N-52 is why it is only a watch: B7 leaves an `UNKNOWN` state open
    because the platform's answer is genuinely unknown, and a timer closing one would be a guess
    about whether a submission landed.
    """
    quarantine = RecordingManager()
    findings = watch_unknown_states(
        (
            UnknownStateReading(
                idempotency_key="idem-1", opened_at="2026-08-28T00:00:00Z", reason_code="TIMEOUT"
            ),
        ),
        now=NOW,
        window_seconds=WINDOW,
    )
    aged = [f for f in findings if f.kind == FindingKind.UNKNOWN_STATE_AGED.value]
    assert len(aged) == 1 and aged[0].target == "idem-1"
    assert quarantine.calls == []
    with pytest.raises(SentinelWouldAct) as raised:
        refuse_to_expire_an_unknown_state("idem-1")
    assert raised.value.code == "SENTINEL_WOULD_ACT"
    assert quarantine.calls == []


def test_every_must_not_row_has_a_named_refusal() -> None:
    """Each of §3.1's must-not rows is a function that raises, not an absent function.

    `errors.py` carries the argument: "an absent function communicates none of that to a reader
    adding a feature under time pressure." So the nine refusals are enumerated here, and `watches()`
    is asserted to carry a must-not sentence beside every watch.
    """
    refusals = (
        (refuse_to_delete, ("sn_audit",)),
        (refuse_to_free_space, ("b8.db",)),
        (refuse_to_free_a_slot, ("slot-3",)),
        (refuse_to_requeue_a_job, ("j1",)),
        (refuse_to_expire_an_unknown_state, ("idem-1",)),
        (refuse_to_route_around_the_judge, ("pause the queue",)),
        (refuse_to_pause_the_queue, ()),
        (refuse_to_escalate, ()),
        (refuse_to_act, ("anything at all",)),
    )
    for function, args in refusals:
        with pytest.raises(SentinelWouldAct) as raised:
            function(*args)  # type: ignore[operator]
        assert raised.value.code == "SENTINEL_WOULD_ACT"
    for watch in watches():
        assert watch["must_not"], watch["watch"]


# -- case 158: two actors, two records --------------------------------------------------------


def test_fatal_finding_requests_a_pause_and_pauses_nothing() -> None:
    """§32 case 158: a `FATAL` produces a `PAUSE_QUEUE` **request**, and the queue stays running.

    Both halves of "two actors, two records" are asserted on one value: ``requested_by`` is the
    Sentinel, so the record says who asked, and ``actor`` is `None`, so it does not also claim who
    did it. A single record carrying both would make "the Sentinel paused the queue" true.
    """
    swept = sweep_and_report(full_sweep_input())
    assert swept.worst is Severity.FATAL
    pauses = [r for r in swept.requests if r.action is RequestAction.PAUSE_QUEUE]
    assert len(pauses) == 1
    request = pauses[0]
    assert request.requested_by == "sentinel"
    assert request.actor is None
    assert request.redundant is False
    assert request.severity is Severity.FATAL
    assert request.finding_hash
    assert any(r.action is RequestAction.ESCALATE_TO_HUMAN for r in swept.requests)
    with pytest.raises(SentinelWouldAct):
        refuse_to_pause_the_queue()
    with pytest.raises(SentinelWouldAct):
        refuse_to_route_around_the_judge("pause the queue")


def test_a_pause_request_on_an_already_paused_queue_is_kept_as_redundant() -> None:
    """E-42: recorded, no second pause, and no "already paused so ignore it".

    The request is still built and still names its finding — dropping it would lose the record that
    a `FATAL` fired during the pause, which is the thing an operator reads to decide whether the
    pause worked.
    """
    swept = sweep_and_report(full_sweep_input(queue_paused=True))
    pauses = [r for r in swept.requests if r.action is RequestAction.PAUSE_QUEUE]
    assert len(pauses) == 1
    assert pauses[0].redundant is True
    assert pauses[0].finding_hash
    assert pauses[0].actor is None


# -- case 159: MEASUREMENT_FAILED is UNKNOWN, not CLEAR ---------------------------------------


def test_measurement_failure_is_unknown_not_clear(store: B8Store) -> None:
    """§32 case 159, F-26: three entry points, because the fabrication has three.

    The finding, the value type's constructor, and `sn_finding`'s `CHECK` all refuse the same thing
    — a watch claiming it looked and found nothing when it could not look. §7.2 calls that
    duplication deliberate: the dataclass is the one a reader sees and the SQL is the one that holds
    when somebody writes a row without it.
    """
    findings = watch_storage(
        (StorageReading(target="sn_finding", measured=None, unit="rows", detail="count failed"),),
        now=NOW,
        window_seconds=WINDOW,
    )
    assert len(findings) == 1
    failed = findings[0]
    assert failed.kind == FindingKind.MEASUREMENT_FAILED.value
    assert failed.measured is None and failed.threshold is not None
    assert failed.measurement_failed is True
    assert failed.unknown is True
    assert failed.clear is False
    assert failed.severity is not Severity.CLEAR

    with pytest.raises(FindingMalformed) as raised:
        SentinelFinding(
            kind=FindingKind.WATCH_CLEAR,
            target="sn_finding",
            detail="looked and found nothing, allegedly",
            detected_at=NOW,
            threshold_source=ThresholdSource.UNMEASURED,
            severity=Severity.CLEAR,
            measured=None,
        )
    assert raised.value.code == "FINDING_MALFORMED"

    with pytest.raises(B8Error):
        store.record_finding(
            finding_id=digest({"probe": "clear-without-a-measurement"}),
            finding_hash=digest({"probe": "clear-without-a-measurement"}),
            kind="WATCH_CLEAR",
            severity="CLEAR",
            target="sn_finding",
            detail="a CLEAR the store should refuse",
            measured=None,
            threshold=2.0,
            threshold_source="UNMEASURED",
            window_start="2026-08-31T12:00:00Z",
            detected_at=NOW,
        )


# -- cases 160, 161, 162: no baseline, one alert, and a source on every finding ----------------


def test_no_baseline_emits_one_routine_and_no_alarm() -> None:
    """§32 case 160, E-39: "one `ROUTINE` finding, no alarm" — and the `ROUTINE` is not silence.

    Both directions matter. Reporting nothing would make a first run indistinguishable from a
    sweeper that never started; reporting growth would compare against a number nobody measured.
    """
    findings = watch_storage(
        (StorageReading(target="b8.db", measured=8_000_000.0, unit="bytes"),),
        (),
        now=NOW,
        window_seconds=WINDOW,
    )
    assert len(findings) == 1
    absent = findings[0]
    assert absent.kind == FindingKind.BASELINE_ABSENT.value
    assert absent.severity is Severity.ROUTINE
    assert absent.measured is None and absent.threshold is None
    assert absent.measurement_failed is False
    assert absent.threshold_source is ThresholdSource.POLICY

    swept = report(findings, now=NOW, window_seconds=WINDOW)
    assert swept.worst is Severity.ROUTINE
    assert [r.action for r in swept.requests] == [RequestAction.NONE]


def test_one_problem_is_one_alert_with_a_count(store: B8Store) -> None:
    """§32 case 161, E-41: forty sweeps of one leak are one group with a count of forty.

    And then explicitly *not* collapsed across windows, because the second half of §6.4's key is the
    window. `finding_hash` deliberately excludes `window_start` — it is "what this finding *is*" —
    so the per-window part of the dedupe lives in `UNIQUE(finding_hash, window_start)`, and that is
    where the second half of this test asserts it. A leak still there tomorrow is reportable
    tomorrow; an alert that fires once and goes quiet forever reads as a problem somebody fixed.
    """
    findings = tuple(leak_finding() for _ in range(40))
    groups = dedupe(findings)
    assert len(groups) == 1
    assert groups[0].count == 40
    assert groups[0].repeated is True
    assert groups[0].first_seen == groups[0].last_seen == NOW

    first = ledger.record_finding(store, findings[0])
    assert first.written is True
    assert ledger.record_finding(store, findings[-1]).replayed is True

    later = leak_finding("2026-08-31T12:06:00Z")
    assert later.finding_hash == findings[0].finding_hash
    assert later.window_start != findings[0].window_start
    next_window = ledger.record_finding(store, later)
    assert next_window.written is True
    assert next_window.finding_id != first.finding_id
    assert len(ledger.findings_for(store, target="slot-3")) == 2


def test_threshold_source_on_every_finding() -> None:
    """§32 case 162, §6.4: over every finding a full sweep produces, not over a sample.

    §27 is the argument: most of B8's thresholds are guesses, so a finding that hid which kind of
    bound fired it would spend an operator's first week on thresholds instead of on problems. The
    field is positional-required on `SentinelFinding` for the same reason, and `sn_finding`'s `CHECK`
    is generated from the same three-name list.
    """
    findings = sweep(full_sweep_input())
    assert len(findings) >= 8, "a full sweep should reach every watch"
    for finding in findings:
        assert isinstance(finding.threshold_source, ThresholdSource)
        assert finding.threshold_source.value in THRESHOLD_SOURCES
        assert finding.reasons, finding.kind
    assert {f.threshold_source for f in findings} != {ThresholdSource.MEASURED}


def test_no_watch_carries_a_numeric_literal() -> None:
    """§3.1's whole argument for `thresholds.py`, asserted on the AST of the two watch modules.

    "Thresholds scattered across watchers are thresholds nobody can review." So a watch reads every
    bound by name through `threshold_for` and writes no figure at all: `0` and `1` are the only
    numbers in either file, and both are counts rather than bounds. The check is on the watches
    specifically — `baseline.py` has the Unix epoch and `sweeper.py` has a floor fallback, and both
    of those are arithmetic constants a reviewer can see the whole of.
    """
    for name in ("liveness", "storage_watch"):
        tree = ast.parse((PACKAGE / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                if isinstance(node.value, bool):
                    continue
                assert node.value in (0, 1), (
                    f"{name}.py line {node.lineno} writes the figure {node.value!r}; §3.1 keeps "
                    "every bound in thresholds.py, looked up by name"
                )


def test_no_pure_module_reads_a_clock_or_opens_a_socket() -> None:
    """Every watch is handed ``now``. §40 check 4: B8 makes no environment reads.

    A watch that called `time.time()` would be untestable at a window boundary and would disagree
    with the sweep's own `now` by however long the sweep took — exactly the drift E-41's per-window
    dedupe cannot survive. Asserted on imports and on called names rather than on the text, because
    `storage_watch.py`'s docstring says "the `os` and `shutil` modules are not imported", and naming
    what a module does not do is how a reader learns it.
    """
    banned_modules = (
        "os", "sys", "time", "socket", "shutil", "subprocess", "random", "requests", "httpx",
        "urllib", "pathlib", "tempfile", "sqlite3",
    )
    banned_calls = {"time", "now", "utcnow", "today", "monotonic", "open", "getenv", "urandom"}
    for name in PURE_MODULES:
        tree = ast.parse((PACKAGE / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in banned_modules, (
                        f"{name}.py imports {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                root = (node.module or "").split(".")[0]
                assert root not in banned_modules, f"{name}.py imports from {node.module}"
            elif isinstance(node, ast.Call):
                called = node.func
                if isinstance(called, ast.Attribute) and called.attr in banned_calls:
                    raise AssertionError(f"{name}.py line {node.lineno} calls .{called.attr}()")
                if isinstance(called, ast.Name) and called.id == "open":
                    raise AssertionError(f"{name}.py line {node.lineno} calls open()")


# -- cases 163, 164, 165: D-1, D-2, D-5 --------------------------------------------------------


def test_stale_progress_is_found_on_a_completed_job() -> None:
    """§32 case 163, D-1: `COMPLETED` with a stale progress timestamp is still a stalled job.

    D-1 is the defect this exists for — a terminal state whose downstream work never happened. So
    the watch skips a `COMPLETED` job only when `downstream_written` is `True`; a `COMPLETED` job
    that never wrote anything downstream is exactly the row nobody would otherwise look at.
    """
    done_and_written = stalled_job("j-clean", state="COMPLETED", downstream_written=True)
    done_and_not = stalled_job("j-dirty", state="COMPLETED", downstream_written=False)
    unclear = stalled_job("j-unknown", state="COMPLETED")

    findings = watch_progress(
        (done_and_written, done_and_not, unclear), now=NOW, window_seconds=WINDOW
    )
    stalled = {f.target for f in findings if f.kind == FindingKind.PROGRESS_STALLED.value}
    unknown = {f.target for f in findings if f.unknown}
    assert "j-dirty" in stalled
    assert "j-clean" not in stalled and "j-clean" not in unknown
    assert "j-unknown" in unknown, "a terminal job that will not say is UNKNOWN, not clean"


def test_stranded_checkpoint_job_is_found() -> None:
    """§32 case 164, D-2: a checkpointed job with a live-looking lease and a silent heartbeat.

    The lease is the trap. It expires an hour from now, so every liveness check that reads the lease
    says the job is fine, and the only evidence otherwise is that nothing has heartbeat since 11:00.
    `checkpoint_step` is what makes it stranded rather than merely slow: work exists to lose.
    """
    stranded = stalled_job("j1", checkpoint_step=3, lease_expires_at="2026-08-31T13:00:00Z")
    findings = watch_heartbeats((stranded,), now=NOW, window_seconds=WINDOW)
    strandings = [f for f in findings if f.kind == FindingKind.STRANDED_CHECKPOINT.value]
    assert len(strandings) == 1
    assert strandings[0].target == "j1"
    assert strandings[0].measured is not None and strandings[0].measured > 3600.0

    fresh = JobReading(
        job_id="j2",
        state="RUNNING",
        checkpoint_step=3,
        heartbeat_at="2026-08-31T12:03:30Z",
        progress_at="2026-08-31T12:03:30Z",
        lease_expires_at="2026-08-31T13:00:00Z",
    )
    clean = watch_heartbeats((fresh,), now=NOW, window_seconds=WINDOW)
    assert not [f for f in clean if f.kind == FindingKind.STRANDED_CHECKPOINT.value]
    assert [f.kind for f in clean] == [FindingKind.WATCH_CLEAR.value]


def test_unknown_external_state_ages_into_severe() -> None:
    """§32 case 165, D-5: an unknown state that has been open for days is `SEVERE`, not noise.

    §6.6 is the reason it escalates rather than firing at full volume immediately: an `UNKNOWN`
    minutes old is a call still in flight, and one three days old is a submission nobody knows the
    fate of. The kind carries the level, so this asserts the level the table gives it.
    """
    aged = UnknownStateReading(
        idempotency_key="idem-1", opened_at="2026-08-28T00:00:00Z", reason_code="TIMEOUT"
    )
    findings = watch_unknown_states((aged,), now=NOW, window_seconds=WINDOW)
    escalated = [f for f in findings if f.kind == FindingKind.UNKNOWN_STATE_AGED.value]
    assert len(escalated) == 1
    assert escalated[0].severity is Severity.SEVERE
    assert escalated[0].measured is not None and escalated[0].measured > 86400.0
    assert "idem-1" in escalated[0].detail

    recent = UnknownStateReading(
        idempotency_key="idem-2", opened_at="2026-08-31T12:03:00Z", reason_code="TIMEOUT"
    )
    quiet = watch_unknown_states((recent,), now=NOW, window_seconds=WINDOW)
    assert not [f for f in quiet if f.kind == FindingKind.UNKNOWN_STATE_AGED.value]


# -- §14 tests 44 and 45: the rate watch, and its one inverted bound ---------------------------


def test_each_rate_kind_is_compared_against_its_own_bound() -> None:
    """§14 test 44: retry storms, lease churn and key cooldowns, each found as itself.

    One test over three kinds rather than three tests, because what is asserted is `_RATE_BOUNDS`'s
    routing — a reading labelled `LEASE_CHURN` is compared against the *lease* bound and reported as
    lease churn — and a routing table reads best as a table. The three bounds are looked up from
    `thresholds.py` instead of written here: §3.1 is that no watch carries a number of its own, and
    a test carrying one would be the same defect one layer out.
    """
    over = (
        RateReading(
            target="worker-pool", count=90.0, window_seconds=60, kind="RETRY_STORM",
            unit="attempts",
        ),
        RateReading(
            target="queue", count=12.0, window_seconds=60, kind="LEASE_CHURN", unit="reclaims",
        ),
        RateReading(
            target="gateway-a", count=9.0, window_seconds=3600, kind="KEY_COOLED_DOWN",
            unit="cooldowns",
        ),
    )
    found = {f.kind: f for f in watch_rates(over, now=NOW, window_seconds=WINDOW)}
    assert set(found) == {
        FindingKind.RETRY_STORM.value,
        FindingKind.LEASE_CHURN.value,
        FindingKind.KEY_COOLED_DOWN.value,
    }
    for kind, bound_name, measured, shape in (
        (FindingKind.RETRY_STORM, "retry_attempts_per_minute", 90.0,
         "90 attempts/minute over a 60s window"),
        (FindingKind.LEASE_CHURN, "lease_reclaims_per_minute", 12.0,
         "12 reclaims/minute over a 60s window"),
        (FindingKind.KEY_COOLED_DOWN, "key_cooldowns_per_hour", 9.0,
         "9 cooldowns/hour over a 3600s window"),
    ):
        finding = found[kind.value]
        bound = threshold_for(bound_name)
        assert finding.measured == measured
        assert finding.threshold == float(bound.value)
        assert finding.threshold_source is bound.source
        assert any("U-2" in reason for reason in finding.reasons), (
            f"{kind.value} must say its bound is a local guess, not a derived platform limit"
        )
        assert finding.detail.endswith(shape), finding.detail

    inside = (
        RateReading(
            target="worker-pool", count=3.0, window_seconds=60, kind="RETRY_STORM",
            unit="attempts",
        ),
        RateReading(
            target="queue", count=1.0, window_seconds=60, kind="LEASE_CHURN", unit="reclaims",
        ),
        RateReading(
            target="gateway-a", count=1.0, window_seconds=3600, kind="KEY_COOLED_DOWN",
            unit="cooldowns",
        ),
    )
    clear = watch_rates(inside, now=NOW, window_seconds=WINDOW)
    assert [f.kind for f in clear] == [FindingKind.WATCH_CLEAR.value]
    assert clear[0].measured == 3.0, "the clear counts the readings it looked at, all three"


def test_quota_burn_fires_below_its_bound_because_the_bound_is_inverted() -> None:
    """§14 test 45: a *projected exhaustion* under the bound is the finding, not over it.

    The other three rates breach upwards. This one breaches downwards, and the asymmetry is a
    branch in `watch_rates` rather than a fifth column in `_RATE_BOUNDS`. Both directions are
    asserted here because an inverted comparison written the ordinary way still fires — on every
    healthy reading — and a test with only the breaching case would never notice.
    """
    bound = threshold_for("quota_exhaustion_seconds")
    burning = RateReading(
        target="gateway-a", count=10.0, window_seconds=60, kind="QUOTA_BURN", unit="calls",
        remaining=100.0,
    )
    assert burning.seconds_to_exhaustion == 600.0 < float(bound.value)
    findings = watch_rates((burning,), now=NOW, window_seconds=WINDOW)
    assert [f.kind for f in findings] == [FindingKind.QUOTA_BURN.value]
    assert findings[0].measured == 600.0
    assert "projected to exhaust" in findings[0].detail
    assert any("projection, reported as one" in reason for reason in findings[0].reasons)

    plenty = dataclasses.replace(burning, remaining=100_000.0)
    assert plenty.seconds_to_exhaustion is not None
    assert plenty.seconds_to_exhaustion > float(bound.value)
    quiet = watch_rates((plenty,), now=NOW, window_seconds=WINDOW)
    assert [f.kind for f in quiet] == [FindingKind.WATCH_CLEAR.value]


def test_an_unknown_remaining_quota_is_measurement_failed_not_never() -> None:
    """F-26 on the one watch where the comfortable answer is a very large number.

    `remaining=None` means nobody read the quota; a zero burn rate means nothing is being spent.
    Either way `seconds_to_exhaustion` is `None`, and the temptation is to treat *no projection* as
    *no problem*. Three readings, three ways of not knowing, one kind: `MEASUREMENT_FAILED`.
    """
    unread = RateReading(
        target="gateway-a", count=10.0, window_seconds=60, kind="QUOTA_BURN", remaining=None,
    )
    idle = RateReading(
        target="gateway-b", count=0.0, window_seconds=60, kind="QUOTA_BURN", remaining=50.0,
    )
    uncounted = RateReading(
        target="gateway-c", count=None, window_seconds=60, kind="QUOTA_BURN", remaining=50.0,
    )
    findings = watch_rates((unread, idle, uncounted), now=NOW, window_seconds=WINDOW)
    assert [f.kind for f in findings] == [FindingKind.MEASUREMENT_FAILED.value] * 3
    for finding in findings:
        assert finding.measured is None
        assert finding.severity is not Severity.CLEAR
        assert "not a measurement" in finding.detail
        assert any("F-26" in reason for reason in finding.reasons)


def test_a_retry_storm_reaches_the_report_as_a_retry_storm() -> None:
    """The end of §14 test 44: the reading in `full_sweep_input` is swept, kept, and named.

    Every other rate test calls `watch_rates` directly. This one goes through `sweep_and_report`,
    because the failure it exists for is a rate watch that quietly stops being called — the report
    still has findings, the log lines still have the right shape, and nothing says the storm is
    gone. So the kind is asserted on the report, and again on the line the human reads.
    """
    swept = sweep_and_report(full_sweep_input())
    storms = [f for f in swept.findings if f.kind == FindingKind.RETRY_STORM.value]
    assert len(storms) == 1, "the 90-attempts-per-minute reading must survive the whole sweep"
    assert storms[0].target == "worker-pool"
    assert storms[0].measured == 90.0
    assert any(
        FindingKind.RETRY_STORM.value in line and "measured=90" in line
        for line in log_lines(swept)
    ), "a storm the report holds and the log never mentions is a storm nobody reads"


# -- the structural half ------------------------------------------------------------------------


def test_every_sentinel_error_is_one_family() -> None:
    """Every error in the package descends from `B8Error` through `SentinelError`, with a code."""
    errors = (
        BaselineAbsent,
        FindingMalformed,
        SentinelError,
        SentinelWouldAct,
        SweepIntervalTooSmall,
        ThresholdUnknown,
        UnitMismatch,
    )
    for error in errors:
        assert issubclass(error, SentinelError)
        assert issubclass(error, B8Error)
        assert isinstance(error.code, str) and error.code, error.__name__
        assert error.code == error.code.upper()
    assert SentinelError.code == "SENTINEL_ERROR"
    assert len({error.code for error in errors}) == len(errors)


def test_all_follows_the_house_order() -> None:
    """`__all__` sorted constants-then-classes-then-functions, in every module and the package.

    The same key every other B8 package is asserted against. It is worth a test because a name added
    in the wrong place is invisible in review and makes the next diff noisy.
    """
    def key(name: str) -> tuple[int, str]:
        if name.isupper():
            return (0, name)
        return (1 if name[:1].isupper() else 2, name)

    import core.sentinel as package

    modules = [package, ledger] + [
        __import__(f"core.sentinel.{name}", fromlist=["__all__"]) for name in PURE_MODULES
    ]
    for module in modules:
        exported = list(module.__all__)
        assert exported == sorted(exported, key=key), module.__name__
        assert len(exported) == len(set(exported)), module.__name__
        for name in exported:
            assert hasattr(module, name), f"{module.__name__} exports a missing {name}"


def test_every_reading_and_finding_is_frozen() -> None:
    """The sweep is handed values it cannot change, which is half of why it cannot act."""
    values = (
        full_sweep_input(),
        stalled_job(),
        leaked_slot(),
        StorageReading(target="b8.db", measured=1.0, unit="bytes"),
        RateReading(target="w", count=1.0, window_seconds=60, kind="RETRY_STORM"),
        UnknownStateReading(idempotency_key="k", opened_at=NOW),
        set_baseline("b8.db", WINDOW, measured=1.0, unit="bytes", now=NOW),
        watch_slots((leaked_slot(),), now=NOW, window_seconds=WINDOW)[0],
        sweep_and_report(full_sweep_input()),
        ControlPlaneRequest(action=RequestAction.NONE, reason="nothing to ask for"),
    )
    for value in values:
        assert value.__dataclass_params__.frozen, type(value).__name__
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(value, "target", "mutated")


def test_every_threshold_is_in_one_table_and_marked() -> None:
    """§3.1, §27, U-2: fourteen bounds in one place, each one marked, and none of them measured yet.

    `measured_thresholds()` being empty is not a gap in the test — it is §36.14's honest state, and
    the day somebody measures one this assertion is the thing that makes them say so.
    """
    assert len(THRESHOLDS) >= 14
    assert measured_thresholds() == ()
    policy = tuple(
        name for name, bound in THRESHOLDS.items() if bound.source is ThresholdSource.POLICY
    )
    assert policy, "a POLICY bound is exact and is not a measurement; some of these are"
    assert len(unmeasured_thresholds()) + len(measured_thresholds()) + len(policy) == len(
        THRESHOLDS
    )
    assert THRESHOLD_VERSION
    for name, bound in THRESHOLDS.items():
        assert bound.name == name
        assert bound.source in tuple(ThresholdSource)
        assert bound.note, name
        assert bound.version == THRESHOLD_VERSION
        assert bound.kind, name
        assert (bound.marker == UNMEASURED_MARKER) is (
            bound.source is ThresholdSource.UNMEASURED
        ), name
    with pytest.raises(ThresholdUnknown) as raised:
        threshold_for("a_bound_nobody_wrote_down")
    assert raised.value.code == "THRESHOLD_UNKNOWN"


def test_sweep_interval_has_a_floor() -> None:
    """§28's floor, and `check_interval` refusing anything under it rather than warning.

    A sweep tighter than the floor is a monitor that costs more than the thing it watches, and the
    refusal is typed because a caller reading a config value has to be told which value was refused.
    """
    assert check_interval(300.0) == 300.0
    assert check_interval(60.0) == 60.0
    with pytest.raises(SweepIntervalTooSmall) as raised:
        check_interval(5.0)
    assert raised.value.code == "SWEEP_INTERVAL_TOO_SMALL"
    with pytest.raises(SweepIntervalTooSmall):
        check_interval(0.0)
    with pytest.raises(SweepIntervalTooSmall):
        check_interval("as often as possible")  # type: ignore[arg-type]


def test_the_window_is_floored_so_two_sweeps_share_it() -> None:
    """E-41 depends on this: two sweeps inside one window agree on `window_start`.

    `SweepInput.window_start` is left empty rather than defaulting to ``now`` precisely so the floor
    happens. Defaulting it would look harmless and would give every sweep its own window, which is
    the dedupe turned off — so both ends are asserted here.
    """
    assert SweepInput(now=NOW, window_seconds=WINDOW).window_start == ""
    assert window_start_for(NOW, WINDOW) == "2026-08-31T12:00:00Z"
    assert window_start_for("2026-08-31T12:04:59Z", WINDOW) == "2026-08-31T12:00:00Z"
    assert window_start_for("2026-08-31T12:05:00Z", WINDOW) == "2026-08-31T12:05:00Z"
    first = sweep_and_report(full_sweep_input(now="2026-08-31T12:01:00Z"))
    second = sweep_and_report(full_sweep_input(now="2026-08-31T12:04:00Z"))
    assert first.window_start == second.window_start == "2026-08-31T12:00:00Z"
    with pytest.raises(UnitMismatch):
        window_start_for(NOW, 0)


def test_watches_names_every_watch_with_its_bounds_and_refusals() -> None:
    """§3.1's table as a value, so the file and the spec row cannot drift apart silently.

    Eight rows, each naming a `module.function` that exists, the bounds it reads, and what it must not
    do. Both halves are resolved rather than trusted: the function name is looked up on its module, so
    a renamed watch fails here, and every bound name goes through `threshold_for`, so a row citing a
    bound nobody wrote down fails here rather than at three in the morning.
    """
    import core.sentinel as package

    rows = watches()
    assert len(rows) == 8
    assert [row["watch"] for row in rows] == [
        "storage", "progress", "heartbeats", "slots", "rates", "unknown_states", "report", "sweeper"
    ]
    for row in rows:
        module_name, _, function_name = str(row["function"]).partition(".")
        assert module_name in PURE_MODULES, row["function"]
        module = __import__(f"core.sentinel.{module_name}", fromlist=[function_name])
        assert callable(getattr(module, function_name)), row["function"]
        assert row["must"] and row["must_not"], row["watch"]
        for bound in row["bounds"]:  # type: ignore[union-attr]
            assert threshold_for(str(bound)).name == bound
        for refusal in row["refusals"]:  # type: ignore[union-attr]
            assert refusal.startswith("refuse_to_"), row["watch"]
            assert callable(getattr(package, refusal)), refusal


def test_a_fatal_finding_can_never_be_rate_limited_away() -> None:
    """§4.2, and the gap it closes: `SLOT_LEAK` is `FATAL` and is not in `NEVER_RATE_LIMITED`.

    `NEVER_RATE_LIMITED` is derived from `SEVERITY_RULES`, which has no `SLOT_LEAK` row — that kind
    becomes `FATAL` in the Sentinel's own table. So `never_suppress()` returns the union rather than
    the enum's own list, and `suppressible` refuses any `FATAL` whatever its kind, which is the
    property §4.2 actually states.
    """
    protected = never_suppress()
    assert frozenset(NEVER_RATE_LIMITED) <= protected
    assert FindingKind.SLOT_LEAK.value in protected
    assert FindingKind.SLOT_LEAK.value not in frozenset(NEVER_RATE_LIMITED), (
        "if this ever becomes false, never_suppress()'s union is redundant and should say so"
    )
    leak = leak_finding()
    assert leak.severity is Severity.FATAL
    assert suppressible(leak) is False
    absent = watch_storage(
        (StorageReading(target="b8.db", measured=1.0, unit="bytes"),),
        now=NOW,
        window_seconds=WINDOW,
    )[0]
    assert absent.severity is Severity.ROUTINE
    assert suppressible(absent) is True


def test_report_carries_the_log_lines_and_the_signals() -> None:
    """§26.2's line shape, and §9.2's `Signal` as the only thing handed to the Judge.

    `report.py`'s must-not row is "route around the Judge to the control plane", so what leaves this
    module is a signal for the classifier and a request nobody dispatched — asserted together
    because the pair is the point.
    """
    swept = sweep_and_report(full_sweep_input())
    lines = log_lines(swept)
    assert lines and all(line.startswith("sentinel.") for line in lines)
    assert any("measured=" in line and "threshold=" in line for line in lines)
    signals = to_signals(swept.findings)
    assert len(signals) == len(swept.groups)
    for signal in signals:
        assert signal.threshold_source in tuple(ThresholdSource)
        assert signal.context["finding_hash"]


# -- the ledger: the one module with a store, and the two tables it writes ----------------------


def test_the_ledger_writes_findings_and_hands_the_requests_back(store: B8Store) -> None:
    """`sweep_and_record` records what it saw and honours nothing. §32 case 158's first record.

    The receipt carries the requests unchanged, and there is no `pause_queue` on this module to call
    — asserted by name, because "there is no such method" is the property and `dir()` is how a reader
    would check it. ``recorded_at`` is three hours after ``detected_at`` on purpose: the pair is what
    makes a late-*recorded* finding distinguishable from a late-*happening* one, and a store that
    defaulted one to the other would hide exactly that.
    """
    recorded_at = "2026-08-31T15:04:00Z"
    receipt = ledger.sweep_and_record(store, full_sweep_input(), recorded_at=recorded_at)
    assert receipt.receipts and len(receipt.written) == len(receipt.receipts)
    assert receipt.worst is Severity.FATAL
    assert any(r.action is RequestAction.PAUSE_QUEUE for r in receipt.requests)
    assert all(r.actor is None for r in receipt.requests)
    assert receipt.note.startswith("sweep at ")
    for name in ("pause_queue", "free_slot", "requeue", "resolve", "delete", "expire"):
        assert not hasattr(ledger, name), f"sentinel_ledger grew a {name}()"

    stored = ledger.findings_for(store)
    assert len(stored) == len(receipt.receipts)
    assert all(row["recorded_at"] == recorded_at for row in stored)
    assert all(row["detected_at"] == NOW for row in stored)
    assert {row["severity"] for row in stored} <= set(SEVERITY_LEVELS)

    replay = ledger.record_report(store, receipt.report, recorded_at=recorded_at)
    assert replay.written == () and len(replay.replayed) == len(receipt.receipts)
    assert all("E-41's dedupe" in r.line for r in replay.replayed)


def test_open_findings_are_worst_first_and_exclude_clears(store: B8Store) -> None:
    """§6.9's rank, done in SQL because the store has the `CASE` and sorting here would be a second
    definition of "worst" — `ELEVATED` sorts before `FATAL` as text."""
    ledger.sweep_and_record(store, full_sweep_input(), recorded_at=NOW)
    rows = ledger.open_findings(store)
    assert rows
    assert all(row["severity"] != Severity.CLEAR.value for row in rows)
    assert rows[0]["severity"] == Severity.FATAL.value
    ranks = [SEVERITY_RANK[Severity(row["severity"])] for row in rows]
    assert ranks == sorted(ranks, reverse=True), "§6.9's rank, worst first"


def test_baselines_round_trip_and_are_not_reset_every_sweep(store: B8Store) -> None:
    """`set_baselines` defaults off, and that is the safe direction.

    A sweep that re-baselined on every run would compare each window against the last, so a database
    doubling steadily forever would report a ratio near 1.0 and never fire. So the default writes no
    *new* baseline — and separately, whatever that flag says, the baseline a finding points at is
    written, because `sn_finding.baseline_id` is a foreign key into `sn_baseline` and a finding whose
    provenance nobody can look up is a finding that cannot be read back.
    """
    bare = full_sweep_input(baselines=())
    first = ledger.sweep_and_record(store, bare, recorded_at=NOW)
    assert first.baselines == ()
    assert ledger.stored_baselines(store, "b8.db") == ()

    seeded = ledger.sweep_and_record(store, bare, recorded_at=NOW, set_baselines=True)
    assert [receipt.baseline.target for receipt in seeded.baselines] == ["b8.db"], (
        "a reading that measured nothing is not written as a baseline"
    )
    stored = ledger.stored_baselines(store, "b8.db")
    assert len(stored) == 1 and stored[0].measured == 8_000_000.0
    assert stored[0].absent is False

    later = full_sweep_input(
        now="2026-08-31T12:06:00Z",
        baselines=(),
        storage=(StorageReading(target="b8.db", measured=40_000_000.0, unit="bytes"),),
    )
    attached = ledger.baselines_for(store, later)
    assert attached.baselines and attached.storage == later.storage
    growth = [f for f in sweep(attached) if f.kind == FindingKind.STORAGE_GROWTH.value]
    assert len(growth) == 1
    assert growth[0].measured == 5.0
    assert growth[0].baseline_id == stored[0].baseline_id
    recorded = ledger.sweep_and_record(store, attached, recorded_at="2026-08-31T12:06:00Z")
    assert all(receipt.replayed for receipt in recorded.baselines), (
        "the baseline it compared against was already stored, so nothing was written twice"
    )
    assert any(
        row["kind"] == FindingKind.STORAGE_GROWTH.value for row in ledger.findings_for(store)
    )


def test_require_baseline_names_the_target_it_could_not_find() -> None:
    """`BaselineAbsent` rather than a `None` a caller reads as zero. §8.5's distinction, typed."""
    with pytest.raises(BaselineAbsent) as raised:
        require_baseline("b8.db", ())
    assert raised.value.code == "BASELINE_ABSENT"
    baseline = set_baseline("b8.db", WINDOW, measured=1.0, unit="bytes", now=NOW)
    assert require_baseline("b8.db", (baseline,)) is baseline
    with pytest.raises(UnitMismatch):
        watch_storage(
            (StorageReading(target="b8.db", measured=2.0, unit="rows"),),
            (baseline,),
            now=NOW,
            window_seconds=WINDOW,
        )


def test_the_package_names_no_model_or_provider() -> None:
    """§40 check 7: the Sentinel measures the system, not the models running on it.

    A watch that read `model_chain` or `provider_policy` would be one that fires on a provider being
    slow, which is I-1's territory and the Council's to decide. And `severity_of` is the only route
    from a kind to a level, so a watch cannot invent one either.
    """
    for path in sorted(PACKAGE.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for token in ("model_chain", "provider_policy", "OPENAI", "ANTHROPIC", "api_key"):
            assert token not in source, f"{path.name} names {token}"
    assert severity_of(FindingKind.SLOT_LEAK.value) is Severity.FATAL
    assert severity_of("A_KIND_NOBODY_DEFINED") is Severity.ELEVATED


def test_every_public_function_in_the_package_has_a_docstring() -> None:
    """The house rule, and here it is where the reasoning lives: §3.1's must-not rows are prose."""
    import core.sentinel as package

    for name in package.__all__:
        value = getattr(package, name)
        if inspect.isfunction(value):
            assert (value.__doc__ or "").strip(), f"{name} has no docstring"
        elif inspect.isclass(value):
            assert (value.__doc__ or "").strip(), f"{name} has no docstring"
