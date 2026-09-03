"""The Sentinel's caller: that something reads, that it writes findings, and that it cannot act.

`core/sentinel/` was complete and unreachable. `sweep()` took frozen values, `sweep_and_record`
wrote them to `sn_finding`, `runtime.status` projected that table into a screen — and no caller
sat between the two, so the table was permanently empty and "no findings" meant "nobody looked".
These tests are about that gap and the seam that closes it, in three groups:

* **reading** — one reading per database, every queue row rather than the in-flight ones, the one
  rate this process can measure, and the three watches it names as unmeasured instead of faking.
* **writing** — the handler records findings, defaults `set_baselines` off, and puts enum
  *values* in its result rather than Python reprs a screen would render verbatim.
* **not acting** — the bound capability is four read handles, the sweep's requests stay requests,
  and the kind is registered only when a caller asked to monitor.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from core.queue import job_kinds
from core.runtime import (
    DB_NAMES,
    KEY_COOLDOWN_KIND,
    OPTIONAL_KINDS,
    SWEEP_KIND,
    UNIMPLEMENTED_KINDS,
    UNMEASURED,
    Controller,
    WatchSources,
    build_runtime,
    gather,
    job_readings,
    pump,
    rate_readings,
    runtime_status,
    sentinel_sweep_handler,
    storage_readings,
    unknown_state_readings,
)
from core.sentinel.contracts import FindingKind, Severity

NOW = "2026-09-03T12:00:00+00:00"


@pytest.fixture(autouse=True)
def _clean_registry():
    """B4's registry is process-global; a sweep left bound would answer another test's worker."""
    job_kinds.clear_handlers()
    yield
    job_kinds.clear_handlers()


def _cool(store, *, scope: str, opened_at: str) -> None:
    """One `sec_backoff` row, through B8's own writer so the reason stays a closed status code."""
    store.open_backoff(
        scope=scope,
        attempt=1,
        delay_seconds=30.0,
        retry_after="2026-09-03T12:05:00+00:00",
        reason="HTTP429",
        opened_at=opened_at,
        updated_at=opened_at,
    )


# -- reading -------------------------------------------------------------------


def test_one_storage_reading_per_database_named_by_store_and_not_by_path(tmp_path):
    """Seven readings, targets `db:<name>`, and a file nothing has written measured as empty.

    The target is the store name because a baseline is `UNIQUE(target, window_start)`: keying it
    on an absolute path would start a fresh baseline the moment the same database is opened from
    a different root, and growth would be unobservable for a window. `0.0` and not `None` for a
    file that does not exist yet — a database nothing has written is measurably empty, whereas
    `None` is reserved for a measurement that failed.
    """
    runtime = build_runtime(root=tmp_path)
    readings = storage_readings(runtime.paths, observed_at=NOW)

    assert [reading.target for reading in readings] == [f"db:{name}" for name in DB_NAMES]
    assert all(reading.unit == "bytes" for reading in readings)
    assert all(reading.observed_at == NOW for reading in readings)
    assert all(reading.measured is not None and reading.measured >= 0.0 for reading in readings)
    assert all(reading.detail == "" for reading in readings)


def test_a_store_with_no_configured_path_reads_as_a_failed_measurement(tmp_path):
    """`None` with a reason, not a zero. An unmeasured store must not look like an empty one."""
    readings = storage_readings(SimpleNamespace(), observed_at=NOW)

    assert len(readings) == len(DB_NAMES)
    assert all(reading.measured is None for reading in readings)
    assert all(reading.detail == "no path configured for this store" for reading in readings)


def test_every_queue_row_is_read_including_the_ones_that_claim_to_be_finished(tmp_path):
    """Not filtered to `LEASED`/`RUNNING`, because D-1 means a state is not evidence.

    `complete()` never checks `rowcount`, so a `COMPLETED` row is not proof anybody finished the
    work. §8.5's stuck-job watch measures timestamps for that reason, and filtering by state here
    would hide precisely the row that lies about itself.
    """
    runtime = build_runtime(root=tmp_path)
    queued = runtime.queue.enqueue(
        kind="AUDIT_PROVENANCE",
        payload={"fields": [], "run_id": "R-1", "scope": "USA:TOP3000:EQUITY"},
        hypothesis_version_id="HV-1",
    )
    assert pump(runtime.worker(worker_id="w1"), max_steps=5).completed == 1

    readings = job_readings(runtime.queue)

    assert len(readings) == 1
    assert readings[0].job_id == queued
    assert runtime.queue.get(queued)["state"] == "COMPLETED"


