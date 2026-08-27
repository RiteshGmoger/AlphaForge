from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pytest

from core.critic.critic_ai import CriticAI
from data_fetcher.market_data import MarketBar, MarketDataAPI, MarketDataCache, MarketDataError, MarketSeries
from core.mining.duplicate_detector import MiningDuplicateDetector
from core.market_regime import RegimePolicy
from core.research_pipeline import ResearchPipeline
from core.simulator_tester import SimulationSettings, SimulatorTester
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from memory_bank.regret_ledger import RegretLedger
from rule_book.ingestion import ParsedRule
from rule_book.rule_engine import RuleBook
from storage.backtest_storage import BacktestStorage
from storage.trial_record_storage import TrialRecordStorage


class Response:
    def __init__(self, status_code: int, *, data=None, headers=None, text=""):
        self.status_code = status_code
        self._data = data or {}
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, alpha_by_id=None, terminal_by_url=None):
        self.cookies = {"session": "test"}
        self.alpha_by_id = alpha_by_id or {}
        self.terminal_by_url = terminal_by_url or {}
        self.post_calls = []
        self.get_calls = []

    def post(self, url, json):
        self.post_calls.append((url, json))
        index = len(self.post_calls)
        return Response(201, headers={"Location": f"https://progress/{index}"})

    def get(self, url):
        self.get_calls.append(url)
        if url.startswith("https://progress/"):
            return Response(200, data=self.terminal_by_url[url])
        alpha_id = url.rsplit("/", 1)[-1]
        return Response(200, data=self.alpha_by_id[alpha_id])


@dataclass
class RegionConfig:
    universe: str = "TOP3000"


class MarketProvider:
    name = "integration-fixture"

    def fetch(self, *, symbol, start, end, frequency):
        dates = [f"2026-01-{day:02d}" for day in range(1, 9)]
        closes = [100, 102, 104, 106, 106, 104, 102, 100]
        return MarketSeries(
            symbol, symbol, "USA", "index", frequency, "UTC", self.name, "now",
            tuple(
                MarketBar(day, value, value, value, value, value, 1.0)
                for day, value in zip(dates, closes)
            ),
        )


def _rule_book() -> RuleBook:
    book = RuleBook()
    book.ingest_parsed_rules([
        ParsedRule(
            rule_id="no-forbidden",
            text="Candidate expression must not contain forbidden.",
            source_doc="integration-rules.md",
            location="1",
            ingested_at="2026-08-10T00:00:00+00:00",
        )
    ])
    book.classify_rule("no-forbidden", "hard")
    book.attach_checker(
        "no-forbidden",
        lambda candidate: "forbidden" not in candidate["expression"],
    )
    return book


def _regional_result(expression: str, region: str, success: bool = True):
    return {
        "template": expression,
        "region": region,
        "sharpe": 1.0 if success else -0.2,
        "fitness": 0.5 if success else -0.1,
        "returns": 0.1 if success else -0.02,
        "success": success,
        "alpha_id": f"{region}-existing",
    }


def _system(tmp_path: Path, expression: str):
    trial_storage = TrialRecordStorage(tmp_path / "memory.db")
    writer = MemoryBankWriter(storage=trial_storage)
    query = MemoryBankQueryAPI(storage=trial_storage)
    backtests = BacktestStorage(str(tmp_path / "backtests.db"))

    dates = [f"2026-01-{day:02d}" for day in range(1, 9)]
    comparison = dict(zip(dates, [0.5, -0.5, 0.5, -0.5, 1.0, 2.0, 1.0, 2.0]))
    writer.log_trial({
        "expression_text": "rank(comparison_field)",
        "region": "USA",
        "universe": "TOP3000",
        "pnl_series": comparison,
        "metrics": {"sharpe": 0.8},
        "final_decision": "kept",
    })
    for region in ("EUR", "GLB", "IND"):
        assert backtests.store_result(_regional_result(expression, region))

    critic = CriticAI(
        duplicate_detector=MiningDuplicateDetector(str(tmp_path / "backtests.db")),
        writer=writer,
    )
    market_data = MarketDataAPI(
        MarketProvider(), MarketDataCache(tmp_path / "market-cache"), {"USA": "X"}
    )
    defender = ResearchPipeline.build_defender(
        writer=writer,
        query_api=query,
        backtest_storage=backtests,
        market_data_api=market_data,
        pbo_partition_count=2,
        regime_min_observations=4,
        regime_policy=RegimePolicy(window_size=4, step_size=4),
    )
    pipeline = ResearchPipeline(
        writer=writer,
        query_api=query,
        rule_book=_rule_book(),
        critic=critic,
        backtest_storage=backtests,
        defender=defender,
    )
    return pipeline, query, backtests, dates


