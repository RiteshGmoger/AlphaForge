# Development State

## Completed modules
- 5.1 Cost/ROI Dashboard Data Layer
- 5.3 Per-role Model Routing Config
- 2.8 Defender AI — Pipeline Complexity Penalty
- 2.9 Explainer AI
- 2.10 Leakage-specific Bias Detector
- 2.7 Defender AI — Regime-Conditioned Breakdown
- 2.6 Defender AI — Correlation-to-Fleet Wrapper
- 6.2 Self-Modification Lockdown Policy
- 6.1 Self-Evolution Governance Gate
- 4.4 Dataset Drift / Schema Watchdog
- 4.1 Market Regime Tagger
- 3.6 Idea Scoring / Priority Queue
- 3.4 Alpha Health Monitor / Decay Detector
- 3.2 Correlation Fleet Monitor
- 0.1 Canonical Duplicate Detector
- 1.2 Memory Bank Write API
- 1.3 Memory Bank Query API
- 1.6 Rule Book / Rule Engine
- 1.13 Regret Ledger
- 2.1 Critic AI
- 2.2 Defender AI — Orchestrator
- 2.3 Defender AI — DSR Calculator
- 2.4 Defender AI — PBO/CSCV Calculator
- 2.5 Defender AI — Cross-Region Transfer Tester

## Current status
Module 2.2 is now finalized and verified with the canonical production composition of all six real checks 2.3–2.8. `ResearchPipeline.build_default()` constructs this battery by default, while `ResearchPipeline.build_defender(...)` is the explicit shared composition boundary used by production and deterministic integration tests. The orchestrator remains pure aggregation and persists one complete verdict through real 1.2.

Module 2.8 is complete. It uses the real 1.12 genealogy traversal through 1.3 when a connected stored family exists, accepts only an explicitly named `metrics["variant_count"]` proxy when genealogy is unavailable/partial, and emits a bounded deterministic complexity penalty through the canonical 2.2 `SubCheckResult` contract. No DSR/PBO, simulation, write, or lineage mutation logic is inside 2.8.

Module 2.7 is complete and verified against real 1.3 Trial Record PnL and real 4.1 regime-window labels. It reports sample-aware PnL diagnostics by combined classification, trend regime, and volatility regime without defining regimes, calculating a false Sharpe, changing Trial Records, or triggering simulations.

Module 2.6 is complete and verified against the real Module 3.2 implementation. It remains a pure adapter: it delegates candidate expression/returns to `CorrelationFleetMonitor.evaluate_candidate(...)`, projects only the existing Defender-required score/reasoning fields, and preserves the complete 3.2 mapping in `SubCheckResult.details`.

Module 6.2 is implemented and verified as the single non-configurable protected-path policy inside 6.1. It identifies safety-critical targets and forces an explicit protected-path review requirement without creating a second gate or weakening 6.1's approval binding.

Module 6.1 is implemented and verified as the authoritative fail-closed boundary in front of self-evolution file writes, code evaluation, module loading, and integration. Generated proposals stop at human review; no clean proposal is auto-approved.

Module 4.4 is implemented and verified. It compares discovered region-specific WorldQuant field caches with a fresh response from the real `DataFieldFetcher`, reports structural drift and cache age separately, and never refreshes or mutates the inspected cache.

Module 4.1 is implemented and verified. Its former blocker was resolved by adding the canonical provider-independent historical market-data layer to the existing `data_fetcher` package; 4.1 consumes only that API and contains no downloader, alpha evaluation, simulation, or trial-decision logic.

Module 3.6 is implemented and verified as an additive extension of evolution/advanced_bandits.py using the real 1.7 DatasetOperatorLedger. It returns deterministic evidence scores and ranked results; it does not allocate or consume simulation budget.

Module 3.4 is implemented and verified as an additive extension of evolution/alpha_quality_monitor.py. The existing tracking, pruning, degradation, scoring, statistics, and removal behavior remains authoritative and unchanged.

Module 3.2 is implemented and verified. Module 2.6 remains adapter-only and was not rebuilt in this task; its existing boundary now consumes real 3.2 output successfully.

Module 2.5 is implemented and verified. It reads the USA source trial/expression through real 1.3 and existing EUR/GLB/IND Simulator results through the real BacktestStorage read API; it never submits simulations and classifies transfer using the Simulator result `success` field without inventing a metric threshold.

Module 2.4 is implemented and verified. It performs genuine CSCV across aligned full daily PnL series read through real 1.3, returns raw PBO and fold count, and emits a 2.2-compatible SubCheckResult without applying a pass/fail threshold.

Module 1.13 is implemented and verified. It reads Critic-rejected Trial Records through the real 1.3 API, accepts an explicit read-only re-evaluation trigger, and reports disagreements without modifying or resurrecting trials.

Module 2.2 is implemented and verified.

Module 2.3 is implemented and verified. It computes standard Deflated Sharpe Ratio from supplied Sharpe/PnL and comparable-trial count read through the real 1.3 query API, and returns an auditable 2.2-compatible SubCheckResult. It invokes exactly six injected sub-check interfaces, averages their supplied probability-of-real scores, combines their reasoning, preserves only their hardened-variant suggestions, and persists the Defender Verdict through the real 1.2 MemoryBankWriter.

## Architecture decisions
- Canonical Defender composition lives at `ResearchPipeline.build_defender(...)`: real `DSRCalculator`, `PBOCalculator`, `CrossRegionTransferTester`, `CorrelationToFleetWrapper(CorrelationFleetMonitor)`, `RegimeBreakdown(MarketRegimeTagger)`, and `PipelineComplexityPenalty(AlphaGenealogyTracker)`, in roadmap order 2.3–2.8.
- `ResearchPipeline.build_default()` now configures the canonical Defender automatically. Production 4.1 uses `MarketDataAPI(YFinanceProvider(), MarketDataCache("market_data_cache"))` unless a caller injects another canonical `MarketDataAPI`; tests inject a deterministic provider and explicit `RegimePolicy` without replacing 2.7.
- 2.2 aggregation is unchanged: exactly six `SubCheckResult` values are required, their bounded scores are averaged equally, written defense concatenates each check name and its actual reasoning, unique non-empty hardening suggestions are joined, and the complete per-check dictionaries remain individually inspectable.
- 2.2 does not produce a partial favorable verdict. If a real check raises an expected evidence/configuration error, `ResearchPipeline` records `defender_status="unavailable"` plus the exact error on the existing Trial Record and persists no `defender_verdict`.
- 2.8 lives at `core/defender/complexity_penalty.py`. `PipelineComplexityPenalty(query_api, genealogy_tracker, reference_count=100)` reads only through real 1.3 and real 1.12 public traversal; it returns the existing `SubCheckResult` with raw count/source/formula evidence in `details`.
- Preferred count: the in-store connected component of the candidate's lineage graph, discovered through 1.12 `family_tree(..., ancestor_depth=1, descendant_depth=1)` calls. This includes ancestors, descendants, siblings, and other connected stored family members while avoiding unrelated global trial counts. Dangling external parents make the evidence partial.
- Fallback count: only an explicit integer `TrialRecord.metrics["variant_count"]`, used when the preferred family is a singleton or partial. Invalid fallback values fail; missing partial lineage without fallback fails rather than becoming zero complexity. A complete singleton genealogy is count 1 and therefore zero penalty, with the limitation that unrecorded search variants cannot be inferred.
- Complexity formula: `penalty(n) = log(n) / (log(n) + log(reference_count))` for integer `n >= 1`; default `reference_count=100`. It is bounded in `[0, 1)`, deterministic, numerically stable for very large integer counts, zero at one, and monotonic. Defender's required score is the explicit projection `1 - penalty`, not a probability.
- 2.8 is conceptually separate from 2.3 DSR (multiple-testing correction), 2.4 PBO/CSCV (backtest overfitting), 2.5 transfer, 2.6 correlation, and 2.7 regime robustness. It does not calculate or call any of those checks.
- 2.7 lives at `core/defender/regime_breakdown.py`. `RegimeBreakdown(query_api, regime_tagger, min_observations=20)` reads a Trial Record with real 1.3, obtains authoritative windows from real 4.1 `MarketRegimeTagger.tag_region(...)`, and returns the canonical 2.2 `SubCheckResult`.
- Trial Record `pnl_series` is treated as date-keyed PnL with unspecified units, not assumed percentage returns. 2.7 therefore reports total/mean/sample-standard-deviation PnL and positive-observation fraction, but does not call any statistic Sharpe or annualize it.
- 4.1 labels are window-level. 2.7 attributes exact PnL dates only when they fall within a label's inclusive ISO-date boundaries, reports unmatched PnL dates, preserves all label windows, and rejects overlapping windows because they make single-attribution ambiguous.
- 2.6 lives at `core/defender/correlation_to_fleet.py`. `CorrelationFleetMonitorPort.evaluate_candidate(*, expression, returns)` is the structural boundary implemented by real 3.2's `CorrelationFleetMonitor`; 2.6 has no direct dependency on `CorrelationTracker`.
- CorrelationToFleetWrapper.evaluate(simulation_result) accepts the existing Defender input aliases (expression_text/expression/template and pnl_series/returns), delegates once to the injected 3.2 port, and returns the canonical SubCheckResult expected by 2.2.
- Real 3.2 supplies probability_of_real and reasoning; 2.6 deliberately derives neither. The complete raw 3.2 mapping is preserved in SubCheckResult.details.
- 2.6 contains no correlation mathematics, fleet lookup/storage, simulation submission, Memory Bank writes, or direct dependency on CorrelationTracker. Defender 2.2 remains the owner of verdict aggregation and persistence through 1.2.
- 2.5 lives at `core/defender/cross_region_transfer.py`; 1.3 identifies the source Trial Record and existing `BacktestStorage.get_results()` supplies newest persisted per-region Simulator results.
- 2.4 lives at `core/defender/pbo_calculator.py`; its even CSCV partition count is explicit and it compares the target against region/universe-comparable Trial Records with aligned full PnL dates.
- 1.13 lives at `memory_bank/regret_ledger.py`; it has no persistence or simulator dependency and consumes the real 2.1 verdict dictionary.
- 2.2 lives under `core/defender/`.
- 2.3–2.8 are represented by the replaceable `DefenderSubCheck` protocol and `SubCheckResult`; no statistical logic is implemented in 2.2.
- Defender verdicts are stored in the existing TrialRecord `defender_verdict` dict through 1.2 and read via 1.3.

## Blockers
- The historical Module 4.1 market-data blocker is resolved. No blocker remains for 4.1.
- None for Modules 1.13, 2.2, 2.3, 2.4, or 2.5.
- None for Modules 2.6 or 3.2.
- None for Module 2.7.
- None for Module 2.8.

## Next recommended step
Proceed to Module 2.14 Planner AI, Pyramid/Expert-aware. Module 5.1 now exposes machine-readable cost/ROI data for future Dashboard 7.1; no dashboard UI was added.

## 5.1 implementation record (2026-08-18)
- Status: COMPLETE.
- Created: core/cost_roi.py and tests/test_cost_roi.py.
- Modified: storage/trial_record_storage.py (migration 4 and durable llm_usage_events table), memory_bank/ingest_api.py, memory_bank/query_api.py, core/llm_client.py, core/explainer/explainer_ai.py, tests/test_memory_bank_query_api.py, this development record, and docs/system_architecture.md.
- Spend-log finding: no prior persistent token/cost log existed. The smallest missing surface was added to the existing Trial Record database, not a second database. LLMUsageEvent is deduplicated by event_id and supports trial_id, role, provider, model, tier, prompt/completion/total tokens, monetary_cost, timestamp, and request_id.
- Real logging path: DeepSeekChatClient records provider-returned usage metadata through the real 1.2 MemoryBankWriter. Production Explainer local/Ollama calls record an event with explicit missing token/cost fields when the provider exposes no usage metadata. No token counts or prices are fabricated.
- Real read path: MemoryBankQueryAPI.llm_usage() reads events through 1.3; CostROIDataLayer also queries Trial outcomes only through 1.3.
- Identity linkage: usage is joined to Trial Records only by exact trial_id. Null trial_id is unlinked spend; unknown trial_id is unmatched spend. No timestamp-only joins occur.
- Outcome semantics: survivors are final_decision kept or submitted, matching existing project survival semantics. The Trial Record contract has no WorldQuant accepted state; accepted_count is therefore zero, acceptance_data_available=false, and cost_per_accepted_alpha=None rather than a fabricated metric. submitted is not conflated with accepted.
- Aggregation formulas: total spend/tokens cover events in an explicit optional ISO timestamp window. Spend on survivors includes only linked events whose Trial Record is a survivor. cost_per_survivor = attributable survivor monetary spend / survivor count, only when all relevant monetary costs are known. Token totals preserve missing-usage counts. Monetary totals and cost metrics are unavailable when required costs are missing.
- Output: CostROIDataset is an on-demand, serializable data object with total events/spend/tokens, linked/unlinked/unmatched counts, missing-data counts, survivor metrics, acceptance availability, and breakdowns by role/provider/model/tier. It contains no dashboard UI.
- Duplicate/missing behavior: duplicate event_id writes are ignored by the existing storage contract; missing tokens/costs are not converted to zero; zero survivor/acceptance denominators return None.
- Verification: 68 focused tests passed across 5.1, real DeepSeek usage logging, 5.3 routing, 2.9, Trial Record storage, and 1.2/1.3. Compilation and git diff --check passed. Only the known /dev pytest-cache warning occurred.
- Limitations: Ollama commonly does not expose token usage through the current interface, provider pricing is not configured, and WorldQuant acceptance is not persisted. Dashboard 7.1 must display these as unavailable rather than infer them.

## 5.3 implementation record (2026-08-18)
- Status: COMPLETE.
- Created: core/model_routing.py and tests/test_model_routing.py.
- Modified: core/config/config_manager.py, core/explainer/explainer_ai.py, this development record, and docs/system_architecture.md.
- Confirmed current AgentVerdict role identifiers: critic_ai, defender_ai, explainer_ai, and leakage_bias_detector. template_generator is retained as the existing non-council LLM caller. No unimplemented Researcher/Judge/Planner role was invented.
- Tiers: reasoning, local, and default. Default preserves the existing DeepSeek-first behavior; local prefers Ollama/local before reasoning; reasoning prefers DeepSeek/reasoning before local. Algorithmic fallback remains last when the caller supplies its existing fallback handler.
- Default assignments: critic_ai=local, defender_ai=default, explainer_ai=reasoning, leakage_bias_detector=local, template_generator=reasoning. Critic, Defender, and Leakage are currently deterministic and therefore incur no model call despite having future-ready preferences.
- Configuration: the existing ConfigManager now owns one model_routing section with default_tier and roles. RoleRoutingConfig validates and exposes it, supports runtime changes, and provides an inspectable snapshot for future 5.1. No credentials, URLs, API keys, or provider authentication state are stored there.
- Call-time integration: production ExplainerAI resolves explainer_ai on every call through LLMRouter. Deterministic injected models remain supported for tests. Unknown roles use default tier and therefore the established reasoning-first behavior.
- Fallback ownership: LLMRouter orders caller-provided existing provider handlers and records attempted tiers/errors. It does not implement DeepSeek or Ollama clients. Provider calls remain in DeepSeekChatClient and OllamaManager. The specialized TemplateGenerator fallback internals were not rewritten.
- Failure behavior: unavailable/empty/erroring preferred tiers fall through to the other configured existing handler and then the caller-provided algorithmic fallback. Exhaustion without a fallback raises RoutingUnavailableError.
- Verification: 24 focused routing plus real Explainer regression tests passed. Tests cover all confirmed roles, unknown role default, preferred availability, unavailable-tier fallback, multiple roles, live config changes, algorithmic fallback, malformed tiers, and persisted real Explainer routing. Compilation passed.
- Limitations: only Explainer is currently a model-consuming Research Council agent. Critic, Defender, and Leakage are deterministic; their tier entries become active only if those modules later gain authorized model calls. 5.3 performs no cost accounting or adaptive routing.
- Next sequential module: 5.1 Cost/ROI Dashboard Data Layer.

## 2.10 implementation record (2026-08-18)
- Status: COMPLETE.
- Created: core/leakage/leakage_detector.py, core/leakage/__init__.py, data_fetcher/provenance.py, and tests/test_leakage_detector.py.
- Modified: storage/trial_record_storage.py (additive migration 3 and leakage_verdict), data_fetcher/__init__.py, memory_bank/ingest_api.py documentation, this development record, and docs/system_architecture.md.
- Leakage types: POINT_IN_TIME, SURVIVORSHIP, and DATA_REVISION. Findings are suspected risks, not proof or rejection decisions.
- Evidence model: DataFieldProvenanceCatalog is a read-only adapter over the real DataFieldFetcher public metadata surface. It preserves raw field metadata and extracts only explicit availability/effective/revision timestamps, point-in-time and survivorship flags, universe-construction type, and source version. Missing fields are never invented.
- Timing boundary: the canonical Trial Record created_at timestamp is the assessment cutoff. Explicit field availability/effective dates after that cutoff produce point-in-time findings. All compared timestamps must be timezone-aware ISO-8601 values.
- Survivorship: flagged only when metadata explicitly says survivorshipFree=false or universeConstruction=current_constituents. Merely current or refreshed metadata is not treated as proof.
- Revision: explicit isRevised=true or a revision timestamp after the trial cutoff is flagged. Ordinary updatedAt/cache refresh metadata is ignored.
- Uncertainty: explicit assessable metadata with no conflict returns no_evidence_of_leakage, which is not a clean proof. Missing timing/revision/universe provenance returns insufficient_evidence.
- Contract/persistence: LeakageBiasDetector.evaluate(trial_id) reads through real 1.3, returns the existing AgentVerdictEnvelope with grounded evidence and limitations, persists only leakage_verdict through real 1.2, and supports real 1.3 readback without creating another Trial Record.
- Scope: no DSR/PBO/correlation/regime statistics, no Defender/Critic modification, no simulation/submission, no automatic reject, and no direct SQLite access.
- Verification: 55 focused tests passed across 2.10, Trial Record migration, 1.2/1.3, and 2.9 regressions. Compilation and git diff --check passed. Only the known /dev pytest-cache warning occurred.
- Limitations: current WorldQuant field metadata often lacks complete historical publication, revision, and point-in-time-universe provenance. In those cases the honest result is insufficient evidence. The detector does not parse expression semantics or reconstruct vendor revision history.