def test_the_key_cooldown_rate_counts_rows_inside_the_window_and_no_others(tmp_path):
    """A count over a window, because `opened_at` is a real timestamp on a real row.

    This is the one rate this process can honestly measure. The window is floored from ``now``, so
    a row opened at 12:01:30 is inside `[12:00:00, 12:05:00)` and one from 11:40 is not — a total
    with no time on it could not tell those apart, which is why the other two rates are unmeasured
    rather than divided by a window nobody measured them over.

    `remaining` stays `None` — a cooldown pool has no quota figure, and `seconds_to_exhaustion`
    returning `None` is what stops the quota watch inventing a projection out of a number that was
    never a capacity.
    """
    runtime = build_runtime(root=tmp_path)
    _cool(runtime.b8, scope="gateway-a", opened_at="2026-09-03T12:01:30+00:00")
    _cool(runtime.b8, scope="gateway-b", opened_at="2026-09-03T11:40:00+00:00")

    readings = rate_readings(runtime.b8, now="2026-09-03T12:04:00+00:00", window_seconds=300)

    assert len(readings) == 1
    reading = readings[0]
    assert (reading.target, reading.kind, reading.unit) == (
        "sec_backoff", KEY_COOLDOWN_KIND, "cooldowns",
    )
    assert reading.count == 1.0
    assert reading.window_seconds == 300
    assert reading.remaining is None
    assert KEY_COOLDOWN_KIND == FindingKind.KEY_COOLED_DOWN.value


def test_an_unreadable_backoff_table_yields_no_rate_rather_than_a_zero(tmp_path):
    """A store that raises is a read that failed, and a failed read is not a measured zero."""

    class Broken:
        def backoffs(self):
            raise RuntimeError("table is gone")

    assert rate_readings(Broken(), now=NOW, window_seconds=300) == ()


def test_open_quarantines_are_read_as_values_and_not_resolved(tmp_path):
    """B7's unresolved external outcomes, counted and aged. Nothing here writes to that table."""
    runtime = build_runtime(root=tmp_path)

    assert unknown_state_readings(runtime.simulations) == ()


def test_gather_names_the_three_watches_this_process_cannot_measure(tmp_path):
    """`unmeasured` is the field that keeps the screen honest.

    A `SweepInput` alone cannot distinguish a watch that found nothing from a watch that was
    handed nothing, and the sweep is deliberately unable to tell. So the gap travels beside the
    input. Two rates have no source in B4's schema and the slot watch has no second opinion to
    disagree with, and each says which.
    """
    runtime = build_runtime(root=tmp_path)
    readings = gather(WatchSources.of(runtime), now=NOW)

    assert set(UNMEASURED) == {"RETRY_STORM", "LEASE_CHURN", "slots"}
    assert len(readings.unmeasured) == 3
    for name, reason in UNMEASURED.items():
        assert any(entry.startswith(f"{name}: ") and reason in entry
                   for entry in readings.unmeasured)
    assert readings.input.slots == ()
    assert readings.notes == ()


def test_gather_floors_the_window_so_one_sweep_shares_one_window_start(tmp_path):
    """`UNIQUE(finding_hash, window_start)` dedupes a sweep against itself, not against 12:00:01."""
    runtime = build_runtime(root=tmp_path)
    first = gather(WatchSources.of(runtime), now="2026-09-03T12:04:59+00:00")
    second = gather(WatchSources.of(runtime), now="2026-09-03T12:00:01+00:00")

    assert first.input.window_start == second.input.window_start
    assert first.input.window_seconds == 300


def test_a_queue_that_cannot_report_its_pause_state_becomes_a_note_not_a_crash(tmp_path):
    """E-42 wants the queue's state known, and an unknown state is recorded as unknown."""
    runtime = build_runtime(root=tmp_path)

    class Unreadable:
        def is_paused(self):
            raise RuntimeError("no such column")

        def list_jobs(self):
            return []

    readings = gather(
        SimpleNamespace(
            paths=runtime.paths,
            queue=Unreadable(),
            simulations=runtime.simulations,
            b8=runtime.b8,
        ),
        now=NOW,
    )

    assert readings.input.queue_paused is False
    assert readings.notes == ("queue pause state unread: RuntimeError",)


