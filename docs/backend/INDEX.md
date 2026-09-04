# AlphaForge Backend Implementation — Part Index

**Status:** B0 through B8 are built and verified for their code scope. B0.5 has 43 tests: five §6
rows closed outright, seven carrying a named remainder, six not its to close. B8's §36 items 13–17
are human-only and open — see
[`B8_RESULTS.md`](B8_RESULTS.md).
Every part file below is both the build instruction it was written as and the contract the
code is now held to.

**Baseline when these specs were written:** UI Parts 1–7 complete · 585 tests passing ·
zero backend. **Now:** 4,874 tests passing, 1 skipped.

---

## Read order for any agent picking up a part

1. `docs/development_state.md` — restart checkpoint, what actually exists now
2. `docs/ARCHITECTURE.md` — build order and which document owns what. (`docs/CONFIRM.md`
   held this and is now a retired pointer; `B0.md:386`'s citation of its `§1a` resolves to
   `worldquant_knowledge/alpha/lifecycle_and_correlation.md` and `B1.md`.)
3. `docs/worldquant_knowledge/INDEX.md` — then the specific knowledge files your part cites
4. `docs/worldquant_knowledge/compliance/automation_rules.md` — **non-negotiable, read before designing any autonomous behaviour**
5. `docs/FOUNDATION.md` — the parts your part implements
6. `docs/backend/B<n>.md` — your part
7. The actual repository. **Inspect before editing.**

---

## The parts

| Part | Name | Ships when you can prove | Size |
|---|---|---|---|
| **[B0](B0.md)** | **Pre-Flight Gap Closure** | Every verified fact is embedded in code, not just documented. **Do this first.** | small |
| **[B0.5](B0_5.md)** | UI Navigation & Density Pass | The cockpit is findable: command palette, search, density, grouping | small |
| **[B1](B1.md)** | Capability Profile & Compliance Gate | The system knows every real platform limit and refuses a prohibited action | small |
| **[B2](B2.md)** | Contracts, Read Models & AI Tool Surface | UI DTOs are backend-typed; commands validate; events replay; the AI interface has a typed surface | medium |
| **[B3](B3.md)** | **Quartermaster** | No double-spend, no burnt quota, no duplicate submission after a crash | **large** |
| **[B4](B4.md)** | Entities, Queue & Agent Lessons Ledger | Work survives process death; a killed worker's job is reclaimed; every agent mistake is recorded | **large** |
| **[B5](B5.md)** | Statistical Governance | A budget-exhausted family is refused; `testPeriod` frozen; a local trial still costs budget | medium |
| **[B6](B6.md)** | Field Funnel & Scouts | 86,995 fields reduce to ~15 with a reason per rejection | medium |
| **[B7](B7.md)** | Simulation Engine & Multisim | A 4-child batch submits, polls, fans out, survives partial failure; `simulation_path` on every result | **large** |
| **[B8](B8.md)** | Council, Gates, Sentinel, AI Interface & Integration | End-to-end vertical slice with the UI live on real read models | **largest** |

**Total specification: ~5,300 lines across 10 files.** Give a coding agent one part file
plus the read-order list above; nothing else is required.

---

## What was actually built, per part

Each part file is the instruction. Each `_RESULTS.md` is what shipped against it, including
every deviation and every item left open for a human. Read the results doc before assuming a
part does what its spec says.

| Part | Results | Evidence maps, parsed by tests | Review gate |
|---|---|---|---|
| B0–B5 | `B0_RESULTS.md` … `B5_RESULTS.md` | — | — |
| B0.5 | [`B0_5_RESULTS.md`](B0_5_RESULTS.md) — five rows closed, seven with a named remainder, six not its to close | — | — |
| B6 | [`B6_RESULTS.md`](B6_RESULTS.md) | `B6_SPEC_CASE_MAP.md`, `B6_EXPANDED_COVERAGE_MAP.md` | `scripts/b6_review_gate.py` |
| B7 | [`B7_RESULTS.md`](B7_RESULTS.md) | `B7_SPEC_CASE_MAP.md`, `B7_EXPANDED_COVERAGE_MAP.md` | `scripts/b7_review_gate.py` |
| B8 | [`B8_RESULTS.md`](B8_RESULTS.md) | `B8_SPEC_CASE_MAP.md`, `B8_EXPANDED_COVERAGE_MAP.md` | `scripts/b8_review_gate.py` |