## 2.9 implementation record (2026-08-17)
- Status: COMPLETE.
- Created: core/explainer/explainer_ai.py, core/explainer/__init__.py, core/llm_client.py, tests/test_explainer_ai.py.
- Modified: storage/trial_record_storage.py (additive migration 2 and explainer_verdict), core/critic/critic_ai.py (optional verdict_payload), and core/template_generator.py (shared DeepSeek client).
- 1.3 integration: ExplainerAI.explain(trial_id) reads the survivor Trial Record through MemoryBankQueryAPI.get_by_id; it does not inspect SQLite.
- Survivor boundary: only final_decision kept/submitted is explainable. Pending/rejected records are refused; 2.9 never decides survivor status.
- Output: existing AgentVerdictEnvelope with verdict advisory and structured payload containing mechanisms, observed facts, interpretations, limitations, source evidence, and advisory_only=true.
- Grounding: prompts include expression, hypothesis, metrics, region/universe, datasets/operators, and Defender evidence. Output must be valid JSON, preserve observed facts and limitations, and reference supplied evidence. Observed facts and interpretations remain separate.
- Model path: shared DeepSeekChatClient uses existing DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, and DEEPSEEK_MODEL conventions. The boundary is injectable for deterministic tests; no key is hard-coded.
- Persistence: written through MemoryBankWriter.log_trial into explainer_verdict and read back through 1.3. No duplicate Trial Record is created and the final decision is unchanged.
- Failure behavior: missing gateway, timeout, malformed/empty response, missing fields, or ungrounded facts raise ExplanationUnavailableError; no fabricated explanation is persisted.
- Scope: advisory only; no validation statistics, Defender mutation, simulation/submission, RAG, embeddings, or document retrieval.
- Verification: 56 focused tests passed across 2.9, Trial Record, 1.2/1.3, Critic, Defender, and pipeline regressions. Compilation and git diff --check passed. Only the known /dev pytest-cache warning occurred.
- Limitation: output is an economic hypothesis, not causal proof, calibrated probability, or evidence that an alpha is valid. Gateway availability remains external.

## 2.2 final six-check integration record (2026-08-17)
- Status: COMPLETE and canonically wired.
- Modified: `core/research_pipeline.py`, `core/enhanced_template_generator_v3.py`, `tests/test_research_pipeline_integration.py`, this development record, and `docs/system_architecture.md`. `core/defender/defender_ai.py` required no statistical or aggregation redesign.
- Production construction: `EnhancedTemplateGeneratorV3` calls `ResearchPipeline.build_default(...)`; `build_default` creates shared real 1.2 writer, real 1.3 query API, BacktestStorage, Rule Book, Critic, canonical market-data API, and then calls `ResearchPipeline.build_defender(...)`. That builder constructs exactly six real checks in order: 2.3 DSR, 2.4 PBO/CSCV, 2.5 cross-region, 2.6 wrapping real 3.2, 2.7 using real 4.1, and 2.8 using real 1.12.
- Dependency sharing: all six checks receive the same Trial Record query API; 2.5 receives the same BacktestStorage used by pipeline finalization; 2.6 receives a real `CorrelationFleetMonitor` over that query API; 2.7 receives a real `MarketRegimeTagger` over the configured canonical `MarketDataAPI`; 2.8 receives a real `AlphaGenealogyTracker` over that query API. No duplicate database or storage path is created.
- Aggregation: existing `DefenderAI` invokes all six sequentially, rejects non-`SubCheckResult` outputs, computes the arithmetic mean of the six supplied bounded scores, prefixes and joins their exact reasoning, deduplicates only actual hardened-variant suggestions, preserves every complete result through `dataclasses.asdict`, and creates one `DefenderVerdict`. It implements no specialist formulas.
- Written defense/hardening: canonical integration verifies all six check names and evidence appear in the persisted result and reasoning. With no real sub-check suggestion, `hardened_variant` remains `None`; 2.2 does not fabricate an expression.
- Persistence: `DefenderAI` writes only `{"defender_verdict": verdict.to_dict()}` through the injected real `MemoryBankWriter.log_trial(..., trial_id=target_trial_id)`. Readback through real 1.3 returns the same six individually inspectable results. No direct SQL exists in 2.2 or the composition path.
- Canonical integration fixture: `tests/test_research_pipeline_integration.py::_system` now uses `ResearchPipeline.build_defender(...)` and a deterministic real `MarketDataAPI`; historical `future_2_6_test_double`, `future_2_7_test_double`, and `future_2_8_test_double` checks were removed. The full simulation bridge test proves exactly one candidate Trial Record, all six real check names in order, real 3.2 fleet evidence, real 4.1 regime evidence, real 1.12 complexity evidence, one persisted verdict, and no fabricated hardened variant.
- Failure behavior: a real 4.1 provider failure is exercised. `ResearchPipeline` catches the explicit expected `MarketDataError`, stores `defender_status="unavailable"` and the typed error in Trial Record metrics, persists no partial verdict, creates no duplicate Trial Record, and never substitutes a favorable score. Other expected `KeyError`, `TypeError`, and `ValueError` evidence failures follow the same path.
- Simulation boundary: Defender never triggers simulations. The canonical integration's one WorldQuant-style submission is the expected upstream `SimulatorTester` action; all Defender checks consume stored/current evidence only. Cross-region consumes already persisted regional rows.
- Compatibility additions: `ResearchPipeline.build_defender` accepts explicit `MarketDataAPI`, PBO partition count, regime minimum observations, and optional real `RegimePolicy`. This keeps production 4.1 defaults intact while allowing deterministic complete-window integration fixtures. `EnhancedTemplateGeneratorV3` forwards an optional canonical market-data API for controlled deployments/tests.
- Verification: focused 1.2, 1.3, 1.12, 2.2–2.8, 3.2, 4.1, market-data, and ResearchPipeline tests passed: 97 tests. Compilation, imports, stale-double search, pure-orchestrator inspection, and `git diff --check` passed. Only pytest's `/dev` cache warning remains.
- Remaining limitations: the default production regime path depends on yfinance/cache availability; when evidence is unavailable the pipeline records no Defender verdict rather than a partial aggregate. The six scores have different diagnostic semantics and are equally averaged because that is the current 2.2 contract, not because calibration has proven equal weights. Successful simulation plus Defender output still does not imply keep/submit; downstream decision policy remains separate.
- Next sequential module: 2.9 Explainer AI.

## 2.8 implementation record (2026-08-17)
- Status: COMPLETE as the final standalone Defender sub-check implementation.
- Created: `core/defender/complexity_penalty.py` and `tests/test_complexity_penalty.py`.
- Modified: `core/defender/__init__.py`, this development record, and `docs/system_architecture.md`. No completed validator, genealogy store, Defender orchestrator, or simulator was redesigned.
- Real 1.12/1.3 evidence: `AlphaGenealogyTracker.family_tree(...)` is used through its public API, backed by `MemoryBankQueryAPI`. 2.8 traverses one-generation ancestor/descendant neighborhoods until the connected in-store family component is known. The count includes the target and stored connected relatives once each; dangling parent references are preserved as missing IDs.
- Preferred/fallback source traceability: `details["variant_count_source"]` is `genealogy_connected_family`, `trial_metrics.variant_count`, or `genealogy_singleton`. The fallback is not a hidden global trial count. It is only accepted as an integer >=1. Partial lineage without that explicit fallback raises; malformed fallback raises.
- Formula: `penalty(n) = log(n) / (log(n) + log(reference_count))`, with default reference count 100. This is a bounded logarithmic diagnostic: search expansion has diminishing marginal penalty, `penalty(1)=0`, `penalty(100)=0.5`, larger counts always increase it, and finite counts remain below 1. The units are none; it is not a probability, expected PnL, confidence, or alpha-failure likelihood.
- Output contract: `PipelineComplexityPenalty.evaluate(...) -> SubCheckResult` with check name `pipeline_complexity_penalty`. `details` preserves count, source, lineage IDs/completeness, missing parents, fallback count, penalty, Defender score projection, reference count, formula, and semantics. The canonical `probability_of_real` field receives `1 - penalty` only because 2.2 requires a bounded score slot; the reasoning explicitly disclaims probability interpretation.
- Edge behavior: zero/negative/non-integer counts fail; huge integer counts remain finite and bounded; identical counts are deterministic; missing explicit count never becomes zero; complete singleton genealogy is count one; partial genealogy needs the explicit proxy; no Trial Record or lineage mutation occurs.
- 2.2 integration: real `DefenderAI` consumes 2.8 as the sixth `DefenderSubCheck` and persists the result via real 1.2. The existing 2.3–2.7 check contracts remain unchanged.
- Side-effect boundary: 2.8 imports neither DSR/PBO calculators nor simulator/submission/writer/storage APIs. Scope tests verify no DSR/PBO calculator calls, simulation path, or direct persistence dependency.
- Verification: 69 focused tests passed across 2.3–2.8, real 1.12 genealogy, 1.3 query, 3.2 fleet, 4.1 market regime, market data, Defender, and research-pipeline regressions. Compilation/import/scope/diff checks also pass. Only pytest's `/dev` cache warning remains.
- Limitations: Trial Record lineage records derivations, not every attempted sibling variant unless those variants were stored and linked. A singleton genealogy can undercount an unrecorded search. The metric proxy is available only when callers explicitly write `metrics["variant_count"]`; no architecture-wide producer for that field exists yet. This is a diagnostic adjustment, not a statistically calibrated correction and not a replacement for DSR/PBO.
- Structural status: all six real sub-check implementations 2.3, 2.4, 2.5, 2.6, 2.7, and 2.8 now exist and satisfy the shared contract. The next task is final canonical six-check assembly verification, not another sub-check implementation.
- Next sequential position: final real six-check Defender integration verification.

## 2.7 implementation record (2026-08-17)
- Status: COMPLETE.
- Created: `core/defender/regime_breakdown.py` and `tests/test_regime_breakdown.py`.
- Modified: `core/defender/__init__.py`, this development record, and `docs/system_architecture.md`. Modules 1.3, 4.1, 2.2, and the simulator were not redesigned.
- Real 1.3 interface: `MemoryBankQueryAPI.get_by_id(trial_id) -> TrialRecord | None`. 2.7 reads the record's `region`, `universe`, and canonical `pnl_series: dict[date_iso, pnl]`; it performs no SQL and no Trial Record writes.
- Real 4.1 interface: `MarketRegimeTagger.tag_region(*, region, start: date, end: date, frequency="1d", refresh=False) -> tuple[RegimeLabel, ...]`. 2.7 derives only the requested start/end bounds from PnL dates. It consumes `RegimeLabel.window_start`, `window_end`, `observation_count`, `classification`, `trend_regime`, and `volatility_regime` without inventing or reclassifying labels.
- Public 2.7 interface: `RegimeBreakdown(query_api, regime_tagger, min_observations=20)`; `evaluate(simulation_result) -> SubCheckResult`; and `evaluate_labeled(pnl, labels, ...) -> SubCheckResult` for evaluating already-produced real 4.1 labels. The check name is `regime_conditioned_breakdown`.
- Breakdown evidence: three views are preserved under `details["breakdowns"]`: combined 4.1 classification, trend, and volatility. Each regime includes the exact matched PnL dates, source window coverage, observation count, total PnL, mean PnL, sample standard deviation when at least two observations exist, positive-observation fraction, sufficient-evidence flag, and explicit insufficiency reason.
- Date alignment: PnL and label boundaries must be ISO calendar dates. Inputs are normalized into deterministic date order. No timezone shift, forward-fill, backfill, weekend insertion, or nearest-date matching occurs. PnL dates outside all complete 4.1 windows are listed in `unmatched_pnl_dates`. Overlapping label windows fail explicitly instead of double-counting PnL. Duplicate PnL dates cannot exist in the canonical dict/storage primary key; ambiguous duplicate/overlapping label coverage is rejected.
- Sample awareness: `min_observations` is configurable and must be at least two. Limited regimes remain fully visible but are excluded from the diagnostic score. If no classification regime has sufficient evidence, evaluation raises rather than fabricating a safe/default score. Limited evidence never directly rejects an alpha.
- Defender score: because 2.2 requires `probability_of_real`, 2.7 supplies an explicitly non-calibrated regime-balance diagnostic: the fraction of sufficiently sampled combined regimes with non-negative mean PnL, equally weighted by regime. It is not a probability that the alpha is real and is not a keep/reject threshold.
- PnL/statistical assumption: the repository names the stored series daily PnL and does not prove it is percentage returns or capital-normalized. 2.7 therefore does not calculate Sharpe, compounded return, annualized return, or annualized volatility from it. Reported aggregation remains in the input PnL units. This module does not address lookahead, point-in-time universe membership, survivorship, leakage, costs, slippage, turnover, or out-of-sample validation.
- Failure behavior: unknown trial, absent region, empty/malformed/non-finite PnL, invalid dates, absent labels, malformed labels, no overlap/no sufficient regime, and overlapping 4.1 windows fail explicitly. Missing evidence is never converted into a positive result.
- 2.2 integration: real `DefenderAI` consumes 2.7 through the existing `DefenderSubCheck` protocol and persists the complete regime details through real 1.2. 2.7 performs no aggregation and makes no final alpha decision.
- Verification: focused 2.7, real 4.1, canonical market-data, Defender 2.2, DSR 2.3, PBO/CSCV 2.4, cross-region 2.5, correlation-to-fleet 2.6, fleet 3.2, and research-pipeline integration tests passed: 46 tests. Compilation, import checks, scope search, and `git diff --check` passed. The only warning was pytest's unavailable cache path under `/dev`.
- Limitations: 4.1 labels complete fixed-size benchmark windows, so a trailing partial window may leave PnL dates unmatched. Window labels contain boundaries and aggregate benchmark evidence, not an enumerated trading-date calendar. The default 21-observation regime window is compatible with the default 20-observation evidence threshold, but custom 4.1 policies may require a corresponding explicit 2.7 threshold choice.
- Next sequential module: 2.8 Pipeline Complexity Penalty only.

## 2.6 implementation record (2026-08-17)
- Status: COMPLETE.
- Modified: `core/defender/correlation_to_fleet.py`, `core/mining/correlation_fleet_monitor.py`, `tests/test_correlation_to_fleet.py`, `tests/test_correlation_fleet_monitor.py`, this development record, and the new living architecture record `docs/system_architecture.md`. No new correlation engine, fleet store, simulator path, or Defender result type was created.
- Real 3.2 interface: `CorrelationFleetMonitor(query_api, correlation_tracker=None)` obtains non-archived `kept` and `submitted` Trial Records through real 1.3; `evaluate_candidate(*, expression, returns) -> dict[str, Any]` delegates pairwise calculations to the existing `CorrelationTracker` and returns candidate/fleet identity, pairwise values, missing-member IDs, evaluated-pair count, nearest member/correlation, maximum absolute correlation, `probability_of_real`, reasoning, score semantics, and stable-decision metadata.
- 2.6 interface: `CorrelationFleetMonitorPort.evaluate_candidate(*, expression, returns)` captures exactly the real 3.2 candidate-query boundary. `CorrelationToFleetWrapper(fleet_monitor).evaluate(simulation_result) -> SubCheckResult` accepts Defender aliases `expression_text`/`expression`/`template` and `pnl_series`/`returns`, calls the injected monitor once, and returns check name `correlation_to_fleet`.
- Raw-output preservation: 2.6 does not reconstruct or filter the 3.2 result. The complete copied mapping is stored in `SubCheckResult.details`; `probability_of_real`, reasoning, and an optional hardened-variant suggestion are projected only because those fields are required by the existing 2.2 contract. Tests compare the entire adapted details mapping with a direct call to the same real 3.2 instance for correlated and uncorrelated candidates.
- 2.2 integration: the real wrapper result is consumed by `DefenderAI` as one of its exactly six injected `DefenderSubCheck` implementations. The 2.6 details survive `dataclasses.asdict`, Defender aggregation, and persistence through real 1.2 into the Trial Record's `defender_verdict`. Module 2.2 itself is complete as an orchestrator; its final production six-real-check assembly is not complete until 2.7 and 2.8 are implemented.
- Failure behavior: missing expression or returns raises before delegation; invalid/empty returns and real 3.2 evaluation errors propagate rather than becoming an uncorrelated result; malformed 3.2 output is rejected if it lacks numeric `probability_of_real` or non-empty reasoning. The previous real 3.2 empty-fleet score of 1.0 was corrected to a conservative 0.0 because an absent stable supplies no redundancy evidence and must not appear maximally safe. The empty fleet and no-valid-pair states remain explicit in raw details and reasoning.
- Scope proof: source-level tests confirm 2.6 contains no `CorrelationTracker`, pairwise-correlation call, simulator, submission, or HTTP dependency. Stable selection and all correlation policy remain owned by 3.2; pairwise mathematics remains owned by `correlation_tracker.py`.
- Verification: focused 2.6, real 3.2, Defender 2.2, DSR 2.3, PBO/CSCV 2.4, cross-region 2.5, and research-pipeline integration tests passed: 27 tests. Compilation and import checks passed. The only warning was pytest's inability to write its cache under `/dev`; it does not affect test results.
- Quant interpretation: 3.2's `probability_of_real` is explicitly a non-redundancy score `1 - max(abs(correlation))`, not a calibrated probability that an alpha is genuine. It provides no protection against lookahead, survivorship bias, leakage, transaction costs, slippage, turnover, or in-sample overfitting; those remain separate pipeline responsibilities.
- Limitations: the default `ResearchPipeline.build_default(...)` does not manufacture a partial Defender because 2.7 and 2.8 are absent. Callers must inject a configured `DefenderAI`; this is deliberate and avoids presenting an incomplete battery as production-ready.
- Next sequential module: 2.7 Regime-Conditioned Breakdown only.

