# AlphaForge Recommendations

## 3.1 Program-wide multiple-testing budget

- **Recommendation:** Keep the program-wide budget policy explicit and versioned (currently a configured Bonferroni-style planned-trial budget). **Why:** A raw trial count is not itself FWER control; changing the planned count or target changes per-trial alpha. **Affected modules:** 3.1, 3.3, Dashboard. **Status:** Implemented now as explicit configuration; durable policy history is future work. **Classification:** REQUIRED for 3.1 correctness.
- **Recommendation:** Preserve all attempted Trial Records, including rejected and failed attempts, in the program budget unless a separately approved policy says otherwise. **Why:** Excluding losers undercounts search multiplicity and can make the budget gameable. **Affected modules:** 3.1, Research Pipeline. **Status:** Implemented now. **Classification:** STRONGLY RECOMMENDED.
- **Recommendation:** Add research-program/family identifiers and policy-version audit history before multi-program operation. **Why:** A single global quarter budget cannot distinguish independent research families or policy changes. **Affected modules:** 1.1/1.3, 3.1, 3.3. **Status:** Future enhancement; current schema has trial identity and lineage but no program-family field. **Classification:** STRONGLY RECOMMENDED.
- **WorldQuant-specific behavior:** No current project-provided, authenticated WorldQuant multiple-testing policy was found. It is **UNVERIFIED** and is not embedded in production logic.

## 3.3 Simulation slot/budget negotiation

- **Recommendation:** Keep slot reservation and daily-counter increment atomic with the eventual Simulator submission. **Why:** The existing `SlotManager` and `SimulationCounter` are separate; a transient ordering result cannot itself guarantee capacity if another worker submits first. **Affected modules:** 3.3, `core/research_pipeline.py`, Simulator. **Status:** Not implemented in 3.3; caller integration is required. **Classification:** REQUIRED FOR 3.3 CORRECTNESS.
- **Recommendation:** Add an auditable submission identity/state transition for queued, reserved, submitted, and completed candidates. **Why:** Current Trial Record identity exists, but slot/counter state is not linked to queue decisions. **Affected modules:** 1.1/1.3, 3.3, Simulator. **Status:** Future enhancement. **Classification:** STRONGLY RECOMMENDED.
- **Recommendation:** Replace the fixed UTC-5 counter clock with an approved DST-aware timezone only after confirming the platform reset convention. **Why:** The current counter can drift during daylight time. **Status:** Future enhancement; WorldQuant reset semantics are UNVERIFIED.

## Atomic simulation capacity reservation at submission (design complete; implementation FUTURE WORK)

**Current problem (verified):** 3.3 (`core/scheduling/slot_budget_negotiator.py`) only snapshots idle slots and daily allowance and returns ordered/pending candidates. It does not reserve either resource. The GUI and mining paths then submit concurrently. In `gui/components/workflow_steps/step6_mining_modules/mining_engine.py`, `run_batch()` calls `SimulationCounter.increment_count()` at lines 319-320, checks slots at 326-340, calls `SlotManager.assign_slot()` at 343, and starts daemon threads at 348-354. This increments the daily count before a slot is secured; a no-slot path can consume daily allowance without a submission. The Step 5 and Step 6 paths ultimately call `SimulatorTester.submit_simulation()` (the HTTP boundary) at `gui/components/workflow_steps/step5_simulation.py:544` and `core/simulator_tester.py:104-229`; `simulate_template_concurrent()` also submits from the executor at `core/simulator_tester.py:619-651`.

**Current locking (verified):** `SlotManager` has a `threading.Lock`, but `find_available_slots()` releases it before `assign_slot()` reacquires it (`core/slot_manager.py:109-156`), and `assign_slot()` does not revalidate the snapshot. Two workers can therefore observe the same idle slots. `SimulationCounter` opens independent SQLite connections for reads and increments; its upsert is database-atomic per call, but `get_status()/can_simulate()` followed by a later increment is not a reservation. `SimulatorTester` only locks progress-URL to trial-ID mapping; there is no submission-capacity lock.

**Race scenario:** workers A and B both observe one free slot; both pass 3.3/`find_available_slots`; both reach assignment/submission. In the mining path, A can also increment the daily count before discovering no slot. A failed HTTP request after increment leaves count consumed even though no WorldQuant submission occurred. A retry can consume a second count unless it has an idempotent reservation/submission identity.

**Required invariants:**

