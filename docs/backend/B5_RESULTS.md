# B5 Statistical Governance Results

**Status:** COMPLETE AND VERIFIED — 2026-08-26 (independent verification pass applied)

## Outcome

B5 now blocks statistically unauthorized work before execution and preserves the full
search history needed to interpret surviving alphas. It does not implement B6, B7, or
B8 behavior and does not modify the existing Defender calculators.

## Acceptance Evidence

| B5 requirement | Evidence |
|---|---|
| Frozen preregistration is immutable | `gov_preregistration` is durable across restart; database triggers refuse direct update/delete of frozen rows |
| Frozen changes fork a family | `PreregistrationStore.fork()` creates a fresh family/budget and links the superseded row |
| Family and program budgets bind | `BudgetGate.reserve()` uses `BEGIN IMMEDIATE`, checks both scopes, and returns `Reservation` or `Refusal` |
| Crash/retry accounting is safe | Reservations have caller idempotency keys, durable references, explicit release, and expiry sweeping |
| Every real attempt counts | Remote, local, pre-screen, pre-acceptance, failed, and rejected attempts consume; cache hits do not |
| Losers remain visible | `AttemptLedger.count()` includes losers by default; `losers()` and `by_path()` expose composition |
| Local free compute is not statistically free | BrainLabs local screens consume the same family/program trial budget as remote trials |
| Confirmation cannot be shopped | `ConfirmationFirewall` freezes `testPeriod` and BrainLabs start/end dates and exposes forbidden sweep axes |
| Evidence gate is deterministic | `ExperimentStatistician` has no model dependency and reports separate DSR, PBO, ledger, budget, and confirmation reasons |
| Best-of-N is discounted | `FamilyHistorian` reuses `PipelineComplexityPenalty.penalty_for_count()`; 10,000 local trials receive a larger discount than 200 remote trials |
| No composite reality probability | Six evidence channels stay separate and labels are restricted by `EvidenceLabel` |
| Calibration source is preserved | The parser reads all 57 `Simulation Settings` records and source hashing proves `5.md` is unchanged |
| Existing math is preserved | No file under `core/defender/` was modified |

## Files

Created under `core/governance/`: `__init__.py`, `contracts.py`, `errors.py`,
`labels.py`, `preregistration.py`, `budget_reservation.py`, `attempt_ledger.py`,
`confirmation_firewall.py`, `experiment_statistician.py`, `family_historian.py`, and
`calibration_seed.py`.

Additive integration changes were made in `core/multiple_testing/budget_tracker.py`,
`core/research_pipeline.py`, `core/calibration/confidence_calibration.py`,
`core/queue/job_kinds.py`, `core/simulator_tester.py`,
`core/enhanced_template_generator_v3.py`, and `gui/main_window.py`.

Contract surfaces extended (declared here because B5 owns the additions):
`core/contracts/commands.py` (`FREEZE_PREREGISTRATION`, `FORK_PREREGISTRATION`,
`REAUTHORISE_FAMILY_BUDGET` — all human-only), `core/contracts/states.py`
(preregistration lifecycle states), and `core/contracts/events.py` (the budget,
preregistration, and attempt event vocabulary).

Tests: `tests/b5_fixtures.py` plus the seven files named in `B5.md` §3 —
`test_preregistration.py`, `test_confirmation_firewall.py`, `test_budget_gate.py`,
`test_attempt_ledger.py`, `test_experiment_statistician.py`,
`test_family_historian.py`, `test_calibration_seed.py` — alongside the original
`test_b5_governance.py`.

## Independent Verification Pass (2026-08-26)

The first delivery was audited against the spec and the running code. Two blockers and
five latent defects were found and fixed; all seven are covered by regression tests.

