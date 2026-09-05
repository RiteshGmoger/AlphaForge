# AlphaForge / WorldQuant Miner System Architecture

Last updated: 2026-09-05

**Scope.** This is the architecture record for the **operational miner and the module 1.x–8.x
research-OS layer** — everything reached through `core/research_pipeline.py`. The `B0`–`B8`
backend and the `core/runtime/` wiring layer built after 2026-08-17 are **not** described here;
their records are `docs/backend/INDEX.md` and the ten `docs/backend/B*_RESULTS.md` documents.
`docs/ARCHITECTURE.md` registers this file as "authoritative for the current system; will be
superseded stage by stage", and eight stages have since happened — so it is authoritative for the
generation it names and for nothing wider. Whether it should be extended to cover B0–B8 or
formally retired in favour of the backend records is an open question for a human, recorded as
number 11 in `docs/DOC_CODE_RECONCILIATION.md`.

Update it whenever a module in that scope is added, removed, integrated, or changes ownership.
`docs/development_state.md` records chronological implementation history; this document records
how the generation above is shaped and connected.

## 1. What The System Is

AlphaForge is a WorldQuant BRAIN alpha-mining application being extended into a quantitative research operating system. It does four broad jobs:

1. Discovers WorldQuant fields/operators and constructs alpha expressions.
2. Screens and submits candidates to WorldQuant simulations.
3. Stores every research trial, including failures and rejections, with full available evidence.
4. Learns from research history while enforcing statistical, operational, and self-modification controls.

The repository contains two connected architectural generations:

- The operational miner: GUI, authentication, data/operator discovery, expression generation, simulation, mining, backtest storage, correlation tracking, optimization, and evolution.
- The research-OS layer: Trial Records, Memory Bank APIs, Rule Book, Critic, Defender, statistical checks, analytical ledgers, market intelligence, and self-evolution governance.

These are no longer isolated. `core/research_pipeline.py` is the bridge between candidate generation/simulation and the research-OS records and agents.

## 2. Canonical Runtime Flow

```text
User / GUI / mining loop
        |
        v
EnhancedTemplateGeneratorV3
        |
        +--> TemplateGenerator
        |      DeepSeek -> Ollama -> algorithmic fallback
        |
        v
SimulatorTester.submit_simulation
        |
        v
ResearchPipeline.screen_candidate
        |
        +--> RuleBook.check_candidate
        +--> MemoryBankWriter creates Trial Record
        +--> CriticAI evaluates candidate
        |
        +-- rejected --> Trial Record marked rejected; no WorldQuant submission
        |
        v accepted
WorldQuant BRAIN simulation API
        |
        v
SimulatorTester.monitor_simulation
        |
        v
ResearchPipeline.finalize_simulation
        |
        +--> update Trial Record metrics and full available daily PnL
        +--> mirror legacy result to BacktestStorage
        +--> DefenderAI when configured and simulation succeeded
        |       2.3 DSR
        |       2.4 PBO/CSCV
        |       2.5 cross-region transfer
        |       2.6 correlation-to-fleet -> 3.2 -> CorrelationTracker
        |       2.7 regime-conditioned breakdown
        |       2.8 complexity penalty
        |
        v
Memory Bank / analytics / future planning
```

Important state boundary: a successful simulation is evidence, not an automatic `kept` decision. `ResearchPipeline.finalize_simulation` intentionally leaves successful trials pending because final portfolio/research acceptance belongs to later decision policy, not raw simulator success or Defender average alone.

## 3. Application And GUI Layer

### Entrypoints

- `gui/run_gui.py`: starts the Tkinter application.
- `gui/main_window.py`: authenticates, constructs `EnhancedTemplateGeneratorV3`, builds panels, and constructs governed self-evolution execution.
- `core/enhanced_template_generator_v3.py`: operational composition root for generation, simulation, storage, optimization, and evolution.

### Workflow panels

- Step 1: select/fetch data fields.
- Step 2: select/fetch operators.
- Step 3: configure region, universe, delay, decay, neutralization, truncation, and related simulation settings.
- Step 4: generate expressions.
- Step 5: submit and monitor simulations through `SimulatorTester`.
- Step 6: continuous mining coordination and result handling.

Other GUI panels expose current dashboards, configuration, monitoring, database inspection, logs, and governed evolution. Module 7.1's unified research funnel is implemented: the Dashboard tab is `UnifiedDashboardPanel` over the `core/dashboard/funnel_view.py` data layer, described in §20's Module 7.1 entry. The remaining screens are the older operational interface.

## 4. Authentication And Provider Access

