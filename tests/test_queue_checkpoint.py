from core.queue import JobStore, JobCheckpoint, WeightedRoundRobinScheduler, clear_handlers, register_handler


def _handler(payload, checkpoint, token):
    step, partial = checkpoint.resume()
    if step == 0:
        checkpoint.save(1, {"stage": "fetched", "payload": payload})
        step, partial = checkpoint.resume()
    return {"done": True, "step": step, "partial": partial}


def test_checkpoint_persists_and_resumes(tmp_path):
    clear_handlers()
    register_handler("SCOUT_FIELDS", _handler)
    store = JobStore(tmp_path / "queue.db")
    scheduler = WeightedRoundRobinScheduler()

    job_id = store.enqueue(
        kind="SCOUT_FIELDS",
        payload={"field": "close"},
        hypothesis_version_id="H1",
    )
    claimed = store.claim(worker_id="w1", scheduler=scheduler)
    assert claimed is not None

    cp = JobCheckpoint(store=store, job_id=job_id, worker_id="w1")
    cp.save(4, {"progress": "step4"})
    step, partial = cp.resume()
    assert step == 4
    assert partial == {"progress": "step4"}
    assert store.get(job_id)["state"] == "RUNNING"

