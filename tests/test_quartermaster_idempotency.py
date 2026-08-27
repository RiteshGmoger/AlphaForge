import json
import subprocess
import sys

from core.quartermaster import CacheHit, Quartermaster, Reservation, config_hash

from tests.test_quartermaster_reservation import config, quartermaster


def test_same_config_hits_cache_after_terminal_ids_recorded(tmp_path):
    qm = quartermaster(tmp_path)
    reserved = qm.reserve([config()])
    qm.record_simulation_result(reserved.key, alpha_ids=("alpha-1",), simulation_ids=("sim-1",))
    qm.release(reserved.key, reason="terminal result recorded")
    hit = qm.reserve([config()])
    assert isinstance(hit, CacheHit)
    assert hit.alpha_ids == ("alpha-1",)


def test_full_configuration_changes_identity(tmp_path):
    assert config_hash(config(decay=0)) != config_hash(config(decay=5))


def test_identity_is_stable_across_processes(tmp_path):
    payload = json.dumps(config(), sort_keys=True)
    command = "import json; from core.quartermaster import config_hash; print(config_hash(json.loads(%r)))" % payload
    first = subprocess.check_output([sys.executable, "-c", command], text=True).strip()
    second = subprocess.check_output([sys.executable, "-c", command], text=True).strip()
    assert first == second == config_hash(config())


def test_pending_duplicate_is_refused_and_visible(tmp_path):
    qm = quartermaster(tmp_path)
    reservation = qm.reserve([config()])
    duplicate = qm.reserve([config()])
    assert duplicate.code == "DUPLICATE_PENDING"
    connection = qm.store._connect()
    try:
        row = connection.execute("SELECT pending FROM qm_simulation_hash_cache WHERE reservation_key=?", (reservation.key,)).fetchone()
        assert row["pending"] == 1
    finally:
        connection.close()