- `core/credential_manager.py` owns credential loading, validation, and authenticated session creation.
- `TemplateGenerator` and `SimulatorTester` reuse the authenticated session rather than performing independent logins.
- WorldQuant simulation submission occurs only in `SimulatorTester`/existing mining paths. Defender sub-checks, including 2.6, never submit simulations.
- Cloud model configuration is supplied by environment/configuration; Ollama provides a local fallback; algorithmic generation is the final fallback.
- Provider policy is uniform for every real LLM caller: the cloud model chain (`reasoning`) first, Ollama (`local`) second, then the caller's existing deterministic fallback or an explicit unavailable state. Deterministic/statistical modules make no model call and are unaffected.
- Module 5.3 adds a role-aware configuration layer above those providers. ConfigManager owns role to tier preferences; RoleRoutingConfig validates them; LLMRouter resolves preferences at call time and invokes existing cloud/Ollama/algorithmic handlers without owning credentials or provider implementations. `LLMRouter` enforces the cloud-first order for every role outside the deliberately empty `LOCAL_ONLY_ROLES`, so a stale `local` preference cannot silently downgrade a caller; persisted `local` values are repaired on load.
- `core/model_chain.py` implements the `reasoning` tier as an ordered chain of validated cloud models (`ChainedChatClient`), satisfying the existing `ChatModel` protocol so no caller changes. One model is tried per healthy request; the chain escalates to the next only on a genuine provider/model fault (`should_escalate`), never on a caller's own content/validation error. A process-shared circuit breaker parks a hard-failing link for a cooldown instead of re-probing it every request, and a whole-request latency budget stops escalation from multiplying a hung gateway's timeout -- except for a link on a gateway not yet tried, which always gets one attempt so a cross-gateway reserve remains useful. Endpoints live in the `model_chain` config section and reference credentials by environment-variable name only.
- `core/provider_policy.py` (`ProviderStack`) is the shared glue that builds the router's tier-to-handler map from the cloud chain and the one `OllamaManager`. It is not a second router: it owns no credentials, no HTTP, and no tier ordering. Callers that already accept an injected model keep doing so; the stack is the default they use when nothing is injected.
- Provider observability lives in the existing `llm_usage_events` table: `status`, `latency_ms`, `error_type`, and `fallback_from` make provider failure and fallback frequency answerable, and each link records its own `provider`/`model` so a non-DeepSeek gateway is not mislabelled. The per-link client logs its own attempts; the router logs the rest without duplicating them. `RoutingResult.model` reports the chain link that actually answered. No credential is recorded.
- Module 5.1 adds the data layer for usage economics. Durable LLMUsageEvent rows live in the existing Trial Record database and are written by the real 1.2 writer/read through the real 1.3 query API. CostROIDataLayer joins only exact trial_id values, counts only successful events, keeps unlinked spend separate, measures kept/submitted survivors, and reports WorldQuant acceptance as unavailable because no accepted Trial Record state exists. It does not render Dashboard 7.1 or invent token prices.

External platform facts must be separated from repository configuration. The code currently defines six configured regions (`USA`, `GLB`, `EUR`, `ASI`, `CHN`, `IND`), but this is not proof of the complete current WorldQuant platform capability set.

## 5. Data And Operator Discovery

- `data_fetcher/data_field_fetcher.py`: authenticated WorldQuant field discovery, normalization, filtering, pagination, and cache writing.
- `data_fetcher/operator_fetcher.py`: operator discovery/cache support.
- `data_fetcher/smart_search.py`: search utilities over available metadata.
- `data_fetcher/dataset_drift_watchdog.py` (4.4): read-only comparison of real fresh field metadata against region/delay/universe cache files; reports staleness and structural drift without refreshing the inspected cache.
- `data_fetcher/market_data.py`: provider-independent historical market-data interface used by the Market Regime Tagger.

Field caches follow `data_fields_cache_<REGION>_<DELAY>_<UNIVERSE>.json`. Empty or partial provider responses must not be interpreted as mass field removal.

## 6. Expression Generation

- `core/template_generator.py`: generation routing and primary expression construction.
- `core/algorithmic_template_generator.py`: deterministic fallback generator.
- `ollama/ollama_manager.py`: local-model generation interface.
- `ollama/region_theme_manager.py`: region-aware generation themes.
- `core/template_validator.py`: syntactic/structural validation.
- `core/fast_expr_ast.py` and `core/expression_compiler.py`: expression parsing/compilation support.
- `core/template_similarity.py`: expression similarity support.
- `core/mining/duplicate_detector.py`: canonical duplicate detector for the mining/critic path.

The separate `ollama/duplicate_detector.py` remains historical/provider-side code; new research decisions should use the reconciled canonical mining detector unless a later explicit migration changes ownership.

Generation does not prove an alpha is economically meaningful or statistically valid. It produces candidates for screening.

## 7. Pre-Simulation Screening

### Rule Book (1.5/1.6)

- `rule_book/ingestion.py` parses rule sources.
- `rule_book/rule_engine.py` versions, classifies, and executes hard/soft rules.
- Hard failures block candidates. Rule verdicts remain auditable evidence.
- The same Rule Book is reused by self-evolution governance for generated code proposals.

### Critic AI (2.1)

