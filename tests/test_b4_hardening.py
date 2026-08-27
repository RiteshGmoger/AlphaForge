import sqlite3
import threading

import pytest

from core.entities import EntityStore
from core.entities.models import Hypothesis, ResearchProgram
from core.lessons.ledger import LessonsLedger
from core.queue import JobStore, WeightedRoundRobinScheduler, clear_handlers, register_handler

H = {"config_hash": "cfg", "rule_bundle_hash": "rules"}


def test_entity_parent_is_relationally_enforced(tmp_path):
    store = EntityStore(tmp_path / "entities.db")
    with pytest.raises(ValueError, match="parent entity does not exist"):
        store.save(Hypothesis(parent_id="missing", authored_by="human:r", hypothesis_text="x", **H))
    program = ResearchProgram(quarter_objective="q", **H)
    store.save(program)
    hypothesis = Hypothesis(parent_id=program.entity_id, authored_by="human:r", hypothesis_text="x", **H)
    store.save(hypothesis)
    connection = sqlite3.connect(str(tmp_path / "entities.db"))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM entities WHERE entity_id=?", (program.entity_id,))
    connection.close()


def test_entity_aggregate_save_is_atomic(tmp_path):
    store = EntityStore(tmp_path / "entities.db")
    program = ResearchProgram(quarter_objective="q", **H)
    bad = Hypothesis(parent_id="does-not-exist", authored_by="human:r", hypothesis_text="x", **H)
    with pytest.raises(ValueError):
        store.save_all([program, bad])
    assert store.get(program.entity_id) is None


def test_entity_tree_survives_restart_and_concurrent_roots(tmp_path):
    path = tmp_path / "entities.db"
    store = EntityStore(path)
    errors = []

    def create(index: int) -> None:
        try:
            local = EntityStore(path)
            program = ResearchProgram(quarter_objective=f"q-{index}", **H)
            local.save(program)
            local.save(Hypothesis(parent_id=program.entity_id, authored_by=f"human:{index}", hypothesis_text=f"idea-{index}", **H))
        except Exception as exc:  # collected so thread failures cannot disappear
            errors.append(exc)

    threads = [threading.Thread(target=create, args=(index,)) for index in range(8)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert errors == []
    reopened = EntityStore(path)
    assert len(reopened.list(ResearchProgram)) == 8
    assert len(reopened.list(Hypothesis)) == 8


def test_old_queue_schema_migrates_scope_columns(tmp_path):
    path = tmp_path / "queue.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, kind TEXT, payload_json TEXT, payload_hash TEXT, state TEXT, priority INTEGER, attempts INTEGER, max_attempts INTEGER, hypothesis_version_id TEXT, checkpoint_step INTEGER, checkpoint_data TEXT, result_json TEXT, created_at TEXT, leased_by TEXT, lease_expires_at TEXT, heartbeat_at TEXT, last_error TEXT, cancel_requested INTEGER)")
    connection.commit()
    connection.close()
    store = JobStore(path)
    columns = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(jobs)")}
    assert {"program_id", "family_id"} <= columns
    clear_handlers()
    register_handler("SCOUT_FIELDS", lambda payload, checkpoint, token: {"ok": True})
    job_id = store.enqueue(kind="SCOUT_FIELDS", payload={}, program_id="P", hypothesis_version_id="H", family_id="F")
    row = store.get(job_id)
    assert row["program_id"] == "P" and row["family_id"] == "F"


def test_queue_mutations_require_current_lease_owner(tmp_path):
    clear_handlers()
    register_handler("SCOUT_FIELDS", lambda payload, checkpoint, token: {"ok": True})
    store = JobStore(tmp_path / "queue.db")
    job_id = store.enqueue(kind="SCOUT_FIELDS", payload={}, hypothesis_version_id="H")
    store.claim(worker_id="owner", scheduler=WeightedRoundRobinScheduler())
    with pytest.raises(RuntimeError, match="lease ownership"):
        store.complete(job_id=job_id, worker_id="stale")
    with pytest.raises(RuntimeError, match="lease ownership"):
        store.save_checkpoint(job_id=job_id, step=1, data={}, worker_id="stale")
    assert store.get(job_id)["state"] == "LEASED"


def test_lessons_ledger_uses_wal_and_handles_concurrent_writes(tmp_path):
    path = tmp_path / "lessons.db"
    ledger = LessonsLedger(path)
    assert sqlite3.connect(path).execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"

    def write(index: int) -> None:
        ledger.record(
            deterministic_evidence=True, agent_name=f"agent-{index}", agent_version="1",
            model_identity=None, provider=None, evidence_packet_hash=None,
            what_it_claimed="x", what_was_true="y", who_caught_it="test",
            category="SCHEMA", severity="LOW", prompt_config_version=None,
        )

    threads = [threading.Thread(target=write, args=(index,)) for index in range(12)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert len(ledger.history()) == 12


def test_submit_batch_requires_quartermaster_contract(tmp_path):
    clear_handlers()
    register_handler("SUBMIT_BATCH", lambda payload, checkpoint, token: {"ok": True})
    store = JobStore(tmp_path / "queue.db")
    with pytest.raises(ValueError, match="requires a Quartermaster"):
        store.enqueue(kind="SUBMIT_BATCH", payload={}, hypothesis_version_id="H")


def test_hypothesis_cancellation_releases_unsubmitted_reservation(tmp_path):
    class FakeQuartermaster:
        def __init__(self): self.released = []
        def release(self, key, *, reason): self.released.append((key, reason))

    quartermaster = FakeQuartermaster()
    clear_handlers()
    register_handler("SUBMIT_BATCH", lambda payload, checkpoint, token: {"ok": True})
    store = JobStore(tmp_path / "queue.db")
    job_id = store.enqueue(
        kind="SUBMIT_BATCH", payload={"reservation_key": "reservation-1"},
        hypothesis_version_id="H", quartermaster=quartermaster,
    )
    assert store.cancel_hypothesis("H", quartermaster=quartermaster) == 1
    assert store.get(job_id)["state"] == "CANCELLED"
    assert quartermaster.released == [("reservation-1", "hypothesis cancelled before submission")]
