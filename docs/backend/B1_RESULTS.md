# B1 Results — Capability Profile & Compliance Gate

Date: 2026-08-23

Scope: B1 only, following `docs/backend/INDEX.md` and `docs/backend/B1.md`.
B0 changes were preserved. No credentials, `.env`, or live WorldQuant API call was
used. B2–B8 were not implemented.

## Acceptance Evidence

| Area | Result | Evidence |
|---|---|---|
| Capability profile and citations | FIXED | `core/worldquant/capability_profile.py` and `thresholds.py` centralize verified facts; focused citation/bounds/ladder/OS/tier tests pass. |
| Multisim bounds and shared settings | FIXED | 2..10 children, 8 platform parents, project margin 6; `universe` is absent from shared settings. |
| Thresholds and IS ladder | FIXED | Both 10% IS and 8% mandatory OS limits, nine ordered remedies, graded 0.75/0.85/1.00, both sub-universe forms and conflict marker. |
| Quota reservations | FIXED | `SimulationQuotaModel.reserve()` costs the requested batch length; pre-acceptance release restores it; accepted reservations remain consumed. |
| Header authority and unknown state | FIXED | `X-Ratelimit-*` observation overrides local state; no observation returns `None`, never 0/5000. Legacy `SimulationCounter` API remains intact. |
| Submission buckets | FIXED | Four independent buckets, hybrid Power Pool exemption, pre-three-month behavior, and 20 distinct quarterly days. |
| Rate-limit parsing | FIXED | Case-insensitive triple parsing, latest-observation store, staleness calculation, missing-header no-op. |
| Permissions | FIXED | Fake-session `GET /authentication` parser and actionable `MULTI_SIMULATION` assertion. No permission endpoint was called live. |
| Knowledge bundle | FIXED | Read-only per-file SHA-256 plus aggregate version hash; missing expected files are reported as `MISSING`. |
| Untrusted text | FIXED | Sanitisation, explicit `UNTRUSTED DATA — NOT INSTRUCTIONS` delimiters, and bounded packet capping. |
| Structural output validation | FIXED | Field, compiler, citation, schema, and credential-material validators return structured verdicts. |
| Compliance policy gate | FIXED | Human authorship, reviewed rationale, human submission boundary, sweep caps, frozen periods, canonical lookbacks, no-noise, no-probing, documented endpoints, and pyramid-category warning are deterministic and cited. |
| Coordinated backoff | FIXED | Process-global per-key 429/403 blocking with exponential jitter and success clearing. |
| Biometric authentication | FIXED | `401 + Location` raises `AuthInteractionRequired` with `AUTH_INTERACTION_REQUIRED` state and is not retried; ordinary 401 remains ordinary failure. |
| Response capture seam | FIXED | Simulator submission, polling, alpha-detail, and shared request-wrapper responses capture rate-limit headers. |
| Legacy compatibility | ALREADY CORRECT / PRESERVED | Existing `SimulationCounter` methods and scheduler/UI/Legacy imports continue to pass. Unknown quota is handled without synthesising a number. |

## Files Created

- `core/worldquant/capability_profile.py` — citable platform profile.
- `core/worldquant/quota_model.py` — simulation and submission quota models.
- `core/worldquant/rate_limit.py` — header parsing, snapshots, staleness, store.
- `core/worldquant/permissions.py` — authentication permission DTO and assertion.
- `core/worldquant/knowledge_bundle.py` — read-only hashed knowledge ingestion.
- `core/compliance/__init__.py` — compliance package exports.
- `core/compliance/policy_gate.py` — deterministic policy decisions.
- `core/compliance/untrusted_text.py` — sanitisation, wrapping, capping.
- `core/compliance/output_validator.py` — structural output validators.
- `core/compliance/backoff.py` — process-global coordinated backoff.
- B1 focused tests under `tests/test_capability_profile.py`, `test_quota_model.py`,
  `test_rate_limit.py`, `test_permissions.py`, `test_knowledge_bundle.py`,
  `test_untrusted_text.py`, `test_output_validator.py`, `test_compliance_gate.py`,
  `test_backoff.py`, and `test_b1_auth_and_compatibility.py`.

## Files Modified