## 6.2 implementation record (2026-08-15)
- Status: COMPLETE.
- Created: `self_evolution/lockdown_policy.py` and `tests/test_self_modification_lockdown.py`.
- Modified: `self_evolution/governance_gate.py`, `self_evolution/__init__.py`, and this development record. No second gate, diff renderer, executor, Rule Engine, or persistence layer was created.
- Protected components discovered from actual repository paths: `self_evolution/` (all generator/evaluator/executor/governance code), `rule_book/` (1.5/1.6 ingestion and RuleBook), `memory_bank/` (1.1/1.2/1.3 and knowledge-layer APIs), `storage/trial_record_storage.py` (1.1 Trial Record storage), and `core/defender/` (Defender validation/orchestration). No unrelated directories are protected by this policy.
- Public policy interface: immutable `PROTECTED_COMPONENTS`; `SelfModificationLockdownPolicy(workspace_root).inspect(target_paths) -> LockdownResult`; `ProtectedTarget` records requested and normalized paths, component, and explanation. The 6.1 `GovernanceResult` now carries `protected_targets` and adds a mandatory protected-path review requirement when any target matches.
- Decision semantics: because 6.1's `BLOCKED` state is terminal and `REQUIRES_HUMAN_REVIEW` is its explicit non-automatic state, protected proposals remain `REQUIRES_HUMAN_REVIEW` when RuleBook checks pass. They cannot be auto-approved; only the existing explicit human-review API can produce `APPROVED_AFTER_HUMAN_REVIEW`. Hard RuleBook failures remain `BLOCKED`. This preserves the existing contract while allowing a deliberate, auditable human-reviewed safety change.
- Complete target-set handling: `create_proposal` always includes the primary target plus any auxiliary target paths, deduplicated in order. A protected path anywhere in a mixed proposal is reported; callers cannot omit the primary path from lockdown inspection. This policy is independent of rendered-diff ordering and does not inspect only the first path.
- Path safety: paths are resolved relative to the governed workspace; `./` and `..` normalization maps equivalent spellings to one target; workspace escapes fail closed; absolute target paths remain rejected by 6.1's relative-target contract; symlink resolution follows `Path.resolve()` so spelling tricks cannot leave a protected component unrecognized.
- Non-configurability: the policy is instantiated internally by `SelfEvolutionGovernanceGate` from code constants. It accepts no allow/disable configuration. No existing configuration section exposes a protected-path override; proposal metadata, model instructions, or caller flags such as `allow_protected_paths=True` are ignored by the policy. Tests cover those override-like inputs directly without inventing a configuration field.
- Execution safety: protected proposals have no approved handle before explicit review. The existing 6.1 target digest revalidation and exact-content execution path remain unchanged; changing a reviewed target invalidates approval. 6.2 does not implement 8.1 or a separate executor.
- Verification: focused 6.2, 6.1, and real 1.6 tests passed 43 tests after the primary-target omission regression was added; the preceding focused run passed 42 before that additional case. Existing governance/pipeline/integration regressions passed 32 tests. Compilation and `git diff --check` passed; only the environment pytest-cache warning under `/dev` remained.
- Limitations: protection is process-local and uses path-component definitions; durable governance audit and external human identity remain future concerns. The current 6.1 proposal model renders one primary file's content while 6.2 inspects the complete declared target set; a future multi-file proposal contract should carry content/digests for every changed file before supporting multi-file execution. No current authenticated Forge capability manifest exists in this workspace, so this policy protects repository safety components rather than attempting platform-specific configuration enforcement.
- Downstream: Sleep Mode 8.1 must treat the 6.1 gate plus this lockdown policy as a hard prerequisite and must not introduce an alternate unattended execution path.
- Next sequential module: 2.6 Correlation-to-Fleet Wrapper completion/reclassification against real 3.2; then 2.7.

## 6.1 implementation record (2026-08-15)
- Status: COMPLETE.
- Created: `self_evolution/governance_gate.py` and `tests/test_self_evolution_governance.py`.
- Modified: `self_evolution/evolution_executor.py`, `self_evolution/__init__.py`, root `__init__.py`, `gui/main_window.py`, `core/enhanced_template_generator_v3.py`, and this development record.
- Exact governance interface: `SelfEvolutionGovernanceGate(rule_book, workspace_root)`; `create_proposal(...) -> GovernanceResult`; `record_human_review(proposal_id, reviewer, approved, reason) -> GovernanceResult`; `get_result(...)`; `get_approved_proposal(...)`. Contracts are immutable `CodeChangeProposal`, `HumanReview`, `GovernanceResult`, plus decisions `BLOCKED`, `REQUIRES_HUMAN_REVIEW`, `APPROVED_AFTER_HUMAN_REVIEW`, and `REJECTED_BY_HUMAN`.
- Audit evidence: each result preserves proposal ID, governed target, complete unified diff, changed-file list, addition/deletion counts, actual `RuleVerdict` snapshots, hard violations, review requirements, human review event, timestamps, content/base digests, and generator metadata. No general-purpose database was added; this is the smallest in-process contract needed until a durable governance store is specified.
- Actual 1.6 integration: the gate calls the real `RuleBook.check_candidate(...)` with proposal metadata and rendered diff. Hard-rule `fail` or unresolved `warn` is `BLOCKED`; soft warnings remain `REQUIRES_HUMAN_REVIEW`. RuleBook exceptions, malformed proposals, path escapes, and diff-render failures fail closed.
- Human semantics: a clean proposal can only become `APPROVED_AFTER_HUMAN_REVIEW` through an explicit `record_human_review(... approved=True, reviewer, reason)` event. Empty reviewer/reason is rejected. Rejection produces `REJECTED_BY_HUMAN`; blocked/rejected/pending proposals cannot be retrieved as approved. Rule pass, empty violations, evaluator success, model confidence, and previous approvals never imply approval.
- Execution boundary: `EvolutionExecutor.execute_evolution_cycle(...)` now generates and gates in-memory proposals only. It does not call `save_module`, `evaluate_module` (which executes generated code), `load_module`, or integration. `approve_and_execute(...)` is the sole executor path that records human approval, revalidates the target base digest, saves the exact reviewed content, evaluates it, and then loads/integrates only on evaluation success. `reject_proposal(...)` never writes or executes.
- Bypass closure: the GUI now constructs the executor with the real `ResearchPipeline.rule_book` and gate. `EnhancedTemplateGeneratorV3` previously referenced an uninitialized executor; it now constructs the same governed executor and callback. The production search found no other self-evolution orchestrator or direct executor/evaluator call. `EvolutionExecutor` refuses construction without a gate. Generic `CodeEvaluator` remains a low-level public utility for non-self-evolution callers; no production self-evolution path invokes it outside the governed executor.
- TOCTOU protection: proposal approval re-reads the target and compares the base digest captured during diff rendering. A target changed after review becomes `BLOCKED`; it is never overwritten or executed.
- Current platform/configuration audit: repository evidence defines six configured regions (`USA`, `GLB`, `EUR`, `ASI`, `CHN`, `IND`) in `core/region_config.py`, with region-specific default universes (`TOP3000`, `TOP2500`, `TOP2000U`, `MINVOL1M`, `TOP500`) and region-specific neutralization lists including industry, subindustry, sector, country, market, crowding, fast, slow, and slow+fast where configured. `SimulationSettings` exposes region, universe, instrument type, delay, decay, neutralization, truncation, pasteurization, unit handling, NaN handling, max trade, language, visualization, and test period. Operator metadata evidences grouping dimensions such as country, exchange, market, sector, industry, and subindustry.
- Configuration correction: `EnhancedTemplateGeneratorV3` now iterates the authoritative `REGION_DEFAULT_UNIVERSE` mapping rather than a duplicated six-region list, preserving all currently configured regions without adding unsupported ones. No blanket `TOP3000` replacement, neutralization expansion, or market/industry catalog was invented.
- Current-versus-old evidence boundary: no authenticated current Consultant/Forge capability manifest or live settings catalog is present in this repository/session. Therefore the six regions, universes, delays, and neutralizations above are VERIFIED REPOSITORY CONFIGURATION, not claims of complete current WorldQuant platform capability. Market-specific, industry-specific, sub-industry-specific availability by region, and any newer platform dimensions remain UNVERIFIED and require a future authenticated capability inspection. This module does not need those dimensions to enforce code-change governance.
- Verification: focused 6.1 plus real 1.6 tests passed 27 tests; governance plus existing research-pipeline/integration regressions passed 32 tests. Compilation and `git diff --check` passed. The only warning was the environment pytest-cache warning under `/dev`.
- Remaining limitations: governance decisions are process-local and not durable across restart; explicit human approval is represented by an API event and reviewer identity/reason, not an external identity provider or cryptographic signature; 6.2 protected-path lockdown is intentionally not implemented yet; direct callers can still misuse low-level `CodeEvaluator` outside the self-evolution orchestrator, so future 6.2 should formalize protected-path enforcement and API ownership.
- Next sequential module: 6.2 Self-Modification Lockdown Policy.

## 4.4 implementation record (2026-08-15)
- Status: COMPLETE.
- Created: `data_fetcher/dataset_drift_watchdog.py` and `tests/test_dataset_drift_watchdog.py`.
- Modified: `data_fetcher/data_field_fetcher.py` with an additive `write_cache` option and live-fetch completeness diagnostic; `data_fetcher/__init__.py` exports the 4.4 contract; this development record was updated. Existing caller defaults and cache-writing behavior remain unchanged.
- Public interface: `DatasetDriftWatchdog(fetcher, cache_dir="constants", stale_after=timedelta(days=7))`; `discover_caches()`; `inspect_cache(path, now=None)`; `inspect_all(now=None)`; immutable machine-readable `DriftFinding` and `DriftReport`, each with `to_dict()`.
- Actual cache inventory/schema: discovery found `data_fields_cache_EUR_1_TOP2500.json`, `data_fields_cache_GLB_1_TOP3000.json`, `data_fields_cache_IND_1_TOP500.json`, and `data_fields_cache_USA_1_TOP3000.json`. Files are JSON arrays of raw WorldQuant field dictionaries. The current EUR/GLB/IND files are valid empty arrays; USA contains field IDs plus dataset/category/subcategory, region, delay, universe, type, description, coverage/dateCoverage, usage counts, and themes.
- Region handling: caches are discovered by glob and region/delay/universe are parsed from each actual filename; no fixed region list is embedded in 4.4. This supports existing and future cache files following the canonical `data_fields_cache_<REGION>_<DELAY>_<UNIVERSE>.json` convention.
- Live interface: the watchdog calls the real `DataFieldFetcher.fetch_data_fields(region=..., delay=..., universe=..., force_refresh=True, write_cache=False)`. This reuses the authenticated WorldQuant session, dataset discovery, pagination, filtering, and normalization already owned by `data_fetcher`; no second client was created.
- No-refresh boundary: `write_cache=False` skips both `_save_cache` and `self.data_fields` mutation. The watchdog has no write/delete/storage API. Its production-path test byte-compares the inspected cache before/after and confirms the fetcher's in-memory cache remains empty.
- Drift categories: `DATASET_ADDED`, `DATASET_REMOVED`, `FIELD_ADDED`, `FIELD_REMOVED`, `FIELD_TYPE_CHANGED`, `REGION_COVERAGE_CHANGED`, `UNIVERSE_COVERAGE_CHANGED`, `METADATA_CHANGED`, and `CACHE_STALE`. Findings contain severity, region/universe/delay, dataset/field/property identity, cached/live values, detection timestamp, and explanation.
- Comparison semantics: field identity is WorldQuant field `id`; dataset identity is nested `dataset.id`. Structural properties compared are type, description, region, universe, delay, coverage, dateCoverage, category, subcategory, and dataset. Dictionary/list ordering is canonicalized. Field ordering and volatile `userCount`, `alphaCount`, and retrieval/file formatting are ignored.
- Staleness semantics: no project freshness policy or embedded retrieval timestamp existed. The project default is therefore configurable seven days, using cache file modification time. A stale finding is independent of structural drift and does not trigger a refresh.
- False-positive protections: malformed cache produces `cache_valid=False` and no comparison; malformed, empty, failed, or partial live responses produce `live_metadata_available=False` plus an issue, never removal findings. The real fetcher now records category/page failures in `last_fetch_complete`; dataset IDs are sorted before its existing ten-dataset limit for deterministic selection.
- Alert System 7.4 shape: `DriftReport.to_dict()` supplies cache identity, check/age state, independent `is_stale` and `has_structural_drift` flags, ordered findings, and operational issues. 7.4 was not implemented and 4.4 persists or delivers no alerts itself.
- Tests: no drift; volatile/order normalization; field add/remove/type change; dataset add/remove; region and universe changes; configurable staleness; provider failure; empty/partial/malformed live data; malformed cache; dynamic cache discovery; and the roadmap acceptance case using the real `DataFieldFetcher` HTTP path with a synthetic `MATRIX` -> `STRING` change.
- Verification: focused 4.4 tests passed 10/10 after partial-response protection was added. Combined 4.4, data-fetcher/4.1, and 1.7 affected regressions passed 31 tests. Compilation and `git diff --check` passed; only the environment pytest-cache warning under `/dev` remained.
- Limitations: current caches contain field records rather than a separate complete dataset manifest, so dataset availability is inferred from nested field dataset IDs. The existing fetcher intentionally examines at most ten datasets and five pages per dataset; 4.4 detects changes within that existing fetch contract and does not claim exhaustive WorldQuant catalog coverage. Empty live snapshots are conservatively treated as unavailable because the legacy fetcher cannot prove that an entirely empty catalog is a complete successful response. Cache age uses filesystem mtime until cache manifests gain a canonical retrieval timestamp.
- Scope boundary: no cache rewrite/delete, database, Memory Bank or Trial Record access, alpha evaluation, simulation/submission, automatic repair, or Alert System implementation was added.
- Next sequential module: 6.1 Self-Evolution Governance Gate, then 6.2.