1. A reservation must atomically claim the required contiguous slots and one daily allowance unit before a submission attempt is started.
2. No reservation operation may exceed the current slot or configured daily limit.
3. One candidate/submission identity maps to at most one active reservation and one successful submission.
4. A pre-submit failure releases the slot reservation and rolls back/reconciles the daily allowance according to an explicit policy; an accepted HTTP submission keeps the usage count even if later monitoring fails.
5. Reservations have an owner/token and timeout/recovery path; process restart must not leave capacity permanently stuck.
6. Reservation, submission result, and release/rollback transitions are auditable and idempotent.

**Recommended minimal architecture (future implementation):** add a reservation operation at the existing submission boundary, not inside 3.3. A coordinator should acquire one shared re-entrant process lock, then atomically (a) deduplicate the candidate/submission identity, (b) reserve contiguous `SlotManager` slots using one lock-held method, and (c) perform a conditional daily-counter reservation (`count < limit` then increment) in one transaction. It returns a reservation token containing candidate ID, trial ID when available, slot IDs, counter date, and creation/expiry time. Only after this succeeds may the caller invoke `SimulatorTester.submit_simulation()`.

On HTTP 201 with a `Location`, mark the token submitted and retain the daily usage. On validation failure, HTTP error, exception, or missing `Location`, release slots and cancel/reconcile the reservation exactly once. A 401/authentication failure is a failed submission attempt, not a successful WorldQuant submission; whether the platform counts such a request must remain a configured/unverified policy, so the implementation should record both attempted and accepted states rather than silently decrementing an externally consumed quota. Monitoring failure after a valid 201 must never roll back usage or resubmit automatically.

**Concurrency and restart strategy:** use a process-wide `RLock` around reservation state and a SQLite transaction/conditional update for the daily counter. If multiple processes are supported later, the reservation ledger must be durable with a unique candidate/submission key and lease expiry; for the current GUI process, an in-memory token registry plus durable counter is the smallest implementation. Recovery should scan expired in-flight tokens and release slots; unknown post-crash HTTP outcomes must be reconciled by idempotency key or manual review, never blindly retried.

**Timezone/rate semantics:** the `SimulationCounter` currently uses fixed UTC-5 (`core/simulation_counter.py:14-15,57-60`) and documents a 5,000 limit, but no authenticated current WorldQuant limit/reset policy is present in project evidence. Treat 5,000 and UTC-5 as PROJECT CONFIGURATION/legacy behavior, not verified platform truth. Future work should make the timezone policy explicit and DST-aware only after confirming the platform reset convention, and expose any internal safety buffer separately from the platform limit.

**Testing strategy:** add deterministic concurrency tests with two workers and one slot; GLB two-slot contention; daily allowance of 1 with two candidates; no-slot-after-counter regression; HTTP 201 success; HTTP non-201/exception/missing-Location rollback; retry with the same identity; timeout/recovery; process-restart/expired lease; and counter/slot invariant checks. Use the real `SlotManager`, `SimulationCounter`, and `SimulatorTester` boundary with a transport seam, while keeping WorldQuant network calls out of unit tests.

**Affected files/prerequisites:** `core/slot_manager.py`, `core/simulation_counter.py`, `core/simulator_tester.py`, `gui/components/workflow_steps/step5_simulation.py`, `gui/components/workflow_steps/step6_mining_modules/mining_engine.py`, and the 3.3 caller integration. Prerequisites are a confirmed submission identity policy and an explicit decision on whether failed HTTP attempts consume the external platform quota.

**Priority:** REQUIRED BEFORE PRODUCTION/HIGH-VOLUME CONCURRENT SIMULATION. **Status:** FUTURE WORK; this design/recommendation is complete, but no production behavior was changed in this documentation pass. **Evidence:** repository code inspection above; WorldQuant-specific limit/reset semantics remain UNVERIFIED.

## 7.1 Unified Dashboard