- `core/critic/critic_ai.py` screens expressions before a simulation slot is spent.
- It consumes rule verdicts and canonical duplicate detection.
- It persists its verdict through `MemoryBankWriter`.
- A Critic rejection marks the Trial Record rejected and prevents submission.

Critic output is advisory screening evidence, not statistical proof. Regret Ledger can later identify Critic disagreements without resurrecting trials automatically.

## 8. Simulation Layer

- `core/simulator_tester.py` owns WorldQuant simulation request construction, submission, monitoring, result parsing, and `SimulationResult`.
- `SimulationSettings` carries region, universe, instrument type, delay, decay, neutralization, truncation, pasteurization, unit handling, NaN handling, maximum trade, language, visualization, and test period.
- `SimulationResult` carries metrics, API identifiers, checks, raw data, exact daily PnL when exposed, and the Trial Record ID assigned by `ResearchPipeline`.
- `core/slot_manager.py` and `core/simulation_counter.py` support existing operational pacing/counting. Module 3.3 provides a deterministic scheduling preview, but it is not atomically coupled to submission.

Research risks that remain relevant at this layer include lookahead, survivorship bias, target leakage, unavailable point-in-time universes, transaction costs, slippage, turnover, and in-sample selection. A WorldQuant simulation success flag alone does not resolve them.

## 9. Storage Architecture

### Trial Record Storage (1.1)

- `storage/trial_record_storage.py` owns the canonical SQLite schema, migrations, Trial Record dataclass, daily PnL table, and lineage table.
- One Trial Record exists per attempted research trial, including rejected and failed attempts.
- Canonical fields include expression, datasets/operators, region/universe, hypothesis, metrics, full available daily PnL, Critic/Defender verdicts, prompt/config version, final decision, lineage, archive time, and retention tier.

### Memory Bank APIs

- `memory_bank/ingest_api.py` (1.2): only supported convenience write/patch boundary. Unknown fields and illegal write-once patches fail explicitly.
- `memory_bank/query_api.py` (1.3): supported query/read boundary for downstream analytics.
- Direct storage access should remain limited to storage ownership/tests; roadmap modules should use 1.2/1.3.

### Legacy backtest storage

- `storage/backtest_storage.py` stores operational `SimulationResult` rows and regional results.
- `ResearchPipeline` currently dual-writes simulation evidence to Trial Records and BacktestStorage because existing regional/operational consumers still depend on the legacy schema.
- This is intentional compatibility, not two competing Trial Record systems.

## 10. ResearchPipeline Integration Bridge

`core/research_pipeline.py` owns orchestration only. It does not generate expressions, submit HTTP simulations, implement rule logic, or calculate Defender statistics.

Public operations:

- `build_default(...)`: constructs Memory Bank writer/query, Rule Book, BacktestStorage, Critic, and the canonical six-check Defender battery.
- `screen_candidate(...)`: rule-checks, creates the Trial Record, runs Critic, and records pre-simulation rejection.
- `record_submission_failure(...)`: retains failed submission attempts.
- `finalize_simulation(...)`: patches metrics/PnL, mirrors legacy storage, and invokes configured Defender for successful simulations.

This bridge is the canonical way the original miner reaches the new research layer.

### Post-Trial Research Orchestrator

`core/orchestration/research_orchestrator.py` is the single lifecycle and
ordering layer after `ResearchPipeline.finalize_simulation()`. It does not
reimplement any research module. `SimulatorTester` invokes it only after the
canonical Trial Record finalization succeeds.

- State, attempts, failure reasons, result references, and chronological events
  are persisted under the existing `TrialRecord.metrics.orchestration` object
  through 1.2. Existing verdict fields remain canonical.
- Per-Trial in-process locks plus persisted completed-stage state prevent
  refreshes, repeated Analyze actions, and concurrent local calls from
  duplicating completed work. A new process resumes from persisted evidence.
- Automatic eligible work includes provenance Leakage, basic health capture,
  cost/usage readback, Alert 7.4 evaluation, and Digest 7.3 availability.
  Crowding and Portfolio wait for comparison evidence; Skeptic waits for a
  survivor and PnL; Judge waits for Critic, Defender, and Skeptic. Retirement
  is assessed only with sufficient history and is never applied automatically.
- A failure preserves prior evidence, persists `FAILED`, and stops that run.
  Failed work is explicitly retryable; blocked work records its prerequisite.
- Explainer, Region/Universe Advisor, Research Git, calibration, irreversible
  submission, retirement application, self-modification, and live Sleep Mode
  remain outside automatic post-Trial execution.

## 11. Defender Architecture

### Defender Orchestrator (2.2)