## 4.1 implementation record (2026-08-14)
- Status: COMPLETE. The earlier investigation record below is retained as the historical blocker record; this implementation satisfies its exact unblock condition.
- Created: `data_fetcher/market_data.py`, `core/market_regime.py`, `tests/test_market_data.py`, and `tests/test_market_regime.py`.
- Modified: `data_fetcher/__init__.py` to expose the canonical API and `pyproject.toml` to declare optional-provider dependency `yfinance>=0.2.50`. No second downloader or 4.1-specific cache was created.
- Canonical flow: `MarketDataProvider` -> provider adapter -> `MarketDataAPI` -> normalization/integrity validation -> `MarketDataCache` -> `MarketRegimeTagger` and future consumers.
- Public market-data contract: immutable `MarketBar` and `MarketSeries`; replaceable `MarketDataProvider`; `MarketDataAPI.get_history(...)` and `get_benchmark(...)`; `MarketSeries.prices(...)` and `returns(...)`; `YFinanceProvider` is only an adapter and no consumer depends directly on yfinance.
- Provider choice: yfinance was already importable and is the smallest practical adapter for this repository. It is unofficial Yahoo access intended for personal/research use, so it is isolated behind the protocol and can be replaced. OpenBB was not added because no existing installation/integration justified its much larger overlapping surface.
- Storage: default `market_data_cache/`, using one deterministic canonical CSV plus JSON manifest per symbol/frequency. It is intentionally separate from Trial Record / Memory Bank storage. Writes use temporary files followed by replacement; invalid/provider-failed refreshes do not overwrite a valid cache.
- Incremental behavior: complete cached ranges are read without a provider call; range extensions fetch only missing left/right calendar ranges, normalize/merge, de-duplicate by date, sort, validate, and persist. `refresh=True` deliberately refetches the requested range.
- Canonical fields/metadata: symbol, benchmark, region, asset type, ISO date, OHLC, adjusted close when available, volume when available, provider, UTC retrieval timestamp, frequency, timezone when supplied, and explicit integrity warnings. Unavailable values remain `None`; no values are fabricated.
- Integrity/reliability: bounded exponential retries in the yfinance adapter; explicit empty/malformed-response failures; schema/manifest checks; ISO-date validation; finite positive price checks; non-negative volume; OHLC consistency; duplicate and sort normalization recorded as warnings; daily calendar gaps greater than five days reported. Suspicious data is rejected before cache commit.
- Return policy: deterministic simple or log returns; basis must be explicitly `adjusted_close` or `close`. Regime defaults use adjusted close, approximating split/dividend-adjusted total-return behavior to the extent the provider supplies it; adjusted and unadjusted prices are never silently mixed.
- Benchmark proxy defaults: USA `^GSPC`, IND `^NSEI`, EUR `^STOXX`, GLB `ACWI`, ASI `^N225`, CHN `000001.SS`. These are configurable provider identifiers and documented proxies, not claims of perfect regional representation.
- 4.1 policy defaults/assumptions: 21 observations per non-overlapping window (`step_size=21`); cumulative adjusted-close return; bull >= +5%, bear <= -5%, otherwise sideways; sample standard deviation of simple daily returns annualized by sqrt(252); high volatility >= 30%, low volatility <= 12%, otherwise normal volatility. All values live in immutable `RegimePolicy`, are validated, and are emitted with every result as project defaults rather than WorldQuant ground truth.
- Output: auditable `RegimeLabel` with benchmark, region, window dates/count, cumulative return, annualized volatility, trend and volatility dimensions, combined classification, provider, retrieval revision timestamp, frequency, and complete policy snapshot. Incomplete trailing windows are not emitted; fewer than one full window raises explicitly.
- Historical sanity: deterministic dated 2008 and 2020 fixtures execute the real classifier. A live yfinance smoke fetch also executed the canonical API and classifier for `^GSPC`: the selected 2008 subwindows included `bull/high-volatility`, and the selected 2020 subwindows included `sideways/high-volatility`. These results demonstrate configured window sensitivity and are not replaced by hard-coded crisis labels.
- Verification: 12 focused market-data/regime tests passed. The Stage 4 plus research-pipeline regression selection passed 31 tests. `git diff --check` passed. The only warning was the environment's inability to create pytest cache under `/dev` when using `-c /dev/null`.
- Limitations: yfinance availability, symbol coverage, revisions, rate limits, and terms remain external constraints; CSV/JSON is robust and dependency-light but not optimized for very large intraday stores; gap detection is calendar-gap evidence rather than an exchange-calendar proof; benchmark mappings remain configurable proxies; no point-in-time constituent universe is implied; refresh updates provider-revised observations only in the explicitly refreshed requested range.
- Downstream now unblocked: 2.7 Regime-Conditioned Breakdown and 4.3 Region/Universe Advisor can consume the canonical market/regime contracts. Future 3.4 or Track 9 consumers can use market history/returns without provider knowledge. None was built or modified in this task.

## 4.1 investigation record (2026-08-14)
- Status: BLOCKED; implementation not started and completion not claimed.
- Inspected: data_fetcher/__init__.py, data_field_fetcher.py, operator_fetcher.py, smart_search.py, repository caches/data files, WorldQuant API call sites, roadmap 4.1/2.7 contracts, and development state.
- Existing fetcher reality: DataFieldFetcher retrieves/caches data-set and data-field metadata; OperatorFetcher retrieves/caches operator metadata; SmartSearchEngine searches those metadata collections. None returns dated market prices or returns.
- Repository data reality: no CSV/Parquet/HDF market series, benchmark cache, market-history model, or authenticated historical-price endpoint exists. TrialRecord PnL is alpha-specific and cannot be used because 4.1 must label market windows without evaluating an alpha.
- Missing classification contract: benchmark identity, region mapping, sampling frequency, adjusted price versus return semantics, window length/step, bull/bear measurement and threshold, volatility estimator and high/low threshold, overlapping-window policy, and missing-observation policy.
- 2008/2020 validation cannot be run without real dated benchmark data and defined semantics. Hard-coded crisis labels would test fixtures rather than the classifier.
- Files changed in this investigation: docs/development_state.md only. No source code, fetcher, tests, dependency, persistence, simulation, alpha evaluation, 2.7, or 4.3 code was added.
- Exact unblock condition: add an approved historical-market-series method to the existing data_fetcher public surface, then specify deterministic regime configuration. After that, 4.1 can consume the injected real fetcher, classify windows, and expose auditable labels for 2.7 and 4.3.
- Next sequential module remains 4.1 after its upstream contract is supplied.

## 3.6 implementation record (2026-08-13)
- Status: COMPLETE.
- Modified: evolution/advanced_bandits.py, evolution/__init__.py.
- Created: tests/test_idea_priority_queue.py.
- Baseline: no dedicated advanced-bandits unit suite existed; a direct smoke regression for ThompsonSamplingArm and ThompsonSamplingBandit passed. The real 1.7 ledger baseline passed 9 tests before editing.
- Public interfaces: HypothesisIdea, HypothesisPriority, IdeaPriorityScorer.score_hypothesis(hypothesis), and IdeaPriorityScorer.rank_hypotheses(hypotheses).
- Advanced-bandit relationship: existing ThompsonSamplingArm remains the authoritative Beta expected-value primitive. Existing stochastic Thompson selection/exploration behavior is unchanged and is not duplicated in deterministic pre-simulation ranking.
- 1.7 relationship: each scoring call reads DatasetOperatorLedger.build_scorecard(); batch ranking uses one shared scorecard snapshot. Only decided kept/submitted/rejected evidence exposed by 1.7 contributes.
- Formula: for each known dataset/operator item, posterior survival mean = (1 + survived) / (2 + total), matching a Beta(1,1) Thompson arm. Hypothesis priority is the observation-count-weighted mean of those item posterior means.
- Missing evidence: unknown items are reported explicitly. A hypothesis with no known evidence receives priority_score=None and ranks after scored hypotheses; partial evidence scores only known items and preserves missing-item lists.
- Ranking: descending priority_score, with deterministic hypothesis_id tie-break; duplicate IDs and malformed evidence names are rejected.
- Interpretation: priority_score is a Laplace-smoothed historical survival-evidence heuristic. It is not financial expected value, expected PnL, a calibrated success probability, or a simulation-allocation decision.
- Side-effect boundary: no simulation/submission, slot consumption, Planner invocation, retirement, external API, persistence, ledger mutation, or hidden queue state.
- Verification: focused 3.6 plus real 1.7 tests 15 passed; broader relevant evolution/pipeline/Memory Bank/Defender/3.2/3.4 regressions 56 passed. Both runs had only the environment pytest-cache warning.
- Downstream: ranked HypothesisPriority results are exported from evolution for future 2.14 Planner and 3.3 Slot Negotiator consumers; neither downstream module was modified.
- Limitations: 1.7 has dataset/operator survival counts only, not hypothesis-level outcomes, costs, returns, or simulation value. Dataset/operator evidence can be correlated and is not statistically independent, so the weighted aggregate must not be treated as calibrated EV.
- Next sequential module: 6.1 Self-Evolution Governance Gate. Module 3.5 remains blocked on 2.12.

## 3.4 implementation record (2026-08-13)
- Status: COMPLETE.
- Modified: evolution/alpha_quality_monitor.py, evolution/__init__.py.
- Created: tests/test_alpha_quality_monitor.py.
- Baseline: no dedicated unit test existed; a direct regression smoke test of detect_degradation, get_alpha_health_score, get_alpha_statistics, get_all_alpha_ids, and remove_alpha passed before editing.
- Additive interface: immutable AlphaHealthStatus plus AlphaQualityMonitor.get_alpha_health_status(alpha_id) and get_all_alpha_health_statuses().
- Status contract: untracked, insufficient_data, healthy, or degrading; includes is_degrading, existing health_score, record count, sufficiency flag, reasoning, first_seen, and last_seen.
- Existing methodology reused: healthy/degrading delegates to detect_degradation; health_score delegates to get_alpha_health_score. No new decay threshold or health calculation was added.
- Evidence nuance: the legacy detector returns False below 10 records but needs at least 1 older record plus the recent 10 to perform a comparison. The new status therefore reports insufficient_data through 10 records and only classifies health from 11 onward; the legacy method was not changed.
- Observational boundary: no persistence, SQLite access, simulation/submission, retirement, deletion, or automatic alpha-management behavior was added.
- Verification: focused 3.4 tests 4 passed; relevant evolution/pipeline/Memory Bank/Defender/3.2 regressions 56 passed with one environment pytest-cache warning.
- Limitation: history remains in-memory and is pruned by the pre-existing monitoring_window behavior. 3.4 does not create a durable live-performance feed; callers must continue supplying performance through track_alpha.
- Downstream: AlphaHealthStatus is exported from evolution for future 3.5 and Dashboard consumers.
- Next sequential unblocked module: 3.6 Idea Scoring / Priority Queue; 3.5 remains dependent on missing 2.12.

## 3.2 implementation record (2026-08-13)
- Status: COMPLETE.
- Created: core/mining/correlation_fleet_monitor.py, tests/test_correlation_fleet_monitor.py.
- Modified: core/mining/correlation_tracker.py, core/mining/__init__.py.
- Interface: get_fleet_members(), build_matrix(), evaluate_candidate(*, expression, returns).
- Tracker reuse: added CorrelationTracker.calculate_pairwise_correlation; 3.2 delegates all pairwise calculations to it.
- 1.3 integration: selects only non-archived kept/submitted Trial Records through MemoryBankQueryAPI; no SQLite bypass.
- Matrix: Trial Record IDs, diagonal 1.0, aligned-date Pearson off-diagonals, explicit None for insufficient/constant/missing data.
- 2.6: output includes pairwise evidence, fleet identities, reasoning, and probability_of_real; existing CorrelationToFleetWrapper consumes it unchanged.
- Score limitation: probability_of_real is a bounded non-redundancy score, 1 minus maximum absolute valid correlation, not a calibrated statistical probability.
- Verification: focused 3.2 plus 2.6 tests 8 passed; relevant regressions 62 passed with two pre-existing warnings.
- No new persistence, direct SQLite reader, simulation triggering, or independent correlation engine.
- Genuine limitation: stable membership uses the current schema-level kept/submitted contract; a future retirement policy may refine it.
- Next sequential module: 3.4 Alpha Health Monitor.

## 1.13 implementation record
- Created: `memory_bank/regret_ledger.py`, `tests/test_regret_ledger.py`.
- Acceptance/regression result: 39 tests passed.
- Integration: real 1.3 reads; real 2.1 verdict fields; reporting only.

## 2.4 implementation record
- Created: `core/defender/pbo_calculator.py`, `tests/test_pbo_calculator.py`.
- Modified: `core/defender/__init__.py`.
- Acceptance/regression result: 47 tests passed.
- Integration: real 1.3 reads, full TrialRecord daily PnL, raw CSCV PBO/fold count, 2.2 SubCheckResult.

## 2.5 implementation record
- Created: `core/defender/cross_region_transfer.py`, `tests/test_cross_region_transfer.py`.
- Modified: `core/defender/__init__.py`.
- Acceptance/regression result: 48 tests passed.
- Integration: real 1.3 target lookup; real read-only BacktestStorage regional result path; USA to EUR/GLB/IND evidence; no simulation submission.

## 2.6 blocked implementation record (2026-08-11)
- Historical note: this was the state on 2026-08-11; its missing-3.2 dependency was resolved by the 2026-08-13 implementation record above.
- Status: BLOCKED on missing real Module 3.2; interface/adapter boundary is ready and tested, but production correlation-to-fleet behavior is not claimed.
- Created: core/defender/correlation_to_fleet.py, tests/test_correlation_to_fleet.py.
- Modified: core/defender/__init__.py to export CorrelationFleetMonitorPort and CorrelationToFleetWrapper.
- Existing upstream inspected: core/mining/correlation_tracker.py; it is not Module 3.2 and was deliberately not modified or wrapped as if it were.
- Interface: future 3.2 implements evaluate_candidate(*, expression: str, returns: Any) -> Mapping[str, Any] and owns stable/fleet access, correlation calculations, thresholds/classification, and correlation-to-probability policy.
- Output/integration: 2.6 translates the real 3.2 mapping into the existing 2.2 SubCheckResult, preserving the entire raw mapping in details. It performs no persistence; 2.2 continues to persist the Defender verdict through real 1.2.
- Tests: focused 2.6 contract tests 4 passed; relevant Modules 1.1, 1.2, 1.3, 1.13, 2.1-2.6 and pipeline regressions 59 passed; full suite 167 passed with 6 pre-existing warnings.
- Test limitation: RecordingFleetMonitor exists only inside tests/test_correlation_to_fleet.py. It proves delegation, output preservation, missing-policy rejection, and 2.2 compatibility; it does not pretend to be production Module 3.2.


## Integration hardening pass (2026-08-10)
- Completed the current implemented-system integration bridge in core/research_pipeline.py.
- Live SimulatorTester paths now screen candidates with the real RuleBook + canonical core/mining/duplicate_detector.py + 2.1 Critic before submission, persist every pre-simulation attempt through 1.2, and carry the canonical trial_id from progress URL to terminal result.
- Terminal successful and failed Simulator results are finalized through the same bridge; failed submissions and Critic rejections are retained, and legacy BacktestStorage receives every actual simulation attempt for compatibility.
- Daily PnL is extracted only from explicit upstream series fields (pnl_series, pnlSeries, daily_pnl, dailyPnl). Scalar summary PnL is never expanded or fabricated.
- 1.1/1.2 now support transactional post-simulation PnL enrichment, and TrialRecordStorage is safe for the existing multi-threaded simulation slots (check_same_thread=False plus locking).
- Legacy backtest_results has a backward-compatible trial_id column/migration and readback field, making Memory Bank to old-storage identity deterministic for bridged rows.
- 1.3 now enumerates via public TrialRecordStorage.list_trial_ids() rather than private SQLite access.
- Corrected package import fallbacks for implemented roadmap modules and corrected pyproject.toml package mapping so generation_two installs/imports as its console-script namespace.
- Added PDF runtime/test dependency declarations (pdfplumber, reportlab) and verified the existing PDF Rule Book regression.
- Added tests/test_research_pipeline_integration.py covering clean, Critic rejection/no submission, failed simulation retention, exact daily-PnL round-trip, Defender 2.2 with real 2.3/2.4/2.5 plus test-only future-check doubles, Regret reporting without mutation, regional evidence, legacy identity, scalar-PnL non-fabrication, and concurrent writer use.
- Verification: full pytest -q -c /dev/null tests => 163 passed, 6 pre-existing warnings (five tests return bool; pytest cache cannot write under /dev).
- Remaining genuine limitations:
  - Default live RuleBook is an empty in-memory book until a caller ingests/classifies the project's actual rule corpus; the bridge invokes the real RuleBook but cannot invent rules.
  - The current Simulator API does not demonstrably provide a daily PnL series in every response. When it does not, the Trial Record remains auditable with an empty series and DSR/PBO correctly refuse to invent history.
  - 2.6 has only a blocked adapter boundary; 2.7-2.8 are not implemented. Live Defender must still be explicitly configured with six real checks; the integration bridge does not fake missing modules.
- Historical next step at that time: implement Module 3.2. This dependency is now resolved; current next step is Module 3.4.
## 2.14 implementation record (2026-08-18)
- Status: COMPLETE (prioritization layer).
- Created: `core/planner/planner_ai.py`, `core/planner/__init__.py`.
- Integration: consumes the real `IdeaPriorityScorer`/`HypothesisPriority` interface (3.6), which is backed by the real 1.7 `DatasetOperatorLedger`.
- Output: deterministic ranked `PlannerResult` records containing direction-only guidance, 3.6/ledger evidence, reasons, uncertainty, deadline factor, Pyramid factor/source, and executable status.
- Constraints: explicit RuleBook failures or configured blocked directions are hard blocks; no expressions, simulations, queue allocation, or submissions are performed.
- Deadline/Pyramid: caller-supplied only. Missing or unverified values remain unavailable and are never fabricated. Repository region/neutralization settings remain configuration facts, not proof of current platform Expert/Pyramid rules.
- Scoring: transparent additive heuristic: 3.6 score + 0.20*configured Pyramid factor + 0.20*bounded deadline urgency (available factors only).
- Verification: module compile smoke check passed.
- Limitation: no durable persistence was added because the current architecture has no canonical planner-result store; results are structured and on-demand for downstream consumers.
- Next sequential module: 6.1 Self-Evolution Governance Gate.
## 3.1 implementation record (2026-08-18)
- Status: COMPLETE.
- Created: `core/multiple_testing/budget_tracker.py`, `core/multiple_testing/__init__.py`, `tests/test_multiple_testing_budget.py`.
- Trial definition: every distinct Trial Record `trial_id` created in the requested quarter; pending, rejected, failed, kept, and submitted records count. Archived inclusion is configurable. Retries only count separately when they have separate Trial Record IDs; no timestamp-based deduplication is invented.
- Quarter semantics: UTC ISO `created_at`; quarter upper bound is exclusive, so boundary records belong to exactly one quarter.
- Statistical method: explicit Bonferroni-style accounting with configured `fwer_target` and `planned_trial_budget`; per-trial alpha is target/budget. This is budget accounting, not DSR/PBO or calibrated FWER evidence.
- Output: deterministic `BudgetStatus` with count, consumed/remaining budget, utilization, status, methodology, query scope, IDs, and limitations for downstream 3.3/Dashboard consumers.
- Integration: all records are read through real `MemoryBankQueryAPI`/1.3; no direct SQLite access or second Trial store.
- Verification: focused 3.1 plus direct 1.3 regression: 20 passed (one pre-existing pytest cache warning).
- Limitations: no verified WorldQuant-specific multiple-testing policy; no research-family identifier or durable policy-version history exists yet.
- Recommendations recorded in `docs/alphaforge_recommendations.md`.
- Next sequential module: 3.3 Simulation Slot Negotiator.
## 3.3 implementation record (2026-08-18)
- Status: COMPLETE (transient scheduling layer).
- Created: `core/scheduling/slot_budget_negotiator.py`, `core/scheduling/__init__.py`, `tests/test_slot_budget_negotiator.py`.
- Existing infrastructure reused: real `SlotManager` slot snapshots/region slot requirements and real `SimulationCounter.get_status()` daily allowance. No second counter, queue database, or simulator was created.
- Priority semantics: consumes supplied 2.14 planner priority when present, otherwise 3.6 priority; missing priorities sort last. `from_priority_sources()` adapts the existing result contracts without recalculating them.
- Ordering/capacity: deterministic priority, sequence, candidate-ID ordering; contiguous slot layout is respected locally; daily allowance and current idle slots are hard bounds. Deferred candidates remain in `pending`.
- Duplicate protection: duplicate candidate IDs are suppressed within a scheduling cycle and while internally marked active; `mark_completed()` releases the transient identity.
- Simulator integration: output fields match `SimulatorTester.submit_simulation(template, region, settings)`; 3.3 performs no HTTP calls and does not reserve/increment resources.
- Verification: focused 3.3 tests: 5 passed (one pre-existing pytest cache warning).
- Limitations: SlotManager reservation and SimulationCounter increment are not atomic with downstream submission; caller integration must close that race. Existing daily counter uses fixed UTC-5 and its WorldQuant reset semantics are unverified.
- Recommendations recorded in `docs/alphaforge_recommendations.md`.
- Next sequential module: 7.1 Unified Dashboard - Funnel View.

