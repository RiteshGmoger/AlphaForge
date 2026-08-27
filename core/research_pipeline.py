"""Canonical integration bridge for the currently implemented research pipeline.

This module coordinates existing components; it does not generate expressions,
submit simulations, implement rule logic, or implement Defender statistics.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, is_dataclass
from typing import Any, Mapping, Optional

try:
    from .critic.critic_ai import AgentVerdictEnvelope, CriticAI
    from .defender import (
        CorrelationToFleetWrapper,
        CrossRegionTransferTester,
        DSRCalculator,
        DefenderAI,
        DefenderVerdict,
        PBOCalculator,
        PipelineComplexityPenalty,
        RegimeBreakdown,
    )
    from .market_regime import MarketRegimeTagger, RegimePolicy
    from .mining import CorrelationFleetMonitor
    from data_fetcher.market_data import MarketDataAPI, MarketDataCache, MarketDataError, YFinanceProvider
    from memory_bank.genealogy import AlphaGenealogyTracker
    from .mining.duplicate_detector import MiningDuplicateDetector
    from memory_bank.ingest_api import MemoryBankWriter
    from memory_bank.query_api import MemoryBankQueryAPI
    from rule_book.rule_engine import RuleBook, RuleVerdict
    from storage.backtest_storage import BacktestStorage
except ImportError:  # package import as generation_two.core.research_pipeline
    from .critic.critic_ai import AgentVerdictEnvelope, CriticAI
    from .defender import (
        CorrelationToFleetWrapper,
        CrossRegionTransferTester,
        DSRCalculator,
        DefenderAI,
        DefenderVerdict,
        PBOCalculator,
        PipelineComplexityPenalty,
        RegimeBreakdown,
    )
    from .market_regime import MarketRegimeTagger, RegimePolicy
    from .mining import CorrelationFleetMonitor
    from ..data_fetcher.market_data import MarketDataAPI, MarketDataCache, MarketDataError, YFinanceProvider
    from ..memory_bank.genealogy import AlphaGenealogyTracker
    from .mining.duplicate_detector import MiningDuplicateDetector
    from ..memory_bank.ingest_api import MemoryBankWriter
    from ..memory_bank.query_api import MemoryBankQueryAPI
    from ..rule_book.rule_engine import RuleBook, RuleVerdict
    from ..storage.backtest_storage import BacktestStorage

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScreeningOutcome:
    trial_id: str
    accepted: bool
    rule_verdicts: tuple[RuleVerdict, ...]
    critic_verdict: AgentVerdictEnvelope
    budget_state: Any = None


@dataclass(frozen=True)
class FinalizationOutcome:
    trial_id: str
    final_decision: Optional[str]
    defender_verdict: Optional[DefenderVerdict]
    defender_status: str


class ResearchPipeline:
    """Connect Rule Book, Critic, Trial Records, Simulator results, and Defender."""

    def __init__(
        self,
        *,
        writer: MemoryBankWriter,
        query_api: MemoryBankQueryAPI,
        rule_book: RuleBook,
        critic: CriticAI,
        backtest_storage: Optional[BacktestStorage] = None,
        defender: Optional[DefenderAI] = None,
        budget_gate: Any | None = None,
        budget_family_id: str | None = None,
        governance_required: bool = False,
        attempt_ledger: Any | None = None,
        statistician: Any | None = None,
        family_historian: Any | None = None,
        confirmation_firewall: Any | None = None,
        preregistrations: Any | None = None,
    ) -> None:
        self.writer = writer
        self.query_api = query_api
        self.rule_book = rule_book
        self.critic = critic
        self.backtest_storage = backtest_storage
        self.defender = defender
        self.budget_gate = budget_gate
        self.budget_family_id = budget_family_id
        self.governance_required = governance_required
        self.attempt_ledger = attempt_ledger
        self.statistician = statistician
        self.family_historian = family_historian
        self.confirmation_firewall = confirmation_firewall
        self.preregistrations = preregistrations

    @classmethod
    def build_default(
        cls,
        *,
        memory_db_path: str = "generation_two_memory_bank.db",
        backtest_db_path: str = "generation_two_backtests.db",
        rule_book: Optional[RuleBook] = None,
        defender: Optional[DefenderAI] = None,
        market_data_api: Optional[MarketDataAPI] = None,
        budget_gate: Any | None = None,
        budget_family_id: str | None = None,
        governance_db_path: str = "generation_two_governance.db",
        quartermaster_db_path: Optional[str] = None,
        governance_program_id: str = "LOCAL_RESEARCH_PIPELINE",
        family_trial_budget: int = 1000,
        program_trial_budget: int = 10000,
        governance_required: bool = True,
    ) -> "ResearchPipeline":
        writer = MemoryBankWriter(db_path=memory_db_path)
        query_api = MemoryBankQueryAPI(storage=writer.storage)
        book = rule_book or RuleBook()
        backtests = BacktestStorage(backtest_db_path)
        critic = CriticAI(
            duplicate_detector=MiningDuplicateDetector(db_path=backtest_db_path),
            writer=writer,
        )
        configured_defender = defender or cls.build_defender(
            writer=writer,
            query_api=query_api,
            backtest_storage=backtests,
            market_data_api=market_data_api or MarketDataAPI(
                YFinanceProvider(), MarketDataCache("market_data_cache")
            ),
        )
        gate, family_id, ledger, statistician, historian, firewall, preregistrations = (
            cls.provision_governance(
                budget_gate=budget_gate,
                budget_family_id=budget_family_id,
                governance_db_path=governance_db_path,
                quartermaster_db_path=quartermaster_db_path or backtest_db_path,
                program_id=governance_program_id,
                family_trial_budget=family_trial_budget,
                program_trial_budget=program_trial_budget,
                required=governance_required,
            )
        )
        return cls(
            writer=writer,
            query_api=query_api,
            rule_book=book,
            critic=critic,
            backtest_storage=backtests,
            defender=configured_defender,
            budget_gate=gate,
            budget_family_id=family_id,
            governance_required=governance_required,
            attempt_ledger=ledger,
            statistician=statistician,
            family_historian=historian,
            confirmation_firewall=firewall,
            preregistrations=preregistrations,
        )

    @staticmethod
    def provision_governance(
        *,
        budget_gate: Any | None,
        budget_family_id: Optional[str],
        governance_db_path: str,
        quartermaster_db_path: Optional[str],
        program_id: str,
        family_trial_budget: int,
        program_trial_budget: int,
        required: bool,
    ) -> tuple[Any, Optional[str], Any, Any, Any, Any, Any]:
        """Return a live B5 governance set, creating one when none was supplied.

        ``governance_required`` used to be asserted without ever being satisfied,
        which turned every screening call into a fatal error. Governance is a
        precondition, so the default build now *provisions* it: a durable
        BudgetGate, a registered family under a program budget, and the read
        views that make the spend auditable. The Quartermaster database is passed
        through so remote attempts recorded by B3 are counted here as well --
        a family whose remote trials are invisible is not budgeted at all.
        """
        from .governance import (
            AttemptLedger,
            BudgetGate,
            ConfirmationFirewall,
            ExperimentStatistician,
            FamilyHistorian,
            PreregistrationStore,
        )

        family_id = budget_family_id or f"{program_id}:DEFAULT_FAMILY"
        gate = budget_gate
        if gate is None:
            if not required:
                return None, budget_family_id, None, None, None, None, None
            gate = BudgetGate(
                governance_db_path,
                program_trial_budget=program_trial_budget,
                quartermaster_db_path=quartermaster_db_path,
            )
        try:
            gate.state(family_id)
        except KeyError:
            gate.register_family(
                family_id, program_id=program_id, trial_budget=family_trial_budget
            )
        db_path = getattr(gate, "db_path", governance_db_path)
        ledger = AttemptLedger(
            db_path,
            quartermaster_db_path=getattr(gate, "quartermaster_db_path", None)
            or quartermaster_db_path,
        )
        return (
            gate,
            family_id,
            ledger,
            ExperimentStatistician(ledger, gate),
            FamilyHistorian(ledger),
            ConfirmationFirewall(),
            PreregistrationStore(budget_gate=gate, db_path=db_path),
        )

    @staticmethod
    def build_defender(
        *,
        writer: MemoryBankWriter,
        query_api: MemoryBankQueryAPI,
        backtest_storage: BacktestStorage,
        market_data_api: MarketDataAPI,
        pbo_partition_count: int = 2,
        regime_min_observations: int = 20,
        regime_policy: Optional[RegimePolicy] = None,
    ) -> DefenderAI:
        """Construct the canonical production Defender from real 2.3-2.8 checks."""
        fleet_monitor = CorrelationFleetMonitor(query_api)
        regime_tagger = MarketRegimeTagger(market_data_api, regime_policy)
        genealogy = AlphaGenealogyTracker(query_api=query_api)
        checks = (
            DSRCalculator(query_api),
            PBOCalculator(query_api, partition_count=pbo_partition_count),
            CrossRegionTransferTester(query_api, backtest_storage),
            CorrelationToFleetWrapper(fleet_monitor),
            RegimeBreakdown(
                query_api,
                regime_tagger,
                min_observations=regime_min_observations,
            ),
            PipelineComplexityPenalty(query_api, genealogy),
        )
        return DefenderAI(checks, writer)

    @staticmethod
    def _settings_dict(settings: Any) -> dict[str, Any]:
        if settings is None:
            return {}
        if is_dataclass(settings):
            return asdict(settings)
        if isinstance(settings, Mapping):
            return dict(settings)
        return {
            name: value
            for name, value in vars(settings).items()
            if not name.startswith("_")
        }

    def _enforce_confirmation_window(self, candidate: dict[str, Any]) -> None:
        """Hold a candidate to the frozen confirmation window, or refuse it.

        A frozen ``testPeriod`` is pinned onto the candidate when the caller left
        it unset, because falling back to whatever the platform defaults to is
        itself a change to the confirmation period. Anything the caller does set
        is compared against the frozen record, and a confirmation field that was
        never preregistered is a violation rather than a free choice.
        """
        firewall = self.confirmation_firewall
        if firewall is None or self.preregistrations is None or not self.budget_family_id:
            return
        frozen = self.preregistrations.confirmation_fields(self.budget_family_id)
        if not frozen:
            return
        settings = candidate.setdefault("settings", {})
        if frozen.get("testPeriod") and not settings.get("testPeriod"):
            settings["testPeriod"] = frozen["testPeriod"]
        proposed = dict(frozen)
        for name in firewall.FIELDS:
            if candidate.get(name) is not None:
                proposed[name] = candidate[name]
        if settings.get("testPeriod") is not None:
            proposed["testPeriod"] = settings["testPeriod"]
        firewall.enforce(frozen, proposed)

    def screen_candidate(
        self,
        expression: str,
        *,
        region: str,
        universe: Optional[str] = None,
        settings: Any = None,
        metadata: Optional[Mapping[str, Any]] = None,
        attempt_key: Optional[str] = None,
    ) -> ScreeningOutcome:
        """Screen one candidate against the Rule Book and Critic under budget.

        ``attempt_key`` is an optional crash-retry identity. Supplied, a replay
        of the same key reuses the original reservation and attempt row. Omitted,
        every call is a fresh trial -- re-screening a byte-identical expression
        is a real trial of the search, so it is never statistically free.
        """
        if (self.budget_gate is None or not self.budget_family_id) and self.governance_required:
            from .governance.errors import GovernanceNotConfigured

            raise GovernanceNotConfigured(
                "B5 statistical governance must be configured before screening"
            )
        candidate = {
            "expression": expression,
            "expression_text": expression,
            "region": region,
            "universe": universe,
            "settings": self._settings_dict(settings),
        }
        if metadata:
            candidate.update(dict(metadata))
        # The confirmation window is checked before any budget is reserved: a
        # candidate that varies a frozen window must not spend a trial.
        self._enforce_confirmation_window(candidate)
        reservation = None
        if self.budget_gate is not None and self.budget_family_id:
            reservation = self.budget_gate.reserve(
                self.budget_family_id, 1, path="LOCAL_PIPELINE",
                idempotency_key=(
                    f"screen:{self.budget_family_id}:{attempt_key}"
                    if attempt_key
                    else None
                ),
            )
            if not reservation:
                from .governance.errors import BudgetExhausted
                raise BudgetExhausted(f"statistical budget refused screening: {reservation.reason}")
        rule_verdicts = tuple(self.rule_book.check_candidate(candidate))
        metrics = {
            "pipeline_stage": "pre_simulation",
            "simulation_status": "screened",
            "rule_verdicts": [asdict(verdict) for verdict in rule_verdicts],
            "simulation_settings": dict(candidate.get("settings") or {}),
        }
        if metadata:
            metrics["candidate_metadata"] = dict(metadata)
        trial_id = self.writer.log_trial(
            {
                "expression_text": expression,
                "region": region,
                "universe": universe,
                "metrics": metrics,
            }
        )
        critic_verdict = self.critic.evaluate(
            expression,
            rule_verdicts,
            target_trial_id=trial_id,
            region=region,
        )
        accepted = critic_verdict.verdict == "pass"
        if reservation is not None:
            self.budget_gate.consume(
                reservation,
                outcome="PRE_SCREEN_PASS" if accepted else "PRE_SCREEN_REJECTION",
                simulation_path="LOCAL_PIPELINE",
                config_hash=str(candidate.get("config_hash") or expression),
                reason=None if accepted else critic_verdict.reasoning,
                attempt_key=f"screen:{attempt_key}" if attempt_key else None,
            )
        if not accepted:
            self._patch_metrics(
                trial_id,
                {
                    "pipeline_stage": "critic_rejected",
                    "simulation_status": "not_submitted",
                },
                final_decision="rejected",
            )
        budget_state = self.budget_gate.state(self.budget_family_id) if reservation is not None else None
        return ScreeningOutcome(trial_id, accepted, rule_verdicts, critic_verdict, budget_state)

    def record_submission_failure(self, trial_id: str, error_message: str) -> None:
        self._patch_metrics(
            trial_id,
            {
                "pipeline_stage": "submission_failed",
                "simulation_status": "failed_to_submit",
                "simulation_success": False,
                "error_message": error_message,
            },
            final_decision="rejected",
        )

    def finalize_simulation(self, trial_id: str, result: Any) -> FinalizationOutcome:
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"unknown trial_id {trial_id!r}")
        setattr(result, "trial_id", trial_id)
        pnl_series = getattr(result, "pnl_series", None)
        if pnl_series is None:
            pnl_series = {}
        if not isinstance(pnl_series, dict):
            raise ValueError("SimulationResult.pnl_series must be a date-to-PnL dict")

        success = bool(getattr(result, "success", False))
        # A successful simulation is evidence, not a production keep
        # decision; Judge/portfolio policy is a downstream responsibility.
        final_decision = None if success else "rejected"
        metrics_update = {
            "pipeline_stage": "simulation_complete",
            "simulation_status": "success" if success else "failed",
            "simulation_success": success,
            "alpha_id": str(getattr(result, "alpha_id", "") or ""),
            "error_message": str(getattr(result, "error_message", "") or ""),
        }
        for name in (
            "sharpe", "fitness", "turnover", "returns", "drawdown", "margin",
            "longCount", "shortCount", "pnl", "volatility", "max_drawdown",
            "win_rate", "avg_return", "timestamp",
        ):
            metrics_update[name] = getattr(result, name, None)
        self._patch_metrics(
            trial_id,
            metrics_update,
            final_decision=final_decision,
            pnl_series=pnl_series,
        )

        if self.backtest_storage is not None:
            if not self.backtest_storage.store_result(result):
                self._patch_metrics(trial_id, {"legacy_backtest_write": "failed"})
            else:
                self._patch_metrics(
                    trial_id,
                    {
                        "legacy_backtest_write": "stored",
                        "legacy_backtest_trial_id": trial_id,
                    },
                )

        defender_verdict: Optional[DefenderVerdict] = None
        defender_status = "not_configured"
        if self.defender is not None and success:
            payload = dict(vars(result))
            payload["target_trial_id"] = trial_id
            payload["trial_id"] = trial_id
            payload["pnl_series"] = pnl_series
            try:
                defender_verdict = self.defender.evaluate(payload, target_trial_id=trial_id)
            except Exception as exc:
                defender_status = "unavailable"
                self._patch_metrics(
                    trial_id,
                    {
                        "defender_status": defender_status,
                        "defender_error": f"{type(exc).__name__}: {exc}",
                    },
                )
                logger.exception("Defender unavailable for trial %s", trial_id)
            else:
                defender_status = "persisted"
                self._patch_metrics(trial_id, {"defender_status": defender_status})
        elif self.defender is not None:
            defender_status = "skipped_failed_simulation"
            self._patch_metrics(trial_id, {"defender_status": defender_status})
        else:
            self._patch_metrics(trial_id, {"defender_status": defender_status})

        return FinalizationOutcome(
            trial_id=trial_id,
            final_decision=final_decision,
            defender_verdict=defender_verdict,
            defender_status=defender_status,
        )

    def _patch_metrics(
        self,
        trial_id: str,
        updates: Mapping[str, Any],
        *,
        final_decision: Optional[str] = None,
        pnl_series: Optional[dict[str, float]] = None,
    ) -> None:
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"unknown trial_id {trial_id!r}")
        metrics = dict(record.metrics)
        metrics.update(dict(updates))
        payload: dict[str, Any] = {"metrics": metrics}
        if final_decision is not None:
            payload["final_decision"] = final_decision
        if pnl_series is not None:
            payload["pnl_series"] = pnl_series
        self.writer.log_trial(payload, trial_id=trial_id)