- `core/defender/defender_ai.py` is complete as an orchestrator.
- It requires exactly six injected objects implementing `DefenderSubCheck`.
- Every check returns the shared immutable `SubCheckResult` from `core/defender/contracts.py`.
- It averages supplied scores, concatenates named reasoning, deduplicates hardened-variant suggestions, preserves each complete sub-check result, and persists a `DefenderVerdict` through 1.2.
- It contains no DSR, PBO, transfer, correlation, regime, or complexity mathematics.
- Canonical construction is `ResearchPipeline.build_defender(...)`, which creates real 2.3–2.8 in roadmap order from shared writer/query/backtest/market-data dependencies.
- `ResearchPipeline.build_default()` installs that real battery automatically; `EnhancedTemplateGeneratorV3` therefore reaches it through the normal production composition path.
- One failed/unavailable real check prevents a partial aggregate. ResearchPipeline records the typed unavailable reason on the same Trial Record and persists no favorable partial verdict.

The orchestrator and full real battery are now both complete and canonically wired. The six score fields retain different diagnostic meanings; their equal arithmetic mean is the current orchestration contract, not a claim of statistical calibration.

### 2.3 DSR

- `core/defender/dsr_calculator.py` computes Deflated Sharpe Ratio using candidate evidence and comparable-trial count from Memory Bank.
- It corrects for multiple trials but does not prove economic rationale, eliminate leakage, or replace out-of-sample validation.

### 2.4 PBO/CSCV

- `core/defender/pbo_calculator.py` performs CSCV over aligned full daily PnL series and reports raw PBO/fold evidence.
- It requires sufficient aligned observations and comparable candidates; it must not silently manufacture evidence from summary metrics.

### 2.5 Cross-Region Transfer

- `core/defender/cross_region_transfer.py` reads the source Trial Record through 1.3 and existing EUR/GLB/IND results through BacktestStorage.
- It never submits missing simulations. Missing evidence is an error, not an assumed failure or success.

### 2.6 Correlation-To-Fleet

```text
DefenderAI
   -> CorrelationToFleetWrapper.evaluate(simulation_result)
      -> CorrelationFleetMonitor.evaluate_candidate(expression=..., returns=...)
         -> MemoryBankQueryAPI selects non-archived kept/submitted fleet
         -> CorrelationTracker calculates aligned pairwise correlations
      <- complete 3.2 mapping
   <- SubCheckResult(details=complete mapping)
```

- 2.6 contains adaptation only.
- 3.2 owns stable selection, fleet construction, score semantics, and missing-pair behavior.
- `CorrelationTracker` owns pairwise mathematics/alignment.
- The score is non-redundancy `1 - max(abs(valid correlation))`; it is not a calibrated probability of truth.
- Empty fleet and no valid comparisons produce a conservative 0.0 with explicit reasoning, not a fake safe result.

### 2.7 Regime-Conditioned Breakdown

- `core/defender/regime_breakdown.py` reads the target Trial Record through real 1.3 and obtains benchmark regime windows from real 4.1.
- It produces combined-classification, trend, and volatility views with exact matched dates, coverage, observation count, total/mean/dispersion PnL, positive-observation fraction, and insufficient-evidence state.
- Stored values are treated as PnL of unspecified units. It does not invent regime Sharpe or compounded returns.
- Alignment uses exact ISO calendar boundaries with no shifting or filling. Unmatched PnL dates are preserved; overlapping windows are rejected as ambiguous.
- Its required Defender score is an explicitly non-calibrated regime-balance diagnostic over sufficiently sampled regimes, not a final alpha decision.

### 2.8 Pipeline Complexity Penalty

- `core/defender/complexity_penalty.py` is the sixth real Defender check.
- It reads real 1.12 genealogy through 1.3 and counts the candidate's connected stored family, not global trials or repository size.
- It accepts `TrialRecord.metrics["variant_count"]` only as an explicit, traceable fallback when genealogy cannot establish a usable family count.
- Its bounded formula is `log(n) / (log(n) + log(reference_count))`, default reference count 100. Larger relevant search families receive larger penalties with diminishing marginal growth.
- It preserves the count/source/formula/partial-lineage evidence in `SubCheckResult.details`. The Defender score projection is `1 - penalty`; this field is required by 2.2 but is explicitly not a probability.
- It performs no DSR/PBO calculation, simulation, submission, write, lineage mutation, or final decision.

## 12. Mining And Fleet Intelligence

- `core/mining/mining_coordinator.py`: continuous mining coordination.
- `core/mining/search_strategy.py`: existing search strategy selection.
- `core/mining/correlation_tracker.py`: low-level pairwise correlation implementation and existing tracking behavior.
- `core/mining/correlation_fleet_monitor.py` (3.2): reads active stable Trial Records, builds the matrix, and evaluates candidate redundancy.
- `evolution/advanced_bandits.py` (3.6): idea scoring/priority ranking using measured field/operator evidence; does not consume simulation budget.
- `evolution/alpha_quality_monitor.py` (3.4): alpha health/decay monitoring extension over the existing quality monitor.