## 3.3 atomic reservation recommendation (2026-08-18)
- Design status: COMPLETE; implementation status: FUTURE WORK.
- Verified boundary: GUI/mining code performs counter increment, slot checks/assignment, and daemon-thread submission separately; `SimulatorTester.submit_simulation()` performs the HTTP POST and only locks progress-URL identity mapping.
- Required future fix: one reservation coordinator must atomically claim contiguous slots and daily allowance before HTTP submission, return an idempotent lease/token, and commit/release/reconcile capacity based on the HTTP outcome.
- Documented failure semantics: pre-submit failures release capacity; accepted HTTP 201 retains usage even if monitoring fails; retries require the same submission identity; stale leases require timeout recovery.
- Known limitations: current `SlotManager.find_available_slots()` and `assign_slot()` are not one lock-held operation; current counter uses fixed UTC-5 and legacy 5,000 configuration whose current WorldQuant semantics are unverified.
- Full implementation-ready recommendation, invariants, affected files, and test plan are recorded in `docs/alphaforge_recommendations.md`. No production behavior was modified in this pass.
## 7.1 implementation record (2026-08-18)
- Status: COMPLETE (read-only funnel dashboard).
- Created: `core/dashboard/funnel_view.py`, `core/dashboard/__init__.py`, `gui/components/unified_dashboard.py`, `tests/test_dashboard_funnel.py`.
- Modified: `gui/main_window.py` to use the unified panel when the authenticated generator exposes the real `ResearchPipeline.query_api`; legacy dashboard fallback remains available.
- Data path: 1.3 `MemoryBankQueryAPI` -> one filtered snapshot -> Tkinter widgets. Persisted Critic/Defender/Explainer/Leakage fields are read from Trial Records; no direct agent calls are made.
- Funnel semantics: unique expression texts = ideas; Trial Records = trials; `kept` + `submitted` = survivors; submitted is not accepted. Pending/rejected/kept/submitted counts remain distinct.
- Metrics: funnel counts, Defender availability/details, leakage visibility, AlphaHealthStatus provider results where supplied, and 5.1 cost/tokens semantics where its date-only dimensions match the filter. Accepted and unsupported cost metrics show unavailable.
- Filters: ISO-8601 start/end, region, and actual Trial Record final-decision states. Backend failures are represented separately from empty data.
- Read-only guarantee: dashboard refresh uses query/read APIs only; no Trial Record writes, simulation submission, LLM calls, or queue mutation.
- Verification: focused dashboard tests 4 passed; compile/import checks passed (one pre-existing pytest cache warning).
- Alpha Health: the Dashboard tab consumes the authenticated generator's existing `quality_monitor.get_alpha_health_status` interface; untracked trials remain explicitly unavailable. The monitor itself remains in-memory per 3.4's existing limitation.
- Limitations: 3.1 budget status is not persisted onto Trial Records; 5.1 cannot slice cost by region/status; WorldQuant acceptance remains unavailable.
- Recommendations recorded in `docs/alphaforge_recommendations.md`.
- Next sequential module: 7.4 Alert System.
## 7.3 implementation record (2026-08-18)
- Status: COMPLETE.
- Created: `core/digest/digest_generator.py`, `core/digest/__init__.py`, `tests/test_digest_generator.py`.
- Data path: real 1.3 `MemoryBankQueryAPI` fetches one explicit timezone-aware window; real 1.8 `render_journal_entry()` supplies the Research Notes section.
- Output: reusable immutable `DigestResult` plus Markdown content for daily/weekly periods. No delivery, scheduling, notification, persistence, simulation, or LLM call was added.
- Sections: period, funnel, top survivors, failures/rule violations with trial IDs/reasons, Defender highlights, 1.8 notes, needs attention, and limitations.
- Ranking: persisted Defender `probability_of_real` where available; otherwise deterministic created-at/trial-ID fallback explicitly stated in content. No new statistic is calculated.
- Failure semantics: empty periods are explicit; query failures and malformed records are explicit unavailable/error results.
- Verification: focused 7.3 plus 1.8 regressions: 17 passed (one pre-existing pytest cache warning).
- Limitations: no canonical accepted WorldQuant state; no 3.1 budget result persisted on Trial Records; large-volume truncation is future work.
- Recommendations recorded in `docs/alphaforge_recommendations.md`.
- Next sequential module: 7.4 Alert System.
## 7.4 implementation record (2026-08-18)
- Status: COMPLETE.
- Created: `core/alerts/alert_system.py`, `core/alerts/__init__.py`, `tests/test_alert_system.py`.
- Alert contract: immutable `AlertEvent` with stable SHA-256-derived event ID, type, severity, timestamp, source module, source entity, title, reason, evidence, deduplication key, and minimal `fired` status.
- Sources: consumes real 2.2 `DefenderVerdict`, 1.6 `RuleVerdict`, 3.3 `ScheduleResult`/capacity mappings, 4.4 `DriftReport`/`DriftFinding`, and existing `ollama_health.py` health/model evidence. No source signal is recalculated.
- Triggers: strong Defender candidate, near quota, RuleBook fail/warn, explicit provider outage, and 4.4 structural drift. Healthy/unavailable provider states and CACHE_STALE-only findings do not alert.
- Configuration: strong-candidate probability threshold and remaining-quota threshold are explicit `AlertConfig` values; no WorldQuant official limit is claimed.
- Deduplication: same deterministic condition key is emitted once per `AlertSystem` instance; genuinely distinct rule/drift incidents retain distinct IDs.
- Boundary: event generation only; no notification delivery, scheduling, persistence, acknowledgement, or resolution workflow.
- Verification: focused 7.4 tests 4 passed (one pre-existing pytest cache warning).
- Limitations: alert deduplication is in-process; durable history/acknowledgement and cross-process suppression are future delivery-platform work. Existing Ollama helpers expose model discovery rather than a canonical outage state, so callers must provide the existing health semantics.
- Next sequential module: none in this task; 7.4 is the final requested module.
## 7.3/7.4 recommendation completion and 2.12 implementation (2026-08-18)
- 7.3 actionable recommendation COMPLETE: `DigestGenerator` now accepts bounded `max_items`, preserves total funnel counts, reports `Detail records shown: N / total`, retains top survivors, and limits notebook/detail rendering. Focused digest tests pass.
- 7.4 recommendation assessment: stable IDs and in-process deduplication were already implemented. Durable history/cross-process deduplication and acknowledgement/resolution remain deferred because no delivery consumer exists. Ollama outage semantics remain caller-provided because existing helpers expose model discovery, not a canonical outage state. Quota thresholds remain configurable legacy project policy; no WorldQuant limit/reset semantics were invented.

## 2.12 implementation record (2026-08-18)
- Status: COMPLETE (advisory marginal-value layer).
- Created: `core/portfolio/portfolio_manager_ai.py`, `core/portfolio/__init__.py`, `tests/test_portfolio_manager_ai.py`.
- Inputs: real 2.2 `DefenderVerdict` shape and real 3.2 `CorrelationFleetMonitor.evaluate_candidate()` mapping shape. 2.12 performs no correlation calculations and does not persist or mutate upstream state.
- Formula: weighted geometric mean `Defender_probability ** defender_weight * non_redundancy ** novelty_weight`, default weights 0.6/0.4. This joint score makes near-total redundancy low even with excellent standalone evidence; it is not a probability or portfolio optimizer.
- States: HIGH MARGINAL VALUE, LOW MARGINAL VALUE, INTERMEDIATE MARGINAL VALUE, or INSUFFICIENT EVIDENCE. Missing/failed Defender or 3.2 evidence never becomes novelty.
- Output: immutable `MarginalValueResult` with trial identity, score, classification, reasoning, raw Defender/fleet evidence, sufficiency, limitations, and advisory flag.
- Persistence: none; the existing architecture does not define a Portfolio Manager Trial Record field or required persistence path.
- Verification: focused 2.12 plus digest recommendation tests 9 passed (one pre-existing pytest cache warning).
- Limitations: correlation non-redundancy is not realized portfolio contribution; no portfolio PnL, regime conditioning, turnover, capacity, or historical calibration is added.
- Next sequential module: none in this task.
## 2.13 implementation record (2026-08-18)
- Status: COMPLETE.
- Created: `core/skeptic/skeptic_ai.py`, `core/skeptic/__init__.py`, `tests/test_skeptic_ai.py`.
- Modified: `storage/trial_record_storage.py` with migration 5 and dedicated mutable `skeptic_verdict` persistence/readback through real 1.2/1.3.
- Input path: survivor lookup through `MemoryBankQueryAPI.get_by_id()`; expression and real `{date: pnl}` TrialRecord series are used. Only `kept`/`submitted` survivors are eligible.
- Perturbations: remove largest absolute PnL observation and drop latest observation. Each records parameters, before/after cumulative PnL, relative change, threshold, sign flip, result, and interpretation.
- Timing boundary: deterministic expression scan flags explicit future/negative-delay syntax as adversarial suspicion. It does not inspect 2.10 provenance metadata or classify datasets.
- Output: canonical `AgentVerdictEnvelope` with `robust_under_tests`, `sensitive`, `suspected_issue`, or `insufficient_evidence`; advisory-only limitations and configuration are preserved.
- Verification: focused 2.13 plus TrialRecord/1.2/1.3 regressions: 38 passed (one pre-existing pytest cache warning).
- Limitations: perturbations are cheap deterministic checks, not statistical proof; no regime-aware, cost-aware, or historical robustness tracking was added.
- Recommendations: future configurable perturbation coverage, historical red-team trend tracking, Judge/retirement integration, and alerting for repeated findings. No optional future infrastructure was implemented.
- Next sequential module: 2.15 Judge AI.

## 5.2 implementation record (2026-08-18)
- Status: COMPLETE (read-only prompt/config comparison layer).
- Created: `core/experiments/prompt_ab_testing.py`, `core/experiments/__init__.py`, `tests/test_prompt_ab_testing.py`.
- Data path: supplied variants are compared in memory; historical prompt versions are read through `PromptMemory` (1.11) and its real `MemoryBankQueryAPI` (1.3). `SelfOptimizer` is used only for an optional current-parameter snapshot; its operational tuning behavior is unchanged.
- Metric semantics: `compare_prompt_versions()` uses the existing 1.11 terminal outcome convention (`kept`/`submitted` = 1, `rejected` = 0) as a survival-rate metric. Generic supplied observations support binary outcomes and continuous values.
- Statistical method: independent binary outcomes use a pooled-proportion normal approximation; independent continuous outcomes use a Welch-style mean-difference normal approximation; paired observations use matched observation IDs and a paired mean-difference normal approximation. Multi-variant comparisons apply Bonferroni alpha correction across pairs.
- Decision contract: result includes deterministic experiment ID, sample sizes, effect sizes, p-values where estimable, practical-delta assessment, per-variant evidence, reasoning, limitations, and `WINNER_SUPPORTED` or `NO_CLEAR_WINNER`. A winner must beat every other variant with both statistical support and the configured practical delta; no prompt/configuration is deployed or rewritten.
- Data quality: duplicate IDs with the same value are counted once; conflicting duplicates and malformed/non-finite values fail explicitly. Empty or under-sized variants remain insufficient rather than being treated as failures or wins.
- Persistence: no new experiment store was added; comparisons are returned as immutable structured results and do not modify Trial Records, Prompt Memory, SelfOptimizer, or production configuration.
- Verification: focused 5.2 plus direct 1.11/1.3/SelfOptimizer tests: 46 passed, with only the pre-existing pytest cache warning under `/dev`.
- Limitations: p-values use normal approximations and are not calibrated probabilities; no sequential stopping, experiment-family contamination controls, regime adjustment, cost-aware objective, or durable experiment history was added.
- Recommendations: future minimum-sample/sequential-testing policy, explicit experiment-family and population compatibility identifiers, and durable comparison history for auditability. These are not required for the current read-only framework.
- Next sequential pending module: 4.2 Crowding/Uniqueness Estimator.

## 4.2 implementation record (2026-08-18)
- Status: COMPLETE (advisory structural crowding layer).
- Created: `core/crowding/crowding_estimator.py`, `core/crowding/__init__.py`, `tests/test_crowding_estimator.py`.
- Modified: `storage/cluster_analysis.py` and `storage/__init__.py` with a public structural feature/comparison contract; no existing duplicate detector or cluster persistence was replaced.
- Real integration: `CrowdingEstimator.evaluate_trial()` reads the candidate and comparison population through 1.3 `MemoryBankQueryAPI`; 1.12 `AlphaGenealogyTracker.family_tree()` supplies ancestor/descendant evidence; `AlphaRegrouper.regroup_by_operator()` supplies contextual operator-group evidence.
- Structural representation: deterministic lower-case tokenization preserves operator hierarchy/order, argument punctuation, field identifiers, numeric parameters, and nesting depth. Identifiers used as function calls remain operators; other identifiers remain field evidence. Whitespace/case are normalized only.
- Similarity formula: pair score is `0.35*shape + 0.15*operator-sequence + 0.15*operator-set + 0.25*field-set + 0.05*parameter-sequence + 0.05*nesting`; crowding is the maximum pair score over the usable population; uniqueness is the explicitly documented complement `1 - crowding` only when evidence is sufficient. These are bounded heuristics, not probabilities.
- Output: immutable `CrowdingResult` with classification (`HIGH_CROWDING`, `INTERMEDIATE_CROWDING`, `LOW_CROWDING_HIGHER_UNIQUENESS`, or `INSUFFICIENT_EVIDENCE`), strongest deterministic matches, component evidence, lineage status, operator grouping, score policy, and limitations.
- Boundary: literal duplicates are only surfaced as evidence; ownership remains with 0.1/2.1. No expression generation, simulation, submission, lineage mutation, cluster mutation, Trial Record writes, or economic return inference was added.
- Retrospect/regroup finding: 0.2 confirms `retrospect.py` is performance-only and would introduce survivorship/performance assumptions into this structural signal, so it remains unchanged. `regroup.py` is reused only for operator context; its existing Trial Record adapter remains in 1.9.
- Insufficient data: empty/malformed candidate structure or no comparable population returns explicit `INSUFFICIENT_EVIDENCE`; missing/incomplete genealogy is reported as a limitation and never treated as uniqueness.
- Verification: focused 4.2 plus 1.12 and retrospect/regroup regressions: 38 passed, with one pre-existing pytest cache warning.
- Limitations/recommendations: no AST/parser, semantic field taxonomy, time-decay, region/universe/neutralization-specific crowding, historical crowding evolution, or large-fleet index was added. Future work should add a domain-aware canonical parser and population scoping/indexing before treating this heuristic as production-scale economic crowding.
- Next sequential pending module: 3.5 Alpha Retirement Policy.

