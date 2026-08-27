# B4 Results — Entities, Queue & Agent Lessons Ledger

**Audit date:** 2026-08-24  
**Status:** **COMPLETE — HARDENED 2026-08-25**

## What was implemented

- Durable entity models and SQLite `EntityStore` under `core/entities/`.
- Human-authored hypotheses, immutable hypothesis versions, frozen preregistrations,
  evidence/gate immutability, append-only audit events, lineage, pause/resume, and
  killed-hypothesis revival as a new version.
- WAL-backed queue under `core/queue/` with atomic `BEGIN IMMEDIATE` claims, leases,
  heartbeats, expired-lease reclaim, checkpoints, dead letters, cooperative cancellation,
  queue pause/resume, hypothesis cancellation, job-kind registration, and round-robin
  scheduling.
- Agent Lessons Ledger under `core/lessons/`, with seven mistake categories,
  deterministic-evidence-only recording, append-only triggers, and untrusted recall.
- Trial Record migration 9: nullable `hypothesis_version_id`, with Memory Bank filtering.
- Entity-backed `ControlTowerDTO` and `HypothesisWorkspaceDTO` projection seams.

## Verification performed

- B4 queue/lessons/integration focused run: **35 passed**.
- B4 plus Trial Record and Memory Bank compatibility run: **61 passed**.
- Full repository regression before hardening: **794 passed, 5 warnings, 0 failures**.
- The five warnings are pre-existing pytest warnings from tests returning booleans.
- No credential file, `.env`, or live WorldQuant call was used.

## Defects and gaps found in the initial audit

1. **Entity parent relationships are not database foreign keys.** `parent_id` is indexed
   but can reference a nonexistent entity. The full tree is therefore convention-enforced,
   not relationally enforced.
2. **EntityStore writes are not consistently explicit `BEGIN IMMEDIATE` transactions.**
   Individual writes are atomic, but multi-row aggregate creation/fork workflows are not
   one transaction.
3. **The queue schema omits B4-specified `program_id` and `family_id`.** Only
   `hypothesis_version_id` is persisted, limiting program/family isolation and queries.
4. **Quartermaster capacity deferral is not production-wired or proven.** B4 registers
   job kinds, but B6/B7/B8 own handlers; no current `SUBMIT_BATCH` handler demonstrates
   the queue-to-Quartermaster seam.
5. **Killed-hypothesis cancellation does not prove B3 reservation release.** It cancels
   queued/paused jobs and preserves monitoring kinds, but slot release depends on future
   handlers.
6. **Checkpoint update ownership is weak when `worker_id` is omitted.** Public
   `save_checkpoint()` can update a job without lease ownership; current workers pass an
   owner, but the store permits unsafe external callers.
7. **Several state-changing methods ignore zero-row updates.** `complete()`, checkpoint
   saves, and some cancellation paths can return without proving the expected state
   transition occurred, making stale-worker failures less visible.
8. **Lessons Ledger lacks WAL, busy timeout, and explicit concurrent-write tests.** Its
   append-only triggers work, but concurrency durability is weaker than the queue.
9. **The specification names tests/files that do not exist under those exact names.**
   Coverage is distributed across current B4/queue/lessons tests instead.
10. **The prior checkpoint's “B4 complete” statement was too strong.** Passing tests prove
    implemented behavior, not the missing relational and integration guarantees above.

## Hardening completed 2026-08-25

The ten initial gaps are closed:

1. Entity parent ownership is enforced through `entity_relationships`, parent-type validation, delete protection, and immutable parent links.
2. Entity aggregate writes use explicit `BEGIN IMMEDIATE` transactions with rollback.
3. Queue migrations add durable `program_id` and `family_id` columns and indexes.
4. Queue checkpoint, completion, and failure updates are lease-owner compare-and-swap operations.
5. The queue exposes a Quartermaster-required `SUBMIT_BATCH` contract and releases queued reservation keys on hypothesis cancellation.
6. Lessons Ledger uses SQLite WAL, busy timeout, and explicit transactional append-only writes.
7. Restart and concurrent entity-tree creation are covered by regression tests.
8. Old queue schemas are migrated and tested without data loss.
9. Stale-worker mutation attempts are rejected and tested.
10. Documentation now records B4 as complete and leaves B5/B6/B7/B8 outside scope.

Final verification after hardening: focused B4 hardening/compatibility tests **39
passed**; full repository regression **802 passed, 5 pre-existing warnings**;
`compileall` and `git diff --check` passed. The disposable root `_probe_b4.py` was
removed.

## What is genuinely complete

- Core queue leasing/checkpoint/dead-letter/cancellation mechanics.
- Basic entity persistence, provenance validation, lifecycle helpers, and immutability
  triggers.
- Nullable Trial Record hypothesis-version compatibility.
- Deterministic lessons recording and untrusted recall.
- Backward compatibility: the full 794-test suite passes.

## Remaining work

No B4 work remains. B5 statistical governance is the next backend part; B6 may run
in parallel after the B4 boundary. B7 multisim/evidence fetching and B8 council,
gates, and live UI integration remain intentionally out of scope.

## Scope boundary

No B5 statistical governance, B6 field funnel, B7 multisim engine, or B8 council/live UI
integration was implemented during this audit.

## Exact next task

Implement **B5 Statistical Governance** only. Preserve B0–B4 behavior and do not
start B6/B7/B8 functionality in the B5 change.
