from datetime import datetime, timezone

import pytest

from core.digest.digest_generator import DigestGenerator
from core.scheduling import SimulationCandidate, SlotBudgetNegotiator
from core.simulation_counter import SimulationCounter
from core.sleep_mode import SleepMode, SleepModeStatus
from core.slot_manager import SlotManager
from memory_bank.query_api import MemoryBankQueryAPI
from rule_book.ingestion import ParsedRule
from rule_book.rule_engine import RuleBook
from storage.trial_record_storage import TrialRecordStorage

NOW = datetime(2026, 8, 20, 22, tzinfo=timezone.utc)


def build(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    book = RuleBook()
    book.ingest_parsed_rules([ParsedRule("safe", "overnight safe", "fixture", "1", NOW.isoformat())], now=NOW)
    book.classify_rule("safe", "hard", now=NOW)
    book.attach_checker("safe", lambda candidate: True)
    storage = TrialRecordStorage(str(tmp_path / "memory.db"))
    query = MemoryBankQueryAPI(storage=storage)
    scheduler = SlotBudgetNegotiator(SlotManager(2), SimulationCounter(str(tmp_path / "counter.db")))
    return SleepMode(rule_book=book, query_api=query, scheduler=scheduler, digest_generator=DigestGenerator(query), now=NOW), scheduler, storage


def items():
    return [SimulationCandidate("a", "rank(close)", "USA", .9), SimulationCandidate("b", "rank(volume)", "USA", .5)]


def test_live_execution_is_blocked(tmp_path):
    sleep, _, _ = build(tmp_path)
    with pytest.raises(PermissionError):
        sleep.run(items(), live=True)
    assert not sleep.readiness().live_allowed


def test_dry_run_has_no_submission_or_trial_side_effect(tmp_path):
    sleep, scheduler, storage = build(tmp_path)
    report = sleep.run(items())
    assert report.status == SleepModeStatus.COMPLETED_DRY_RUN
    assert report.scheduled_candidate_ids == ("a", "b")
    assert scheduler._active_ids == set()
    assert storage.list_trial_ids() == []
    assert "submit_simulation" in report.blocked_actions


def test_morning_digest_is_prepared(tmp_path):
    sleep, _, _ = build(tmp_path)
    report = sleep.run(items())
    assert report.digest["period_kind"] == "daily"


def test_same_inputs_and_clock_are_deterministic(tmp_path):
    first, _, _ = build(tmp_path / "one")
    second, _, _ = build(tmp_path / "two")
    assert first.run(items()).run_id == second.run(items()).run_id


def test_scheduler_failure_is_fail_closed(tmp_path):
    sleep, _, _ = build(tmp_path)
    sleep.scheduler = object()
    report = sleep.run(items())
    assert report.status == SleepModeStatus.FAILED_DRY_RUN
    assert not report.scheduled_candidate_ids