## 3.5 implementation record (2026-08-18)
- Status: COMPLETE (conservative, reversible retirement policy).
- Created: `core/retirement/alpha_retirement_policy.py`, `core/retirement/__init__.py`, `tests/test_alpha_retirement_policy.py`.
- Modified: `storage/trial_record_storage.py` with migration 6 and additive `tracking_status` (`active`/`retired`); `memory_bank/ingest_api.py` exposes the canonical patch path and `memory_bank/query_api.py` supports active/retired filtering.
- Real upstream path: 3.4 `AlphaHealthStatus` is consumed via `AlphaQualityMonitor.get_alpha_health_status()`; 2.12 `MarginalValueResult` is consumed through its existing `to_dict()` contract; 1.12 `AlphaGenealogyTracker` supplies visible family context.
- Policy: `RETIRE` only when 3.4 reports `degrading`, `sufficient_history=True`, and `is_degrading=True`, while 2.12 reports evidence-sufficient `LOW MARGINAL VALUE`. Healthy-but-redundant (`healthy` + low marginal value) is explicitly `KEEP`; low marginal value alone is not treated as a health failure. Healthy/high or intermediate marginal value is `KEEP`.
- Insufficient evidence: untracked/insufficient 3.4, missing/failed 2.12, inconsistent statuses, or missing identity return `NO_DECISION` and do not mutate tracking state. A single bad observation cannot retire an alpha because 3.4's own sufficient-history contract is required.
- Family semantics: no canonical family ID exists in 1.12, so the policy derives a deterministic `lineage:<hash>` from visible root ancestry and includes visible branches reachable through the public genealogy API. Out-of-store roots remain explicit limitations; only in-store members can be changed.
- Reversibility/persistence: `apply()` uses 1.2 `MemoryBankWriter` to change only `tracking_status`; `RETIRE` maps to `retired`, `KEEP` maps to `active`. Trial Records, PnL, verdicts, lineage, and historical evidence are never deleted or rewritten. Retirement decision history is not separately persisted because no canonical audit store exists.
- Output: immutable `RetirementDecision` with family identity, member IDs, decision, current/resulting state, both upstream evidence payloads, policy version, timestamp, reasoning, limitations, reversibility, and applied IDs.
- Verification: focused 3.5 plus direct 3.4/2.12/1.12/1.2/1.3 regressions: 58 passed, with one pre-existing pytest cache warning.
- Limitations/recommendations: cooldown/hysteresis, human approval, explicit retirement audit history, reactivation evidence thresholds, and richer family/category policies remain future work. The current policy is intentionally conservative and not a portfolio optimizer.
- Next sequential pending module: 2.11 Researcher AI.

## 2.11 implementation record (2026-08-18)
- Status: COMPLETE (read-only, evidence-grounded Researcher AI).
- Created: `core/researcher/researcher_ai.py`, `core/researcher/__init__.py`, compatibility re-exports under `researcher/`, and `tests/test_researcher_ai.py`.
- Real evidence path: 1.7 `memory_bank.intelligence_ledger.DatasetOperatorLedger.build_scorecard()` supplies decided dataset/operator survival evidence; 1.9 `memory_bank.lessons_learned.LessonsLearnedLedger.extract_failure_patterns()` supplies recurring classified failure patterns. No direct SQLite access or ledger mutation was added.
- Hypothesis contract: immutable `Hypothesis` includes deterministic ID, title, economic-mechanism caveat, expected relationship, research direction, dataset/operator references, region context, supporting and contradictory evidence references, evidence-strength label, provenance, lineage type, limitations, timestamp, and optional 3.6 research priority.
- Evidence semantics: survival proposals require configured 1.7 observation and survival thresholds; failure-derived proposals use real 1.9 patterns. Missing or unavailable evidence returns `ResearcherResult(status="NO_HYPOTHESIS")` rather than a fabricated pattern.
- Contradictions: rejected appearances and positive survival evidence are retained as explicit counter-evidence where available. Evidence strength is a research-evidence label, not a probability or calibrated confidence.
- Lineage/Generator boundary: `NEW`, `RECOMBINATION`, and `DERIVED_FROM_FAILURE` are represented, but no canonical hypothesis genealogy exists, so parent IDs remain unset. `Hypothesis.to_generator_prompt()` returns plain hypothesis text for the existing `TemplateGenerator.generate_from_hypothesis()` boundary; no expression is generated here.
- Determinism/read-only behavior: identity hashes exclude volatile scorecard read timestamps; fixed evidence/configuration/timestamp produces stable results. The module performs no simulation, submission, Trial Record write, or expression generation.
- Verification: focused 2.11 tests 7 passed; direct 1.7/1.9/3.6 regressions 30 passed; compilation and `git diff --check` passed.
- Limitations: 1.7 is aggregate and global rather than region-scoped; 1.9 currently exposes classified failure patterns rather than a durable success-lesson/hypothesis store. No economic mechanism taxonomy, contradiction graph, hypothesis aging, durable hypothesis persistence, or hypothesis-to-expression lineage was added.
- Recommendation: add a durable hypothesis family/lineage and population/regime scope before using proposals for automated research scheduling. The supplied `ledgers.*` acceptance fixture was not adopted because those mock-only modules are absent from the repository and do not match the real 1.7/1.9 contracts.
- Next sequential pending module: 7.2 Consultant Chat Mode.

## 7.2 implementation record (2026-08-19)
- Status: COMPLETE (read-only, evidence-grounded research-history Q&A).
- Created: `core/consultant/consultant_chat.py`, `core/consultant/__init__.py`, and `tests/test_consultant_chat.py`.
- Retrieval path: real 1.3 `MemoryBankQueryAPI` retrieves Trial Records with deterministic lexical ranking and explicit region, status, and UTC calendar date filters. Real 1.9 `LessonsLearnedLedger.extract_failure_patterns()` supplies matching classified failure patterns. 1.8 `render_journal_entry()` renders only the retrieved Trial Records into the bounded evidence packet; 1.8 has no independent journal query/persistence API.
- Answer contract: `ConsultantAnswer` reports `ANSWERED`, `NO_EVIDENCE`, `RETRIEVAL_ERROR`, `LLM_UNAVAILABLE`, or `INVALID_GROUNDED_RESPONSE`, with answer, citations, uncertainty, scope, evidence packet ID, and provider metadata.
- Grounding: the model must return strict JSON citations. Citations are validated against retrieved `trial:<id>`, `journal:retrieved`, and `lesson:<dimension>:<value>` evidence IDs; unknown, missing, or unsupported citations are rejected. Stored research text is treated as untrusted context.
- LLM path: reuses the existing `ChatModel`/`DeepSeekChatClient` boundary through dependency injection; no new provider, router, persistence, or execution capability was added.
- Read-only guarantee: the module imports only query/render/read contracts and cannot write Trial Records, lessons, alerts, retirement state, simulations, or submissions.
- Context limit: retrieval is capped at 12 records, 8 lesson patterns, and 18,000 serialized context characters. No vector store or full-memory dump was introduced.
- Verification: focused 7.2 tests 8 passed; direct 1.3/1.8/1.9 regressions 53 passed; compilation and `git diff --check` passed.
- Limitations: retrieval is lexical rather than semantic; 1.3 currently iterates its public in-memory record list; durable 3.5 retirement rationale is unavailable when not present on Trial Records; chat history and answer caching are not persisted.
- Recommendations: consider semantic retrieval, citation-quality scoring, contradiction-aware ranking, and prompt-injection hardening for stored text after the basic read-only workflow has real production volume. None were required for this module.
- Next sequential pending module: 4.3 Region/Universe Advisor.

## 4.3 implementation record (2026-08-19)
- Status: COMPLETE (read-only region/universe research-priority advisor).
- Created: `core/region_advisor/region_universe_advisor.py`, `core/region_advisor/__init__.py`, and `tests/test_region_universe_advisor.py`.
- 1.7 integration: `DatasetOperatorLedger.build_scorecard()` now exposes additive `ScopeScore` aggregates keyed by real `region/universe` pairs. Only decided `kept`/`submitted` trials count as survivors; `rejected` trials count as failures; pending trials are excluded; records missing either scope dimension are excluded from scope aggregates and reported separately.
- Ranking policy: `hit_rate * total / (total + evidence_prior)` with configurable `minimum_trials` and `evidence_prior`. This transparent evidence-volume adjustment prevents tiny high-rate samples from outranking larger, credible samples. Ties are broken by region then universe.
- 4.2 integration: accepts already-computed `CrowdingResult` values keyed by `(region, universe)`. When sufficient crowding evidence exists, score is secondarily adjusted by `1 - crowding_penalty * crowding`; 4.3 never recalculates structural similarity or treats uniqueness as performance evidence.
- Output: immutable `AdvisorResult` containing ranked `RegionUniverseRecommendation` objects with rank, score, hit rate, survivor/failure counts, coverage, crowding/uniqueness evidence, reasoning, limitations, and `RECOMMENDED`, `LOWER_PRIORITY`, or `INSUFFICIENT_EVIDENCE` state.
- Boundary: advisory only. No expressions, hypotheses, simulations, submissions, Trial Records, lineage, or 1.7/4.2 state are modified. No Planner integration was added.
- Verification: focused 4.3 tests 7 passed; direct 1.7/4.2 regressions 18 passed; compilation and `git diff --check` passed.
- Limitations: 1.7 currently provides global decided-trial aggregates rather than time/regime-conditioned scope evidence; 4.2 is candidate-level and has no native region aggregate, so scope crowding is optional caller-supplied evidence; the shrinkage policy is a transparent heuristic, not calibrated probability.
- Recommendations: add point-in-time/time-decayed and regime-conditioned scope statistics, then consider Bayesian/shrinkage calibration and a native region-aware 4.2 aggregate before automated Planner allocation. These remain future work.
- Next sequential pending module: 2.14 Planner integration (optional consumer).

## 2.14 / 1.13 verification and 2.15 gate (2026-08-19)
- 1.13 and 2.14 are already implemented in this repository; no rebuild was performed.
- 1.13 remains at `memory_bank/regret_ledger.py` and is covered by `tests/test_regret_ledger.py`; it reads Critic-rejected records through 1.3 and reports explicit re-evaluation disagreements without mutation.
- 2.14 remains at `core/planner/planner_ai.py`; it consumes 3.6/1.7 priority evidence plus caller-supplied deadline, Pyramid, and RuleBook constraints and emits direction-only ranked signals. It does not generate expressions or allocate simulations.
- 2.15 real-data gate: BLOCKED/DEFERRED. The repository contains no persisted 1.3 Memory Bank database or runtime Trial Record corpus to inspect. The only discovered database, `generation_two_backtests.db`, is legacy backtest storage with 1 row and no `critic_verdict`, `defender_verdict`, or `skeptic_verdict` fields.
- Disagreement definition: a material difference among the persisted current verdict labels for the same Trial Record (`critic_verdict.verdict`, `defender_verdict`/sub-check outcome, and `skeptic_verdict.verdict`), not wording differences. Inspected real corpus: 0 relevant Trial Records; disagreements found: 0; held-out cases: 0.
- Unblock requirement: populate a real shared 1.3 Trial Record store with production Critic, complete Defender, and Skeptic verdicts on the same trials, including enough genuine disagreements for separate development and held-out validation sets. No synthetic disagreement or Judge placeholder was added.

## 2.15 implementation record (2026-08-19)
- Status: IMPLEMENTED; real production disagreement validation PENDING.
- Created: `core/judge/judge_ai.py`, `core/judge/__init__.py`, and `tests/test_judge_ai.py`.
- Persistence: added migration 7 and dedicated `judge_verdict` on the existing 1.1 Trial Record, writable through 1.2 and readable through 1.3. Critic, Defender, and Skeptic fields are never overwritten; `final_decision` is never changed.
- Real contract path: `judge_trial()` reads `critic_verdict`, `defender_verdict`, and `skeptic_verdict` from a real 1.3 Trial Record. It consumes the canonical 2.1 `AgentVerdictEnvelope`, 2.2 `DefenderVerdict` dictionary including `probability_of_real` and `subcheck_results`, and 2.13 envelope payload/perturbations.
- Evidence hierarchy: Defender hard numerical measurements > concrete Skeptic perturbation evidence > concrete Critic findings > written reasoning. No majority vote or rhetorical persuasion is used.
- Arbitration policy: weak Defender aggregate rejects; strong Defender plus high-quality Skeptic sensitivity/sign-flip evidence rejects; strong Defender versus a concrete Critic failure remains `UNRESOLVED`; strong Defender with no higher-priority counter-evidence keeps; intermediate or incomplete evidence remains `UNRESOLVED`.
- LLM boundary: optional injected existing `ChatModel` can provide explanation only. It receives a compact packet and must return JSON with citations limited to supplied evidence IDs. Malformed or hallucinated citations produce `INVALID_MODEL_RESPONSE` and are never persisted.
- Synthetic validation: 9 focused tests cover strong-Defender/Skeptic conflict, Critic conflict, counterevidence, majority-vote trap, insufficient evidence, malformed/hallucinated model output, real contracts, 1.3 readback, persistence, determinism, and read-only behavior. These fixtures are development-only and do not satisfy real disagreement validation.
- Regression verification: focused 2.15 plus direct 1.2/1.3/2.1/2.2/2.13 tests: 49 passed; compilation and `git diff --check` passed.
- Real-data limitation: current repository has zero persisted 1.3 Trial Records and no real disagreement corpus or held-out disagreement cases. The only local database is legacy backtest storage without agent verdict fields.
- Recommendations: collect a production disagreement corpus with separate development/held-out splits; calibrate Judge outcomes against later decisions; add disagreement taxonomy, consistency monitoring, human review for high-impact cases, and repeated Skeptic-conflict alerts. These are future work.
- Next sequential module: none; 2.15 is implemented, pending real-data validation.

## 5.4 implementation record (2026-08-19)
- Status: COMPLETE (read-only calibration reporting machinery); real production calibration validation PENDING.
- Created: `core/calibration/confidence_calibration.py`, `core/calibration/__init__.py`, and `tests/test_confidence_calibration.py`.
- Confidence semantics: Critic `confidence` is deterministic/subjective confidence in a screening verdict; Skeptic `confidence` is confidence in an adversarial finding or availability of perturbation evidence; Judge currently exposes no confidence field. Defender `probability_of_real` is an equal-weight aggregate of six diagnostically incompatible bounded scores, several explicitly non-calibrated. These sources are reported separately as `UNAVAILABLE_SEMANTICS` by default and are never merged or silently treated as probabilities.
- Compatible-source boundary: Brier scoring is enabled only through an explicit `CalibrationSourceSpec(compatible=True)` that declares which verdict field predicts which binary event. This supports future canonical probability contracts without changing agents.
- Outcome convention: `kept`/`submitted` = survival outcome 1; `rejected` = 0; pending records are excluded. `submitted` is not WorldQuant accepted, and retirement alone is not treated as a new binary outcome because no durable outcome timestamp/history exists.
- Method: per-source Brier score `mean((prediction - outcome)^2)`, mean prediction, observed frequency, signed bias, 10 reliability bins, provenance observations, configurable minimum sample, and deterministic overall/recent-period summaries. No confidence adjustment or model invocation occurs.
- Lineage/identity: each observation preserves trial ID, source, bounded prediction, outcome, verdict identity/hash, timestamp, outcome timestamp when available, region, and universe. Duplicate observation IDs are counted once and reported.
- Verification: focused 5.4 tests 10 passed; focused 5.4 plus direct 1.3/storage/Critic/Defender/Skeptic regressions 41 passed; compilation and `git diff --check` passed.
- Real-data limitation: current repository has no production Trial Record corpus, and the existing agent fields do not define compatible calibrated probability semantics. Synthetic explicit-probability fixtures validate the mathematics only; they do not establish that any live agent is calibrated.
- Recommendations: define a canonical probability/event contract before scoring live agents; persist outcome timestamps/versioned verdict identities; add rolling/regime calibration and drift alerts only after sufficient production samples; calibrate Judge separately against later human/realized outcomes. No optional behavior was implemented.
- Next sequential module: none in this task.

## 5.5 implementation record (2026-08-20)
- Status: COMPLETE; deterministic, read-only Research Git correlation.
- Created: `core/research_git.py` and `tests/test_research_git.py`.
- Change sources: real Git commit metadata (hash, author, timestamp, summary, changed paths, category) and the real 1.11 `PromptMemory` interface for prompt-version identities. No duplicate prompt store and no Git mutation.
- Outcome semantics: real 1.3 `MemoryBankQueryAPI` records; `kept`/`submitted` are survivors and `rejected` is a loss. Submitted is not treated as external acceptance.
- Correlation: explicit seven-day pre/post windows by default, sample sizes, before/after rates, deltas, deterministic statuses, evidence, confounders, limitations, and an explicit temporal-association-only disclaimer. Simultaneous changes are reported as `CONFOUNDED`; missing activation timestamps produce `NO_OUTCOME_LINK`; small samples produce `INSUFFICIENT_DATA`.
- Verification: focused 5.5 plus direct governance/rule-book/1.3/1.11 tests: 45 passed. Full repository suite: 387 passed, 6 existing pytest warnings. Compileall and `git diff --check` passed.
- Limitations: PromptMemory currently exposes version history without activation timestamps, so prompt events cannot be temporally correlated until that provenance exists. Correlation is observational, not causal, and does not adjust for market regime or other unobserved confounders.
- Recommendations: indexed Git/change tables, prompt activation timestamps, rolling post-change monitoring, regime-aware analysis, and release/change bundles remain RECOMMENDED / NOT IMPLEMENTED.
- Track 8 NOT STARTED.

## 8.1 implementation record (2026-08-20)
- Status: SAFE DRY-RUN COMPLETE; LIVE UNATTENDED EXECUTION BLOCKED.
- Created: `core/sleep_mode/sleep_mode.py`, `core/sleep_mode/__init__.py`, and `tests/test_sleep_mode.py`.
- Design: bounded, deterministic rehearsal over already-created `SimulationCandidate` objects. The real RuleBook is checked before the existing 3.3 scheduler preview; candidates failing hard rules are excluded. Existing SlotBudgetNegotiator state is restored after preview so dry-run does not reserve capacity.
- Morning output: reuses the existing read-only 7.3 `DigestGenerator` and can optionally write one local JSON report. No Trial Records, prompts, rules, source files, simulator requests, alerts, or external services are mutated.
- Fail-closed controls: `live=True` raises `PermissionError`; report explicitly lists blocked actions. Readiness remains `LIVE_BLOCKED` until battle-tested 6.1/6.2 evidence, atomic submission-capacity reservation, and an explicit human-approved unattended-run policy exist.
- Verification: focused Sleep Mode tests 5 passed; compileall and `git diff --check` passed.
- Known system blocker: 3.3 currently snapshots slots/daily quota without atomically reserving them at the submission boundary, so enabling live overnight execution would be unsafe. This implementation intentionally does not bypass that boundary.
- Track 8.1 is implemented as a safe rehearsal layer, not authorized for live unattended research.