| # | Defect | Fix |
|---|---|---|
| 1 | **Blocker** — `governance_required` was asserted but never satisfied, so every production `screen_candidate` call raised. B5 silently killed every simulation. | `ResearchPipeline.provision_governance()` builds the gate, family, ledger, statistician, historian, firewall, and preregistration store; `build_default` calls it. |
| 2 | **Blocker** — the B3→B5 attempt seam did not exist at runtime: the family id was hard-coded `"LEGACY"` and no `quartermaster_db_path` was ever passed, so remote attempts were never counted against the family. | The real `budget_family_id` flows into `Quartermaster.reserve`; `quartermaster_db_path` is threaded through `enhanced_template_generator_v3` → `build_default` → `BudgetGate`/`AttemptLedger`. |
| 3 | The whole B5 API was unreachable from `core.governance` — `__init__.py` exported a fraction of it. | `__all__` rewritten to 46 verified names, since grown to 54 as the refusal vocabulary was added. |
| 4 | `record_attempt` raised `BudgetExhausted` inside its own write transaction, so the `BudgetRefused` / `ProgramBudgetExhausted` rows rolled back with it — refusals were invisible to any reviewer. | Internal `_Exhausted` signal plus `_emit_standalone`, so the refusal event is written on its own transaction after rollback. |
| 5 | `gov_attempt_ledger` had no append-only triggers: I3 was trusted to callers, and any attempt row could be edited or deleted. | `_install_attempt_triggers`, installed after `_migrate_attempt_ledger` because SQLite drops triggers with the table that migration rebuilds. |
| 6 | `reauthorize` accepted `approver="automation"` — an automation could top up its own budget, contradicting the human-only command. | `require_human_actor(approver)`. |
| 7 | `screen_candidate` keyed reservation idempotency on the expression, so re-screening the same expression returned an already-consumed reservation and crashed. | Idempotency keys on an explicit caller-supplied `attempt_key`. |
| 8 | The GUI anchored the Quartermaster database to the package directory while the generator's databases defaulted to the process cwd, so B3 attempts and B5 trial counts could land in different files depending on launch directory. | All three paths anchored to the package root. |
| 9 | `ConfidenceCalibrationTracker(prior=...)` accepted the seed and never surfaced it, making a seeded report indistinguishable from an unseeded one and dropping the seed's own caveats. | `CalibrationReport` carries `prior_source` / `prior_record_count` and merges the prior's limitations. |
| 10 | Governance refusals in the simulator path were swallowed by a broad `except` and returned `None`. | Typed `GovernanceError` handler logs CRITICAL, records the submission failure, and re-raises. |

Live end-to-end probe (run outside the repository): `build_default` provisioned family
`LOCAL_RESEARCH_PIPELINE:DEFAULT_FAMILY`; three `screen_candidate` calls consumed 1/2/3
trials leaving 999/998/997; `AttemptLedger.count()` = 3 with
`by_path == {'LOCAL_PIPELINE': 3}`; `losers_complete()` True; the statistician returned
"Eligible under configured rules" with `trials_in_family=1` genuinely differing from
`trials_including_losers=3`.

## Verification

- Eight B5 test files: **98 passed**.
- Full repository: **900 passed, 5 pre-existing warnings** (baseline before this pass:
  815 passed, same 5 warnings).
- `python -m compileall -q core gui tests`: passed.
- `git diff --check`: passed.
- `core/defender/**`: unchanged, asserted by `git diff` and by SHA-256 against HEAD in
  `tests/test_calibration_seed.py`.
- `docs/internal_details_of_worldquant/5.md`: unchanged, asserted by SHA-256 before and
  after parsing.
- No credential file, `.env`, or live WorldQuant endpoint was read or contacted.


## Honest Limitation

The repository source contains 57 real alpha records and all expressions parse, but the
text export provides OS/IS headers without numeric OS/IS values. Consequently the seed
records 57 source records and an empty numeric ratio distribution with explicit warnings.
No OS/IS ratio or empirical decay factor is fabricated.

## Next Task

Implement **B6 Field Funnel only**. B7 multisim, B8 council/gates/live UI adapters, and
all future-part behavior remain out of scope until B6 is independently complete and
verified.