3.1 and 3.3 are both built, and they are **not** the same kind of layer. `core/scheduling/slot_budget_negotiator.py` (3.3) orders candidates and reserves nothing; its own comment at `core/scheduling/slot_budget_negotiator.py:90` calls it a dry-run layer that leaves submission authorization to the Quartermaster. `core/multiple_testing/budget_tracker.py` (3.1) has two halves: `status()` is the read-only quarter accounting §20 describes, while `reserve()` and `consume()` delegate to B5's governance gate at `core/multiple_testing/budget_tracker.py:105`, so a call through them **is** a binding reservation that spends program budget. Atomic reservation at submission is therefore not future work: the production path reserves twice before any request is posted — program budget per round at `core/runtime/controller.py:814`, and a slot per batch at `core/simulation/jobs.py:704`, whose store takes the write lock up front. Neither of those goes through 3.1, which nothing under `core/` calls; it is a compatibility façade over the same gate. Current bandit ranking must still not be confused with budget allocation.

## 13. Memory And Learning Views

These modules analyze or enrich Trial Record history; their existence does not automatically mean every live GUI path displays them.

- `memory_bank/intelligence_ledger.py` (1.7): dataset/operator survival evidence.
- `memory_bank/research_notebook.py` (1.8): research-session narrative/reporting.
- `memory_bank/lessons_learned.py` (1.9): repeated patterns extracted from history.
- `memory_bank/mistake_tracker.py` / historical numbered file (1.10): failure taxonomy.
- `memory_bank/prompt_memory.py` (1.11): prompt/config outcome history.
- `memory_bank/genealogy.py` (1.12): parent/child alpha lineage views.
- `memory_bank/regret_ledger.py` (1.13): read-only re-evaluation of Critic-rejected trials and disagreement reporting.
- `core/researcher/researcher_ai.py` (2.11): read-only hypothesis proposals grounded in 1.7 survival scorecards and 1.9 failure patterns; it does not generate expressions.
- `memory_bank/pruning_engine.py` (1.4): retention/archive behavior over schema fields reserved from day one.
- `memory_bank/fixtures.py`: shared synthetic Trial Record fixtures for tests.

Storage-side historical analysis also exists in `storage/retrospect.py`, `storage/regroup.py`, and `storage/cluster_analysis.py`. New roadmap modules should extend or adapt these where specified instead of creating parallel stores.

## 14. Market And Domain Intelligence

- `core/market_regime.py` (4.1): classifies historical market windows through the canonical market-data interface. It does not evaluate alpha performance; 2.7 (`core/defender/regime_breakdown.py`, §11) owns joining regimes to alpha PnL.
- `data_fetcher/dataset_drift_watchdog.py` (4.4): detects schema/coverage/cache drift without mutating caches.
- 4.2 crowding/uniqueness and 4.3 region/universe advice are implemented as
  read-only advisory layers; 4.3 consumes 1.7 scope evidence and optional
  precomputed 4.2 crowding results.

## 15. Evolution And Self-Modification

### Research evolution

- `evolution/alpha_evolution_engine.py`: expression mutation/evolution.
- `evolution/self_optimizer.py`: operational parameter optimization.
- `evolution/on_the_fly_tester.py`: immediate testing support.
- `evolution/advanced_bandits.py`: evidence-based idea priority.
- `evolution/alpha_quality_monitor.py`: ongoing health tracking.

### Code self-evolution safety

- `self_evolution/code_generator.py`: proposes code.
- `self_evolution/code_evaluator.py`: low-level evaluation utility.
- `self_evolution/governance_gate.py` (6.1): fail-closed proposal/diff/rule/human-review boundary.
- `self_evolution/lockdown_policy.py` (6.2): non-configurable protection for self-evolution, Rule Book, Memory Bank, Trial storage, and Defender paths.
- `self_evolution/evolution_executor.py`: production self-evolution orchestration; generation stops at review, and only exact approved content may be written/evaluated/integrated.

No clean generated proposal is auto-approved. Protected-path changes require explicit human review. Sleep Mode must never create an alternate unattended write/execute path.

## 16. Configuration And Regions

- `core/region_config.py` is the authoritative repository mapping for configured region defaults, universes, delays, and neutralizations.
- `core/config/` owns application configuration loading/management.
- `SimulationSettings` is the canonical runtime simulation settings object.

Repository configuration is evidence of what this application supports, not proof of all currently available WorldQuant settings. New platform-specific rules require authenticated ground-truth inspection before being hard-coded.

## 17. Current Completion Boundary

Implemented and connected core path:

- Trial Record storage/write/query
- Rule Book
- Critic pre-screen
- Simulator bridge and full available PnL persistence
- Defender orchestrator
- DSR, PBO/CSCV, cross-region transfer, correlation-to-fleet, regime breakdown
- pipeline complexity penalty
- Correlation fleet monitor
- alpha health and idea scoring
- market regime tagging and dataset drift detection
- self-evolution governance and lockdown

Important incomplete boundaries:

