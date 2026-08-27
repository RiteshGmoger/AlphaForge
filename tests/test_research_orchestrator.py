from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from core.orchestration import ResearchOrchestrator
from core.simulator_tester import SimulationResult, SimulationSettings, SimulatorTester
from core.sleep_mode import SleepMode
from evolution.alpha_quality_monitor import AlphaQualityMonitor
from gui.components.unified_dashboard import build_workbench_view
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


NOW = datetime(2026, 8, 20, 18, 30, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.tick = 0

    def __call__(self):
        self.tick += 1
        return NOW.replace(second=self.tick)


class PersistingStage:
    def __init__(self, writer, field, *, fail_once=False, verdict="ok"):
        self.writer = writer
        self.field = field
        self.fail_once = fail_once
        self.verdict = verdict
        self.calls = []

    def evaluate(self, trial_id):
        self.calls.append(trial_id)
        if self.fail_once:
            self.fail_once = False
            raise RuntimeError("provider unavailable")
        result = {"target_trial_id": trial_id, "verdict": self.verdict}
        self.writer.log_trial({self.field: result}, trial_id=trial_id)
        return result


class JudgeStage:
    def __init__(self, writer):
        self.writer = writer
        self.calls = []

    def judge_trial(self, trial_id, *, persist=True):
        self.calls.append(trial_id)
        result = {"trial_id": trial_id, "final_verdict": "KEEP", "status": "ARBITRATED"}
        if persist:
            self.writer.log_trial({"judge_verdict": result}, trial_id=trial_id)
        return result


class CrowdingStage:
    def __init__(self):
        self.calls = []

    def evaluate_trial(self, trial_id):
        self.calls.append(trial_id)
        return {"candidate_id": trial_id, "evidence_sufficient": True, "crowding_score": .2}


class Fleet:
    def __init__(self, query):
        self.query = query
        self.calls = []

    def get_fleet_members(self):
        return [
            {"trial_id": record.trial_id}
            for record in self.query.query(include_archived=False)
            if record.final_decision in {"kept", "submitted"}
        ]

    def evaluate_candidate(self, *, expression, returns, exclude_trial_id=None):
        self.calls.append(exclude_trial_id)
        members = [item for item in self.get_fleet_members() if item["trial_id"] != exclude_trial_id]
        return {
            "fleet_member_ids": [item["trial_id"] for item in members],
            "evaluated_pair_count": len(members),
            "probability_of_real": .8,
        }


class PortfolioStage:
    def __init__(self):
        self.calls = []

    def evaluate(self, defender, fleet):
        self.calls.append((defender, fleet))
        return {
            "candidate_trial_id": defender["target_trial_id"],
            "classification": "HIGH MARGINAL VALUE",
            "evidence_sufficient": True,
        }


class HealthStage:
    def __init__(self):
        self.calls = []

    def track_alpha(self, trial_id, performance):
        self.calls.append((trial_id, performance))

    def get_alpha_health_status(self, trial_id):
        return {
            "alpha_id": trial_id,
            "status": "insufficient_data",
            "sufficient_history": False,
            "is_degrading": None,
        }


class RetirementStage:
    def __init__(self):
        self.calls = []

    def evaluate_trial(self, trial_id, marginal):
        self.calls.append((trial_id, marginal))
        return {"target_trial_id": trial_id, "decision": "NO_DECISION"}


class AlertStage:
    def __init__(self):
        self.calls = []

    def evaluate(self, **kwargs):
        self.calls.append(kwargs)
        defender = kwargs.get("defender") or {}
        return ({"event_id": f"strong:{defender.get('target_trial_id')}", "alert_type": "strong_candidate"},)


class DigestStage:
    def __init__(self):
        self.calls = []

    def generate(self, kind, start, end):
        self.calls.append((kind, start, end))
        return {
            "period_kind": kind,
            "period_start": start,
            "period_end": end,
            "generated_at": end,
            "trial_count": 1,
            "survivor_count": 1,
            "submitted_count": 0,
            "error": None,
        }


@dataclass
class Built:
    storage: TrialRecordStorage
    writer: MemoryBankWriter
    query: MemoryBankQueryAPI
    orchestrator: ResearchOrchestrator
    leakage: PersistingStage
    skeptic: PersistingStage
    judge: JudgeStage
    crowding: CrowdingStage
    portfolio: PortfolioStage
    health: HealthStage
    retirement: RetirementStage
    alerts: AlertStage
    digest: DigestStage


def build(tmp_path, *, fail_leakage=False):
    storage = TrialRecordStorage(tmp_path / "memory.db")
    writer = MemoryBankWriter(storage)
    query = MemoryBankQueryAPI(storage)
    leakage = PersistingStage(writer, "leakage_verdict", fail_once=fail_leakage)
    skeptic = PersistingStage(writer, "skeptic_verdict", verdict="robust_under_tests")
    judge = JudgeStage(writer)
    crowding = CrowdingStage()
    fleet = Fleet(query)
    portfolio = PortfolioStage()
    health = HealthStage()
    retirement = RetirementStage()
    alerts = AlertStage()
    digest = DigestStage()
    orchestrator = ResearchOrchestrator(
        writer=writer,
        query_api=query,
        leakage=leakage,
        skeptic=skeptic,
        judge=judge,
        fleet_monitor=fleet,
        portfolio=portfolio,
        crowding=crowding,
        health_monitor=health,
        retirement=retirement,
        alert_system=alerts,
        digest_generator=digest,
        now=Clock(),
    )
    return Built(storage, writer, query, orchestrator, leakage, skeptic, judge, crowding, portfolio, health, retirement, alerts, digest)


def trial(built, expression="rank(close)", *, survivor=True):
    return built.writer.log_trial({
        "expression_text": expression,
        "created_at": "2026-08-20T18:00:00+00:00",
        "metrics": {"simulation_status": "success", "simulation_success": True, "sharpe": 1.2},
        "pnl_series": {"1": 1.0, "2": 2.0, "3": 1.0},
        "critic_verdict": {"verdict": "pass"},
        "defender_verdict": {"target_trial_id": "pending", "probability_of_real": .9},
        "final_decision": "kept" if survivor else None,
    })


def fix_defender_identity(built, trial_id):
    built.writer.log_trial({
        "defender_verdict": {"target_trial_id": trial_id, "probability_of_real": .9}
    }, trial_id=trial_id)


def test_one_click_runs_missing_eligible_stages_in_order_and_persists_timeline(tmp_path):
    built = build(tmp_path)
    first = trial(built, "rank(volume)")
    fix_defender_identity(built, first)
    target = trial(built)
    fix_defender_identity(built, target)

    result = built.orchestrator.analyze_trial(target)

    assert built.leakage.calls == [target]
    assert built.crowding.calls == [target]
    assert built.portfolio.calls
    assert built.health.calls[0][0] == target
    assert built.skeptic.calls == [target]
    assert built.judge.calls == [target]
    assert built.retirement.calls == []  # health history remains insufficient
    assert result.lifecycle_state == "RESEARCH_COMPLETE"
    completed = [event["stage"] for event in result.timeline if event["status"] == "COMPLETED"]
    assert completed.index("leakage") < completed.index("crowding") < completed.index("portfolio")
    assert completed.index("skeptic") < completed.index("judge")
    assert built.query.get_by_id(target).metrics["orchestration"]["current_state"] == "RESEARCH_COMPLETE"


def test_completed_stage_refresh_and_repeat_analysis_do_not_duplicate_work(tmp_path):
    built = build(tmp_path)
    target = trial(built)
    fix_defender_identity(built, target)
    built.orchestrator.analyze_trial(target, stages={"leakage", "health", "alerts", "digest"})
    before = (
        len(built.leakage.calls), len(built.health.calls), len(built.alerts.calls), len(built.digest.calls)
    )
    first_description = built.orchestrator.describe_trial(target)
    second_description = built.orchestrator.describe_trial(target)
    built.orchestrator.analyze_trial(target, stages={"leakage", "health", "alerts", "digest"})
    after = (
        len(built.leakage.calls), len(built.health.calls), len(built.alerts.calls), len(built.digest.calls)
    )
    assert after == before
    assert first_description.timeline == second_description.timeline
    assert len(first_description.alerts) == 1


def test_failure_preserves_prior_results_and_retry_resumes_only_failed_stage(tmp_path):
    built = build(tmp_path, fail_leakage=True)
    target = trial(built)
    fix_defender_identity(built, target)

    failed = built.orchestrator.analyze_trial(target, stages={"leakage", "health"})
    assert failed.retryable_stages == ("leakage",)
    assert built.health.calls == []
    assert built.query.get_by_id(target).critic_verdict["verdict"] == "pass"

    retried = built.orchestrator.analyze_trial(target, retry_failed=True, stages={"leakage", "health"})
    assert not retried.retryable_stages
    assert built.leakage.calls == [target, target]
    assert len(built.health.calls) == 1
    assert built.query.get_by_id(target).leakage_verdict["verdict"] == "ok"


def test_ineligible_stages_are_explicit_and_judge_waits_for_skeptic(tmp_path):
    built = build(tmp_path)
    target = trial(built, survivor=False)
    fix_defender_identity(built, target)

    result = built.orchestrator.analyze_trial(target, stages={"skeptic", "judge", "retirement"})

    stages = {item.name: item for item in result.stages}
    assert stages["skeptic"].status == "BLOCKED"
    assert "survivor decision" in stages["skeptic"].reason
    assert stages["judge"].status == "BLOCKED"
    assert "Skeptic" in stages["judge"].reason
    assert stages["retirement"].status == "BLOCKED"
    assert built.skeptic.calls == []
    assert built.judge.calls == []


def test_two_trials_progress_independently_and_restart_recovers_state(tmp_path):
    built = build(tmp_path)
    first = trial(built, "rank(close)")
    second = trial(built, "rank(volume)")
    fix_defender_identity(built, first)
    fix_defender_identity(built, second)
    built.orchestrator.analyze_trial(first, stages={"leakage"})

    restarted_leakage = PersistingStage(built.writer, "leakage_verdict")
    restarted = ResearchOrchestrator(
        writer=built.writer,
        query_api=built.query,
        leakage=restarted_leakage,
        now=Clock(),
    )
    restarted.analyze_trial(first, stages={"leakage"})
    restarted.analyze_trial(second, stages={"leakage"})

    assert restarted_leakage.calls == [second]
    assert restarted.describe_trial(first).trial_id == first
    assert restarted.describe_trial(second).trial_id == second


def test_workbench_uses_persisted_state_and_timeline(tmp_path):
    built = build(tmp_path)
    target = trial(built)
    fix_defender_identity(built, target)
    analysis = built.orchestrator.analyze_trial(target, stages={"leakage"})
    record = built.query.get_by_id(target)
    row = {
        "trial_id": target,
        "metrics": record.metrics,
        "critic": record.critic_verdict,
        "defender": record.defender_verdict,
        "orchestration": record.metrics["orchestration"],
    }
    view = build_workbench_view(row, analysis)
    assert view.trial_id == target
    assert any("Leakage: COMPLETED" in line for line in view.pipeline_lines)
    assert any("leakage" in line for line in view.timeline_lines)


def test_sleep_mode_reuses_read_only_preview_without_writes(tmp_path):
    built = build(tmp_path)
    target = trial(built)
    fix_defender_identity(built, target)
    before = built.query.get_by_id(target).metrics.copy()

    class RuleBook:
        def check_candidate(self, candidate):
            return ()

    sleep = SleepMode(
        rule_book=RuleBook(),
        query_api=built.query,
        research_orchestrator=built.orchestrator,
        now=NOW,
    )
    report = sleep.run([target])

    assert report.pending_candidate_ids == (target,)
    assert report.orchestration_previews[target]["trial_id"] == target
    assert built.query.get_by_id(target).metrics == before
    assert "submit_simulation" in report.blocked_actions


def test_real_health_snapshot_is_json_safe(tmp_path):
    built = build(tmp_path)
    target = trial(built)
    fix_defender_identity(built, target)
    built.orchestrator.health_monitor = AlphaQualityMonitor()

    built.orchestrator.analyze_trial(target, stages={"health"})

    health = built.query.get_by_id(target).metrics["orchestration"]["results"]["health"]
    assert isinstance(health["first_seen"], str)
    assert isinstance(health["last_seen"], str)


def test_simulator_automatically_invokes_orchestrator_after_final_persistence():
    calls = []

    class Pipeline:
        def finalize_simulation(self, trial_id, result):
            calls.append(("finalize", trial_id))

    class Orchestrator:
        def analyze_trial(self, trial_id):
            calls.append(("analyze", trial_id))

    simulator = SimulatorTester(
        session=object(),
        region_configs={},
        research_pipeline=Pipeline(),
        research_orchestrator=Orchestrator(),
    )
    simulator._trial_ids_by_progress_url["progress"] = "trial-1"
    simulator._monitor_simulation_unfinalized = lambda *args, **kwargs: SimulationResult(
        template="rank(close)",
        region="USA",
        settings=SimulationSettings(),
        success=True,
    )

    result = simulator.monitor_simulation("progress", "rank(close)", "USA", SimulationSettings())

    assert result.trial_id == "trial-1"
    assert calls == [("finalize", "trial-1"), ("analyze", "trial-1")]
    assert "progress" not in simulator._trial_ids_by_progress_url
