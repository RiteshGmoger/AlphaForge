from datetime import datetime, timezone

from core.alerts import AlertConfig, AlertSystem
from core.defender import DefenderVerdict
from core.scheduling import ScheduleResult, SimulationCandidate
from data_fetcher.dataset_drift_watchdog import DriftFinding, DriftReport
from ollama.ollama_health import get_model_names_from_ollama
from rule_book.rule_engine import RuleVerdict


NOW = datetime(2026, 8, 18, tzinfo=timezone.utc)


def test_all_real_source_categories_and_deduplication():
    system = AlertSystem(AlertConfig(.8, 500))
    defender = DefenderVerdict("trial-1", .9, "strong", None, (), timestamp=NOW.isoformat())
    rule = RuleVerdict("RULE-1", 2, "hard", "fail", "invalid neutralization", NOW.isoformat())
    schedule = ScheduleResult((), (), 1, 1, 100, "low")
    report = DriftReport("cache", "USA", "TOP3000", 1, NOW.isoformat(), 1, 10, (DriftFinding("FIELD_REMOVED", "critical", "USA", "TOP3000", 1, "ds", "field", None, "x", None, NOW.isoformat(), "field removed"),), (), True, True)
    health = {"provider": "ollama", "status": "outage", "reason": "connection refused"}
    events = system.evaluate(defender=defender, rule_verdicts=[rule], schedule=schedule, provider_health=health, drift_reports=[report], now=NOW)
    assert {event.alert_type for event in events} == {"strong_candidate", "rule_violation", "quota_near_limit", "provider_outage", "dataset_drift"}
    repeated = system.evaluate(defender=defender, rule_verdicts=[rule], schedule=schedule, provider_health=health, drift_reports=[report], now=NOW)
    assert repeated == ()
    assert len({event.event_id for event in events}) == len(events)


def test_below_threshold_healthy_and_stale_only_are_not_alerts():
    system = AlertSystem(AlertConfig(.8, 500))
    stale = DriftReport("cache", "USA", "TOP3000", 1, NOW.isoformat(), 20, 10, (DriftFinding("CACHE_STALE", "warning", "USA", "TOP3000", 1, None, None, None, 20, 10, NOW.isoformat(), "stale"),), (), True, True)
    assert system.evaluate(defender={"trial_id": "x", "probability_of_real": .79}, schedule={"daily_remaining": 501}, provider_health={"provider": "ollama", "status": "healthy"}, drift_reports=[stale]) == ()


def test_distinct_rule_incidents_and_unavailable_health():
    system = AlertSystem()
    first = RuleVerdict("R1", 1, "hard", "fail", "a", NOW.isoformat())
    second = RuleVerdict("R2", 1, "hard", "fail", "b", NOW.isoformat())
    events = system.evaluate(rule_verdicts=[first, second], provider_health={"provider": "ollama", "status": "unavailable"})
    assert len(events) == 2
    assert all(event.alert_type == "rule_violation" for event in events)


def test_real_ollama_health_helper_is_consumed_without_mutation():
    models = get_model_names_from_ollama(lambda: {"models": [{"name": "qwen2.5"}]})
    system = AlertSystem()
    assert system.evaluate(provider_health={"provider": "ollama", "status": "healthy", "models": models}) == ()
