"""The bounded pump: it drains B4's queue, and it always says why it stopped.

These tests exist because the pump is the one place in the runtime layer where an
unbounded loop would be easy to write and invisible once written. Every test here is
either "it stops" or "it counts honestly".
"""

from __future__ import annotations

import pytest

from core.queue.job_kinds import clear_handlers, register_handler
from core.queue.job_store import JobStore
from core.queue.worker import QueueWorker
from core.runtime.pump import STOP_REASONS, PumpReport, pump

KIND = "SCOUT_FIELDS"


def _ok(payload=None, checkpoint=None, token=None):
    return {"ok": True}


def _boom(payload=None, checkpoint=None, token=None):
    raise RuntimeError("handler exploded with sk-secret-in-the-message")


def _rig(tmp_path, handler=_ok, *, name="queue.db", worker_id="w1"):
    clear_handlers()
    register_handler(KIND, handler)
    store = JobStore(tmp_path / name)
    return store, QueueWorker(store, worker_id=worker_id)


def _fill(store, count, *, kind=KIND):
    return [
        store.enqueue(kind=kind, payload={"n": index}, hypothesis_version_id="HV-1")
        for index in range(count)
    ]


def test_max_steps_must_be_positive_because_there_is_no_unbounded_pump(tmp_path):
    store, worker = _rig(tmp_path)
    for bad in (0, -1, True):
        with pytest.raises(ValueError, match="max_steps"):
            pump(worker, max_steps=bad)


def test_deadline_and_idle_sleep_reject_impossible_values(tmp_path):
    store, worker = _rig(tmp_path)
    with pytest.raises(ValueError, match="deadline_seconds"):
        pump(worker, max_steps=1, deadline_seconds=0)
    with pytest.raises(ValueError, match="idle_sleep_seconds"):
        pump(worker, max_steps=1, idle_sleep_seconds=-1.0)


def test_an_empty_queue_stops_immediately_and_reports_idle(tmp_path):
    store, worker = _rig(tmp_path)
    report = pump(worker, max_steps=10)
    assert report.stopped_because == "IDLE"
    assert report.steps == 0
    assert report.drained is True
    assert report.clean is True


def test_the_queue_turns_which_is_the_whole_point(tmp_path):
    store, worker = _rig(tmp_path)
    job_ids = _fill(store, 3)
    report = pump(worker, max_steps=10)
    assert report.stopped_because == "IDLE"
    assert report.steps == 3
    assert report.completed == 3
    assert report.kinds == (KIND, KIND, KIND)
    assert report.clean is True
    assert [store.get(job_id)["state"] for job_id in job_ids] == ["COMPLETED"] * 3


def test_max_steps_bounds_the_run_and_leaves_the_rest_queued(tmp_path):
    store, worker = _rig(tmp_path)
    _fill(store, 5)
    report = pump(worker, max_steps=2)
    assert report.stopped_because == "MAX_STEPS"
    assert report.steps == 2
    assert report.drained is False
    assert len(store.list_jobs(state="QUEUED")) == 3


def test_the_deadline_is_checked_before_each_claim_on_a_monotonic_clock(tmp_path):
    store, worker = _rig(tmp_path)
    _fill(store, 5)
    ticks = iter([0.0, 0.0, 0.5, 1.0, 9.0, 9.0, 9.0])
    report = pump(
        worker,
        max_steps=50,
        deadline_seconds=2.0,
        monotonic=lambda: next(ticks),
    )
    assert report.stopped_because == "DEADLINE"
    assert report.steps < 5
    assert store.list_jobs(state="QUEUED")


def test_a_cancellation_predicate_stops_the_pump_between_jobs(tmp_path):
    store, worker = _rig(tmp_path)
    _fill(store, 4)
    seen: list[int] = []

    def cancelled() -> bool:
        seen.append(1)
        return len(seen) > 2

    report = pump(worker, max_steps=50, cancelled=cancelled)
    assert report.stopped_because == "CANCELLED"
    assert report.steps == 2


def test_b4s_global_pause_stops_the_pump_rather_than_spinning_on_refused_claims(tmp_path):
    store, worker = _rig(tmp_path)
    _fill(store, 2)
    store.set_paused(True)
    report = pump(worker, max_steps=10)
    assert report.stopped_because == "PAUSED"
    assert report.steps == 0


def test_a_failing_handler_is_counted_and_the_run_continues(tmp_path):
    """`run_once` isolates the exception; the pump must not turn it into a stopped run.

    Three jobs and nine steps, because `JobStore.fail` writes `QUEUED` while attempts remain
    and `DEAD_LETTER` only once they are spent. That is the number worth knowing: a handler
    that always raises costs `max_attempts` steps per job, so a step budget sized for the
    happy path is a third of what a failing run needs. Six retries and three dead letters
    are all accounted — a retried attempt is a failed attempt, not an unobserved one.
    """
    store, worker = _rig(tmp_path, _boom)
    _fill(store, 3)
    report = pump(worker, max_steps=20)
    assert report.steps == 9
    assert report.retried == 6
    assert report.dead_lettered == 3
    assert report.completed == 0
    assert report.accounted is True
    assert report.clean is False
    assert report.stopped_because == "IDLE"
    assert len(store.list_jobs(state="DEAD_LETTER")) == 3


