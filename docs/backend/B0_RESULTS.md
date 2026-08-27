# B0 Results — Pre-Flight Gap Closure

Date: 2026-08-23

Scope: B0 only. No B1–B8 backend/control-plane implementation, credentials,
`.env` changes, or WorldQuant API calls were made.

## G1 — 8% mandatory OS weight

**Status: FIXED**

Evidence: `docs/internal_details_of_worldquant/9.md:1512` documents the mandatory
USA OS rule; the UI previously exposed no IS/OS distinction. Added
`core/worldquant/thresholds.py` with `WEIGHT_LIMIT_IS_SUBMISSION = 0.10` and
`WEIGHT_LIMIT_OS_MANDATORY = 0.08`, then exposed both labelled limits in the
fixture Submission Board DTO and Part 6 UI. Focused B0 tests verify the values.

## G2 — hardcoded daily simulation limit

**Status: FIXED**

Evidence: `core/simulation_counter.py` contained measured `5000` at the counter,
`can_simulate`, and status sites. Added B1 ownership markers stating that
`x-ratelimit-limit` must replace the account-measured value. Behavior was not
changed in B0.

## G3 — `simulation_path`

**Status: ALREADY CORRECT**

Evidence: `gui/alphaforge_ui/contracts.py:98-110` already defines
`SimulationCampaignDTO.simulation_path`, and fixtures populate `REMOTE_API` or
`UNKNOWN`. This was added by Part 7 despite the older B0 expectation that it was
absent. Backend enforcement remains B2 scope.

## G4 — quota burn before slot acquisition

**Status: MARKED FOR B3**

Evidence: `gui/components/workflow_steps/step6_mining_modules/mining_engine.py:318-338`
increments before waiting for or acquiring slots. The inspected Part 5 path assigns
slots without a matching increment, and `core/mining/mining_coordinator.py:128-145`
only checks status. No reorder was made: the retry loop and separate check/assign
calls are not an obviously safe atomic two-line change. Added a B3 marker at the
legacy path; B3 must replace it with Quartermaster reservation.

## G5 — slot-manager check-then-act race

**Status: MARKED FOR B3**

Evidence: `core/slot_manager.py:119-154` releases the lock after
`find_available_slots()` and reacquires it in `assign_slot()`. Added the documented
B3 SQLite `BEGIN IMMEDIATE` ownership marker; no local mutex patch was attempted.

## G6 — sub-universe formula conflict

**Status: FIXED**

Evidence: the fixture had a conflict warning but only placeholder formula strings.
`gui/alphaforge_ui/fixtures.py` now preserves both documented forms from
`docs/internal_details_of_worldquant/2.md:3073` and `:3244`, the non-TOPXXX ratios,
and an explicit `CONFLICT` warning. No formula was selected as authoritative.

## G7 — VECTOR reduction

**Status: ALREADY CORRECT**

Evidence: `gui/alphaforge_ui/fixtures.py:184` marks VECTOR survivors as
`REQUIRES vec_* REDUCTION`, lists `vec_avg`, `vec_count`, `vec_median`, and
`vec_sum`, and records the 130–200% turnover hazard with `ts_decay/ts_rank`.

## G8 — crowding scope

**Status: MARKED FOR B6**

Evidence: `core/crowding/crowding_estimator.py` exposes structural similarity
`crowding_score`, not platform `user_count`/`alpha_count` scoped by
`(region, delay, universe)`. B0 makes no behavioral change; the gap is recorded in
`development_state.md`.

## G9 — determinism / seed threading

**Status: MARKED FOR B6**

Evidence: `core/template_generator.py` selection helpers use `random.sample`; the
broader legacy generator also uses `random.*`. B0 did not remove load-bearing
randomness or add a partial seed parameter because durable candidate-seed
persistence is required for byte-identical regeneration. Added B6 ownership
markers and documented the mandatory OS Bias and Checkpoint implication.

## G10 — BrainLabs environment detector

**Status: FIXED**

Evidence: no permanent `import brain` path existed and the active environment lacks
the SDK (`ModuleNotFoundError`). Added `core/worldquant/sdk_probe.py`; the focused
test confirms it returns `False` without raising locally.

## G11 — local trials consume statistical budget

**Status: FIXED**

Evidence: B0 requires documentation only. Added the prominent warning to
`docs/development_state.md`: free compute is free quota, not free statistics.
Statistical accounting remains B5/B7 scope.

## G12 — biometric re-authentication

**Status: MARKED FOR B1**

Evidence: `core/credential_manager.py:40-63` handles an `inquiry`/browser persona
flow. Added a marker that this is a human-required, non-retryable auth interaction;
B1 owns the typed `AUTH_INTERACTION_REQUIRED` state. No retry or auth behavior was
changed.

## G13 — repository hygiene

**Status: FIXED** (was DEFERRED; closed by the 2026-08-23 B0/B1 audit)

Evidence: `.env` is ignored by `.gitignore:22` and `generation_two/.gitignore:25-26`;
tracked key-pattern search returned no files; `find` found no `.bak`, `.tmp`, or
`*~` files under `generation_two/core` or `gui`.

The original deferral attributed the remaining `git diff --check` whitespace to
"unrelated pre-existing changes". That was wrong for `generation_two/BUILD.md`: the
diff shows the file was rewritten into the AlphaForge build guide as part of this
project's own work, so the trailing blank line at EOF was ours. It has been removed.
The `core/credential_manager.py` and `core/template_generator.py` reports cleared
during B1. `git diff --check` is now clean across the whole repository.

## Verification

- B0 + Part 6/7 focused tests: **23 passed**.
- Python compilation: **passed** (`python -m compileall -q generation_two`).
- Full regression: **589 passed, 5 warnings** (`python -m pytest -q` from
  `generation_two`).
- No WorldQuant network call was made.

## Explicit non-scope

No Quartermaster, durable entities, queue/leases, statistical governance, field
funnel, multisim, council, AI interface, or read-model adapter was implemented.