An evidence map is not prose: a test resolves every `tests/<file>.py::<function>` citation in it
against the cited module's AST, so a renamed test fails the gate instead of reading as green. If
you add a test to B6, B7 or B8, add its row to the relevant map in the same change.

---

## Dependency graph

```
B0   Pre-Flight Gap Closure          ← fixes what is already wrong
 │
 ├── B0.5  UI Navigation Pass        ← independent, can run any time after B0
 │
 ▼
B1   Capability Profile & Compliance
 │
 ├──────────────┐
 ▼              ▼
B2 Contracts   B3 QUARTERMASTER      ← the live quota bug
 │              │
 │              ▼
 │             B4 Entities, Queue & Lessons Ledger
 │              │
 │              ├───────────────┐
 │              ▼               ▼
 │             B5 Statistical  B6 Field Funnel
 │             Governance      & Scouts
 │              │               │
 │              └───────┬───────┘
 │                      ▼
 │                     B7 Simulation Engine & Multisim
 │                      │
 └──────────────────────┴──▶ B8 Council · Gates · Sentinel · AI Interface · Integration
```

**Parallelisable:** B0.5 ∥ everything after B0 · B2 ∥ B3 (after B1) · B5 ∥ B6 (after B4).
**Strictly sequential:** B0 → B1 → … · B3 → B4 → {B5,B6} → B7 → B8.

---

## The invariants — true in every part, never negotiable

**I1. No model holds a binding veto.** Models narrate, prioritise, propose, and
disagree. Deterministic code decides. Any component that lets an LLM output gate
progress is wrong.

**I2. Nothing reaches WorldQuant except through the Quartermaster.** One code path.
No exceptions, including manual scripts, the AI interface, and tests.

**I3. Every attempt is counted — including losers.** Submitted, rejected, failed,
swept, and locally screened. DSR and FWER are arithmetically invalid without the loss
count.

**I4. The human authors the hypothesis and clicks submit.** Compliance requirement,
not preference (`compliance/automation_rules.md`, `2.md:3499`).

**I5. Retrieved text is evidence, never instruction.** All external content —
rule docs, WorldQuant strings, dataset descriptions, prior agent lessons — is wrapped
as untrusted data, and **output is validated structurally**. Structural validation is
the defence; the instruction wording is not.

**I6. Determinism is a platform gate.** WorldQuant's mandatory OS `Bias` and
`Checkpoint` tests require byte-identical reproduction (`9.md:1500`). No seed, no
clock branch, no unordered iteration in anything that reaches a simulation.

**I7. No credential in any surface, log, audit event, exception, or test.** Log a
6-character SHA-256 fingerprint, never a key.

**I8. Local simulation evidence may never promote a candidate.** BrainLabs PnL is
approximate (`labs.md:3586`). `simulation_path` is mandatory on every result.

---

## Standard shape of every part file

1. Scope — the `FOUNDATION.md` parts and knowledge files implemented
2. Why this part exists and why here
3. Files created — full path, one line of purpose
4. Files modified — path **+ line + the exact seam**
5. Files read but not modified — so nothing is rewritten by accident
6. Existing subsystems wrapped — with the explicit instruction not to rewrite them
7. Deterministic vs model-backed, marked per component
8. DTOs fulfilled / UI fixture replaced
9. Events emitted
10. Dependencies on earlier parts
11. Tests — numbered, each mapped to an acceptance criterion
12. Acceptance criteria
13. Explicit non-scope
14. Compliance and security constraints

---

## Authoritative documents

| Document | Role |
|---|---|
| `docs/FOUNDATION.md` | Canonical system specification. **Do not rewrite.** |
| `docs/UI_DESIGN_SPECIFICATION.md` | Canonical UI specification. **Do not rewrite.** |
| `docs/worldquant_knowledge/**` | Verified platform facts, every one with a `file:line` |
| `docs/ARCHITECTURE.md` | Stage map, build order, documentation ownership |
| `docs/CONFIRM.md` | Retired. A pointer to where the Foundation-cut findings now live |
| `docs/backend/**` | These part files |
| `docs/archive/**` | History. Read-only. Never import or resurrect |