# -- writing -------------------------------------------------------------------


def test_the_handler_records_findings_where_the_status_projection_reads_them(tmp_path):
    """The gap this module exists for: a written finding that the existing reader can see.

    `runtime_status` projects `FINDING_FIELDS` out of `B8Store.open_findings`, and before there
    was a caller that projection was permanently empty. One sweep of a fresh install produces
    `BASELINE_ABSENT` for every storage target — the `ROUTINE` finding that asks for a baseline —
    which is exactly the signal a system that has never been watched should give.
    """
    runtime = build_runtime(root=tmp_path)
    result = sentinel_sweep_handler(sources=WatchSources.of(runtime), now=NOW)

    assert result["kind"] == SWEEP_KIND
    assert result["swept_at"] == NOW
    assert result["finding_count"] >= 1
    assert result["new_findings"] >= 1

    written = runtime.b8.open_findings()
    assert written
    status = runtime_status(runtime=runtime)
    assert len(status.open_findings) == len(written)
    assert status.open_findings[0]["kind"]
    assert status.read_errors == ()


def test_set_baselines_is_off_unless_the_caller_asks(tmp_path):
    """A sweep that re-baselined every run would compare each window against the last one.

    A database doubling steadily forever would then report a ratio near 1.0 and never fire. The
    first sweep of a fresh install wants one baseline pass — that is what `BASELINE_ABSENT` is
    asking for — so it is a deliberate payload key rather than a heuristic.
    """
    runtime = build_runtime(root=tmp_path)

    off = sentinel_sweep_handler(sources=WatchSources.of(runtime), now=NOW)
    assert off["baselines"] == 0
    assert runtime.b8.baselines("db:queue") == []

    on = sentinel_sweep_handler({"set_baselines": True}, sources=WatchSources.of(runtime), now=NOW)
    assert on["baselines"] >= 1
    assert runtime.b8.baselines("db:queue")


def test_a_replayed_sweep_writes_no_second_copy_of_the_same_finding(tmp_path):
    """`UNIQUE(finding_hash, window_start)` again, from the caller's side.

    A sweep is retryable — `enqueue` gives it three attempts — so replay is a real path and not a
    hypothetical. The second run inside the same window reports its findings as replayed rather
    than writing them twice, which is what makes a retry safe.
    """
    runtime = build_runtime(root=tmp_path)
    first = sentinel_sweep_handler(sources=WatchSources.of(runtime), now=NOW)
    second = sentinel_sweep_handler(sources=WatchSources.of(runtime), now=NOW)

    assert second["new_findings"] == 0
    assert second["replayed_findings"] == first["new_findings"]
    assert len(runtime.b8.open_findings()) == len(
        {(row["finding_hash"], row["window_start"]) for row in runtime.b8.open_findings()}
    )


def test_the_result_carries_enum_values_and_never_a_python_repr(tmp_path):
    """`str(Severity.CLEAR)` is `"Severity.CLEAR"` — a repr a screen would render verbatim.

    The result of a job is JSON in `jobs.result_json` and a GUI reads it as-is, so every enum in
    it is spelled `.value`. This asserts the whole document rather than the fields I remembered.
    """
    runtime = build_runtime(root=tmp_path)
    result = sentinel_sweep_handler(sources=WatchSources.of(runtime), now=NOW)

    document = json.dumps(result)
    assert "Severity." not in document
    assert "RequestAction." not in document
    assert "FindingKind." not in document
    assert result["worst_severity"] in {member.value for member in Severity}
    for request in result["requests"]:
        assert set(request) == {"action", "target", "severity", "redundant", "reason"}
        assert request["severity"] in {member.value for member in Severity}
        assert isinstance(request["redundant"], bool)


def test_the_handler_refuses_when_it_was_given_no_stores_to_read(tmp_path):
    """The sweep holds none by design, `enqueue` JSON-dumps the payload, so the reader is bound.

    There is no `payload.get("sources")` fallback to fall back to — a live store cannot travel in
    a JSON payload, and an unreachable branch documented as unreachable is worse than no branch.
    """
    with pytest.raises(ValueError, match="requires the stores to read"):
        sentinel_sweep_handler({"window_seconds": 300})