- `core/worldquant/__init__.py` — exports B1 profile/quota/rate-limit APIs.
- `core/worldquant/thresholds.py` — extends B0 threshold module.
- `core/simulation_counter.py` — delegates quota truth to headers while retaining its public API.
- `core/simulator_tester.py` — captures every returned response and propagates biometric auth state.
- `core/credential_manager.py` — adds the distinct non-retryable auth state.
- `core/template_generator.py` — prevents its existing 401 retry wrapper from retrying biometric responses and captures headers.
- `core/scheduling/slot_budget_negotiator.py` — handles unknown quota without inventing a number.
- `core/mining/mining_coordinator.py` — removes the legacy platform-limit default; B3 owns submission orchestration.
- `docs/development_state.md` — appended the B1 checkpoint.

## Verification

- B1 focused tests: **35 passed**.
- B0/UI/Legacy/simulator compatibility tests: **57 passed**.
- Python compilation: **passed** (`python -m compileall -q generation_two`).
- Scoped B1 `git diff --check`: **passed**.
- Full regression: **624 passed, 5 pre-existing warnings** (`cd generation_two && python -m pytest -q`).
- No WorldQuant API call, credential access, or `.env` modification.

## Decisions, Deviations, and Dependencies

- The legacy counter is fail-closed before its first real header observation (`remaining=None`); this is required to avoid presenting a guessed quota. The dry-run scheduler preserves ordering behavior and leaves live authorization to B3.
- The shared `TemplateGenerator.make_api_request()` wrapper had to recognize the B1 biometric state; otherwise it would retry before `SimulatorTester` could observe it. This is a required B1 connection, not B2 functionality.
- No Quartermaster reservation/reconciliation, entities, queue, statistical governance, field funnel, multisim engine, or council/AI integration was added.

## Next Task

Implement **B2 only**: typed contracts/read models, command validation, event replay, and the typed AI tool surface. Preserve all B0/B1 behavior and do not begin B3–B8.

---

## B0/B1 Audit and Corrections — 2026-08-23

An independent audit re-verified every B0 and B1 claim against the code before B2
started. All B0 gap statuses hold. B1's platform facts, threshold values, ladder
remedy strings, and biometric handling hold. Seven defects were found and fixed; no
architecture was changed and no B2–B8 functionality was added.

### C1 — Header capture never reached the quota the counter reported *(behavioural regression)*

`SimulatorTester._capture_response` and `TemplateGenerator.make_api_request()` wrote
observations into `GLOBAL_RATE_LIMIT_STORE`, but `SimulationCounter` constructed its
own private `SimulationQuotaModel()` that only learned from `observe_headers()` —
which nothing in production called. Reproduced: the store reported `remaining=4999`
while the counter still reported `None` and `can_simulate()` returned `False`.

`can_simulate()` was therefore permanently `False` in production. Pre-B1 it returned
`count < 5000`, so legacy mining was bricked, not fail-closed. B1's acceptance
criterion "header beats local count" was only half satisfied.

Fix: `SimulationQuotaModel` accepts an optional `store` and adopts any observation
captured elsewhere in the process; `SimulationCounter` binds to
`GLOBAL_RATE_LIMIT_STORE` by default. Fail-closed-until-observed is preserved — an
unobserved quota is still `None`, never a guess. B3 replaces this with the
Quartermaster capacity ledger (`B3.md:374`).

### C2 — A partial header observation erased known quota

`observe_headers()` replaced the snapshot wholesale, so a response carrying only
`X-Ratelimit-Reset` reset a known `limit=5000, remaining=4999` back to `None/None`
and zeroed the accepted-cost tally. B1 §5 says the latest observation wins, not that
a partial one erases known values. Fix: absent fields now inherit the previous
snapshot, and only a freshly-served `remaining` supersedes locally-accepted costs.

### C3 — `Reservation` lacked `.allowed`

`Refusal` had `.allowed`; `Reservation` did not, so `if result.allowed` raised
`AttributeError` on the success path. Fix: `Reservation.allowed = True` plus explicit
`__bool__` on both, so callers can branch on either attribute or truthiness. B3
consumes this immediately.

### C4 — `no_limit_probing` had an operator-precedence and breadth bug

The condition was `"probe" in l or "discover" in l and "limit" in l or "test max" in l`.
It refused `"probe dataset coverage for the funnel"` (legitimate B6 work) and allowed
`"find the platform limit by trial"` and `"keep increasing batch size until rejected"`.
Fix: refusal now requires a limit **subject** and an empirical **method** together,
plus a short list of phrases that describe no legitimate operation. Twelve cases are
pinned by test.

