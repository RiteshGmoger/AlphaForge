import pytest

from core.queue import (
    JobStore,
    QueueWorker,
    WeightedRoundRobinScheduler,
    clear_handlers,
    register_handler,
)


def _always_fail(payload, checkpoint, token):
    raise RuntimeError("boom")


def test_enqueue_refuses_job_kind_without_handler(tmp_path):
    clear_handlers()
    store = JobStore(tmp_path / "queue.db")

    with pytest.raises(ValueError, match="has no registered handler"):
        store.enqueue(
            kind="SCOUT_FIELDS",
            payload={"field": "close"},
            hypothesis_version_id="H1",
        )


def test_job_moves_to_dead_letter_after_max_attempts(tmp_path):
    clear_handlers()
    register_handler("SCOUT_FIELDS", _always_fail)
    store = JobStore(tmp_path / "queue.db")
    worker = QueueWorker(store, worker_id="w1", scheduler=WeightedRoundRobinScheduler())
    job_id = store.enqueue(
        kind="SCOUT_FIELDS",
        payload={"field": "open"},
        hypothesis_version_id="H2",
        max_attempts=2,
    )

    worker.run_once()
    assert store.get(job_id)["state"] == "QUEUED"
    worker.run_once()
    row = store.get(job_id)
    assert row["state"] == "DEAD_LETTER"
    assert int(row["attempts"]) == 2