- **Funnel semantics:** Ideas are unique expression texts in the filtered Trial Records; trials are Trial Records; survivors are `kept` plus `submitted`; accepted remains unavailable because no persisted WorldQuant accepted state exists. **Classification:** REQUIRED FOR 7.1 CORRECTNESS. **Status:** Implemented in `core/dashboard/funnel_view.py`.
- **Cost filter limitation:** 5.1 currently supports date windows but not region/status slices. The dashboard deliberately marks cost metrics unavailable when those filters are active rather than displaying an aggregate with the wrong denominator. **Classification:** REQUIRED FOR 7.1 CORRECTNESS. **Status:** Implemented; extending 5.1 dimensions is future work.
- **Health source:** 3.4 remains in-memory, but the authenticated generator already owns `quality_monitor`. The Dashboard tab now consumes its real `get_alpha_health_status` interface and displays unavailable for untracked trials. **Classification:** REQUIRED FOR 7.1. **Status:** Implemented; durable health history remains future work under 3.4.
- **Read-only snapshot:** One 1.3 query produces the filtered rows and all displayed persisted verdicts; refresh performs no writes, simulation calls, or LLM calls. **Classification:** REQUIRED FOR 7.1 CORRECTNESS. **Status:** Implemented and tested.
- **WorldQuant acceptance:** submitted and accepted are intentionally separate; accepted/cost-per-accepted are unavailable until an authenticated persisted acceptance field exists. **Classification:** UNVERIFIED / NEEDS EXTERNAL CONFIRMATION for future integration.

## 7.3 Daily/Weekly Digest

- **Reusable content boundary:** Keep digest generation as a pure `DigestResult` producer so 7.4 can choose email, UI, or another delivery mechanism without coupling delivery to data reads. **Classification:** REQUIRED FOR 7.3. **Status:** Implemented in `core/digest/digest_generator.py`.
- **Top-survivor basis:** Use persisted Defender `probability_of_real` when present, then deterministic timestamp/trial-ID ordering; do not invent a new ranking metric. **Classification:** REQUIRED FOR 7.3. **Status:** Implemented; absence of canonical score is stated in the digest.
- **Notebook reuse:** 1.8's `render_journal_entry()` is reused for the Research Notes section; no journal database or duplicate notebook logic was added. **Classification:** REQUIRED FOR 7.3. **Status:** Implemented.
- **Volume limits:** Large periods may need explicit truncation/pagination and a `shown/total` marker before production-scale delivery. **Classification:** FUTURE ENHANCEMENT. **Status:** Not implemented in V1.
- **Accepted-state visibility:** WorldQuant acceptance remains unavailable because the Trial Record contract has no authenticated persisted accepted state. **Classification:** UNVERIFIED / NEEDS EXTERNAL CONFIRMATION.

## 2.14 Planner / 2.15 Judge readiness

- **Planner constraint provenance:** Keep deadline, Pyramid multiplier, and neutralization restrictions caller-supplied and explicitly labeled as configured or unverified until an authenticated platform policy source exists. **Classification:** REQUIRED FOR 2.14 CORRECTNESS. **Status:** Implemented in `core/planner/planner_ai.py`.
- **Planner-to-scheduler boundary:** Preserve 2.14 as a direction-priority producer and let 3.3 own capacity ordering; do not make Planner reserve slots or submit simulations. **Classification:** REQUIRED FOR ARCHITECTURE. **Status:** Implemented; 3.3 consumes the result shape without moving ownership.
- **Judge disagreement corpus:** Persist complete Critic, Defender, and Skeptic verdicts on the same production Trial Records and collect enough genuine disagreements for development and held-out validation splits. **Classification:** REQUIRED FOR REAL-WORLD 2.15 VALIDATION. **Status:** Implementation is complete; production validation remains pending because no real corpus exists in the repository.
- **Judge auditability:** When unblocked, preserve the underlying Defender sub-check numbers and Skeptic perturbation details in every arbitration record; do not reduce arbitration to agent majority vote or prose quality. **Classification:** STRONGLY RECOMMENDED. **Status:** Future work.

## 5.4 Confidence calibration

- **Canonical probability contract:** Add an explicit event name and semantic flag to any future agent output intended for Brier calibration. **Why:** Current `confidence` and `probability_of_real` fields have incompatible meanings, and several are explicitly non-calibrated diagnostics. **Classification:** REQUIRED BEFORE LIVE CALIBRATION. **Status:** Future work; 5.4 refuses unsafe defaults.
- **Outcome timing/version identity:** Persist an outcome timestamp and stable verdict/version identity before rolling production calibration. **Why:** Trial Records currently preserve the current verdict and final decision but not a full supersession/outcome-event history. **Classification:** STRONGLY RECOMMENDED. **Status:** Future work.
- **Calibration monitoring:** Add rolling/regime reliability and 7.4 alerts only after agent-specific minimum sample policies are approved. **Why:** Small buckets and repeated overlapping windows can create noisy false alarms. **Classification:** FUTURE ENHANCEMENT. **Status:** Not implemented.