- All six real sub-check implementations 2.3–2.8 are constructed together by the canonical production pipeline and verified end to end.
- Defender availability still depends on complete evidence for every check, including market benchmark data and regional results; unavailable evidence is recorded without a partial verdict.
- Default `ResearchPipeline` constructs the six-check Defender battery; individual checks may report `unavailable` when real evidence is missing.
- Successful simulations remain pending; final Judge/portfolio acceptance is advisory and requires explicit downstream calls.
- Unified dashboard, digest, and alert evaluators are implemented as read-only/on-demand consumers; they are not event-driven after Trial creation.
- Slot-budget scheduling (3.3) is a read-only ordering layer by design. Program-wide multiple-testing accounting (3.1) is read-only only in its `status()` half; its `reserve()`/`consume()` bind through to the governance gate. What is incomplete is that neither module is on the production path — the runtime reserves budget and slots directly, so two layers exist for one job. §12 names both call sites; atomic reservation at submission is built, not future work.
- Portfolio Manager, Skeptic, Planner, and Judge are implemented as advisory layers; Judge's real disagreement validation remains pending.
- Module 2.10 Leakage-specific Bias Detector is implemented as a deterministic advisory agent outside the six-check Defender battery. It reads Trial Records through 1.3, consumes explicit metadata through the read-only DataFieldProvenanceCatalog adapter over DataFieldFetcher, and persists a canonical AgentVerdictEnvelope to leakage_verdict through 1.2. It distinguishes suspected point-in-time, survivorship, and revision risks from no detected evidence and insufficient provenance.
- Module 2.9 Explainer AI is implemented as an advisory downstream agent. It reads survivor evidence through 1.3, uses the shared configured chat-model boundary, writes an AgentVerdictEnvelope to explainer_verdict through 1.2, and never changes Defender or keep/reject state. Its structured payload separates observed facts, tentative interpretations, mechanisms, and limitations. RAG remains deferred to 8.3.
- Sleep Mode is implemented as the fail-closed dry-run orchestrator described in §20's 8.1 boundary. Live unattended execution remains deliberately deferred, and the conditions are stated there.

## 18. Quant Research Guarantees And Non-Guarantees

The architecture is designed to retain evidence and separate responsibilities, but it does not automatically make every alpha valid.

Required checks across future work:

- Lookahead: verify every shift, rolling window, alignment, and feature timestamp.
- Survivorship: use point-in-time universes and membership where available.
- Leakage: prevent revised/future information entering features.
- Selection: retain all trials; use DSR/PBO and out-of-sample or walk-forward evidence.
- Trading realism: include transaction costs, nonzero slippage, turnover, liquidity/capacity, and realistic execution assumptions.
- Missing data: never silently zero-fill or drop observations without documented justification.
- Economic meaning: statistical scores do not replace a defensible hypothesis.

Correlation-to-fleet proves only redundancy relative to the stored active stable over available aligned PnL. It does not prove causality, robustness, profitability after costs, or future performance.

## 19. Ownership Rules For Future Modules

- Use `ResearchPipeline` to connect operational simulation to research records.
- Use Memory Bank 1.2/1.3 instead of direct SQL in roadmap modules.
- Use `CorrelationFleetMonitor` for fleet logic and `CorrelationTracker` only underneath it.
- Use existing `DefenderSubCheck`/`SubCheckResult`; do not create another Defender result family.
- Use `MarketRegimeTagger` from 4.1 for 2.7; do not rebuild regime classification.
- Keep agent opinions advisory and ground them in stored numerical evidence.
- Do not mark a module complete because a file exists; require real dependencies, failure tests, integration evidence, and a development-state entry.
- Update this file and `docs/development_state.md` whenever architecture changes.

## 20. Next Sequential Work

Module 2.15 Judge AI is implemented — `core/judge/judge_ai.py`, described in this section's
Module 2.15 entry below. What remains deferred is its **validation**: a real persisted
disagreement corpus across Critic, Defender, and Skeptic verdicts, with enough cases for
held-out validation. Do not fabricate that corpus.
### Module 2.14 Planner AI

Implemented as `core/planner/planner_ai.py`. It aggregates the real 3.6
`IdeaPriorityScorer` output (and therefore 1.7 ledger evidence) with
caller-supplied, explicitly identified deadline/Pyramid inputs and RuleBook
restrictions. Missing platform facts remain unknown; the module emits
direction-only ranked signals and never generates expressions or schedules
simulations.
### Module 3.1 Program-wide Multiple-Testing Budget

`core/multiple_testing/budget_tracker.py` reads quarter Trial Records only
through 1.3 and emits deterministic `BudgetStatus` data. The current policy is
explicit Bonferroni-style alpha accounting (`fwer_target / planned_trial_budget`)
over all distinct Trial Record IDs, including failed and rejected attempts.
This is separate from per-alpha DSR/PBO and is not a claim of calibrated FWER.

That paragraph describes `status()`, which is the whole of this module's
read-only surface and was the whole module when this entry was written. It has
since gained a second half: `reserve()` and `consume()` delegate to the
governance gate the module constructs in `__init__`, so calling them holds and
spends real program budget rather than reporting on it. Both halves are one
class on purpose — the accounting view and the compatibility façade over the
gate — and §12 records that the production runtime uses the gate directly and
reaches neither.
### Module 3.3 Simulation Slot / Budget Negotiator