def test_a_handler_exception_message_never_reaches_the_report(tmp_path):
    """I7: the message is where a credential ends up, so B4 stores the type only."""
    store, worker = _rig(tmp_path, _boom)
    job_ids = _fill(store, 1)
    report = pump(worker, max_steps=5)
    assert "sk-secret-in-the-message" not in repr(report)
    assert "sk-secret-in-the-message" not in repr(report.to_dict())
    assert store.get(job_ids[0])["last_error"] == "RuntimeError"


def test_repeated_failures_reach_dead_letter_and_are_counted_separately(tmp_path):
    store, worker = _rig(tmp_path, _boom)
    job_id = store.enqueue(
        kind=KIND, payload={"n": 0}, hypothesis_version_id="HV-1", max_attempts=1
    )
    report = pump(worker, max_steps=10)
    assert store.get(job_id)["state"] == "DEAD_LETTER"
    assert report.dead_lettered + report.failed == 1
    assert report.clean is False


def test_reclaim_returns_a_killed_workers_job_to_the_queue(tmp_path):
    """The recovery path for a worker killed mid-job: nothing else requeues an expired lease."""
    from datetime import datetime, timedelta, timezone

    store, worker = _rig(tmp_path)
    job_id = _fill(store, 1)[0]
    claimed = store.claim(worker_id="dead-worker", scheduler=worker.scheduler)
    assert claimed is not None
    assert store.get(job_id)["state"] in {"LEASED", "RUNNING"}

    later = datetime.now(timezone.utc) + timedelta(seconds=99999)
    report = pump(worker, max_steps=5, reclaim=False)
    assert report.steps == 0  # still leased by the dead worker

    store.requeue_expired_leases(now=later)
    report = pump(worker, max_steps=5)
    assert report.completed == 1
    assert store.get(job_id)["state"] == "COMPLETED"


def test_reclaim_runs_once_at_entry_and_is_reported(tmp_path):
    store, worker = _rig(tmp_path)
    report = pump(worker, max_steps=1)
    assert report.requeued_leases == 0
    assert pump(worker, max_steps=1, reclaim=False).requeued_leases == 0


def test_stop_when_idle_false_keeps_going_and_sleeps_instead_of_busy_waiting(tmp_path):
    store, worker = _rig(tmp_path)
    slept: list[float] = []
    report = pump(
        worker,
        max_steps=4,
        stop_when_idle=False,
        sleep=slept.append,
        idle_sleep_seconds=0.01,
    )
    assert report.stopped_because == "MAX_STEPS"
    assert report.steps == 0
    assert slept == [0.01] * 4


def test_stop_when_idle_false_still_honours_the_deadline(tmp_path):
    store, worker = _rig(tmp_path)
    ticks = iter([0.0, 0.0, 0.0, 5.0, 5.0])
    report = pump(
        worker,
        max_steps=100,
        stop_when_idle=False,
        deadline_seconds=1.0,
        monotonic=lambda: next(ticks),
        sleep=lambda _: None,
    )
    assert report.stopped_because == "DEADLINE"


def test_every_stop_reason_is_declared_and_the_report_serialises(tmp_path):
    store, worker = _rig(tmp_path)
    _fill(store, 1)
    report = pump(worker, max_steps=3)
    assert report.stopped_because in STOP_REASONS
    payload = report.to_dict()
    assert set(payload) == {
        "steps",
        "completed",
        "retried",
        "failed",
        "dead_lettered",
        "cancelled",
        "unaccounted",
        "kinds",
        "requeued_leases",
        "stopped_because",
        "elapsed_seconds",
    }
    import json

    assert json.loads(json.dumps(payload))["stopped_because"] in STOP_REASONS


def test_an_empty_report_is_not_falsey_because_a_quiet_pump_is_not_a_failure():
    empty = PumpReport()
    assert empty.clean is True
    assert empty.drained is True
    assert empty.accounted is True
    assert bool(empty) is True


def test_every_step_lands_in_exactly_one_bucket_on_a_mixed_run(tmp_path):
    """The accounting invariant, on a run with both outcomes in it.

    A report whose counters do not sum to `steps` has silently lost an observation, which is
    the failure the repository's gates exist to catch — a miscounting reporter reads green
    while measuring nothing.
    """
    calls = {"n": 0}

    def flaky(payload=None, checkpoint=None, token=None):
        calls["n"] += 1
        if calls["n"] % 2:
            raise RuntimeError("odd attempt fails")
        return {"ok": True}

    store, worker = _rig(tmp_path, flaky)
    _fill(store, 4)
    report = pump(worker, max_steps=40)
    assert report.accounted is True
    assert report.steps == report.completed + report.retried + report.dead_lettered
    assert report.completed > 0
    assert report.retried > 0
    assert report.unaccounted == 0
    assert report.clean is False