def test_a_cancelled_token_stops_the_sweep_before_it_writes(tmp_path):
    """`token.check()` is called after reading and before recording, so a cancel loses no work."""
    runtime = build_runtime(root=tmp_path)

    class Cancelled:
        def check(self):
            raise RuntimeError("cancel requested")

    with pytest.raises(RuntimeError, match="cancel requested"):
        sentinel_sweep_handler(None, None, Cancelled(), sources=WatchSources.of(runtime), now=NOW)

    assert runtime.b8.open_findings() == []


# -- not acting ----------------------------------------------------------------


def test_the_bound_capability_is_four_read_handles_and_nothing_that_spends(tmp_path):
    """`Runtime` carries a Quartermaster, a budget gate and B7's submitter. This does not.

    A sweep that held those could reserve trials, POST a simulation and consume quota — while
    being the thing that reports on all three. The narrowing is the guarantee, so it is asserted
    on the object rather than trusted to the docstring above it.
    """
    runtime = build_runtime(root=tmp_path)
    sources = WatchSources.of(runtime)

    assert set(vars(sources)) == {"paths", "queue", "simulations", "b8"}
    for forbidden in ("quartermaster", "budget", "jobs", "funnel", "entities", "attempts"):
        assert not hasattr(sources, forbidden)
    with pytest.raises(Exception):
        sources.b8 = runtime.b8  # frozen: composition happens once


def test_the_sweep_kind_stays_refused_until_a_caller_asks_to_monitor(tmp_path):
    """Default off, and the default is the honest refusal the other eight kinds get.

    Registering the kind is what makes `ensure_enqueuable` accept a sweep, and a sweep writes on
    the next queue turn. A builder documented as *"nothing here runs"* should not hand that to a
    caller who only wanted a store to read from.
    """
    runtime = build_runtime(root=tmp_path)

    assert SWEEP_KIND in UNIMPLEMENTED_KINDS
    assert OPTIONAL_KINDS == (SWEEP_KIND,)
    assert SWEEP_KIND in runtime.report.unhandled
    assert not job_kinds.has_handler(SWEEP_KIND)
    with pytest.raises(Exception):
        job_kinds.ensure_enqueuable(SWEEP_KIND)


def test_a_monitoring_process_registers_the_kind_without_the_request_budget(tmp_path):
    """`requires_quartermaster=False`, stated at the seam rather than left to a default.

    A sweep reads local files and local tables and reaches no platform endpoint. Saying so where
    the handler is bound is what stops a later author routing a monitor through the request budget
    the simulations need.
    """
    runtime = build_runtime(root=tmp_path, sweeps=True)

    assert job_kinds.has_handler(SWEEP_KIND)
    assert job_kinds.requires_quartermaster(SWEEP_KIND) is False
    assert SWEEP_KIND in runtime.report.registered
    assert SWEEP_KIND not in runtime.report.unhandled
    assert SWEEP_KIND not in runtime.report.quartermaster_kinds
    job_kinds.ensure_enqueuable(SWEEP_KIND)


def test_a_sweep_enqueued_through_b4_is_drained_by_the_real_worker(tmp_path):
    """The whole seam, once, with nothing doubled: enqueue, claim, sweep, record, complete.

    This is the test that would have caught the original gap. It uses the real registry, a real
    `QueueWorker`, a real `B8Store`, and asserts the stored row — so a handler that returned a
    plausible dictionary without writing anything would fail on `open_findings`.
    """
    runtime = build_runtime(root=tmp_path, sweeps=True)
    job_id = runtime.queue.enqueue(
        kind=SWEEP_KIND, payload={"window_seconds": 300}, hypothesis_version_id=None
    )

    report = pump(runtime.worker(worker_id="sentinel-1"), max_steps=5)

    assert report.stopped_because == "IDLE"
    assert (report.steps, report.completed) == (1, 1)
    assert report.clean is True
    row = runtime.queue.get(job_id)
    assert row["state"] == "COMPLETED"
    result = json.loads(row["result_json"])
    assert result["kind"] == SWEEP_KIND
    assert result["finding_count"] >= 1
    assert result["unmeasured"] and len(result["unmeasured"]) == 3
    assert runtime.b8.open_findings()


