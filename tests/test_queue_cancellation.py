from core.queue import (
    Cancelled,
    CancellationToken,
    JobStore,
    QueueWorker,
    WeightedRoundRobinScheduler,
    clear_handlers,
    register_handler,
)


def _cancel_at_boundary_handler(payload, checkpoint, token):
    checkpoint.save(1, {"started": True})
    token.check()
    return {"should": "not-reach"}


def _ok_handler(payload, checkpoint, token):
    token.check()
    return {"ok": payload.get("id")}


def test_cancellation_token_raises_when_requested(tmp_path):
    clear_handlers()
    register_handler("SCOUT_FIELDS", _ok_handler)
    store = JobStore(tmp_path / "queue.db")
    job_id = store.enqueue(kind="SCOUT_FIELDS", payload={"id": 1}, hypothesis_version_id="H1")
    store.request_cancel(job_id)
    token = CancellationToken(store, job_id)
    assert token.requested() is True
    try:
        token.check()
    except Cancelled:
        pass
    else:
        raise AssertionError("expected Cancelled")


def test_worker_skips_pre_cancelled_job(tmp_path):
    clear_handlers()
    register_handler("SCOUT_FIELDS", _cancel_at_boundary_handler)
    store = JobStore(tmp_path / "queue.db")
    scheduler = WeightedRoundRobinScheduler()
    worker = QueueWorker(store, worker_id="w1", scheduler=scheduler)
    job_id = store.enqueue(kind="SCOUT_FIELDS", payload={"id": 2}, hypothesis_version_id="H2")
    store.request_cancel(job_id)

    result = worker.run_once()
    assert result is None
    assert store.get(job_id)["state"] == "CANCELLED"


def test_cancel_requested_on_leased_job_transitions_to_cancelled(tmp_path):
    clear_handlers()
    register_handler("SCOUT_FIELDS", _ok_handler)
    store = JobStore(tmp_path / "queue.db")
    scheduler = WeightedRoundRobinScheduler()
    job_id = store.enqueue(kind="SCOUT_FIELDS", payload={"id": 4}, hypothesis_version_id="H4")
    claimed = store.claim(worker_id="w1", scheduler=scheduler)
    assert claimed is not None
    store.request_cancel(job_id)
    assert store.cancel_if_requested(job_id=job_id, worker_id="w1") is True
    row = store.get(job_id)
    assert row["state"] == "CANCELLED"


def test_pause_queue_blocks_new_claims(tmp_path):
    clear_handlers()
    register_handler("SCOUT_FIELDS", _ok_handler)
    store = JobStore(tmp_path / "queue.db")
    scheduler = WeightedRoundRobinScheduler()
    store.enqueue(kind="SCOUT_FIELDS", payload={"id": 3}, hypothesis_version_id="H3")
    store.set_paused(True)

    claimed = store.claim(worker_id="w1", scheduler=scheduler)
    assert claimed is None
