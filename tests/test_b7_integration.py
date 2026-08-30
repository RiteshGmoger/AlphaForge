"""B7's documented end-to-end acceptance path, offline and deterministic."""

from core.contracts.dtos import QuotaCost, SimulationPath
from core.evidence.record_sets import RECORD_SET_COUNT
from core.simulation import jobs as job_kinds
from core.simulation.read_models import SimulationReadModels
from tests import test_simulation_jobs as job_support


def test_reserve_submit_poll_fanout_packets_and_read_models_end_to_end() -> None:
    """B7.md §14 case 53 and case 57 through real B7 collaborators.

    Only the credentialed B3 handle and platform GET gateway are scripted. Packing,
    journalling, polling, fan-out, ledger writes, record-set fetching, packet storage,
    and both DTO projections are the production implementations.
    """
    rig, parent_id = job_support.read_rig()
    try:
        assert rig.handle.reserved == [2]
        assert len(rig.handle.submitted) == 1
        assert rig.store.counts()["sim_submission_journal"] == 1

        poll = rig.jobs.poll_parent({"parent_id": parent_id})
        assert poll["terminal"] is True
        assert poll["child_count"] == 2

        fetch = rig.jobs.fetch_child(rig.queued(job_kinds.FETCH_CHILD)[0])
        assert fetch["tally"] == {"COMPLETE": 2}
        assert len(rig.ledger) == 2
        assert {row["ledger_row_key"] for row in rig.ledger} == {"c1", "c2"}

        packet_jobs = rig.queued(job_kinds.FETCH_RECORD_SETS)
        assert len(packet_jobs) == 2
        packet_ids = []
        for payload in packet_jobs:
            outcome = rig.jobs.fetch_record_sets(payload)
            assert outcome["stored"] is True
            assert outcome["availability"]["MISSING"] == RECORD_SET_COUNT
            packet_ids.append(outcome["packet_id"])

        counts = rig.store.counts()
        assert counts["sim_child"] == 2
        assert counts["ev_packet"] == 2
        assert counts["ev_record_set"] == 2 * RECORD_SET_COUNT
        assert len(rig.gateway.record_set_reads) == 2 * RECORD_SET_COUNT

        read_models = SimulationReadModels(rig.store)
        campaign = read_models.simulation_campaign("hv-1")
        assert campaign.state == "COMPLETE"
        assert campaign.child_count == 2
        assert campaign.simulation_path is SimulationPath.REMOTE_API
        assert campaign.quota_cost is QuotaCost.COUNTED
        assert campaign.promotion_eligible is True

        for packet_id in packet_ids:
            packet = read_models.evidence_packet(packet_id)
            assert packet.packet_hash
            assert packet.simulation_path is SimulationPath.REMOTE_API
            assert packet.quota_cost is QuotaCost.COUNTED
            assert packet.promotion_eligible is True
            assert len(packet.record_sets) == RECORD_SET_COUNT
    finally:
        rig.store.close()
