# B3 Results — The Quartermaster

Date: 2026-08-24

Scope: B3 only, following `docs/backend/INDEX.md` then `docs/backend/B3.md`. B0, B1,
and B2 behaviour was preserved. No credential file, `.env`, or live WorldQuant API
call was used at any point; every test drives a stubbed session (B3 §14). B4–B8 were
not implemented, and B0.5 was not touched.

## What B3 Is For

The Quartermaster is the sole owner of everything irreversible that touches
WorldQuant: slots, quota, submission identity, and idempotency. One sentence carries
the whole part — **no double-spend, no burnt quota, no duplicate submission after a
crash.**

The concrete bug it kills: `mining_engine.py` called
`sim_counter.increment_count()` *before* checking slot availability, so every
"no slots available" iteration permanently burned one of the day's simulations
against a request WorldQuant never received. `increment_count()` now has zero callers
repo-wide, and `tests/test_b0_gap_closure.py` fails if one reappears.

## Acceptance Evidence (`B3.md` §13)

| Criterion | Result | Evidence |
|---|---|---|
| (5) A failed HTTP request leaks no slot and releases quota | MET | 4xx runs `_release_pre_acceptance`: slots to `IDLE`, state `FAILED`, pending cache rows deleted, attempt ledger `quota_cost=0`. |
| (4) A duplicate submission identity is rejected | MET | `qm_simulation_hash_cache` keyed on the full-config hash; all-hit → `CacheHit` with no HTTP call; partial → `PARTIAL_CACHE_HIT`; pending → `DUPLICATE_PENDING`. |
| (6) A monitoring failure never causes a duplicate submission | MET | The reconciler has no submit path; `Reconciler.submit()` raises `ResubmissionAttempted`, and `_poll` can only issue `GET`. |
| (7) A crash mid-POST leaves `UNKNOWN_EXTERNAL_STATE`, quarantined, not resubmitted | MET | `SUBMITTING` is written before the POST, so a `KeyboardInterrupt` mid-request leaves a durable row; a reopened process escalates it and issues no request. |
| (9) Cooperative stop leaves the DB consistent, no slot permanently occupied | MET | Every state change runs inside `BEGIN IMMEDIATE`; stale `RESERVED` rows are released by the reconciler; ambiguous rows hold deliberately until a human acts. |
| Reservations cost `len(batch)` | MET | `cost = len(payloads)`; a 10-child multisim costs 10. |
| Two threads never claim the same slot | MET | Slot claims happen in one immediate transaction; the 8-thread/6-parent test yields exactly 6 winners with disjoint slots. |
| **A refused reservation consumes zero quota** | MET | 100 consecutive refusals leave `quota_remaining` unchanged. |
| Header-sourced quota overrides every local count | MET | `CapacityLedger` holds no local counter; a smaller *or* larger header immediately becomes the base. |
| `remaining() is None` refuses rather than guessing | MET | `QUOTA_UNKNOWN`; 5000 is never assumed. |
| Nothing reaches WorldQuant except through the Quartermaster (I2) | MET | `SimulatorTester.submit_simulation` returns `None` on refusal and never falls through to the legacy POST when a Quartermaster is injected. |
| Existing GUI callers still work | MET | `SlotManager`, `SimulationCounter`, and `SlotBudgetNegotiator` keep their public APIs over DB-sourced state. |
| Full suite passes | MET | 782 passed, 0 failed. |

## Files Created

| File | Lines | Role |
|---|---|---|
| `core/quartermaster/schema.py` | 86 | `qm_meta`, `qm_slots`, `qm_reservations`, `qm_simulation_hash_cache`, `qm_rate_limit_observations`, `qm_submission_ledger`, `qm_attempt_ledger` — seven tables; idempotent `migrate()`. |
| `core/quartermaster/reservation_store.py` | 128 | The only writer of slot state. `BEGIN IMMEDIATE` transactions, universe-aware idle-slot selection. |
| `core/quartermaster/capacity_ledger.py` | 79 | Header-authoritative quota view. Holds no local counter by design. |
| `core/quartermaster/idempotency.py` | 36 | `stable_hash`, `config_hash`, `batch_hash`, `post_body`, `request_digest`. |
| `core/quartermaster/universe_limits.py` | 34 | `UNIVERSE_CONCURRENCY`; UNKNOWN stays UNKNOWN. |
| `core/quartermaster/submission_buckets.py` | 100 | Hybrid Power Pool exemption, 20-distinct-days gate, pre-3-month account rules. |
| `core/quartermaster/reconciler.py` | 214 | Startup and periodic recovery. GET-only by construction. |
| `core/quartermaster/quartermaster.py` | 552 | `reserve()` / `submit()` / `complete()` / `release()` / `capacity()` / `reconcile()` / `quartermaster_dto()`. |
| `core/quartermaster/errors.py` | 83 | `RefusalReason`, `Refusal`, `CacheHit`, `ReconcileReport`, `HumanReviewRequired`. |
| `core/compliance/backoff.py` | 57 | `CoordinatedBackoff` — process-global, jittered, `clear_all()` for tests. |
| `tests/test_quartermaster_reservation.py` | 4 tests | Cost, refusal-costs-nothing, thread race, quota unknown. |
| `tests/test_quartermaster_idempotency.py` | 4 tests | Full-hit, partial-hit, pending duplicate, digest identity. |
| `tests/test_quartermaster_reconciler.py` | 4 tests | Stale release, quarantine, no-resubmit, report contents. |
| `tests/test_quartermaster_concurrency.py` | 2 tests | Universe caps stay UNKNOWN; resource errors only narrow. |
| `tests/test_quartermaster_buckets.py` | 3 tests | Submission bucket arithmetic. |
| `tests/test_quartermaster_integration.py` | 4 tests | End-to-end reserve → submit → complete against a stubbed session. |
| `tests/test_quartermaster_completion.py` | 17 tests | The `B3.md` §12 criteria the focused suites did not reach (see below). |
| `docs/backend/B3_RESULTS.md` | this file | |