def test_the_controller_enqueues_one_sweep_per_round_only_where_one_can_run(tmp_path):
    """The caller side of the same switch, and it reads the registry rather than a second flag.

    Two switches for one capability can disagree; `has_handler` cannot disagree with itself. With
    sweeps off the round is byte-for-byte what it was — no row, no event — and with them on the
    round's own pump is what drains the sweep, so nothing is left `QUEUED` by a round that ended.
    """
    runtime = build_runtime(root=tmp_path)
    events: list[str] = []
    controller = SimpleNamespace(
        runtime=runtime,
        intake=SimpleNamespace(
            hypothesis_version_id="HV-1", program_id="P-1", family_id="F-1"
        ),
        _emit=lambda name, payload=None: events.append(name),
    )

    assert Controller._sweep(controller, round_index=0) is None
    assert events == []
    assert runtime.queue.list_jobs() == []

    watching = build_runtime(root=tmp_path, sweeps=True)
    controller.runtime = watching
    job_id = Controller._sweep(controller, round_index=0)

    assert job_id and events == ["SWEEP_ENQUEUED"]
    rows = watching.queue.list_jobs()
    assert [row["kind"] for row in rows] == [SWEEP_KIND]
    assert rows[0]["state"] == "QUEUED"
    assert json.loads(rows[0]["payload_json"]) == {"window_seconds": 300}


def test_both_surfaces_ask_to_monitor_and_a_dry_run_deliberately_does_not(tmp_path):
    """The two production entry points, and the one that is right to decline.

    The GUI's worker and a real CLI run each own a queue pump, so each asks for the capability.
    `--dry-run` prints the declaration and stops without turning a pump — a sweep registered there
    could never run, and a bound handler nothing calls is the defect this seam exists to remove,
    so declining is the same rule rather than an exception to it. `--no-sweeps` is the opt-out for
    a real run that wants nothing in the round but the research.
    """
    from core.runtime import __main__ as cli

    # The panel reaches its runtime with `from ...core.runtime import …`, so it resolves only as
    # `generation_two.gui.components.research_panel` — the name `gui/run_gui.py` loads. Importing
    # it under any other name fails on the first import *inside* the run, which `_drive` catches,
    # and the test would then pass while proving nothing.
    workspace = str(Path(__file__).resolve().parents[2])
    if workspace not in sys.path:
        sys.path.insert(0, workspace)
    from generation_two.gui.components.research_panel import ResearchRun, RunFields

    parser = cli.build_parser()
    assert parser.parse_args(["--research", "x", "--author", "A"]).no_sweeps is False
    assert parser.parse_args(["--research", "x", "--author", "A", "--no-sweeps"]).no_sweeps is True

    seen: list[Mapping[str, Any]] = []

    def booter(**options):
        seen.append(dict(options))
        raise RuntimeError("stop here; the flag is what is under test")

    run = ResearchRun(schedule=lambda action: action(), booter=booter)
    run.start(
        RunFields(
            hypothesis="post-earnings drift reverses",
            author="Ritesh G. Moger",
            expression="rank(close - open)",
            region="USA",
            universe="TOP3000",
        )
    )
    thread = run._thread
    assert thread is not None, "start() reported a thread but none was recorded"
    thread.join(30.0)
    assert not thread.is_alive()

    assert seen and seen[0]["sweeps"] is True
    # The booter raised on purpose, so the run ends `REFUSED` with the message attached rather
    # than as a dead thread — which is also the panel's contract for a boot that genuinely fails.
    assert run.state == "REFUSED"
    assert "the flag is what is under test" in run.error


def test_a_sweep_result_asks_and_the_caller_is_given_no_way_to_obey(tmp_path):
    """Checklist item 49: the Sentinel detects, it never acts.

    The requests travel as data. Nothing in the handler's return value is callable, nothing in
    `WatchSources` can pause a queue or release a slot, and `refuse_to_act` stays reachable and
    uncalled so a later author has somewhere to raise instead of inventing a repair path.
    """
    from core.sentinel.sweeper import refuse_to_act

    runtime = build_runtime(root=tmp_path)
    result = sentinel_sweep_handler(sources=WatchSources.of(runtime), now=NOW)

    assert all(not callable(value) for value in result.values())
    assert not hasattr(WatchSources.of(runtime).queue, "release_slot")
    with pytest.raises(Exception):
        refuse_to_act("PAUSE_QUEUE")