## 8.2 implementation record (2026-08-20)
- Status: COMPLETE as an advisory second-opinion layer; no automatic resolution.
- Created: `core/ensemble/second_opinion.py`, `core/ensemble/__init__.py`, and `tests/test_second_opinion_ensemble.py`.
- Provider boundary: accepts the existing DeepSeek `ChatModel` contract and the existing Ollama `.generate(...)` contract through dependency injection. Captures the real 5.3 `LLMRouter` configuration snapshot; it does not create a second routing/config system.
- Protocol: sends the same hypothesis/context to both providers and requires strict JSON (`verdict`, `confidence`, `reasoning`, `evidence`). Invalid or unavailable responses are explicit provider errors, never silently converted to agreement.
- Disagreement: verdict mismatch or configured confidence gap produces `DISAGREEMENT_REQUIRES_HUMAN_REVIEW`. Agreement is only agreement between model outputs, not approval or truth. No winner, final decision, Trial Record, prompt, simulation, or submission is changed.
- Verification: focused 8.2 plus 5.3/8.1/LLM regressions: 22 passed. Full repository regression and compile checks remain required after integration.
- Limitations: provider response quality, model independence, and calibration are not established by this layer; two models can share the same blind spot. Human review workflow persistence/delivery is intentionally outside 8.2.

## 8.4 implementation record (2026-08-21)
- Status: COMPLETE as extraction/seeding only; no paper evaluation.
- Created: `core/papers/paper_ingestion.py`, `core/papers/__init__.py`, and `tests/test_paper_ingestion.py`.
- Inputs: local PDF bytes/files via `pdfplumber` or UTF-8 text fixtures. Output includes document identity/content digest, title/authors/page count, extracted timestamp, extraction method, and bounded `PaperSeed` records.
- Seed contract: exact short source excerpt, page/sentence location, lexical topic terms, stable seed ID, source provenance, `EXTRACTED_VERBATIM` paraphrase status, and `NOT_EVALUATED` status. Duplicate excerpts are removed deterministically.
- 2.11 boundary: `PaperSeed.to_researcher_input()` produces a provenance-preserving seed packet (`hypothesis_text`, source/evidence reference, topics, lineage `NEW`) but does not construct a 2.11 `Hypothesis`, score evidence, generate expressions, or validate a factor.
- Faithfulness policy: no LLM paraphrase is performed during ingestion. Extracted seed text is retained verbatim and labeled as extraction; topical screening is lexical and explicitly not semantic proof.
- Verification: focused PDF/Researcher/rule-ingestion tests: 25 passed after adapter coverage; compile and `git diff --check` passed.
- Limitations: scanned/image-only PDFs need OCR before ingestion; tables, equations, and references are not semantically parsed; topical terms are conservative heuristics; academic claims remain source claims, not validated research conclusions.

## 8.3 implementation record (2026-08-21)
- Status: COMPLETE as an 8.4 grounding extension to 2.9; it does not replace Explainer AI.
- Created: `core/explainer/rag_grounded_explainer.py` and `tests/test_rag_grounded_explainer.py`; updated `core/explainer/__init__.py` exports.
- Retrieval: `PaperSeedRetriever` performs deterministic bounded lexical retrieval over real 8.4 `PaperSeed` objects and returns snippet ID, source ID, page/location, exact excerpt, topic terms, and relevance score. It creates no vector store, embeddings database, or duplicate paper store.
- 2.9 boundary: `RAGGroundedExplainer` preserves the real survivor-only rule, Trial Record evidence shape, `AgentVerdictEnvelope`, advisory-only semantics, 2.9 JSON response validation, candidate-evidence grounding check, and existing `explainer_verdict` persistence path.
- Citation enforcement: model output must contain a non-empty `citations` array. Every cited ID is checked against the exact snippets retrieved for that request. Missing, malformed, or hallucinated citations reject the explanation and nothing is persisted.
- No-snippet behavior: if 8.4 retrieval finds no relevant paper seed, explanation fails explicitly instead of fabricating paper grounding.
- Verification: focused 8.3/2.9/8.4 tests 24 passed. Full repository regression, compile, and diff checks run after documentation.
- Limitations: retrieval is lexical rather than semantic; seed quality is bounded by 8.4 text extraction; a valid citation proves source linkage, not that the paper claim or economic interpretation is correct; no paper ranking by academic quality is performed.

## 8.5 implementation record (2026-08-21)
- Status: COMPLETE as plugin infrastructure only; no product plugin was implemented.
- Created: `core/plugins/plugin_system.py`, `core/plugins/__init__.py`, and `tests/test_plugin_system.py`.
- Contract: versioned `PluginManifest`, `AlphaForgePlugin.run(context, payload)`, immutable execution result, deterministic registration order, duplicate/API/capability validation, enable/disable controls, and optional Python entry-point discovery under `alphaforge.plugins`.
- Isolation boundary: plugin code receives only a capability-scoped `PluginContext` and read-only payload/services views. No core loop object, Trial Record writer, simulator, submission client, self-modification gate, or prompt mutator is exposed by default.
- Failure policy: plugin exceptions become `FAILED` results and do not propagate into the core loop; malformed output is rejected. Disabled plugins return `DISABLED`.
- Reference acceptance: trivial echo plugin registers and runs without changing core loop code. Capability, duplicate, incompatible-version, failure, disable, and mutation-attempt tests are included.
- Security limitation: this is an in-process Python extension boundary, not an OS sandbox. Untrusted plugins must be run in a separately managed process/container with resource and network restrictions before production use.
- Verification: focused plugin tests 7 passed; full repository regression, compile, and diff checks run after documentation.
- Track 8 final module complete; no further Track 8 module is planned in this task.

## Production trace and first-real-run verification (2026-08-20)
- Status: VERIFIED for source-level first-run readiness; no WorldQuant request was made and no production Trial Record was fabricated.
- Automatic path: GUI Step 4 generation -> Step 5/6 `SimulatorTester.submit_simulation()` -> `ResearchPipeline.screen_candidate()` creates one canonical Trial Record through 1.2, runs Critic, and blocks rejected candidates before POST -> WorldQuant simulation/monitor -> `ResearchPipeline.finalize_simulation()` patches the same Trial Record, mirrors the result to legacy BacktestStorage, and attempts the six-check Defender only after a successful simulation.
- Before the unified workflow, Leakage, Skeptic, Judge, Explainer, Portfolio/Marginal Value, retirement, Region/Universe Advisor, Crowding, Research Git, Digest, Alerts, and 3.1/3.3 reports were manual/on-demand; the current post-Trial orchestrator now invokes only eligible supported stages, while the remaining history-heavy/advisory modules stay manual by contract. Dashboard reads 1.3 on construction/Refresh and now exposes the persisted orchestrator state; Refresh remains read-only.
- Safety fixes: unexpected Defender failures are recorded as `defender_status=unavailable` without losing a completed simulation; progress-url to Trial identity is removed only after finalization succeeds; generation usage metadata is sent through the existing LLM usage writer without inventing a Trial ID; runtime health tracking prefers the canonical Trial ID; Research Git no longer duplicates reports and now includes 1.11 prompt-version identities with explicit `NO_OUTCOME_LINK` when activation time is unavailable.
- Persistence: canonical Trial Records and verdict fields remain in `generation_two_memory_bank.db` (schema migration 7); legacy `generation_two_backtests.db` is an intentional compatibility mirror. Existing read-only inspection found zero production Trial Records and zero usage events before the first real run.
- Verification: final focused production/governance/UI regressions 70 passed; full repository suite 421 passed with 5 existing pytest return-value warnings; package import and compileall passed; `git diff --check` passed.
- One trial: Critic and post-success Defender attempt are available, but Defender evidence may be unavailable; final decision remains pending; all history-dependent agents and acceptance metrics are insufficient.
- Two trials: basic cross-trial comparisons begin, but 2.4/2.7/3.4/4.3/5.4/5.5 remain sample-limited. 4.3 requires at least 5 decided trials per scope; 3.4 degradation requires at least 11 performance observations; 5.4 requires at least 5 compatible probability observations and currently has no compatible default source.
- Governance: 6.1/6.2 remain fail-closed; Sleep Mode `live=True` raises `PermissionError`; no current Trial path can self-modify protected files.
- Remaining operational limitation: 3.3 slot and daily-counter capacity are still not atomically reserved with HTTP submission. This is primarily a concurrency/overnight safety issue, not a blocker for one manually supervised run.

## Unified post-Trial workflow and Research Workbench (2026-08-20)
- Status: COMPLETE for orchestration/UI integration; no research module was rebuilt and Track 9 was not started.
- Created: `core/orchestration/research_orchestrator.py`, `core/orchestration/__init__.py`, and `tests/test_research_orchestrator.py`.
- Modified production integration: `core/simulator_tester.py`, `core/enhanced_template_generator_v3.py`, `core/mining/correlation_fleet_monitor.py`, `core/dashboard/funnel_view.py`, `gui/components/unified_dashboard.py`, `gui/components/workflow_steps/step5_simulation.py`, `gui/main_window.py`, `core/sleep_mode/sleep_mode.py`, and package exports.
- Canonical lifecycle: post-Trial stage status, attempts, blockers, failure details, result references, alerts, and real evidence-linked timeline events persist under `TrialRecord.metrics.orchestration` through 1.2. Critic, Defender, Leakage, Skeptic, and Judge continue to use their dedicated verdict fields; no second Trial Record, verdict store, dashboard layer, scheduler, or alert engine exists.
- Automatic production trigger: after `ResearchPipeline.finalize_simulation()` durably patches the real Trial Record, `SimulatorTester.monitor_simulation()` invokes the shared orchestrator. Orchestration failure is logged and persisted per stage without changing the successful simulation result or losing the Trial identity.
- Idempotency/recovery: completed stages are skipped; per-Trial locks prevent concurrent local duplication; persisted stage/verdict state supports restart recovery; `FAILED` stops the run and is retryable; `BLOCKED` records the unmet prerequisite. Dashboard Refresh is read-only and never calls an agent.
- Eligibility: Leakage requires the real DataFieldFetcher provenance catalog; Crowding requires another Trial; Portfolio requires Defender/PnL and another kept/submitted fleet member; Skeptic requires kept/submitted plus its PnL minimum; Judge requires Critic+Defender+Skeptic; Retirement requires sufficient 3.4 health and 2.12 marginal-value evidence and is assessment-only. Explainer, Region Advisor, Research Git, calibration, retirement application, irreversible submission, and self-modification remain outside automatic execution.
- 7.1 UI: Dashboard is now the Trial Research Workbench with one `ANALYZE TRIAL` action, contextual `RETRY FAILED`, read-only Refresh, lifecycle/queue columns, full persisted evidence, blockers, and chronological timeline. Work runs off the Tk main thread and updates after persistence.
- 7.3/7.4 reuse: the orchestrator calls the existing Digest generator and Alert engine. Only compact digest availability metadata is stored; alert event IDs/evidence are stored on the Trial and repeated analysis cannot duplicate them.
- Sleep Mode: remains live-blocked and dry-run only. It may call the orchestrator's read-only `preview_trial()` boundary but cannot execute stages, write Trial Records, submit, modify code, or deliver alerts.
- Real bugs fixed: Portfolio candidate-to-fleet evaluation can exclude the candidate's own Trial ID, avoiding false self-correlation; the former second quality-monitor append in `generate_and_evolve()` was removed because health capture now has one idempotent orchestration owner; real `datetime` values in health snapshots are normalized before JSON persistence.
- Verification: focused orchestration and directly affected downstream regressions passed (70 tests). Full repository suite passed (430 tests, with 5 existing pytest return-value warnings); `compileall`, repository/package import smoke checks, and `git diff --check` passed.
- Genuine data-dependent limitations: a successful simulation is still pending until a human/policy marks it kept/submitted; one Trial cannot support portfolio/crowding comparisons or health degradation; WorldQuant accepted state is unavailable; 5.4 still lacks compatible declared-probability production fields; 5.5 is implemented but statistically weak with one/two observations.
- Cleanup decision: README and architecture documentation were updated. No repository generations or broad file groups were deleted because no safe evidence established that they were unused; destructive cleanup was intentionally not inferred from the workflow task.

## AI provider/key readiness audit (2026-08-20)
- Status: READY for a clean GUI launch using the valid DeepSeek credential in the ignored owner-only `.env`; optional local-provider paths are currently unavailable until Ollama is started.
- Credential contract: the canonical DeepSeek client reads `DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL`, and `DEEPSEEK_MODEL`. No key is hard-coded. A dependency-free loader in `core/provider_config.py` loads simple entries from the ignored repository `.env` only when the process environment does not already define them; explicit shell values remain authoritative.
- Current non-secret configuration: gateway host `api.hcnsec.cn`, API path `/v1`, model alias `DeepSeek-V4-Pro`. The gateway advertises that model and a one-token chat-completions check returned HTTP 200. The gateway response identifies its backend as `nvidia/nemotron-3-ultra-550b-a55b`; this is a gateway/backend identity detail, not a project-side model fallback. If strict DeepSeek-weight provenance is required, verify that gateway mapping with its operator before relying on it.
- GUI/backend consistency: `gui/run_gui.py` and backend provider callers now share the same loader through `core.llm_client`; they use the same variable names. Shell exports override `.env`; the valid credential is now present in the ignored owner-only `.env`. WorldQuant credentials remain separate and continue to use `credential.txt`/`credentials.txt` or the login dialog.
- Provider matrix: Template Generator uses DeepSeek first, then Ollama, then a deterministic algorithmic expression fallback. Explainer uses 5.3 routing (local Ollama preferred for `local`, DeepSeek reasoning fallback; reasoning roles reverse the order). Consultant Chat defaults to DeepSeek and returns `LLM_UNAVAILABLE` rather than silently fabricating an answer. Second-Opinion Ensemble requires explicitly injected DeepSeek and Ollama clients and flags provider errors/disagreement for human review. Judge is deterministic unless an optional model is injected. Self-evolution code generation and prompt-based TemplateValidator repairs use Ollama only and are not required for a first alpha.
- Ollama status: the `ollama` executable is installed at `/usr/local/bin/ollama`, but the local server at `http://localhost:11434` is not running and no model list could be read. No model was downloaded or started by this audit. Ollama-backed stages therefore fail closed or fall through their existing explicit fallback; they do not fabricate AI output.
- Fallback semantics: `LLMRouter` tries the configured tier order and then raises `RoutingUnavailableError` unless a caller supplies an algorithmic fallback. Template generation explicitly uses its deterministic fallback. Explainer raises `ExplanationUnavailableError` when no routed provider can answer. Consultant and ensemble preserve explicit unavailable/provider-error states.
- Verification: sanitized environment readback in a clean process loaded the `.env` settings; the gateway request passed (`HTTP 200`) and the gateway model-list request passed; a clean `.env`-only request now passes; focused provider/routing tests passed (`42 passed`, 4 pre-existing Ollama test warnings); compileall and `git diff --check` passed. No secret value was printed, stored in source, or added to documentation.
- Operational action: run the GUI normally. Start `ollama serve` and ensure a compatible local model is installed only if you need local fallback, Explainer local routing, Second-Opinion Ensemble, or self-evolution code generation. The first real alpha does not require Ollama while DeepSeek remains available.

## DeepSeek-primary provider policy (2026-08-20)
- Status: COMPLETE. Every real LLM caller now attempts the configured DeepSeek gateway first, falls back to Ollama, and only then uses the caller's existing deterministic path. Deterministic/statistical modules were not converted to LLM calls.
- Trigger: a real run showed `simulation timeout -> TemplateValidator error-learning -> Ollama -> diagnosis`. `TemplateValidator` held a hardcoded `ollama_manager` and had never been integrated with 5.3 routing; it was the only caller that reached Ollama without trying DeepSeek at all.
- Created: `core/provider_policy.py` (`ProviderStack`) and `tests/test_provider_policy.py`.
- Modified: `core/model_routing.py`, `core/llm_client.py`, `core/template_validator.py`, `core/template_generator.py`, `core/explainer/explainer_ai.py`, `core/consultant/consultant_chat.py`, `core/judge/judge_ai.py`, `core/ensemble/second_opinion.py`, `core/config/config_manager.py`, `core/cost_roi.py`, `self_evolution/code_generator.py`, `self_evolution/evolution_executor.py`, `storage/trial_record_storage.py` (additive migration 8), `tests/test_model_routing.py`.