`core/scheduling/slot_budget_negotiator.py` is a transient ordering layer over
the existing `SlotManager` and `SimulationCounter`. It consumes 2.14/3.6
priority signals, respects current idle-slot layout and daily allowance, keeps
deferred candidates, and returns data compatible with `SimulatorTester`.
It does not submit, reserve, increment counters, or create persistence; those
state transitions remain with the existing submission caller.
### Module 7.1 Unified Dashboard

The existing Tkinter Dashboard tab uses `UnifiedDashboardPanel` as the Trial
Research Workbench. Its table and metrics remain backed by the canonical
`core/dashboard/funnel_view.py` 7.1 data layer. Selecting a Trial shows its
persisted lifecycle, blockers, evidence, and real event timeline. `Refresh` is
read-only. `Analyze Trial` and `Retry Failed` call the shared post-Trial
orchestrator in a background thread; the Dashboard does not reimplement agents
or query logic. WorldQuant acceptance remains unavailable until the platform
persists a real accepted state.
### Module 7.3 Daily/Weekly Digest

`core/digest/digest_generator.py` is a content-only read layer. It queries
Trial Records through 1.3 for an explicit timezone-aware window and reuses the
1.8 notebook renderer for research notes. It emits reusable `DigestResult`
Markdown for future 7.4 delivery; it does not schedule, send, persist, or
modify research state.
### Module 7.4 Alert System

`core/alerts/alert_system.py` consumes existing Defender, RuleBook, scheduler,
dataset-drift, and Ollama-health outputs and emits reusable `AlertEvent`
objects. Event IDs are deterministic from source/type/entity/condition/window,
and repeated observations are suppressed within the evaluator instance. The
module is intentionally content/event-only: delivery, scheduling,
acknowledgement, and resolution remain outside its boundary. The post-Trial
orchestrator retains emitted events and deterministic IDs inside the existing
Trial orchestration metrics; no second alert database or delivery system exists.
### Module 2.12 Portfolio Manager AI

`core/portfolio/portfolio_manager_ai.py` consumes the existing 2.2 Defender
verdict and 3.2 Correlation Fleet Monitor result. It emits an advisory,
non-persistent `MarginalValueResult` using a transparent weighted geometric
mean of standalone quality and fleet non-redundancy. It never recomputes
correlations, changes the fleet, or decides submission.
### Module 2.13 Skeptic / Red-Team AI

`core/skeptic/skeptic_ai.py` reads survivor Trial Records through 1.3 and
persists a canonical `AgentVerdictEnvelope` through 1.2 into the dedicated
`skeptic_verdict` field. It runs deterministic PnL perturbations and a narrow
expression timing-suspicion check. It does not duplicate Defender or 2.10
provenance logic, alter decisions, or submit simulations.
### Module 5.2 Prompt/Config A-B Testing

`core/experiments/prompt_ab_testing.py` compares supplied prompt/configuration
variants without generating, rewriting, deploying, or persisting them. Historical
version outcomes come from `PromptMemory` (1.11) over the public 1.3 query API;
the existing `SelfOptimizer` is only observed for its current parameter snapshot.
Binary survival outcomes use a pooled-proportion normal approximation, continuous
metrics use a Welch-style mean comparison, and explicitly paired observations use
matched IDs. Multi-variant comparisons apply Bonferroni correction. Results are
deterministic, advisory, and return `NO_CLEAR_WINNER` when evidence or practical
effect is insufficient.
### Module 4.2 Crowding/Uniqueness Estimator

`core/crowding/crowding_estimator.py` evaluates one candidate against a queried
population through 1.3. It reuses the structural ownership of
`storage/cluster_analysis.py`, which now exposes deterministic token/skeleton
features and component-level similarity evidence. 1.12 genealogy is read for
family annotations, while `AlphaRegrouper` contributes operator-group context.
The result is a bounded advisory heuristic: maximum pairwise structural
similarity is crowding, and its explicit complement is reported as higher
uniqueness only when comparison evidence exists. Literal duplicate detection,
performance retrospection, and economic portfolio conclusions remain outside
this module.
### Module 3.5 Alpha Retirement Policy

`core/retirement/alpha_retirement_policy.py` consumes the existing 3.4
`AlphaHealthStatus`, 2.12 `MarginalValueResult`, and 1.12 lineage traversal.
It emits an auditable `RetirementDecision` and applies only a reversible
`tracking_status` change through the canonical 1.2 writer. Retirement requires
sufficient 3.4 degradation evidence plus evidence-sufficient low marginal value;
healthy-but-redundant alphas remain tracked because redundancy is not a health
failure. No Trial Records, PnL, verdicts, or lineage are deleted.
### Module 7.2 Consultant Chat Mode