def test_clean_candidate_full_flow_and_daily_pnl_round_trip(tmp_path: Path):
    expression = "rank(close)"
    pipeline, query, backtests, dates = _system(tmp_path, expression)
    pnl = dict(zip(dates, [1.0, 2.0, 1.0, 2.0, -1.0, -2.0, -1.0, -2.0]))
    session = FakeSession(
        alpha_by_id={
            "alpha-clean": {
                "is": {
                    "sharpe": 1.5,
                    "fitness": 1.1,
                    "turnover": 0.2,
                    "returns": 0.12,
                    "drawdown": 0.05,
                    "checks": [],
                },
                "pnlSeries": pnl,
            }
        },
        terminal_by_url={"https://progress/1": {"status": "COMPLETE", "alpha": "alpha-clean"}},
    )
    simulator = SimulatorTester(
        session,
        {"USA": RegionConfig()},
        research_pipeline=pipeline,
    )
    settings = SimulationSettings(region="USA", universe="TOP3000")

    progress_url = simulator.submit_simulation(expression, "USA", settings)
    assert progress_url == "https://progress/1"
    result = simulator.monitor_simulation(progress_url, expression, "USA", settings)

    stored = query.get_by_id(result.trial_id)
    assert stored is not None
    assert stored.expression_text == expression
    assert stored.region == "USA"
    assert stored.metrics["alpha_id"] == "alpha-clean"
    assert stored.metrics["rule_verdicts"][0]["verdict"] == "pass"
    assert stored.pnl_series == pnl
    assert stored.critic_verdict["verdict"] == "pass"
    assert stored.defender_verdict["target_trial_id"] == result.trial_id
    assert len(stored.defender_verdict["subcheck_results"]) == 6
    results = stored.defender_verdict["subcheck_results"]
    assert [item["check_name"] for item in results] == [
        "dsr_calculator",
        "pbo_cscv_calculator",
        "cross_region_transfer",
        "correlation_to_fleet",
        "regime_conditioned_breakdown",
        "pipeline_complexity_penalty",
    ]
    assert results[3]["details"]["fleet_member_ids"]
    assert results[4]["details"]["breakdowns"]["trend"]
    assert results[5]["details"]["variant_count_source"] == "genealogy_singleton"
    assert stored.defender_verdict["reasoning"].count(":") >= 6
    assert stored.defender_verdict["hardened_variant"] is None
    assert stored.final_decision is None

    assert len(query.query(expression_equals=expression)) == 1

    legacy = [row for row in backtests.get_results(region="USA") if row.trial_id == result.trial_id]
    assert len(legacy) == 1
    assert legacy[0].alpha_id == "alpha-clean"


def test_real_subcheck_failure_is_recorded_without_favorable_partial_verdict(tmp_path: Path):
    expression = "rank(close)"
    pipeline, query, _, dates = _system(tmp_path, expression)

    class FailingProvider:
        name = "failing"
        def fetch(self, *, symbol, start, end, frequency):
            raise MarketDataError("benchmark unavailable")

    regime_check = pipeline.defender.subchecks[4]
    regime_check.regime_tagger.market_data.provider = FailingProvider()
    session = FakeSession(
        alpha_by_id={
            "alpha-failure": {
                "is": {"sharpe": 1.5, "fitness": 1.1, "returns": 0.1},
                "pnlSeries": dict(zip(dates, [1.0, 2.0, 1.0, 2.0, -1.0, -2.0, -1.0, -2.0])),
            }
        },
        terminal_by_url={"https://progress/1": {"status": "COMPLETE", "alpha": "alpha-failure"}},
    )
    simulator = SimulatorTester(session, {"USA": RegionConfig()}, research_pipeline=pipeline)
    result = simulator.monitor_simulation(
        simulator.submit_simulation(expression, "USA", SimulationSettings(region="USA", universe="TOP3000")),
        expression,
        "USA",
        SimulationSettings(region="USA", universe="TOP3000"),
    )

    stored = query.get_by_id(result.trial_id)
    assert stored is not None
    assert stored.defender_verdict is None
    assert stored.metrics["defender_status"] == "unavailable"
    assert "MarketDataError: benchmark unavailable" in stored.metrics["defender_error"]
    assert len(query.query(expression_equals=expression)) == 1


