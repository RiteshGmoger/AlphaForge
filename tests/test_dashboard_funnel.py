from core.dashboard import DashboardFilters, FunnelDataLayer
from core.cost_roi import CostROIDataset
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage
from evolution.alpha_quality_monitor import AlphaHealthStatus


def setup(tmp_path):
    storage = TrialRecordStorage(tmp_path / "memory.db")
    writer = MemoryBankWriter(storage)
    return storage, writer, FunnelDataLayer(MemoryBankQueryAPI(storage))


def trial(writer, expression, decision, region, defender=None):
    return writer.log_trial({"expression_text": expression, "final_decision": decision,
                             "region": region, "defender_verdict": defender})


def test_funnel_matches_filtered_query_and_preserves_states(tmp_path):
    storage, writer, layer = setup(tmp_path)
    trial(writer, "rank(close)", None, "USA")
    trial(writer, "rank(close)", "rejected", "USA")
    trial(writer, "rank(volume)", "kept", "EUR", {"probability_of_real": .8, "checks": []})
    trial(writer, "rank(open)", "submitted", "EUR")
    snapshot = layer.build(DashboardFilters(region="EUR"))
    assert snapshot.funnel["trials"] == 2
    assert snapshot.funnel["ideas"] == 2
    assert snapshot.funnel["survivors"] == 2
    assert snapshot.funnel["submitted"] == 1
    assert snapshot.acceptance_available is False
    assert snapshot.records[0]["defender"]["probability_of_real"] == .8
    storage.close()


def test_date_and_status_filters_are_consistent(tmp_path):
    storage, writer, layer = setup(tmp_path)
    trial(writer, "p", None, "USA")
    trial(writer, "a", "kept", "USA")
    trial(writer, "b", "rejected", "USA")
    snapshot = layer.build(DashboardFilters(status="kept"))
    assert snapshot.funnel["trials"] == 1
    assert snapshot.funnel["kept"] == 1
    assert snapshot.funnel["rejected"] == 0
    pending = layer.build(DashboardFilters(status="pending"))
    assert pending.funnel["trials"] == 1
    assert pending.records[0]["status"] == "pending"
    storage.close()


def test_query_failure_is_distinct_from_empty():
    class BrokenQuery:
        def query(self, **kwargs):
            raise OSError("database offline")
    snapshot = FunnelDataLayer(BrokenQuery()).build()
    assert snapshot.error.startswith("Memory Bank query failed:")
    assert snapshot.funnel == {}


def test_health_and_cost_are_read_only_and_persisted_data_is_displayed(tmp_path):
    storage, writer, _ = setup(tmp_path)
    trial_id = trial(writer, "rank(close)", "kept", "USA")
    before = len(storage.list_trial_ids())
    health = AlphaHealthStatus(trial_id, "healthy", False, .91, 12, True, "stable")
    layer = FunnelDataLayer(MemoryBankQueryAPI(storage), health_provider=lambda _: health)
    snapshot = layer.build()
    assert snapshot.health[trial_id]["health_score"] == .91
    assert snapshot.cost is not None
    assert len(storage.list_trial_ids()) == before
    storage.close()