`core/consultant/consultant_chat.py` is a read-only research-history Q&A layer.
It retrieves bounded, filtered Trial Records through 1.3, renders the retrieved
records through the existing 1.8 notebook renderer, and adds matching recurring
failure patterns from 1.9. The compact evidence packet is sent through the
existing `ChatModel` boundary. Answers must cite retrieved evidence IDs and are
rejected when citations are missing or unknown; no chat path can write research
state, run simulations, or submit candidates. Date, region, and status parsing
is deterministic, and no separate database or vector/RAG platform is created.
### Module 4.3 Region/Universe Advisor

`core/region_advisor/region_universe_advisor.py` consumes the additive
region/universe aggregates exposed by 1.7 and optionally accepts precomputed
4.2 `CrowdingResult` evidence. It ranks scopes with an explicit sample-size
adjusted survival score, applies crowding only as a secondary diversification
penalty, and emits immutable advisory recommendations. Pending and unscoped
records are never turned into positive or negative scope evidence. The module
does not generate expressions, run simulations, modify Trial Records, or act as
the Planner.
### Module 2.15 Judge AI

`core/judge/judge_ai.py` arbitrates existing Critic, Defender, and Skeptic
verdicts without replacing them or changing the Trial Record final decision.
It gives priority to persisted Defender numerical evidence, then concrete
Skeptic perturbations and Critic findings, and only then written reasoning.
The deterministic policy supports `KEEP`, `REJECT`, and `UNRESOLVED`; an
optional existing `ChatModel` may explain the result but cannot choose the
verdict or cite evidence outside the compact packet. Results persist in the
dedicated 1.2/1.3 `judge_verdict` field. Implementation is complete, while
real production disagreement and held-out validation remain pending because
the current Trial Record population is empty.
### Module 5.4 Confidence Calibration Tracker

`core/calibration/confidence_calibration.py` is a deterministic, read-only
reporting layer over 1.3 Trial Records. It keeps each agent/source separate and
computes Brier-style metrics only when a source is explicitly declared to be a
probability of the configured binary outcome. Current Critic/Skeptic confidence,
Judge output, and Defender's mixed diagnostic aggregate are therefore reported
as semantically unavailable rather than silently combined. Reports preserve
trial/verdict provenance, remove duplicate observation identities, expose
sample sufficiency and reliability bins, and provide bounded overall/recent
summaries. The tracker never modifies confidence, agents, prompts, routing,
thresholds, decisions, or Trial Records.

### Sleep Mode 8.1 boundary

`core/sleep_mode/sleep_mode.py` is a fail-closed dry-run orchestrator. It consumes existing candidates, rechecks them through RuleBook, previews (without reserving) 3.3 capacity, reuses 7.3 for a morning digest, and may read the shared post-Trial state through `preview_trial()`. It cannot execute analysis stages, submit simulations, modify code/rules/prompts, write Trial Records, or send external alerts. Live unattended execution remains blocked, and of the two conditions this entry originally set only one is still open. Submission capacity reservation **is** atomic now: program budget per round and a simulation slot per batch, both taken before any request is posted, at the two call sites §12 names. What remains missing is operational battle-test evidence for 6.1/6.2, and nothing in this repository has produced any against the live platform.

### Second-Opinion Ensemble 8.2 boundary

`core/ensemble/second_opinion.py` sends the same hypothesis to the configured DeepSeek and Ollama providers, validates both structured opinions, and emits agreement or human-review-required disagreement. It consumes the existing 5.3 routing configuration but does not resolve disagreement, persist decisions, modify prompts, submit simulations, or replace Critic/Defender/Judge.

### Paper/PDF Ingestion 8.4 boundary

`core/papers/paper_ingestion.py` reads local academic PDFs/text, extracts bounded verbatim research-oriented sentences with page provenance and stable content identity, and exposes seed packets for Researcher 2.11. It does not evaluate papers, paraphrase claims, generate expressions, score hypotheses, or persist Trial Records. 8.3 may consume its provenance-preserving seeds for grounded explanation later.

### RAG-grounded Explainer 8.3 boundary

`core/explainer/rag_grounded_explainer.py` is an optional grounding adapter around the existing 2.9 contract. It retrieves bounded 8.4 paper seeds, supplies exact excerpts to the model, and accepts output only when every citation names a snippet retrieved for that request. It persists through the existing `explainer_verdict` field and remains advisory. It does not replace 2.9, evaluate papers, validate alphas, create a second memory store, or accept hallucinated citations.

### Plugin System 8.5 boundary

`core/plugins/plugin_system.py` provides versioned, capability-scoped infrastructure for future trusted plugins. Plugins register through `PluginManifest`/`AlphaForgePlugin`, receive read-only payload and explicitly granted services, and return isolated execution results. The registry does not modify the core loop or expose submission, Trial Record writes, prompts, or self-modification. In-process Python plugins are not an OS sandbox; untrusted code requires an external process/container boundary.