## Files Modified

| File | Change |
|---|---|
| `core/slot_manager.py` | Reads `qm_slots` when a Quartermaster is injected; legacy in-memory path retained for callers without one. GLB=2 heuristic dropped on the new path. |
| `core/simulation_counter.py` | Limit and remaining now read from `Quartermaster.capacity()` instead of a local guess. `increment_count()` is left intact but unreferenced — the local table is a display artifact, no longer an authorization input. |
| `core/simulator_tester.py` | `submit_simulation` goes through `quartermaster.reserve()` → `submit()` and returns `None` on `Refusal`; results are reported back via `record_simulation_result`. |
| `gui/components/workflow_steps/step6_mining_modules/mining_engine.py` | The increment-then-check quota burn is gone; authorization happens inside `SimulatorTester` → Quartermaster after placeholders resolve, and the GLB=2 heuristic is no longer applied. |
| `gui/main_window.py`, `step5_simulation.py`, `core/enhanced_template_generator_v3.py` | Construct and inject one shared Quartermaster. |
| `tests/test_b0_gap_closure.py` | Split into a still-deferred half (B1/B6 markers) and a new B3-delivered half. |
| `docs/development_state.md` | B3 checkpoint (seam #10). |

## Divergences Found and Closed

A second pass over the spec against the code found six places where the
implementation was *nearly* right, which in this part is the dangerous kind of nearly.

1. **`idle_slots(universe=...)` ignored its own argument.** B3 §3.1 defines
   `free_parents` as idle slots filtered by `universe_allows(universe)`. The parameter
   was accepted and dropped, so a per-universe cap could be exceeded. Now
   `universe_parent_count()` computes headroom inside the same transaction and the idle
   list is truncated to it. `universe_cap is None` (UNKNOWN, e.g. MINVOL1M) returns the
   list untruncated — we do not invent a ceiling to enforce.
2. **`request_digest` was `batch_hash`.** Byte-identical to the reservation key, so
   B3 §4's "compare what we think we sent against what the platform shows" field
   carried no independent information. It is now the sha256 of the exact wire body, and
   `reserve()` and `submit()` share one `post_body()` helper so the digest cannot
   describe a body shape different from the one actually sent. A single-child batch
   hashes a bare object here and a one-element array there, which is what makes the two
   hashes independent by construction.
3. **`CapacityLedger` carried dead in-memory accounting.** `_reserved`,
   `_accepted_since_observation`, `reserve()`, `accept()`, and `release()` had zero
   callers repo-wide. Worse, they were the wrong design: an in-memory hold is lost on a
   crash while the platform's spend is not. Removed; outstanding cost is derived from
   `qm_reservations` inside the transaction that spends it.
4. **`reserved_parents` was hardcoded to `0`.** `capacity()` now counts `RESERVED`
   slots for real, so the GUI cannot show idle capacity that is already claimed.
5. **The reconciler only set a report flag.** B3 §6 says a row that may exist on the
   platform escalates to a human. It now raises `HumanReviewRequired`, carrying the
   completed report on `.report` so a caller that catches it still sees the whole pass.
   `raise_on_human_review=False` exists for the periodic background pass.
6. **`human_review_required` was `quarantined > 0 or held > 0`.** A perfectly healthy
   `RESERVED` row two seconds old set the flag, which trains a human to ignore it.
   Review is now an explicit list populated only by the three genuine escalations:
   stale `SUBMITTING`, `UNKNOWN_EXTERNAL_STATE` with no progress URL, and standing
   `QUARANTINED`. Relatedly, `rows_nonterminal()` had excluded `QUARANTINED` — those
   rows hold a slot until a human acts, so a pass that stops reporting them hides an
   occupied slot forever.

`Retry-After` is now honoured on polling (§12.25), and the GET-only guarantee is
structural rather than conventional: `Reconciler.submit()` raises
`ResubmissionAttempted` and `_poll` is the only path to the network.

## Deliberate Reconciliations

- **`SimulatorTester` still accepts no Quartermaster.** Making injection mandatory
  would enforce invariant I2 at the constructor, but B3 §9 seam #1 says "keep the
  method signature so existing callers survive," and legacy tests construct it bare.
  The refusal path is what enforces I2: with a Quartermaster injected, a refusal
  returns `None` and never falls through to the legacy POST. Production wiring
  (`gui/main_window.py:223`, `step5_simulation.py:371`,
  `core/enhanced_template_generator_v3.py:114`) always injects one.
- **`tests/test_b0_gap_closure.py` was reconciled, not deleted.** It asserted the
  `"B3 replaces this path"` and `"B3 moves slot state"` markers were *present*; B3
  removed them by delivering the seams. A marker is a promise, and the part that keeps
  it has to delete it, so the test now asserts both directions: B1/B6 markers still
  present, B3 markers absent, `"B3 DELIVERED"` present, and `increment_count()` with
  zero callers repo-wide.
- **`SlotManager`'s legacy in-memory path survives.** It still releases its lock
  between `find_available_slots()` and `assign_slot()` (the FOUNDATION.md Part 4.2
  race). Fixing it would mean rewriting a class B3 §9 asks to keep API-compatible; the
  Quartermaster-backed path is race-free and the comment now says so plainly instead of
  claiming a future part will fix it.
- **`UNIVERSE_CONCURRENCY` values stay `None`.** MINVOL1M and ILLIQUID_MINVOL1M render
  as `"UNKNOWN"` in the DTO, never as a number. B3 §15 forbids limit probing, so these
  can only narrow by observation.

## 2026-08-24 Adversarial Hardening Delta

The known adversarial findings (`C1`, `C2`, `H1`, `H2`, `M1`, `M2`, `M3` and the
clearly valid `L*` items) were re-audited and mapped to concrete code paths. Two
additional B3 defects were found during this pass.

| Finding | Evidence | Severity | Status |
|---|---|---|---|
| `C1` stale in-process header snapshot could ignore fresher DB observation | `core/quartermaster/quartermaster.py` reads durable `qm_rate_limit_observations` via `_latest_header_snapshot()` before capacity math. | Critical | **FIXED** |
| `C2` accepted spend could be refunded on reconcile/release | `_remaining_in_transaction()` now subtracts accepted spend from `qm_attempt_ledger` after the latest header, not `qm_reservations.state`. | Critical | **FIXED** |
| `H1` Retry-After from one UNKNOWN row not applied to later rows in same pass | `Reconciler.run()` now re-checks backoff inside each UNKNOWN row loop before polling. | High | **FIXED** |
| `H2` terminal reservation key could not be retried | `reserve()` blocks duplicate key only for unresolved states; terminal rows are replaced. | High | **FIXED** |
| `M1` terminal completion without IDs poisoned hash cache (`pending=0` + null IDs) | `record_simulation_result()` deletes hash rows that have neither `alpha_id` nor `simulation_id`. | Medium | **FIXED** |
| `M2` monitor timeout/non-terminal exits left reservations unresolved | `SimulatorTester.monitor_simulation()` now marks non-terminal monitor exits as `MONITORING_UNKNOWN`. | Medium | **FIXED** |
| `M3` production path could silently fallback to legacy submit if fallback Quartermaster init failed | `EnhancedTemplateGeneratorV3` now fails closed (`RuntimeError`) if internal Quartermaster init fails. | Medium | **FIXED** |
| `L1` slot allocation update was not validated per slot | `ReservationStore.insert_reservation()` now asserts each slot claim updates exactly one row. | Low | **FIXED** |
| `L2` accepted submission could be double-subtracted when header already contained the spend | `submit()` now records `SUBMITTED` attempt at `submitted_at` (header observation timestamp when present). | Low | **FIXED** |
| `L3` `record_simulation_result()` was not atomic (`_connect()` + manual commit in autocommit mode) | Method now runs inside `ReservationStore.transaction()` (`BEGIN IMMEDIATE`) and rolls back cleanly on failure. | Low | **FIXED** |
| `L4` `UNKNOWN_EXTERNAL_STATE` + `HTTP 200` reconciliation leaked held slots and pending cache rows | Reconciler now delegates to `record_simulation_result()` on 200, releasing held resources and resolving pending rows consistently. | Low | **FIXED** |
| `L5` monitor terminal-without-alpha path did not clear held resources | Terminal monitor results now route through `record_simulation_result()` even without `alpha_id`. | Low | **FIXED** |

### New defects discovered in this pass

1. **Accepted-at timestamp mismatch could subtract one accepted request twice** when
   a 201 response already included `X-Ratelimit-Remaining` and the local attempt ledger
   wrote a later timestamp.
2. **`record_simulation_result()` non-atomic partial commit risk** (hash/cache updates
   could commit even if slot release failed).
3. **UNKNOWN→200 reconciliation leak** (state terminalized while slot/pending rows
   remained held).

All three were fixed in B3 code and pinned with regression tests.

## Verification

Everything below was run this session. No WorldQuant API call, no credential read, no
`.env` access; every test drives a stubbed session (B3 §14).

| Check | Result |
|---|---|
| `python -m compileall -q core gui tests` | OK |
| Full regression suite | **782 passed, 0 failed** |
| B3 focused (`-k quartermaster`) | **50 passed** |
| B0/B1/B2 + UI compatibility (15 files) | **133 passed** |
| Scheduling and pipeline (negotiator, orchestrator, pipeline integration) | **22 passed** |
| `git diff --check` | clean |
| Credential leak test (§15 / I7) | A forced 400 and a biometric 401 with a secret in `cookies` and `auth`: the secret appears in no result repr, no `qm_*` table dump, and no formatted traceback. |

The five `PytestReturnNotNoneWarning`s are pre-existing and unrelated to B3.

Notable additions in `tests/test_quartermaster_completion.py`:

- **§12.7** — `BEGIN IMMEDIATE` is verified by holding a transaction open with *zero
  writes* and asserting a competing connection with `timeout=0` raises
  `OperationalError` matching "locked". A deferred `BEGIN` would not hold a write lock
  yet, so this discriminates the two rather than assuming.
- **§12.9** — five `subprocess.run` children against one database file, each with
  `project_parent_ceiling=2`: exactly 2 are granted and no slot is handed out twice.
  Separate processes share no memory, so only SQLite can be coordinating them.
- **§12.14** — 100 → reserve 3 → 97; observe 40 → 37; observe 500 → 497. A *larger*
  header wins too, which proves there is no monotonic local guess underneath.
- **§12.28 / §13(7)** — the crash test raises `KeyboardInterrupt`, a `BaseException`,
  so `submit()`'s `except Exception` cannot swallow it — the same shape as a killed
  process. The row is durably `SUBMITTING` with its digest and payload; a reopened
  Quartermaster escalates, issues zero requests, holds the slot, and refuses a manual
  `release()`.
- **Atomic completion rollback** — `test_record_simulation_result_is_atomic_on_failure`
  forces a mid-completion exception and proves hash rows, reservation state, and held
  resources all roll back together.
- **UNKNOWN→200 reconciliation correctness** —
  `test_unknown_progress_200_releases_slot_and_pending_cache` proves the reconciler no
  longer terminalizes a row while leaving slot/pending capacity leaked.

## Non-Scope and Dependencies

- **Not implemented:** B4–B8. Only one read-model adapter ships here,
  `quartermaster_dto()`, so that real capacity is available the moment a provider wants
  it; no UI provider consumes it yet and provider wiring stays in B8 (B3 §14). Until
  then the Quartermaster panel still renders fixture data.
- **Not touched:** B0.5, which remains independent and parallelizable.
- **Left for B1:** the `AUTH_INTERACTION_REQUIRED` path in `credential_manager.py` and
  the retirement of `simulation_counter.py`'s local table. Both markers are still in
  place and still asserted.
- **Left for B6:** seed threading in `template_generator.py`.
- **Consistency nits, recorded not fixed:** the `qm_*` tables live inside
  `generation_two_backtests.db` alongside legacy tables, and
  `step5_simulation.py` constructs `SlotManager(max_slots=8)` while the Quartermaster's
  project parent ceiling is 6. Neither is a correctness bug — the Quartermaster refuses
  past its own ceiling regardless — but the two numbers should agree at one source.

## Remaining Risk (Post-Hardening)

- The legacy `SimulatorTester` constructor still allows `quartermaster=None` for API
  compatibility with older callers. B3 production wiring avoids this path, and
  `EnhancedTemplateGeneratorV3` now fails closed if internal Quartermaster creation
  fails, but direct out-of-band callers can still choose legacy behavior by design.
- `UNIVERSE_CONCURRENCY` for `MINVOL1M` and `ILLIQUID_MINVOL1M` remains `UNKNOWN`
  intentionally (B3 §15 forbids probing limits). Capacity is conservative but not fully
  optimized until real observations narrow those caps.

## Next Task

**B4 only.** Read `docs/backend/INDEX.md`, then `docs/backend/B4.md`, and preserve
B0–B3 behaviour.