### Real DeepSeek capability result
Tested against the configured gateway (`api.hcnsec.cn/v1`, model alias `DeepSeek-V4-Pro`) with bounded requests; no key was printed.
- CONNECTIVITY: pass. Chat completions answer; a deliberately invalid key returns HTTP 401 in ~2s, so auth failure is fast and distinguishable.
- REASONING: pass. Correct substantive answers (it correctly rejected "naive in-sample Sharpe is unbiased"). One early probe was scored WRONG_ANSWER only because the grader matched the first word and the gateway leaked its reasoning preamble into `content` at `max_tokens=200`; at adequate budgets `content` is clean.
- STRUCTURED OUTPUT: pass with a caveat. 8/8 valid JSON at `max_tokens=900` (`finish_reason=stop`). At 120-300 tokens the model spends the budget on hidden reasoning and returns truncated or preamble-only text. This is a reasoning-style backend: `message.reasoning_content` runs 400-1700 chars per call and is billed against `max_tokens`. One earlier call also produced a genuinely corrupt `{"verdict{"verdict": ...` prefix, so malformed output does occur and must remain a fallback trigger.
- HEAVY/PRACTICAL TEST: pass. A ~9.9k-char AlphaForge FASTEXPR repair prompt (200 operator signatures + 400 fields) returned correct structured JSON in 8.2s.
- LATENCY: 3-23s typical, median ~14s, one 70s outlier over 8 calls. Acceptable for research-loop work; not interactive-fast.
- FAILURE BEHAVIOR: timeouts raise `requests.ReadTimeout`, auth raises `HTTPError` 401, truncation surfaces as `finish_reason=length`. All are now distinguishable failures that trigger fallback.
- Consequence: `DeepSeekChatClient` now floors `max_tokens` at `DEEPSEEK_MIN_MAX_TOKENS` (default 1500), defaults `timeout` to 120s (`DEEPSEEK_TIMEOUT_SECONDS`), treats `finish_reason=length` as a failure rather than returning a partial answer, and retries once on timeout/connection/429/5xx only — never on auth or malformed output.

### Provider policy and routing
- Order for every LLM role: DeepSeek (`reasoning`) -> Ollama (`local`) -> caller's deterministic fallback or an explicit unavailable state.
- Fixed centrally, not per caller: `LLMRouter._order` now returns `(reasoning, local)` for every role unless the role is in `LOCAL_ONLY_ROLES`, which is deliberately empty. A stale or mistaken `local` tier can no longer silently downgrade a caller to Ollama.
- `RoleRoutingConfig` repairs persisted configs on load: any role still stored as `local` that is not a declared exception is rewritten to `reasoning`. `ConfigManager` defaults changed to `default_tier=reasoning`, all roles `reasoning`, and `template_generation.ollama_priority=False`.
- `DEFAULT_ROLE_TIERS` and `EXISTING_LLM_CALLER_ROLES` now list every real caller: `template_generator`, `template_validator`, `consultant_chat`, `judge_ai`, `self_evolution_code_generator`, `second_opinion_ensemble`, plus the four council roles.
- `ProviderStack` is glue, not a second router: it owns no credentials, no HTTP, and no ordering. It builds the `{reasoning, local}` handler map for the one `DeepSeekChatClient` and the one `OllamaManager` and hands it to the existing `LLMRouter`. The DeepSeek handler is registered even without a key so the client's explicit "not configured" error is what triggers fallback (it raises before any HTTP call).

### Every AI caller and final provider order
| Caller | Order | Router | Notes |
|---|---|---|---|
| `TemplateGenerator.generate_template_from_prompt` | DeepSeek -> Ollama -> algorithmic | caller-owned chain (unchanged) | Already DeepSeek-first; not rewritten. Now extracts a bare expression from chatty answers. |
| `TemplateValidator` error-learning repair (diagnosis, fix, input-count fix) | DeepSeek -> Ollama -> deterministic AST/regex | `ProviderStack` -> `LLMRouter` | **This is the reported bug.** Was Ollama-only; now DeepSeek-first, sharing the generator's client and usage writer. |
| `ExplainerAI` | DeepSeek -> Ollama -> `ExplanationUnavailableError` | `ProviderStack` -> `LLMRouter` | Was `explainer_ai=reasoning`, so already DeepSeek-first; hand-rolled handler/usage code replaced by the stack. |
| `ConsultantChat` | DeepSeek -> Ollama -> `LLM_UNAVAILABLE` | `ProviderStack` -> `LLMRouter` | Was DeepSeek-only with no fallback. Reports the answering provider. |
| `SecondOpinionEnsemble` | DeepSeek **and** Ollama as peers | uses router snapshot only | Documented exception, see below. |
| `JudgeAI` optional explanation | deterministic policy first; prose DeepSeek -> Ollama | `ProviderStack` -> `LLMRouter` | Verdict remains deterministic. With no model and no stack, no LLM call happens at all. |
| `RAGGroundedExplainer` (8.3) | injected model only | n/a | Takes a required injected `model`; no default provider to change. |
| `self_evolution.CodeGenerator.generate_with_llm` | DeepSeek -> Ollama -> deterministic template | `ProviderStack` -> `LLMRouter` | `generate_with_ollama` kept as an alias. Governance unchanged. |
- Confirmed to contain no LLM call and left untouched: Defender (DSR/PBO/CSCV/transfer/regime), Skeptic, Critic (`model="deterministic-critic"`), Leakage (`model="deterministic-provenance-rules"`), Researcher AI, Planner, Portfolio, Crowding, Retirement, Multiple-testing budget, Region advisor, Scheduling, Calibration, Experiments, Plugins, Digest, Dashboard, Alerts, Papers, Sleep Mode, Orchestration, correlation/fleet monitors, storage, and Rule Book.

### Intentional exceptions
- **Second-Opinion Ensemble (8.2)** stays DeepSeek + Ollama as independent peers. The module's purpose is model disagreement; collapsing both sides onto DeepSeek would make agreement meaningless. Construction now raises `ValueError` if the same provider object is passed for both sides.
- **Judge** stays deterministic-first. LLM prose is optional, must cite only supplied evidence IDs, and cannot change the verdict.
- **Self-evolution** now proposes code with DeepSeek first, but every proposal still routes through the 6.1 governance gate and 6.2 lockdown before it can be saved, evaluated, or executed. LLM assistance stays opt-in: a bare `CodeGenerator()` uses only deterministic templates and builds no provider stack.
- No local-only/sandboxed security path was forced onto a cloud model; `LOCAL_ONLY_ROLES` is empty because no caller currently requires local-only execution.

### Observability
- Additive migration 8 adds `status`, `latency_ms`, `error_type`, and `fallback_from` to `llm_usage_events`, plus a `(provider, status)` index. Existing rows default to `status='success'`.
- `DeepSeekChatClient` writes a `failure` row with `error_type` and latency on every failed attempt; the router writes rows for Ollama attempts and stamps `fallback_from='deepseek'` on the event that finally answered. Tiers whose client self-reports are skipped, so a successful DeepSeek call is logged exactly once.
- "How often did DeepSeek fail and Ollama take over?" is answerable from `llm_usage_events` by `provider`/`status`/`fallback_from`.
- `CostROIDataLayer` counts only `status='success'` rows, so failure rows do not make every window look as if cost data were missing.
- No credential is recorded: a test asserts the key appears in no result, usage row, or provider snapshot.

### Representative smoke test (real DeepSeek, nothing submitted to WorldQuant)
- `TemplateValidator` with a deliberately unavailable Ollama repaired `rank(ts_delta(close 5))` -> `rank(ts_delta(close, 5))` via DeepSeek through the real router in 8.3s. The offline local model was never called.
- `TemplateGenerator` produced a usable mean-reversion expression through DeepSeek in ~3.4s, and with both providers disabled returned its deterministic `-ts_rank(close - ts_mean(close, 20), 10)`.
- Verdict: READY.

### Verification
- `tests/test_provider_policy.py`: 33 focused tests, all offline (the DeepSeek client is driven through a stub `requests.Session`; no test reaches a real gateway). Covers DeepSeek primary, success implies no Ollama call, timeout/auth/truncation/empty/unconfigured fallback, retry policy, both-down deterministic fallback, both-down explicit failure, `max_tokens` floor, TemplateValidator DeepSeek-first, Consultant, Judge determinism, Second-Opinion two-provider requirement, credential non-leakage, usage/latency/fallback logging, single-log-per-success, cost-aggregation exclusion, one-call-per-provider, and expression extraction.
- Full repository suite: 457 passed. Compile/import and `git diff --check` passed.

### Remaining limitations
- Latency is provider-bound: median ~14s and a 70s outlier were observed, and the floor on `max_tokens` means every call pays for hidden reasoning tokens. Batch loops will be slower than with a local model.
- The gateway reports its backend as `nvidia/nemotron-3-ultra-550b-a55b` behind the `DeepSeek-V4-Pro` alias. Strict DeepSeek-weight provenance is still unverified with the gateway operator.
- Ollama was not running during this work, so DeepSeek-to-Ollama fallback is proven by stubbed-provider tests, not by a live local model.
- Ollama exposes no token usage, so its usage rows carry latency and status but no token or cost data.
- One malformed-JSON response was observed in early probing but not reproduced in the 8-call run, so the true malformed rate is only bounded as low, not measured.
- Second-Opinion independence remains a structural claim: two models can still share a blind spot.

## Cloud model chain: glm-5.2 primary (2026-08-20)
- Status: COMPLETE. The `reasoning` tier is now an ordered chain of validated cloud models instead of one hardcoded model. Approved order: `glm-5.2` -> `DeepSeek-V4-Pro` -> `MiniMax-M3` -> `claude-opus-4-8` (second gateway) -> Ollama -> deterministic fallback.
- Created: `core/model_chain.py`, `tests/test_model_chain.py`, `tests/conftest.py`.
- Modified: `core/llm_client.py`, `core/provider_policy.py`, `core/model_routing.py`, `core/config/config_manager.py`, `core/template_generator.py`, `core/ensemble/second_opinion.py`.

### Gateway audit (live `/models`, 2026-08-20)
- `api.hcnsec.cn/v1` advertises 21 models and is a multi-provider aggregator, not DeepSeek-only. None of its aliases maps to a DeepSeek model: `DeepSeek-V4-Pro` is served by `nvidia/nemotron-3-ultra-550b-a55b`, `glm-5.2` by `z-ai/glm-5.2`, `Qwen3.8-35B-A3B` by `nvidia/nemotron-3.5-lightning-30b-a3b`, `Kimi-K2.6` by `thinkingmachines/inkling`. Provenance behind the DeepSeek alias remains unverified with the operator.
- The advertised list is not a capability list: `sensenova-u1-fast` returns HTTP 404 "model is not found", `kat-coder-pro-v2.5` returns HTTP 400 "user is not allowed to access", and `DeepSeek-V4-Flash` never answered (91s read timeout, serially as well as under concurrency). The chain therefore verifies model IDs against the live endpoint rather than trusting the list.
- Rejected after real testing: `glm-4.5-air`, `step-explore`, `sensenova-6.7-flash-lite` (0 parseable JSON), `Kimi-K2.6` and the first `MiniMax-M3` probe (wrong repair), `step-router-v1` (emits `[Advisor consultation #1]` scaffolding into plain-text answers), `Qwen3.8-27B`/`Qwen3.8-35B-A3B` (context-starved at 27k tokens, `finish_reason=length`), `auto` (a non-deterministic router alias, unusable in a deterministic fallback chain), plus embedding/audio/image models.
- Second gateway `tabitoken.com/v1`: HTTP 200, 4 Claude models (`claude-opus-4-8`, `claude-opus-4-8-thinking`, `claude-opus-5`, `claude-opus-5-thinking`). `claude-opus-4-8` scored 3/3 FASTEXPR repair, 4/4 structured JSON, and passed a 33k-token context probe at ~2-9s. Two caveats: the gateway intermittently returns HTTP 403 "Access denied: abusive or non-compliant use is prohibited" under concurrent load (serial calls are clean), and `claude-opus-4-8-thinking`/`claude-opus-5-thinking` are served by the non-thinking model. It is wired as an **optional** cross-gateway reserve.
- Third gateway `gorouter.app/v1`: **not usable.** The supplied key returns HTTP 401 "Invalid token" on `/v1/models` and `/v1/chat/completions`; the key also fails against tabitoken, and the tabitoken key fails against gorouter, so this is not a mixed-up pair. Nothing was wired for it. Re-issue the key on that console and it can be added as one more config entry with no code change.
- Both new gateways sit behind Cloudflare, which rejects the default python-requests User-Agent with an HTML 403 before the API is reached. `DeepSeekChatClient` now sends a standard SDK User-Agent, so that false failure no longer looks like an auth problem.

### Chain architecture
- `core/model_chain.py` owns the chain. `ModelEndpoint` is one (gateway, model) pair; `ChainedChatClient` implements the existing `ChatModel` protocol, so it drops into the `reasoning` tier with no caller change. `ProviderStack` builds it by default via `build_default_cloud_client`, falling back to a single client if the chain cannot resolve.
- Layering: caller -> `LLMRouter` (5.3 tiers) -> `ProviderStack` -> `ChainedChatClient` -> one `DeepSeekChatClient` per link -> Ollama -> caller's deterministic fallback. No caller names a model.
- One model per healthy request. Escalation happens only on a genuine provider/model fault, classified by `should_escalate`: transport errors (timeout, connection, SSL, broken stream), HTTP 401/402/403/404/408/409/429/5xx, unconfigured credentials, and the new `ProviderResponseError` (empty body, non-JSON envelope, `finish_reason=length`). A content-level error the caller raises -- `KeyError`, `JSONDecodeError`, `TypeError`, plain `ValueError` -- does **not** escalate, so a wrong-but-complete answer cannot make the system cycle models. `ProviderResponseError` subclasses `ValueError` so existing callers are unaffected.
- Endpoints are declared in a new `model_chain` ConfigManager section. Each entry names the **environment variables** holding its base URL and API key; no credential is ever stored in config. A test asserts the config blob contains no key material and rejects an inline `api_key` entry. Optional links whose variables are absent are dropped silently; duplicate gateway+model entries are collapsed (they add latency on failure and no resilience).
- Circuit breaker: a link that fails hard is parked for a cooldown (default 300s) instead of being re-probed on every request, and the breaker is process-shared so one model's outage is learned once. Success closes it immediately.
- Latency guard: per-link timeout is 60s (below the 120s single-client default) and a 150s whole-request budget stops escalation from multiplying a hung gateway's timeout by the chain length. One exception -- a link on a gateway not yet tried this request always gets an attempt, because a whole-gateway outage is exactly when the budget is spent and the cross-gateway reserve matters most.
- Gateway output normalization: when a caller asks for `json_object` mode, the client now extracts the single JSON object from fenced or prose-wrapped replies. This was observed live -- the Claude gateway honours JSON mode but wraps the object in a markdown fence, and in one case surrounded it with several paragraphs of commentary. Unparseable text is returned unchanged so the caller's own validation still reports the real problem. Plain-text mode is untouched.
- Non-DeepSeek gateways are labelled honestly: `DeepSeekChatClient` accepts a `provider_name`, so a Claude link records `provider="anthropic_gateway"` in `llm_usage_events` rather than masquerading as DeepSeek.
- `RoutingResult` gained a `model` field, and `ProviderStack` overwrites it with the link that actually answered -- so observability reports the model that produced the text, not the configured primary. Model escalation does not set `fallback_used`; that stays reserved for a tier change (cloud -> Ollama).

### Second Opinion stays independent
- `SecondOpinionEnsemble` collapses an injected chain to a single pinned link at construction (`DeepSeek-V4-Pro`), in addition to the existing rejection of a shared provider object. If its cloud side silently escalated along the chain, "both providers agreed" would stop meaning what it says. Tests assert the primary and tertiary are never called for that role and that a pinned-model failure does **not** substitute another cloud model -- independence beats availability here.

### Test isolation
- New `tests/conftest.py` strips `DEEPSEEK_*`, `CLAUDE_GATEWAY_*`, and `OLLAMA_*` from the environment and repoints the `.env` loader for every test. Without it, two existing tests that "unconfigure" one gateway silently fell through to the next configured chain link and made real network calls -- a slow false pass. Tests that need a provider inject an explicit stub.

### Verification
- `tests/test_model_chain.py`: 63 focused offline tests -- chain order, config/module agreement, credential-free config, optional-link drop, malformed config, duplicate collapse, one-model-per-healthy-request, per-fault escalation (14 fault types including SSL and broken stream), full-chain walk, content-error non-escalation, breaker park/expiry/snapshot, request budget, cross-gateway exemption, timeout restoration, JSON unwrapping, SDK User-Agent, honest provider labelling, and Second Opinion pinning.
- Full repository suite: **532 passed**. compileall, explicit import check of every touched module, and `git diff --check` all pass. The code diff contains no key material and no private hostname.

### Real smoke test (nothing submitted to WorldQuant)
- `TemplateValidator` repaired `rank(ts_delta(close 5))` -> `rank(ts_delta(close, 5))` through the real router with Ollama offline. Structured JSON through the router parsed correctly. Forcing the primary open in the breaker produced an answer from the next link in 2.3s. Second Opinion resolved to `['DeepSeek-V4-Pro']`.
- Verdict: **READY**, with one caveat below.

### Remaining limitations
- `api.hcnsec.cn` was unstable throughout this session: repeated `ReadTimeout`, `SSLError`, and `ConnectionError` across all three of its models, and a measured 1-in-3 timeout rate on `glm-5.2` even for a trivial prompt. During the smoke test all three of its links timed out and the Claude reserve answered -- the chain worked exactly as designed, but the approved primary was not the model that served. Whether `glm-5.2`'s measured 6.5s advantage holds needs a re-measurement when that gateway is healthy.
- The chain makes a single-gateway outage survivable, but only through one optional reserve. Restoring the gorouter key would give a third independent gateway.
- The Claude gateway's intermittent 403 under concurrency means parallel mining could see reserve failures that serial use does not. It is a reserve, not the primary, so this degrades availability rather than correctness.
- Ollama was not running, so cloud -> Ollama fallback remains proven by stubbed-provider tests rather than a live local model.