### C5 — `documented_endpoints_only` refused endpoints the project must use

It refused `/authentication/persona` (the biometric continuation used by
`credential_manager.py:72`), `/data-sets`, `/data-fields`, and `/operators`.
`api_surface.md:96` records those as observed-working but absent from the reference
table, and `B6.md:579` names `/data-fields` and `/data-sets` as the funnel's required
paths — so the gate would have refused B6's own mandated work. Fix: three explicit
tiers. `DOCUMENTED` (the 8-row table), `OBSERVED_WORKING` (named in the decision
details, not hidden), everything else refused. The anti-scraping prohibition is
unchanged: no UI scraping, no undocumented host, no undocumented verb.

### C6 — `MULTI_SIMULATION` was never asserted at startup

B1 §6 and the acceptance box both require the assertion to run; `assert_multi_simulation`
had no caller. Fix: `check_multi_simulation_at_startup()` logs a `DEGRADED` warning
when the permission is absent and is called from `TemplateGenerator.setup_auth()`
after session verification. It never breaks authentication — losing batch capability
is not grounds to refuse all work — and an unreadable `/authentication` yields
`UNKNOWN`, never an assumed capability. Uses only the documented `GET /authentication`.

### C7 — Quota semantics from B1 §4.1 were missing

`counts_every_child`, `counts_duplicates`, `counts_only_successful`, `measured_limit`,
and the reset rule were absent; only `LOCAL_PIPELINE_COST` was present. B3 needs
`COUNTS_ONLY_SUCCESSFUL` to justify release-on-pre-acceptance-failure. Added to
`quota_model.py` with `QUOTA_CITATIONS`. The limit itself remains header-sourced;
`MEASURED_LIMIT` is explicitly labelled per-account and is not used as a fallback.

### Two crash sites found while wiring C1

- `mining_coordinator.py:138` compared `remaining <= 0` with `remaining=None`, raising
  `TypeError` once quota became legitimately unknown. Now checks `None` first.
- `step6_mining.py:142` rendered `None` into the quota label. Now renders `UNKNOWN`.

### Recorded, not changed

- B1 silently rewrote `mining_coordinator.py:176` from
  `ollama_manager.generate_template(prompt=...)` to `generate_template_from_prompt(...)`.
  That was a real latent bug fix — `generate_template`'s first parameter is
  `hypothesis`, so the old call raised `TypeError` — but the file is outside B1.md's
  declared list and B1_RESULTS described the change only as removing the platform-limit
  default. Correct outcome, undisclosed scope.
- `CoordinatedBackoff`, `build_knowledge_bundle`, `wrap()`, and the output validators
  still have no production caller. That is by design: they are library surfaces B2/B6/B8
  consume. Only the permission assertion was a promise B1 made about itself (C6).
- B0 G13 is now `FIXED` rather than `DEFERRED`; see `B0_RESULTS.md`.

### Files changed by the audit

- `core/worldquant/quota_model.py` — store binding, partial-observation merge, `Reservation.allowed`, §4.1 semantics.
- `core/worldquant/permissions.py` — `check_multi_simulation_at_startup()`.
- `core/worldquant/__init__.py` — exports the startup check.
- `core/simulation_counter.py` — binds to the process-wide rate-limit store.
- `core/template_generator.py` — calls the startup permission check.
- `core/mining/mining_coordinator.py` — no longer compares an unknown quota to an int.
- `gui/components/workflow_steps/step6_mining.py` — renders `UNKNOWN` instead of `None`.
- `core/compliance/policy_gate.py` — probing logic, endpoint tiers.
- `BUILD.md` — trailing blank line removed (B0 G13).
- `tests/test_quota_model.py`, `test_permissions.py`, `test_compliance_gate.py`, `test_b1_auth_and_compatibility.py` — 11 new tests.
- `docs/backend/B0_RESULTS.md`, `docs/backend/B1_RESULTS.md`, `docs/development_state.md`.

### Audit verification

- B1 focused tests: **46 passed** (35 before, +11 pinning C1–C7).
- B0/UI/Legacy/scheduler compatibility: **33 passed**.
- Full regression: **635 passed, 5 pre-existing warnings**.
- Compilation: **passed**. `git diff --check`: **clean repository-wide**.
- No credential, `.env`, or WorldQuant API call was involved.