def test_unexpected_defender_failure_keeps_completed_trial_auditable(tmp_path: Path):
    expression = "rank(close)"
    pipeline, query, backtests, _ = _system(tmp_path, expression)

    class UnexpectedFailureDefender:
        def evaluate(self, payload, *, target_trial_id):
            raise RuntimeError("unexpected defender bug")

    pipeline.defender = UnexpectedFailureDefender()
    session = FakeSession(
        alpha_by_id={"alpha-unexpected": {"is": {"sharpe": 1.0}, "pnlSeries": {}}},
        terminal_by_url={"https://progress/1": {"status": "COMPLETE", "alpha": "alpha-unexpected"}},
    )
    simulator = SimulatorTester(session, {"USA": RegionConfig()}, research_pipeline=pipeline)
    settings = SimulationSettings(region="USA", universe="TOP3000")
    progress_url = simulator.submit_simulation(expression, "USA", settings)
    result = simulator.monitor_simulation(progress_url, expression, "USA", settings)

    assert result.success is True
    stored = query.get_by_id(result.trial_id)
    assert stored is not None
    assert stored.metrics["simulation_success"] is True
    assert stored.metrics["defender_status"] == "unavailable"
    assert "RuntimeError: unexpected defender bug" in stored.metrics["defender_error"]
    assert [row for row in backtests.get_results(region="USA") if row.trial_id == result.trial_id]


def test_finalization_failure_retains_progress_to_trial_identity(tmp_path: Path):
    expression = "rank(close)"
    pipeline, _, _, _ = _system(tmp_path, expression)
    session = FakeSession(
        alpha_by_id={"alpha-retry": {"is": {"sharpe": 1.0}, "pnlSeries": {}}},
        terminal_by_url={"https://progress/1": {"status": "COMPLETE", "alpha": "alpha-retry"}},
    )
    simulator = SimulatorTester(session, {"USA": RegionConfig()}, research_pipeline=pipeline)
    settings = SimulationSettings(region="USA", universe="TOP3000")
    progress_url = simulator.submit_simulation(expression, "USA", settings)
    trial_id = simulator._trial_ids_by_progress_url[progress_url]

    def fail_once(target_trial_id, result):
        raise OSError("memory bank unavailable")

    pipeline.finalize_simulation = fail_once
    with pytest.raises(OSError, match="memory bank unavailable"):
        simulator.monitor_simulation(progress_url, expression, "USA", settings)

    assert simulator._trial_ids_by_progress_url[progress_url] == trial_id


def test_critic_rejection_is_persisted_and_never_submitted(tmp_path: Path):
    expression = "rank(forbidden_field)"
    pipeline, query, _, _ = _system(tmp_path, expression)
    session = FakeSession()
    simulator = SimulatorTester(
        session,
        {"USA": RegionConfig()},
        research_pipeline=pipeline,
    )
    settings = SimulationSettings(region="USA", universe="TOP3000")

    assert simulator.submit_simulation(expression, "USA", settings) is None
    assert session.post_calls == []

    matches = query.query(expression_equals=expression)
    assert len(matches) == 1
    rejected = matches[0]
    assert rejected.final_decision == "rejected"
    assert rejected.critic_verdict["verdict"] == "fail"
    assert rejected.metrics["simulation_status"] == "not_submitted"

    before = query.get_by_id(rejected.trial_id)
    report = RegretLedger(query).re_evaluate(
        lambda record: {"verdict": "pass", "reasoning": "later evidence disagrees"}
    )
    after = query.get_by_id(rejected.trial_id)
    assert report.disagreement_count == 1
    assert before == after


def test_failed_simulation_is_not_discarded(tmp_path: Path):
    expression = "ts_rank(volume, 20)"
    pipeline, query, backtests, _ = _system(tmp_path, expression)
    session = FakeSession(
        terminal_by_url={
            "https://progress/1": {"status": "FAILED", "message": "compiler rejected expression"}
        }
    )
    simulator = SimulatorTester(
        session,
        {"USA": RegionConfig()},
        research_pipeline=pipeline,
    )
    settings = SimulationSettings(region="USA", universe="TOP3000")

    progress_url = simulator.submit_simulation(expression, "USA", settings)
    result = simulator.monitor_simulation(progress_url, expression, "USA", settings)

    assert result.success is False
    stored = query.get_by_id(result.trial_id)
    assert stored is not None
    assert stored.final_decision == "rejected"
    assert stored.metrics["simulation_success"] is False
    assert stored.metrics["error_message"] == "compiler rejected expression"
    assert stored.defender_verdict is None
    legacy = [row for row in backtests.get_results(region="USA") if row.trial_id == result.trial_id]
    assert len(legacy) == 1
    assert legacy[0].success is False


def test_scalar_summary_pnl_is_never_fabricated_into_daily_history():
    assert SimulatorTester._extract_pnl_series({"is": {"pnl": 12.5, "returns": 0.2}}) == {}


def test_shared_memory_bank_writer_is_safe_for_concurrent_simulation_slots(tmp_path: Path):
    storage = TrialRecordStorage(tmp_path / "concurrent-memory.db")
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)

    def create(index: int) -> str:
        return writer.log_trial({
            "expression_text": f"rank(field_{index})",
            "region": "USA",
            "metrics": {"slot": index},
        })

    with ThreadPoolExecutor(max_workers=8) as executor:
        trial_ids = list(executor.map(create, range(32)))

    assert len(set(trial_ids)) == 32
    assert len(query.query(region="USA")) == 32
