from datetime import datetime, timedelta, timezone
import threading

from core.queue import JobStore, WeightedRoundRobinScheduler, clear_handlers, register_handler


def _handler(payload, checkpoint, token):
    return {"ok": True, "payload": payload}


def _setup():
    clear_handlers()
    register_handler("SCOUT_FIELDS", _handler)


def test_claim_and_reclaim_expired_lease(tmp_path):
    _setup()
    store = JobStore(tmp_path / "queue.db")
    scheduler = WeightedRoundRobinScheduler()
    job_id = store.enqueue(
        kind="SCOUT_FIELDS",
        payload={"region": "USA"},
        hypothesis_version_id="H1",
    )

    claimed = store.claim(worker_id="w1", scheduler=scheduler, lease_ttl_seconds=60)
    assert claimed is not None and claimed["job_id"] == job_id
    assert store.get(job_id)["state"] == "LEASED"

    expired_now = datetime.now(timezone.utc) + timedelta(minutes=5)
    assert store.requeue_expired_leases(now=expired_now) == 1
    row = store.get(job_id)
    assert row["state"] == "QUEUED"
    assert row["leased_by"] is None


def test_heartbeat_extends_lease(tmp_path):
    _setup()
    store = JobStore(tmp_path / "queue.db")
    scheduler = WeightedRoundRobinScheduler()
    job_id = store.enqueue(
        kind="SCOUT_FIELDS",
        payload={"region": "EUR"},
        hypothesis_version_id="H2",
    )

    base = datetime.now(timezone.utc)
    claimed = store.claim(worker_id="w1", scheduler=scheduler, lease_ttl_seconds=60, now=base)
    assert claimed is not None
    first_expiry = store.get(job_id)["lease_expires_at"]

    advanced = base + timedelta(seconds=30)
    assert store.heartbeat(job_id=job_id, worker_id="w1", lease_ttl_seconds=120, now=advanced) is True
    second_expiry = store.get(job_id)["lease_expires_at"]
    assert second_expiry > first_expiry


def test_two_workers_never_claim_same_job(tmp_path):
    _setup()
    store = JobStore(tmp_path / "queue.db")
    scheduler = WeightedRoundRobinScheduler()
    job_id = store.enqueue(
        kind="SCOUT_FIELDS",
        payload={"region": "USA"},
        hypothesis_version_id="H1",
    )

    claimed_ids: list[str] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def _claim(worker_id: str) -> None:
        barrier.wait()
        row = store.claim(worker_id=worker_id, scheduler=scheduler, lease_ttl_seconds=120)
        if row is not None:
            with lock:
                claimed_ids.append(str(row["job_id"]))

    t1 = threading.Thread(target=_claim, args=("w1",), daemon=True)
    t2 = threading.Thread(target=_claim, args=("w2",), daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert claimed_ids == [job_id]
    assert store.get(job_id)["state"] == "LEASED"
