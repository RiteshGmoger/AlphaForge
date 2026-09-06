# AlphaForge Development State

## READ FIRST

Future coding agents must read this file before changing the project.

1. Read `docs/development_state.md` first.
2. Then read `docs/ARCHITECTURE.md`.
3. Then read `docs/FOUNDATION.md`.
4. Then read `docs/UI_DESIGN_SPECIFICATION.md` and the relevant backend part file under `docs/backend/`.
5. Inspect the actual repository, current tests, and current git worktree before editing anything.

This file is a restart checkpoint, not a replacement for the authoritative
documents above. When this file and an authoritative document disagree, the
authoritative document wins and this file must be corrected.

A multi-session recovery pass is in flight. Read **Recovery Pass Checkpoint — 2026-09-05**
below before starting work: it carries the pass's framing, its standing prohibitions, which
of its phases are closed, and the one gap that no test in this repository can close.

## Current State

- Current implementation track: AlphaForge backend/control plane.
- Current stage: the runtime layer is implemented and verified; B0–B8 code scope is complete
  and verified; B8's and B7's human-only §36 signoff items remain open.
- Completed UI parts: Part 1, Part 2, Part 3, Part 4, Part 5, Part 6, and Part 7.
- Current checkpoint: UI Parts 1–7, backend B0 through B8, and the runtime layer that calls
  them are complete and verified for their code scope. One research input now enters the
  application through `python3 -m core.runtime` or the GUI's START RESEARCH control and comes
  out as one of six terminal states — see the Runtime Layer checkpoint below. B0.5's
  navigation pass has 43 tests: five §6 rows closed outright, seven carrying a named remainder
  and six not its to close — `docs/backend/B0_5_RESULTS.md`. §11's live UI substitution runs
  against real read models.
- Current UI state: Tkinter shell integrated into the existing miner. B8 wires
  `gui/alphaforge_ui/provider_adapter.py`'s `LiveReadModelProvider` onto real B8 read
  models, so the Submission Board, result rows and global state are readings rather than
  fixtures; the screens B8's read models do not feed remain fixture-only. B3's
  `Quartermaster.quartermaster_dto()` returns real SQLite-backed state with
  `mock_marker=""`. Four board fields the fold cannot fill render as `UNKNOWN` or empty
  rather than as a plausible default — see `docs/backend/B8_RESULTS.md`.
- Backend/control-plane state: B1's deterministic capability, quota, permission, and
  compliance layer remains wired into legacy auth/simulation paths. B2 provides typed
  backend DTOs, command validation, append-only event replay, state-machine transition
  tables, read-model protocols, and an inert bounded AI tool surface. B3 adds the
  Quartermaster: durable slot and quota ownership in `qm_*` tables, `BEGIN IMMEDIATE`
  reservations, header-authoritative quota, idempotency caching, and a reconciler that
  never resubmits. B4 adds durable entities, the WAL queue, and the Agent Lessons
  Ledger. B5 adds durable preregistration freeze/fork policy, binding family/program
  trial budgets, complete attempt counting, confirmation-window protection, deterministic
  interpretability and family adjustments, and a read-only 57-record calibration seed. B6
  adds the field funnel and scouts; B7 the simulation/multisim engine and evidence packets.
  B8 adds the nine-seat council and its quorum reducer, the G0–G4 gate chain and the
  nine-rung IS ladder with `NOT_EVALUATED` as a distinct third state, the four judges and
  the decision journal, the bounded sweep and its three caps, the strategy and submission
  layers, post-submission tracking, the eight-watch Sentinel, the key-handle security
  layer, the governed AI boundary, and the read models. `APPROVE_FINAL_SUBMISSION` is
  inert and there is no `submit()` in the B8 package; consequential UI commands other than
  simulation submission remain inert and visibly marked `BACKEND REQUIRED`.
- Runtime-layer state: `core/runtime/` composes every store at one anchored root, registers
  the nine job handlers that exist — B6's three unconditionally, B7's six once a platform
  boundary is supplied — runs both startup reconciles, and drives one hypothesis through
  B5→B6→B7→B8 to a terminal report. The other nine declared job kinds have no handler
  anywhere and are refused rather than stubbed. Human-only actions stay human-only.
  Re-declaring one hypothesis is now reported as a repeat in the warnings and can be charged
  to one trial ceiling with `--program-id`; it is not refused. See the Recovery Pass checkpoint.
- Legacy Workflow: preserved and reachable from the AlphaForge navigation route.
- Repository root has unrelated pre-existing changes. Do not revert them.

## Recovery Pass Checkpoint — 2026-09-05

**Read this before the older checkpoints.** A single multi-session pass is in flight and it is
not ordinary feature work: a 19-phase *final recovery + complete build + discovery pass*. Its
framing lives nowhere in the repository, so it is recorded here. Assume nothing is remembered.
The repository, git history, tests and the authoritative documents are the only source of truth;
a previous claim in a document is not evidence that the code does it.

The target UX is one sentence and every phase serves it: **open AlphaForge → enter research →
start → the system does all legitimately automatable work → only genuinely human-required
actions interrupt → final result.** Nobody should have to operate B0–B8 by hand.

**Standing prohibitions. All still in force.**

- Do not weaken tests to make them pass. `min_passed` in the three review gates is a **floor**:
  raise it when the suite grows, never lower it to make a run go green.
- Do not remove genuine human-only requirements. Binding deterministic seats stay deterministic.
  No AI may override a gate, modify a frozen preregistration, grant itself budget, rewrite
  historical evidence, or submit without authorisation.
- Use the existing provider architecture. Do not create a duplicate provider system.
- Do not fake external WorldQuant success. Do not create an infinite "find perfect alpha" loop.
  Do not turn this into an uncontrolled agent swarm. Do not create features to increase code size.
- Production UI must use authoritative runtime state. Do not fake values with fixtures.
- Never print, expose or request secret values. `generation_two/.env` is the local source.
- Do not begin another architecture-ideation cycle. This is the final completion pass.
- One gateway in the configured provider set is known to be down. It is not a defect to chase.

**Phases closed:** 0 (state recovery) · 2 (dependency graph) · 3 (all six reviewer roles) ·
4 (the salvage pass, below) · 5–7 (automation, the six stopping states, the remaining manual steps
and the bounded advisory workers — below) · 8 (provider audit) ·
9 (security, measured at the composed layer) · 12–16 · 11's first item (below).

**Phases remaining:** the tail of 1 — read and reconcile the whole B0–B8 doc set,
`docs/FOUNDATION.md`, `docs/system_architecture.md` and every `B*_EXPANDED.md` and
`B*_RESULTS.md`, recording every doc-vs-code discrepancy. Three are done:
`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md`, all 2,278
lines read, four findings, one of them a code defect (F17, below); `AGENTS.md`, every claim
accurate except one omission that mattered (F20, below); and `docs/UI_DESIGN_SPECIFICATION.md`, all
2,331 lines read, accurate about behaviour and wrong about its own status, with an acceptance bar of
twenty-five criteria that no test could resolve (F21, below) · 10 crash/recovery
at the boundaries not yet covered (a crash after packets exist but before assessment, a crash
after gate rows are written, an unobserved outcome reaching quarantine through a real run, two
processes over one store) · the rest of 11's research-quality audit · 17 the human-only checklist
as concrete now-actions · 18 a 20-section report ending in exactly one verdict from READY FOR
REAL RESEARCH / READY WITH EXPLICIT LIMITATIONS / NOT READY.

**The largest gap, and it is not a defect to fix quietly:** nothing has run against the live
WorldQuant platform. Every end-to-end figure in this repository comes from the integration rig
with the two credentialed seams scripted. Phase 18's verdict has to say so.

### What Phase 4's salvage pass found, and the one thing it fixed twice

Phase 4 asked which modules the automated path never reaches, and whether any of them is a
capability the system needs. Measured by import reachability over eager and lazy edges — which
over-counts and never under-counts, so anything it calls unreachable is unreachable for certain —
**100 of 339 modules under `core/` had no importer on the automated path**, 19,999 lines with no
caller. Two were salvaged, and both were fixed because they stated a guarantee that was false.

`core/ai_interface/capability_wall.py` asserts at import time that no capability is executable and
that `APPROVE_FINAL_SUBMISSION` is not a tool; its docstring said a failure prevents startup, and
the only thing that had ever imported it was a test. `core/runtime/wiring.py:start` now imports it
before `readmodel_ledger.startup` writes any row, and `StartupOutcome.capabilities` carries the
wall's own computed note rather than a caller-set boolean. Second, B1's six mandatory OS tests were
never pre-checked although three are computable from `Metrics` already in hand:
`core/runtime/handoff.py:os_prechecks` renders all six, naming `NOT_EVALUATED` and what each
unmeasurable one would need, and both `Handoff` and `CandidateReport` carry `os_prechecks` and
`os_would_fail` as tuples of test names with no aggregate verdict anywhere — I8 forbids local
evidence promoting itself, and `refuse_an_os_result` exists for anything tempted to add one.

Then a whole-run test found that the wired battery measured nothing.
`controller.py:_report_for` was passing `mapping.metrics`, the `MetricsMapping` wrapper, where
`build_battery` wanted `mapping.evidence.metrics`; `build_battery` reads its three figures off
whatever it is handed, so all six pre-checks returned `NotEvaluated` on a run whose Sharpe was
2.41 — a wired battery reading blanks, which is worse than an unwired one because it looks like a
finished measurement. No unit test over `os_prechecks` could have seen it. Evidence:
`tests/test_runtime_salvage.py`, 22 tests, each proven load-bearing by a reverted mutation.

**What it did not do:** 93 modules still have no caller and the pass records a disposition and a
reason for each rather than wiring them — four wait on a platform observation that only Phase 17
can produce, `core/ai_interface/authorization.py`'s 32-row table was *measured* as correct to be
uncalled because the sweep-round row is enforced on the path by `core/sweep/authorisation.py`, and
seven modules are an interactive-assistant surface that "do not create features to increase code
size" makes a deliberate boundary. The full disposition table is
`docs/REVIEW_PASSES.md`'s Phase 4 section. Only `os_battery` gained a caller; five other
`core/tracking/` modules became *importable* and stayed uncalled, which is recorded as an
over-count of the instrument, not as five salvages.

### What Phases 5–7 found in the four steps a finished run still hands to a human

The four are `confirm_classification`, `name_alpha`, `apply_tag` and `paste_rationale`, measured on a
real run over the integration rig rather than read off a contract. Three are acts inside the
platform's own UI and §11.3 keeps them there. The fourth is the one this pass tried to automate, and
the outcome is a finding that ends in *recorded*: `submission_handoff` publishes three parameters the
runtime could fill and fills one, and `alpha_name` — the obvious wire, with the operator's own
`hypothesis_text` sitting in the request and `tests/test_b8_integration.py:2890` passing exactly that
string to `build_tag_checklist` — **may not be filled from this layer**. It was implemented, and two
registered tests refused it: `tests/test_runtime_security.py` holds that the human's hypothesis is
never rewritten *because* no rendered surface echoes it, and `tests/test_runtime_governance.py`
requires a run over a hypothesis carrying a prompt-injection payload to report identically to a clean
one — which stops being true the moment the payload is printed in `human_steps`, on the screen where a
person decides. The change was reverted; what replaced it is
`tests/test_runtime_handoff.py::test_only_the_measured_half_of_the_human_text_reaches_the_checklist`,
which reads the one production call site off the AST and fails if `alpha_name` or `tags` is added
*or* if `rationale` is removed, and a paragraph in `_report_for` recording why the blank is deliberate.
`rationale` is safe because `build_tag_checklist` **measures** it against B1's 100-character minimum
instead of echoing it; `tags` is refused because `PowerPoolSelected` records a human's platform
selection and supplying one manufactures it.

The advisory half needed no code. The three model-backed seats (`critic`, `explainer`,
`second_opinion`) are off by default on both production entry points, so `MINIMUM_MODEL_OPINIONS` is
never met and the quorum is permanently `INCOMPLETE_EVIDENCE` on a default run — and that costs
nothing, because `judge_trial` returns before reading the council on a blocking FAIL, an unevaluated
gate or a non-PASS verdict, and a candidate that cleared every gate is `qualified` off the gate rows
before `awaiting` is consulted. §3.1 as specified: no arrangement of advisory seats moves a verdict.
The bounded workers the phase asked for already exist and were verified rather than added — one chain
client per seat so provenance is not crossed, no retry loop wrapped around the chain's own escalation,
schema faults written to the lessons ledger, and a quorum that keeps `DISAGREEMENT` as a terminal
verdict instead of averaging it. Full write-up: `docs/REVIEW_PASSES.md`'s Phases 5–7 section, finding
M-1.

**Open for a human, and nothing is blocked by it:** whether the operator's hypothesis may be echoed
on the handoff at all, scrubbed on the way. That is a security decision about a documented invariant,
not a wiring choice, so this pass did not take it.

### What Phase 1's tail found in the one document that only describes work not yet begun

`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md` is a 2,278-line proposal for a "Living Control Plane"
after B0–B8, registered in the audit's `FORWARD_LOOKING` set on its own status line. Read in full.
Because it proposes rather than records, the only sentences it can get wrong are the ones asserting
something about the system that exists — so the pass listed those and measured each.

Five were accurate, including the two most specific: §2.1's `README.md` line citation resolves
exactly, and §3.2's claim about the alert deduplication set is right down to the attribute. Three
were wrong. §3.9 described a self-evolution path that "executes generated Python in-process" and must
"remain disabled"; no module in either generation of this repository executes generated source at
all, and the mechanism §3.9 dismisses as an inadequate sandbox is a construction-time refusal on
typed query fields that never executes anything. §25 numbered three of its edge cases twice, in a
list its own later sections cite by number. Both corrected in place, with the measurement recorded
rather than the sentence quietly replaced.

The third was a code defect, and the document is the only reason it was found. §18.1 requires account
state to be "live readings, never constants". The Control Tower and the Alpha Portfolio screens each
printed the owner's real Q3 figures — combined performance `-0.56`, gap `+1.06`, 6 submission days of
20 — as literal text; the Control Tower had already fetched the read model holding the true values
into a local it never read, and a third panel had hand-copied one row of the pyramid read model,
contradicting that row's own multiplier. Every figure agreed with the fixture provider, which is why
the suite was green, and on a live store the read models report no gate rows and no pyramid buckets
at all. Fixed: `gui/alphaforge_ui/portfolio.py` folds both read models for display, both screens
render from the DTO, an unprojected read model is named where its numbers would be, and five tests in
`tests/test_alphaforge_ui_live_provider.py` hold it — mutation-proved by putting the literal back.
Full write-up: `docs/DOC_CODE_RECONCILIATION.md` F17–F19.

**Open for a human, and it is the sharper of the two egress questions:** §19.2 says the owner must
record a compliance decision before real council traffic sends full private expressions to
third-party gateways. The advisory brief carries the expression and the operator's hypothesis, and
`--models` is the whole of the change in posture. Recorded as open question 12.

### What Phase 1's tail found in the Defender's own charter

`AGENTS.md`, 108 lines, is the collaboration charter for Codex sessions and the sibling of
`CLAUDE.md`. Every mechanical claim in it is accurate, and they are unusually checkable because each
one names a command: all eleven command forms exist with the flags as written, the lease-keying and
directory-covering sentences are `norm_path` and `paths_overlap` in `agent_coord.py`, "not released
by going quiet" is `prune_leases` dropping expired leases only, the board markers are spelled
exactly, the tracked/ignored split matches `git ls-files` and `.gitignore`, and `doctor` performs
the six checks it claims plus two it does not.

The finding was an omission. The document carried one auto-gate section, for B6; three gates exist
in `scripts/` and `CLAUDE.md` names all three. For b6 and b7 the cost is small, because their steps
are pytest runs a reviewer can reproduce by hand. For b8 it is not: `inventory`, `frozen_paths` and
`test_tree` execute no tests, nothing else in the tree performs them, and `frozen_paths` is the only
check that catches a scope made green by editing B4's arithmetic (R-12) — which is the Defender's
own job description. And the charter never stated that `min_passed` is a floor, so the role most
likely to be handed a failing gate and asked to unblock it had not been told the one rule that makes
lowering it wrong. Fixed additively: a floor paragraph and two new sections, 79 lines inserted and
nothing removed or reworded, with both scopes' open contract questions carried over unclosed. Two
new guards in `tests/test_doc_code_reconciliation.py` read the gate set off the tree with a glob, so
a fourth gate that a charter never mentions fails too; mutation-proved against the pre-fix file.
Full write-up: F20 in `docs/DOC_CODE_RECONCILIATION.md`, which the finding also gave a thirteenth
classification row — the mirror of class L, where the code's check is right and the document that
governs its reader is the thing to fix.

### What Phase 1's tail found in the specification for the surface the whole UX runs through

`docs/UI_DESIGN_SPECIFICATION.md`, 2,331 lines, the largest document in the repository, read in full.
Forty-four sections: thirty screens, fourteen hypothesis states, eleven simulation states, a
twenty-eight-row command matrix, seven read-model DTOs, thirty-four events, and in §43 an acceptance
bar of twenty-five numbered criteria.

It is **accurate about behaviour and was wrong about its own status.** The screen content survives the
read — §31's state matrices are the enums the shell renders, §32's rows are the command table it
holds, §33's DTOs are `contracts.py`, §24's eight-step check order is the order the board applies.
Line 3 nonetheless read "Design only. No code, UI files, or repository changes were made", and §2's
Repository Reality table marked fourteen concepts `Missing` / `BACKEND REQUIRED`. Eighteen modules
under `gui/alphaforge_ui/` implement the document, 114 tests across ten modules measure them, and all
fourteen "missing" concepts resolve to modules — two of them (`core/queue/job_store.py`,
`core/slot_manager.py`) are files the b8 gate pins by sha256, so the gate hashes code the
specification called absent. Corrected with dated supersession notes, not silently rewritten.

The half that could have cost something: `grep -rn "UI_DESIGN_SPECIFICATION" --include=*.py` over
`core/ gui/ scripts/ tests/` returned **one** hit, the audit's own list of documents to audit, and no
review gate names a single `gui/` test. So any of the 114 UI tests could have been renamed and all
three gates would still have reported green — a whole-suite floor notices a deleted test because the
count drops, and notices a renamed one not at all. §43 did have a test
(`test_full_25_acceptance_criteria_have_direct_evidence`, found by measurement after this pass
hypothesised the opposite), and every one of its twenty-five assertions runs against the fixture
provider. What landed is the index the other three acceptance bars already have:
`docs/UI_SPEC_CASE_MAP.md` plus `tests/test_ui_spec_case_map.py`, 5 tests — criterion count derived
from §43's own numbering rather than written as `25`, citations resolved against the cited module's
AST, tallies re-derived from the table, and a **substrate** column recording that 12 criteria have
live-store evidence and 13 are fixture-only. The column exists because six defects in this repository
(S-2…S-6, F17) lived in precisely that gap and none was visible from a fixture. Mutation-proved both
ways. Full write-up: F21 in `docs/DOC_CODE_RECONCILIATION.md`.

**Recorded, not fixed:** criteria 10, 19 and 23 are the genuine residue where a live-store assertion
would say something new — writing them means building live council seats, a live chat read model and
a live event emitter, which is implementation, not reconciliation.

**Open for a human:** all fifteen of §42's "must wait for backend" contracts now exist under `core/`,
measured, while the shell's commands are still inert by six tests. §42's gate has opened and nobody
has decided whether the UI walks through it. `APPROVE_FINAL_SUBMISSION` must stay inert whatever is
decided, because §32's own rule is that approval does not submit. Open question 13.

### What Phase 11's first item found, and what it did about it

Every id minted in `core/runtime/intake.py:admit` is a fresh `uuid4`. So one declaration admitted
twice wrote two `HypothesisVersion`s, two families and — unless the caller named one — two
`ResearchProgram`s. `BudgetGate._reserve_locked` is the **only** cross-family trial bound in the
repository and it bounds per program, so a new program per run meant it never bound more than the
run that created it. The comment above `family_id` claimed the opposite; it was wrong and is fixed.

Measured with a control, at a ceiling of 100: **one** program → family A reserves 80 (allowed),
family B reserves 80 (**refused**, `family_remaining=80, program_remaining=20`); **two** programs,
which was the behaviour before this change → both allowed, 160 trials against a declaration
budgeted for 80.

What landed: `prior_declarations` in `core/runtime/intake.py` reports earlier FROZEN
preregistrations matching on hypothesis text, `config_hash` and `rule_bundle_hash`, read *before*
this run writes anything so a run is never its own prior; two new `Intake` fields
(`program_reused`, `repeated`); a repeat warning that survives to `RunResult.warnings`;
`--program-id` on the CLI and the same field on the cockpit, both sending it *absent* rather than
blank, because `admit` reads `""` as "write a new program". Evidence:
`tests/test_runtime_research_quality.py`, 17 tests. Commits `ab8ea09` and `69fa1fa`.

**Deliberately not done, and this is the point:** it reports; it does not refuse the repeat, reuse
the earlier family, or raise a bound. Which of those is correct is a research-policy question a
human owns — legitimate replication and accidental double-spend look identical from inside the
process. The row is in `docs/future/ALPHAFORGE_FINAL_SYSTEM_TARGET.md`'s open table with the three
defensible answers. Do not close it by picking one.

## Runtime Layer Checkpoint — 2026-09-03

The runtime layer is implemented and verified. Before it, B0–B8 were each built to a spec and
each verified against it, and **none of them had a caller**: one research input could not enter
the application and come out as a qualified candidate. Inspection found three causes, all read
out of code rather than docs. The queue never turned — `core/queue/worker.py` exposed only
`run_once()` and nothing outside tests called it. The handlers that existed were never
registered — `register_b6_handlers()` and `register_all()` had test callers only. And one
adapter was genuinely missing: B8's gates take `gates.contracts.Evidence`, a B7 packet carries
those figures under the platform's own undocumented column names, and nothing mapped one to the
other. So this was a wiring job, and it is recorded as a layer rather than as a B9:
`docs/backend/INDEX.md` has no B9 and no "orchestration" entry, and inventing a subsystem to
hold a wiring job would add a part the build never asked for.

Fifteen modules under `core/runtime/`, named that rather than `core/orchestration/` because the
latter is occupied by generation-one's `ResearchOrchestrator` (764 lines, still called from
`enhanced_template_generator_v3.py`, `simulator_tester.py` and `sleep_mode.py`, untouched
here). Nine landed with the layer itself. `wiring.py` is the composition root: every store
anchored at one root regardless of CWD, the handlers registered in order,
`readmodel_ledger.startup()` and
`fields.service.startup_reconcile()` both called, and a `WiringReport` that names what has no
handler. `intake.py` writes the entity chain in `PARENT_TYPES` order with real
`config_hash`/`rule_bundle_hash` values and a named human author for the freeze.
`metrics_adapter.py` is the missing piece: a declared alias table only, where an unrecognised
platform column stays `None` — which `Metrics` already defines as `NOT_EVALUATED` — and is
returned in `unmapped` alongside, so an absent measurement is reported rather than defaulted.
`pump.py` bounds the queue with a `for` over `max_steps` plus a monotonic deadline; there is no
`while True`, no thread and no daemon anywhere in the layer. `controller.py` drives
`HypothesisState` through `EntityStore.transition_hypothesis` on the existing legal cycle
`ANALYZING → SWEEP_PENDING → RUNNING`, one stage per transition, with stop conditions read from
the frozen preregistration and B8's own caps — no "perfect alpha" criterion was invented,
because the repository defines none. `result.py` reports exactly six terminal states:
`QUALIFIED_RESULT`, `BEST_AVAILABLE_RESULT`, `INCONCLUSIVE`, `BUDGET_EXHAUSTED`,
`HUMAN_DECISION_REQUIRED`, `SYSTEM_BLOCKED`. `council_plan.py`, `providers.py` and `status.py`
are described below.

Five more modules closed the gap between "a human names the expression" and "the system finds
one". `discovery.py` drives B6's implemented pair — `REFRESH_CATALOGUE_SNAPSHOT` then
`RUN_FIELD_FUNNEL` — so the field set comes from the catalogue rather than from the caller, and
`scope_from` narrows a `ResearchScope` out of the frozen preregistration instead of a literal.
`proposer.py` writes and repairs candidate expressions in-process through the existing model
chain, feeding each refusal reason back as `ProposalAttempt` rather than retrying blind; it reads
the operator vocabulary from `constants/operatorRAW.json`, already in the repository.
`platform.py` is the session seam for a real platform boundary, `provider_probe.py` bounds a
liveness probe per gateway and model, and `watch.py` is the Sentinel's missing caller — all three
described below. The fifteenth, `calibration.py`, is the caller `calibration_prior` never had; it
is described with D17 below.

The council's nine seats are split by invariant I1 and the split is enforced at construction by
`Seat.__post_init__`, not by review. The four binding seats — `defender`,
`experiment_statistician`, `family_historian`, `skeptic` — are deterministic and **no model may
be named behind them**; `SEAT_ROLES` is exactly `{critic, explainer, second_opinion}` and
`seat_model_map` refuses the other six by name. `MINIMUM_MODEL_OPINIONS = 2`, so a single
advisory failure does not silently reduce the council to one voice; a seat whose provider is
down is disabled with a recorded reason and the council still returns nine outcomes.
`providers.py` routes every advisory call through B8's existing key-rotation pool, so a
rate-limited key cools for the interval the provider itself asked for and the next key is
claimed — one cooldown row and one jittered backoff, never a retry storm. No credential is
logged: the pool stores a six-character fingerprint, and a bookkeeping failure emits
`PROVIDER_COOLDOWN_NOT_RECORDED` carrying only the exception's type name. Keys are read by the
existing `load_project_env()` from `generation_two/.env` or a file named by `--credentials`; no
key value appears in a log line, an event, a DTO or this repository.

Crash safety reuses what each boundary already had rather than adding a mechanism: B5's
`reserve(..., idempotency_key=)` and `record_attempt(..., attempt_key=)`, B7's write-ahead
journal and its `RECONCILE`/`UNKNOWN` quarantine instead of a blind retry, the two startup
reconciles, B8's `bind_approval`/`validate_approval`, and
`transition_hypothesis`/`resume_hypothesis` for pause and resume.

The surfaces are a CLI and a button over the same function. `python3 -m core.runtime
--research FILE|TEXT --author NAME` exits `0/0/2/3/4/5` for the six terminal states, `64` on
usage and `70` on a refusal; the GUI's START RESEARCH control runs `controller.run(...)` on a
worker thread and reports transitions back through `root.after(...)`, disabled in fixture mode
and while a run is live, and placed away from the approval controls. A read-only runtime status
panel reads `core/runtime/status.py`. Three fixes landed at the `_build_alphaforge_provider`
seam: the real `candidate_id` is passed (the board previously reported the fixture id), a
composition failure is now reported instead of degrading silently to an empty provider, and the
status view was added. `FixtureReadModelProvider` and its `MOCK DATA` marker are untouched.

Verification at this checkpoint. Full suite `4722 passed, 1 skipped` (the plan's floor was
4,237; the three gate scripts' `min_passed` floor was raised 4700 → 4722 in the same change that
added `tests/test_runtime_watch.py`'s 22); `python3 -m compileall -q core gui tests scripts`
clean; `git diff --check` clean.
`scripts/b8_review_gate.py --quick` all five steps pass — `inventory` 19 modules,
`frozen_paths` 11 files digest matching, `test_tree` one added file and no non-B8 test
modified, `expanded` 18, `focused` 1277. `b6_review_gate.py --quick` 62 + 344;
`b7_review_gate.py --quick` 52 + 1591. The decisive proof is
`tests/test_runtime_integration.py`, which enters from one research string through the CLI's
own function with scripted platform responses and no network, and `tests/test_runtime_surfaces.py`
(94 tests) which covers the four surfaces. One of those 94 runs `python3 -m core.runtime` in a
subprocess, because `core.queue.job_kinds._HANDLERS` is module-level state: "fifteen kinds have
no handler" is a property of a whole interpreter, so it is only assertable in a process nothing
else has registered into. `tests/test_runtime_watch.py` proves the sweep seam in three groups —
what it reads, what it writes, and what it refuses to act on — including that a registered
handler is actually driven: one enqueue, one pump, a `COMPLETED` row and a non-empty
`open_findings()`. Neither module is a `test_b6_*`/`test_b7_*`/`test_b8_*` module,
so no evidence-map row was owed and none of the three maps changed.

Open at this checkpoint, and not closed by a green suite. Eight of B4's eighteen declared job
kinds have no handler anywhere, and each has a ruling rather than a plan. `SCOUT_FIELDS` is
superseded by B6's `REFRESH_CATALOGUE_SNAPSHOT` + `RUN_FIELD_FUNNEL`, both implemented and now
driven by `core/runtime/discovery.py`. `SCOUT_RULES` would need an endpoint outside the four
documented reads; the operator list is `constants/operatorRAW.json`, already in the repository
and read by `core/runtime/proposer.py`. `WRITE_TEMPLATES` and `REPAIR_TEMPLATE` are done
in-process by that same proposer, because `enqueue` JSON-dumps its payload and a live model chain
cannot travel in one — `ProposalAttempt` feeds each refusal reason straight back to the model.
`RUN_COUNCIL_SEAT` is the same argument with nine live callables: `CouncilPlan` already bounds
them with `workers=` and `timeout_seconds`, and a verdict needs all nine outcomes together.
`RUN_GATE` is deterministic and takes microseconds; putting it behind a retryable job would
invite "retry until pass". `RECOMPUTE_FAMILY_ADJUSTMENT` is called synchronously from the
authoritative attempt ledger, so a queued recompute would write a staler number, and B5 §23.5's
own caveat warns against adding a checkpointing job while B4's checkpoint defect is open.
`SEED_CALIBRATION` parses a corpus in milliseconds — but ruling on it surfaced a real defect,
recorded below.

The ninth, `SENTINEL_SWEEP`, was **needed and is now implemented** in `core/runtime/watch.py`.
`sweep_and_record` existed, `runtime/status.py` projected `sn_finding` through
`B8Store.open_findings`, and nothing wrote that table — so a status screen showing "no findings"
could not tell a healthy system from an unwatched one, which is the same failure `BASELINE_ABSENT`
exists to prevent one level down. The reader lives on the runtime side of the line because it
imports `JobStore`, `SimStore` and `B8Store`, which `core/sentinel/` may not; §40.2's check C
still proves the sweep itself holds no writer. Four of six watches get real readings plus one of
four rates; `RETRY_STORM`, `LEASE_CHURN` and the slot watch are named in `Readings.unmeasured`
with the reason rather than handed a `None` count, because a column that was never in the schema
is absent every sweep and an `ELEVATED` `MEASUREMENT_FAILED` row every sweep forever would bury
the findings the table exists to surface. Registration is opt-in — `build_runtime(sweeps=True)`,
set by the CLI on a real run and by the GUI's worker, declined on `--dry-run` because a dry run
turns no pump and a bound handler nothing calls is the defect this seam removes. The controller
enqueues one sweep per round, conditional on `has_handler` rather than a second flag that could
disagree with the first, and the round's own pump drains it. The sweep's `PAUSE_QUEUE` /
`RELEASE_SLOT` requests stay requests: checklist item 49 is "the Sentinel detects; it never
acts", so `refuse_to_act` remains reachable and uncalled.

`ensure_enqueuable` refuses every unhandled kind, which is the honest state — a stub would be a
fabricated capability — and it is why the CLI requires `--expression` rather than generating a
template through the unimplemented `WRITE_TEMPLATES`. A composition built without a platform
boundary registers only B6's three, so a `--dry-run` report names fifteen; that figure is a
property of the composition, and `WiringReport.unhandled` is a property of the interpreter, not
of the repository. `build_board` still has no caller anywhere. B7's six and B8's §36 items 13–17
remain **open with unassigned owners**; the runtime layer reaches `HUMAN_DECISION_REQUIRED` and
stops rather than deciding them.

Three defects were open at the previous checkpoint and all three are now closed, in the same
shape each was diagnosed. **D1/D2**: no production caller passed an authenticated `session` into
`build_runtime`, so B7's six kinds stayed unregistered and every run started from a GUI window
that *was* logged in still stopped at `NO_PLATFORM_BOUNDARY`. `core/runtime/platform.py` is the
seam and both callers now use it — the CLI through an opt-in `--connect` (with `--offline`,
`--check-platform`, and a refusal by name for `--connect --dry-run`, because a dry run posts
nothing and a flag that silently does nothing is how a human comes to believe their credentials
were tested), and the GUI by handing `ResearchPanel` the session the window already holds rather
than authenticating a second one. Sharing that `requests.Session` across threads was checked
rather than assumed: nothing under `core/quartermaster/`, `core/simulation/` or `core/fields/`
assigns `session.headers`, `session.auth` or cookies, `Quartermaster` only calls
`request`/`post`/`get`, and how many concurrent sessions the platform tolerates is undocumented —
so finding out would be the platform-limit probing §11 forbids. Neither surface falls back: a
`--connect` that establishes nothing is refused with the link state and whether the next step is a
person or a retry, and the link note goes to stderr on every invocation so `--json` stays one
document.

**D17**: `FamilyHistorian.__init__` had taken `calibration_prior=` since B5, `_decay` knew how to
read it, `FamilyAdjustment` carried `decay_factor` and `decay_source` — and nothing in the
repository ever passed one, so a **binding** council seat multiplied every candidate's Sharpe by
exactly `1.0` and reported `decay_source="none"` while the corpus the discount was designed
around sat parsed and tested in `core/governance/calibration_seed.py`. `core/runtime/calibration.py`
is the caller: `load_calibration` returns a `CalibrationReport` in one of five states, `Runtime`
carries it, and `controller.py` hands `prior` to the seat. `empirical_decay` was extracted as a
public function in `core/governance/family_historian.py` so the composition root can report the
factor without re-deciding which of the prior's two medians wins — two implementations of that
choice would be two answers to a question with one correct answer.

It is **off by default, and that is a governance decision rather than caution.** The measured
figure is real — 57 records, 57 with an annual Sharpe series, `annual_sharpe_decay_median =
0.9031705227077979` — but `os_is_ratio_median` is `None`, because the export carries the
platform's `OS/IS Ratio` column as a header with no numbers. So what is available is a within-in-
sample later/earlier Sharpe ratio, which `calibration_seed.annual_sharpe_decay`'s own docstring
refuses to call the same statistic, and applying a proxy to a binding seat lowers every
candidate's selection-adjusted Sharpe by about 10% — enough to cost a grade against the ladder's
own rung. A choice like that belongs to the person whose account it is: `--empirical-decay` and a
GUI checkbox are how they make it, and both surfaces print `calibration_note` either way, with the
prior's own limitations underneath, because `decay_source` must never be blank. Asking for the
prior and not getting one — absent corpus, unreadable corpus, or a corpus that honestly carries no
median — is **refused** rather than downgraded to no discount: an operator who asked for the
stricter seat and silently got the looser one would read a grade computed under rules they did not
choose, and the looser number is the flattering one. No hard-coded median and no fallback figure
appears anywhere in the module, for the reason `core/tracking/decay.py` states about this same
prior: one invented to fill the gap would be indistinguishable from a measured one.
`core/readmodels/provider.py`'s `empirical_os_prior` stays deliberately empty for the same reason
its own comment gives.

Two storage-reading defects were found by the tests that cover this seam and fixed in the same
change: `Path("")` is `Path(".")`, so a store with no configured path measured the working
directory's size as a database's, and `exists()` accepted a directory where only `is_file()` is a
database. Both now read `None` with a stated reason, which is what `None` is reserved for.

## B4 Checkpoint — 2026-08-25

B4 is implemented and verified. The durable entity tree now persists through `core/entities/store.py` with explicit provenance, human-authored hypotheses, immutable hypothesis versions, frozen preregistrations, append-only audit events, evidence/gate immutability triggers, lineage queries, legal hypothesis lifecycle transitions, pause/resume, and explicit killed-hypothesis revival as a new version.

The SQLite WAL job queue supports registered job-kind contracts, atomic claims, leases, heartbeats, expiry reclaim, checkpoint/resume, dead letters, cooperative cancellation, queue pause/resume, hypothesis-scoped cancellation, round-robin scheduling, and credential-like payload rejection. Trial Records received additive migration 9 with nullable `hypothesis_version_id`; Memory Bank query filtering remains backward compatible. The PF-2 Agent Lessons Ledger is append-only, records only deterministic contradictions, exposes all seven categories, and recalls lessons as untrusted text. Real entity-backed `ControlTowerDTO` and `HypothesisWorkspaceDTO` projections are available for later B8 wiring.

Hardening completed on 2026-08-25. Entity parent ownership is enforced through a durable relationship table and delete/parent immutability triggers; aggregate writes use `BEGIN IMMEDIATE`; queue migrations add `program_id`/`family_id`; checkpoint, completion, and failure updates require the current lease owner; Lessons Ledger writes use WAL, busy timeout, and explicit transactions; and `SUBMIT_BATCH` is refused unless a Quartermaster is supplied. Hypothesis cancellation releases queued unsubmitted reservation keys through the Quartermaster seam, while monitoring/fetch jobs remain untouched. Restart/concurrent entity creation, old-schema migration, stale-worker rejection, concurrent lessons writes, and reservation-release behavior are pinned in `tests/test_b4_hardening.py`.

Verification at the B4 checkpoint: focused B4 hardening and compatibility tests passed (`39 passed`); full suite passed (`802 passed, 5 pre-existing warnings`). B4 remains complete. See the B5 checkpoint below for the current repository state.

## B5 Checkpoint — 2026-08-25

B5 Statistical Governance is implemented and verified. `core/governance/` now owns a
WAL-backed preregistration freeze/fork boundary, atomic family and program budget
reservations, idempotent consumption, expiry/release recovery, human-audited
reauthorisation, a unified attempt ledger that includes losers and local BrainLabs
screens, confirmation-window enforcement, deterministic evidence interpretability,
family-scope best-of-N adjustment, and read-only calibration parsing. All B5 tables use
the `gov_*` ownership prefix and SQLite connections enable foreign keys, WAL, and a
30-second busy timeout. Production `ResearchPipeline.build_default()` fails closed unless
statistical governance is injected; explicitly constructed legacy pipelines retain their
pre-B5 compatibility path.

The calibration source contains 57 records, identified by its 57 `Simulation Settings`
sections, and all 57 expressions parse. Its exported text contains OS/IS column headers
but no numeric OS/IS values, so the calibration prior records that evidence as unavailable
instead of inventing ratios. The source file remains read-only.

Verification: focused B5 tests passed (`13 passed`); B5 compatibility tests passed
(`34 passed`); full suite passed (`815 passed, 5 pre-existing warnings`); compileall and
`git diff --check` passed. No file under `core/defender/` was modified. B6, B7, and B8
were untouched by this part, and at the time of this checkpoint the next backend task was
B6 Field Funnel only. All three have since been built — see the B6, B7 and B8 checkpoints
below.

### B5 Independent Verification Pass — 2026-08-26

B5 was audited against `docs/backend/B5.md` and against the running code, and every
defect found was fixed. Two were blockers: `ResearchPipeline.build_default()` asserted
`governance_required` without ever satisfying it, so every production `screen_candidate`
call raised and B5 silently killed every simulation; and the B3→B5 attempt seam did not
exist at runtime, because the family id was hard-coded `"LEGACY"` and no
`quartermaster_db_path` was ever threaded through, so remote attempts were never counted
against the family that spent them.

Eight further defects were fixed: the `core.governance` package exported only a fraction
of its API; budget refusal events rolled back with the transaction that raised
`BudgetExhausted`, making refusals invisible; `gov_attempt_ledger` had no append-only
triggers, so I3 was trusted to callers; `reauthorize` accepted a non-human approver;
`screen_candidate` keyed reservation idempotency on the expression and crashed on a
re-screen; the GUI could split B3 and B5 state across two database files depending on
launch directory; `ConfidenceCalibrationTracker` accepted a calibration seed it never
surfaced; and governance refusals in the simulator path were swallowed and returned
`None`.

All seven test files named in `B5.md` §3 now exist —
`tests/test_preregistration.py`, `tests/test_confirmation_firewall.py`,
`tests/test_budget_gate.py`, `tests/test_attempt_ledger.py`,
`tests/test_experiment_statistician.py`, `tests/test_family_historian.py`, and
`tests/test_calibration_seed.py`, sharing `tests/b5_fixtures.py` — and cover all 43
numbered §13 tests. Verification after the pass: eight B5 files `98 passed`; full suite
`900 passed, 5 pre-existing warnings`; compileall and `git diff --check` passed;
`core/defender/**` and `docs/internal_details_of_worldquant/5.md` unchanged, asserted by
hash. See `docs/backend/B5_RESULTS.md` for the defect-by-defect table.

### B6 Field Funnel & Scouts — 2026-08-27

B6 is implemented in `core/fields/` (19 modules) and `core/scouts/` (4 modules), and all
ten test files `B6.md` §2.3 names now exist. Five were absent when B6 was first reported
complete: `tests/test_field_catalogue.py`, `tests/test_field_funnel.py`,
`tests/test_semantic_screener.py`, `tests/test_rule_lawyer.py`, and
`tests/test_provenance_auditor.py`. They were written against `B6.md` §16 tests 1–12 and
34–49, and writing them surfaced four defects in code that had no test:

1. `Funnel.stages()` read every stage back with `rejections=()` hard-coded, so a stage
   recording `rejection_count=1` handed the UI an empty tuple — §3.1's reason-free
   rejection, produced on the way *out* of the store rather than on the way in.
2. `FieldCatalogue._snapshot_live` never reached the CSV cache when a page fetch failed
   *retryably*. `fetch_pages` reports a page that never arrived as `PARTIAL` rather than
   raising, so a persistent 5xx pinned a `PARTIAL` snapshot of **zero** rows whose
   `source()` still claimed `LIVE_API` — §4 rule 2's fallback was skipped in the one case
   it exists for. A sweep that pinned no row now falls through to the cache and then to
   `UNAVAILABLE`; a sweep that pinned some rows stays `PARTIAL` on its own source.
3. `SemanticScreener._parse` let `json.JSONDecodeError` escape on a non-JSON model reply,
   which `funnel.py`'s broad handler recorded as `RUN_ERROR`, losing the
   `MALFORMED_RESPONSE` reason code §11 exists to produce.
4. `SemanticScreener._persist` swallowed every `sqlite3.IntegrityError`, so a result
   written against a run that does not exist vanished silently — the model call spent, the
   shortlist shaped by it, and nothing stored to replay it from. Only the duplicate-row
   conflict is swallowed now.

`provenance_auditor.corpus_body` and `rule_lawyer.extract` also treated a bare
`END_UNTRUSTED_DATA` line as platform prose rather than as the envelope, so a dataset whose
name is a substring of the label could test as documented by a corpus containing nothing
but our own label. Both now strip it.

Verification after expanded closure, the §35.1 adversarial pass, and the §32 spec-case audit:
`tests/test_b6_expanded_contracts.py` `62 passed`; `tests/test_b6_adversarial_pass.py`
`49 passed`; `tests/test_b6_spec_cases.py` `20 passed`; B6-focused pack `344 passed`; full suite
`1326 passed, 5 pre-existing warnings`.
`python scripts/b6_review_gate.py` passes on baselines `62 / 344 / 1326`.
No live WorldQuant endpoint was contacted: fixtures are in-memory rows or a `tmp_path`
CSV cache with a manifest; no credential file was read.

`B6_EXPANDED.md` §35.1's ten-attempt adversarial pass is complete and written up in
`docs/backend/B6_ADVERSARIAL_PASS.md`, with each attempt executed as a test in
`tests/test_b6_adversarial_pass.py` rather than asserted in prose. All ten attempts fail;
six succeeded on at least one vector as found, and the nine resulting findings are fixed:

- **A-1** `fld_snapshot_field` had no INSERT guard, so a row appended after the pin closed
  reached a shortlist through `all_fields`. Added `trg_snapshot_field_immutable_insert` and
  a `field_count` cross-check raising the new `SnapshotTampered`.
- **A-2** SQLite's one-argument `trim` strips only spaces, so a tab passed as a rejection
  reason and as a rule-bundle approver. Blankness now names the whitespace set, and
  `_stale_triggers` reinstalls trigger bodies that drifted from the DDL — otherwise the
  tightened guard would never have reached an existing database.
- **A-3** `Funnel.run` used a supplied `FunnelConfig` verbatim, so a `FROZEN` prereg could
  be kept while running at any threshold. Thresholds are now derived from the stored record;
  new `ThresholdsNotPreregistered`.
- **A-4** `UNIQUE(snapshot_hash)` reuse ignored completeness, so a budget-exhausted
  `PARTIAL` sweep inherited a `COMPLETE` pin's id. Reuse now requires matching status; the
  new `content_hash` column keeps replay able to detect row changes.
- **A-5** A cache-integrity refusal mid-ingest left the pin `RUNNING` for ever — the one
  status under which A-1's trigger permits an insert. The pin is now closed first.
- **A-6/A-7** A transport's and a model client's own exception escaped
  `FieldCatalogue.snapshot` and `Funnel.run` verbatim with a URL, cookie and session token
  in it (§19 rule 3, SEC-05/07/18), while events and rows were clean. Both now raise a typed
  refusal carrying only the original's type, built in the handler and raised outside it so
  `__context__` is empty rather than suppressed. New `FunnelRunFailed`, new
  `FUNNEL_RUN_FAILED` event.
- **A-8** `scrub` was defeated by `Authorization: Bearer <token>` and by dotted JWTs; the
  keyword rule now takes the rest of the line and JWT shapes are matched explicitly.
- **A-9** Found by re-reading A-6/A-7's fix for other instances of its shape.
  `SemanticScreener._parse` and `RuleLawyer._read` raised `from failure` on a non-JSON model
  reply; `json.JSONDecodeError` renders only a position but carries `.doc`, the model's whole
  answer, which quotes the untrusted corpus — a response body leaving B6 by attribute. Both
  now build the refusal in the handler and raise it outside with no `from` clause, keeping
  `MALFORMED_RESPONSE` and the original refusal types.

Residuals are stated rather than closed: a row edited directly in the database file is
detected at startup and not repaired; a tampered pin is caught by a row count, not by
rehashing content; an injected fetcher that writes will write (B2's boundary); and redaction
cannot remove text it has no name for. §35.1's independence requirement is only partly met —
attempts 1, 3, 4 and 5 probe code the reviewer had previously edited, as does A-9's screener
surface, and A-6…A-9 were fixed by their finder.

B6 is now claimed contract-complete for the expanded I/N/SEC matrix
(I-01…I-16, N-01…N-40, SEC-01…SEC-18). The one documented open platform ambiguity remains
`B6_EXPANDED.md` §1.4 row 1 (whether read-only `/data-fields` GETs are required to flow
through Quartermaster); implementation keeps the conservative route.

§36 acceptance item 1 ("tests 1–51 pass unchanged, 52–129 pass") is now checkable rather than
asserted. All 78 of §32's numbered cases were audited against the suite: 52 were already
enforced by the per-module tests, 15 were enforced by nothing and are now written in
`tests/test_b6_spec_cases.py` (53, 63, 67, 68, 96, 97, 101, 118, 120, 123, 125, 126, 127, 128,
129), and the case → node-id mapping lives in `docs/backend/B6_SPEC_CASE_MAP.md`, which
`test_every_spec_case_has_a_named_home` parses so an unmapped case or a citation that resolves
to no real test is a red test. The gaps were not cosmetic: cancellation (E-27/E-28), a lost
compare-and-swap (`_guard`/`rowcount`), and a `PRAGMA foreign_keys` that silently did not take
were each implemented deliberately and measured nowhere.

Five §32 cases diverge from the implementation and are stated in that map. Four are design
choices (62 pages are per-sweep receipts, not table rows; 97 has no manifest-update path to
gate; 105 batches and ends `PARTIAL` rather than refusing; 127 uses `ABANDONED` +
`partial_reason='CANCELLED'` rather than a sixth run status). **The fifth is a contradiction
inside `B6_EXPANDED.md` and is open for a human:** §5.4's `snapshot_hash` material excludes
`description`, while case 53 asks a description edit to move the hash. The implementation
follows §5.4. A rewording does move the stored `prompt_hash`, so §22's idempotency key cannot
reuse a model answer across it, but the pin hash is unchanged. Adding `description` to
`HASH_MATERIAL_KEYS` would move every stored `snapshot_hash`/`content_hash`, every determinism
baseline, and the `UNIQUE(snapshot_hash)` reuse branch that finding A-4 was about — a frozen
definition change, so it was recorded rather than made unilaterally.

`register_b6_handlers` in `core/fields/service.py` remains exported but not wired by a
runtime registrar in this checkout; this is integration plumbing, not a B6 contract gap.

The exact next backend task after the human B7 signoff items was B8, and B8's code scope is
now complete — see the B8 checkpoint below. B7's six human-only items are still open.

### B7 Simulation Engine & Multisim — IMPLEMENTATION COMPLETE, HUMAN SIGNOFF OPEN, 2026-08-30

Implementation and automated verification are complete, and §36.1's acceptance bar is now
machine-checked. Current real numbers: full repository suite `2921 passed, 1 skipped,
5 pre-existing warnings`; the focused B7 pack `1591 passed, 1 skipped`; the expanded pack
(`tests/test_b7_expanded_contracts.py` + `tests/test_b7_spec_cases.py`) `52 passed`. The one
skip excludes the redactor module's own URL-pattern description from a literal scan; the
adjacent behavioural test verifies that URL text is removed.

**§36.1's bar is now parsed, not asserted.** Two evidence documents index all 282 rows, and
each is read by a test that resolves every `tests/<file>.py::<function>` citation against the
cited module's AST:

- `docs/backend/B7_SPEC_CASE_MAP.md` — §14's cases 1–60 and §32's cases 61–168, guarded by
  `tests/test_b7_spec_cases.py::test_every_spec_case_has_a_named_home`. Computed by the guard:
  146 pre-covered, 22 newly cited, 7 with no prior home, 11 rows carrying a divergence.
- `docs/backend/B7_EXPANDED_COVERAGE_MAP.md` — I-01…I-22, P-1…P-6, N-01…N-52, SEC-01…SEC-24,
  A-1…A-10 and §35.2, guarded by three tests in `tests/test_b7_expanded_contracts.py`
  (`test_every_expanded_identifier_has_a_named_home`,
  `test_every_paired_id_lists_both_halves`, `test_every_node_id_in_the_coverage_map_exists`).
  The claimed id set must equal §36.1's exactly — a missing id fails, and so does an invented
  one.

`scripts/b7_review_gate.py` is the one command that re-checks all of it (`--quick` for
expanded + focused, no flag for the full regression), writing evidence to
`docs/backend/b7_review_last_run.json`. Its own parser and baselines are tested in
`tests/test_b7_review_gate.py`, including an assertion that every `tests/test_b7_*.py` module
on disk is named by the focused step, so a new B7 test file cannot go unrun on `--quick`.

The durable implementation summary, the eight spec deviations the modules' docstrings promise
are "recorded in `B7_RESULTS.md`", the ten case-level divergences, residual risks, and the
six human-only acceptance items are in `docs/backend/B7_RESULTS.md`. The historical
construction notes below are retained for context, but their old "remaining work" checklist is
superseded by that result document.

**Landed and verified.** Three additive dependency changes: 19 B1 constants in
`core/worldquant/capability_profile.py` each with a `CITATIONS` row, B2's `Retry-After`
parsing reused rather than reimplemented, and 26 + 7 B7 event types registered in
`core/contracts/events.py` (`tests/test_contracts_events.py` now asserts the group counts
and the 105 total; it previously asserted 72 and had to be updated in the same change).
Twelve pure modules under `core/simulation/`, then `sim_store.py` complete with
`tests/test_b7_sim_store.py` at 77 passing, then `submission_journal.py`,
`unknown_state.py`, `multisim_client.py`, `parent_poller.py`, and `child_fanout.py`.
`status_map.py` and `contracts.py` were widened by exactly one value for the fan-out —
see below. Then `reconciler.py` (§9.10's `reconcile` plus §24's twelve-step
`startup_reconcile`), and the whole of item (c): `sdk_gate.py`, `brainlabs_screen.py`,
`core/evidence/record_sets.py`, `core/evidence/packet_builder.py`, and both `__init__.py`
files. Both new packages are regular packages now and the suite is unchanged by it. Then item
(d): `core/quartermaster/b7_boundary.py`, the B3 side of the boundary — `B7SubmissionHandle`,
`ReadOnlyGateway`, `release_sink`, and the `boundary_for` factory that builds all three and
runs B7's own `refuse_session_shaped` against the handle before returning it.

**Three decisions made while writing item (d),** for `B7_RESULTS.md`:

1. **A `401`/`403` is returned, not raised; a biometric `401` is raised.** `classify` already
   maps `AUTH_STATUSES` to a `RETRYABLE` hold and `record_sets._read` already emits its own
   `AUTH_REQUIRED` event before raising, so a gateway that raised on any auth status would jump
   over its callers' bookkeeping. The one auth case that cannot be expressed as a status —
   B2's biometric interaction, a `401` carrying a `Location` — becomes `AuthRequired` with
   `reason_code="AUTH_INTERACTION_REQUIRED"`, raised `from None` so the persona URL inside
   `AuthInteractionRequired`'s message stays out of the chained traceback (§19 rules 4 and 11).
2. **A stored `progress_url` is host-checked, and a failed check is a transport failure.**
   S-4 says never build or edit one; it does not say trust one that came back out of a
   database. A URL whose host is not `api.worldquantbrain.com` over `https` is refused before
   any request, and returned as `transport="CRASH"` with `PROGRESS_URL_OFF_PLATFORM` — which
   `classify` reads as `UNKNOWN`, the honest verdict about a parent whose only address we no
   longer trust. Raising would end the whole polling lap for every other parent in it.
3. **An unparsable body is `MALFORMED_RESPONSE` only on a 2xx.** A `404` or `502` carrying an
   HTML error page is a clear answer with a noisy body, and overwriting its `reason_code` with
   a parse complaint would hide the status from `classify`. Over the byte cap the body is
   dropped entirely rather than clipped (S-9): a half-read record set that decoded cleanly
   would produce a packet hash over partial evidence.

**One defect found and fixed while writing item (d).** `core/simulation/contracts.py` imported
`Reservation`, `Refusal`, `CacheHit` and `SubmissionResult` from B3 eagerly (§13's rule that B7
borrows B3's types rather than declaring parallel ones). That chain runs
`core.quartermaster.quartermaster` → `core.credential_manager` → `import requests`, so
`import core.simulation.contracts` put an HTTP library in the interpreter of every B7 module.
S-1's letter survived it — no B7 *file* imports one — but SEC-01's intent is that an HTTP
client is not *reachable*. The four names now resolve through a PEP 562 module `__getattr__`,
so `from core.simulation.contracts import Reservation` still returns B3's one definition and
still costs nothing to the modules that never touch it. Verified module by module: all 19 files
under `core/simulation/` and all 6 under `core/evidence/` now import with `requests` absent
from `sys.modules`.

**Four decisions made while writing item (c),** for `B7_RESULTS.md`:

1. `sdk_gate.SDK_MODULES` is `("brain", "wqb", "brainlabs")` — three plausible import names,
   because no document names the module the BrainLabs SDK ships as. The flag is read from a
   caller-supplied mapping rather than the environment, so §19 rule 3's "reads no environment
   variable" holds by construction. `LocalScreener._run`'s default SDK arm raises
   `LOCAL_SCREEN_FAILED` with §10.6's real reason — `generate_alpha_matrix` takes a decorated
   Python function, so a FASTEXPR config cannot be screened locally without a translation step
   that does not exist — rather than guessing at an SDK signature.
2. `record_sets.fetch` reads the index (`GET /alphas/<id>/recordsets`) **first**, and a failed
   index read is not fatal: without it we do not know what the platform has, so unfetched sets
   stay `UNKNOWN` rather than becoming `MISSING`. `MISSING` is written on exactly two
   platform statements — a `404` on the set, or an index that lists the others and not this
   one (F-21). A record-set `404` is **not** retried, unlike a child `404`: on a set the
   platform is answering, not contradicting a `children[]` array it just issued.
3. `packet_builder.assemble` takes four keywords §9.7's signature does not list —
   `config_hash` (a `ChildResult` carries a `correlation_id`, not a config hash, and the
   packet field is mandatory), `tables` (a `RecordSetRef` has no rows, so the coverage ratio
   and the PnL series are otherwise uncomputable), `created_at` (reading a clock would make
   the same inputs hash differently), and `schema_version` (E-26's late set becomes a new
   packet at a new version). `smoothing` and `missing_evidence` are parameters only so that
   passing `"EWMA"` or an explicit `None` is a refusal with a reason code.
4. Record sets are emitted **sorted by name**, because `SimStore.record_sets_for` reads them
   back `ORDER BY set_name` and §24 step 11 rehashes from that read. Built in the platform's
   listing order, every packet would report a `DETERMINISM_VIOLATION` on the next boot.
   Related finding: `schema_version` is not in `PACKET_HASHED_FIELDS`, so an E-26 re-issue
   over *identical* evidence gets a new `packet_id` and the *same* `packet_hash` — which is
   the honest reading, since the hash covers the evidence and not the envelope.

**Three decisions made while writing `child_fanout.py`,** all of which belong in
`B7_RESULTS.md` when it is written:

1. `UNKNOWN` is a ninth *child* status and it is B7's own word, admitted by
   `status_map.map_child_status` and nowhere else. `map_status` still raises on it, so a
   platform response literally carrying `"UNKNOWN"` is still F-13 news. `sim_child.status`
   has no `CHECK`, so the database already allowed it; the dataclass was the only obstacle.
2. The B5 ledger row is written **before** the `sim_child` row. §23.1 wants one transaction
   and they are two databases, so one goes first: a counted trial with no child row is
   repaired by the resume, because `BudgetGate.record_attempt`'s `attempt_key` is
   idempotent and B7 passes the child's own platform id as that key. A child row with no
   ledger row is a permanently uncounted trial (I3), because `next_child_index` skips a
   resolved index. One order is recoverable and the other is not.
3. A `401`/`403` on a child GET is **not** a child outcome. §19 rule 7 makes it a hold, so
   `ChildFanout` raises the new `AuthRequired`, emits the newly registered `AUTH_REQUIRED`
   event, opens no quarantine and takes no journal edge. Recording it as an `UNKNOWN` child
   would write a permanent claim about a simulation that in fact finished, once per
   remaining child. Leaving the journal in `SENT` is what makes the job re-runnable after
   B2 fixes the session. A child `404`, by contrast, *is* retried and then becomes
   `UNKNOWN` — the id came out of the parent's own `children[]`, so a `404` is the platform
   contradicting itself one endpoint later, whereas a poll `404` is on a `progress_url` the
   platform handed us and is therefore a definitive negative (F-10, §30.3).

**Resolved ledger item.** B3's legacy `qm_attempt_ledger` remains parent-granular, while B7's
I3 requirement is satisfied through `BudgetGate.record_attempt(..., attempt_key=...)`, one
row per child. `LOSER_OUTCOMES` now includes the distinct `ERROR`, `TIMEOUT`, `FAIL`, and
`CANCELLED` platform outcomes; child `UNKNOWN` remains deliberately unresolved rather than a
success or loser.

### B8 Research Council, Gate Ladder & the Governed AI Boundary — IMPLEMENTATION COMPLETE, HUMAN SIGNOFF OPEN, 2026-09-02

Implementation and automated verification are complete for the B8 code scope, and §36.1's
acceptance bar is machine-checked rather than asserted. Full results, every recorded
deviation and every open item: **`docs/backend/B8_RESULTS.md`**.

Current real numbers, measured 2026-09-06: full repository `5122 passed, 1 skipped, 5
pre-existing warnings` in 226.02s; the focused B8 pack (19 modules, including the gate's own
tests) `1283 passed`; the expanded pair (`tests/test_b8_spec_cases.py` +
`tests/test_b8_determinism_and_boundaries.py`) `18 passed`; B7's packs unchanged at `1591` and
`52`. The 5 warnings are `PytestReturnNotNoneWarning`s in `tests/test_ollama.py` and
`tests/test_simulation_fix.py`; neither is B8's.

**What now exists.** Eleven packages holding 99 files, plus three top-level modules — 102 in
all: `core/council`,
`core/gates`, `core/judges`, `core/sweep`, `core/strategy`, `core/submission`, `core/tracking`,
`core/sentinel`, `core/ai_interface`, `core/readmodels`, `core/security`, plus `core/b8_store.py`,
`core/b8_hash.py` and `core/b8_errors.py`. The store carries §7.1's tables, §7.2's seven triggers
re-verified after every migration, no partial indexes, and a `rowcount` guard on every
conditional UPDATE (D-1).

**Rules a future agent must not break.**

1. A `CouncilResult` carries nine seat outcomes or none. Eight is not a state the type can
   hold, and a binding or deterministic seat may never name a model (I1) — asserted
   structurally as well as behaviourally.
2. `NOT_EVALUATED` is a distinct third state that raises on `bool()`. No path may convert it
   to a pass, and G2 under N trials is `INSUFFICIENT_TRIALS`, verified at N−1, N and N+1.
3. `DECIDED` and `ACTED` stay separate rungs. A decision nobody acted on must remain visible
   rather than assumed.
4. No writer may become reachable in the Sentinel's transitive import closure, and a watch
   that could not measure must report that it could not measure (F-26).
5. No credential in any surface: not a table, an event payload, a log line, a traceback, an
   exception message, a context packet, or the sqlite file read as bytes (I7).
6. B8 has no WorldQuant capability at all (I2), retrieved text is evidence and never
   instruction (I5), `APPROVE_FINAL_SUBMISSION` stays inert with no button, and there is no
   `submit()` anywhere in the package.
7. `UNKNOWN` renders as the word, never as `0` or a blank (R-8); every number on a screen is
   a reading (U-1).
8. `core/defender/`, `core/queue/job_store.py` and `core/slot_manager.py` are frozen under a
   pinned digest in `scripts/b8_review_gate.py` (R-12). When B4 legitimately changes, read the
   diff and update `FROZEN_DIGEST` in the same commit — do not paste a new digest to go green.

**The gate.** `python3 scripts/b8_review_gate.py --quick` before a milestone, without `--quick`
before signoff. It has three steps that are not pytest runs — `inventory`, `frozen_paths`,
`test_tree` — because §36 item 4 and N-83/N-84 describe checks that would be wrong as test
functions. `min_passed` is a floor; raise it when the suite grows, never lower it. Evidence
lands in `docs/backend/b8_review_last_run.json`.

**The evidence index is two documents, both parsed by tests**, so a citation resolves to a real
test function through the module's AST or the gate fails:
`docs/backend/B8_SPEC_CASE_MAP.md` (§14's cases 1–87, §32's 88–252) and
`docs/backend/B8_EXPANDED_COVERAGE_MAP.md` (I-01…I-32, P-1…P-8, N-01…N-84, SEC-01…SEC-24,
A-1…A-12, §35.2). Counted by the guards: 252 spec rows, 246 with a test and 6 with a named
owner, 273 distinct functions; 160 expanded ids, 158 with a test and 2 owned by the review
gate, 200 distinct functions. If you add a B8 test, add its row to the relevant map in the same
change.

**Open, not closed.** §36 items 13–17 are human-only by construction: a written confirmation of
each §1.4 row (U-4's two weight limits, U-5's three transcribed ratios), a measurement or
explicit acceptance of every `[UNMEASURED]` §27 figure and every `thresholds.py` threshold, an
owner for the `UNKNOWN` quarantine and the `DECIDED`-not-`ACTED` queue with a stated maximum
time-to-look, a line-by-line read of the AI's capability set, and the timezone rule for distinct
submission days (U-6). None has an assigned owner yet. Three §14 rows also name a human rather
than a test — 32 (the three Expert-tier gates, not implemented), 84 and 85.

**Twelve divergences between a numbered case and its test** are recorded, machine-checked, in the
two maps' own divergence sections, and summarised in `B8_RESULTS.md`. Two are worth knowing
before touching the code: §40 check 3 counts `sha256(` call sites in B8 and there are **none**,
because `core/b8_hash.py` delegates to B2's `core.contracts.identifiers` (S-16); and §35 names
twenty-four security tests of which nine of those names exist — a naming divergence, not a gap,
kept and struck through in the map so a reviewer searching for the name they hold finds the row.

**The first thing to build next is not a document.** No packet→gate-`Metrics` adapter exists in
`core/`: B8's gates take `gates.contracts.Evidence` and a B7 packet carries the same figures in
`facts["yearly_stats"]` under the platform's own undocumented column names. §33.2's slice runs
the packet across the seam for real — `packet_hash` is what the council binds to and what the
gate ledger cites — but the ladder's metrics come from §3.2's fixture. Writing that adapter
inside the test would have hidden the gap behind a green assertion.

`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md` C0–C21 is specification with no implementation.


## Completed Parts

### Part 1 — Shell, contracts, components, fixtures

Implemented the AlphaForge shell and its typed UI boundary inside the existing
miner:

- Full navigation registry with grouped routes and placeholder screens.
- Global header, primary navigation, main surface, context rail, and status bar.
- Global fixture event states and stale/unknown-state messaging.
- DTOs for the seven documented read models.
- Event envelope, command envelope, and all documented event names.
- Fixture read-model provider and fixture event emitter.
- Shared component library: status badges, metric/evidence surfaces, timeline,
  queue/hypothesis/simulation rows, model/gate panels, evidence drawer,
  confirmation modal, and unknown-state banner.
- Legacy Workflow compatibility route wired back to the existing wizard.

Relevant files:

- `gui/alphaforge_ui/__init__.py`
- `gui/alphaforge_ui/contracts.py`
- `gui/alphaforge_ui/components.py`
- `gui/alphaforge_ui/fixtures.py`
- `gui/alphaforge_ui/shell.py`
- `gui/main_window.py`
- `tests/test_alphaforge_ui_part1.py`

### Part 2 — Control Tower, Programs, Workspace Overview

Implemented the first complete fixture-backed vertical path:

`Control Tower -> Program -> Program detail -> Hypothesis Workspace -> Timeline`

Implemented surfaces and behavior:

- Control Tower active hypotheses, capacity labels, attention, pyramid progress,
  and unavailable-learning state.
- Programs list and program detail.
- Hypothesis Workspace header, lifecycle rail, overview tab, timeline tab, and
  attention drawer.
- Filtering and sorting controls for hypotheses.
- Timeline filters for event type, actor, date, severity, entity, and evidence
  packet.
- Full documented hypothesis lifecycle matrix for all 14 states.
- Distinct text/color semantics for `KILLED`, `FAILED`, `PAUSED`, and
  `UNKNOWN_EXTERNAL_STATE`.
- Six notification severities with stable metadata, navigation targets, and
  evidence links.
- Full fixture lifecycle timeline including dataset/template/simulation/gate
  events and revival as immutable version `v2`.
- All Part 2 consequential commands are inert with explicit backend reasons.

Files added or changed for the AlphaForge UI track:

- `gui/alphaforge_ui/part2.py`
- `gui/alphaforge_ui/fixtures.py`
- `gui/alphaforge_ui/components.py`
- `gui/alphaforge_ui/shell.py`
- `tests/test_alphaforge_ui_part2.py`

### Part 3 — Preregistration, Dataset Intelligence, Template Lab, Knowledge

Implemented the fixture-backed research-input surfaces without adding backend
mutation or future-part behavior:

- Preregistration workspace tab with editable draft fields, session-only draft
  storage, and client-side validation.
- Frozen preregistration fields are disabled and `testPeriod` is visibly marked
  `FROZEN`; the freeze and new-version commands remain inert.
- Dataset Intelligence route and workspace tab backed by the existing
  240-record `constants/data_fields_cache_USA_1_TOP3000.json` file.
- Dataset search, deterministic filtering, sorting, minimum-coverage selection,
  keyboard-navigable table rows, and explicit eligible/rejected/missing-metadata
  panels.
- Every dataset decision exposes its reason, source, rule ID, operator conflict,
  provenance state, reconsideration condition, and evidence packet reference.
- Template Lab route and workspace tab with a strict distinction between a
  parameterised Template Family and concrete Template Candidates.
- Candidate selection/comparison and horizontally scrollable FASTEXPR text.
- Knowledge / WorldQuant Rules route with read-only local-source metadata and
  all six authoritative open questions displayed as `UNRESOLVED`.
- Part 3 command surfaces remain disabled with `BACKEND REQUIRED`.

Exact files added or changed for Part 3:

- `gui/alphaforge_ui/part3.py` — Part 3 screens, filtering/validation helpers,
  candidate comparison, and inert Part 3 commands.
- `gui/alphaforge_ui/fixtures.py` — preregistration, 240-row catalogue,
  template-family/candidate, and knowledge fixtures.
- `gui/alphaforge_ui/part2.py` — corrected the preregistration lifecycle seam so
  draft states remain editable and later states are frozen.
- `gui/alphaforge_ui/shell.py` — registers and dispatches Part 3 routes and
  workspace tabs through the existing shell.
- `data_fetcher/smart_search.py` — corrected negative single-document IDF
  weighting discovered by the first real UI consumer.
- `tests/test_alphaforge_ui_part2.py` — verifies the corrected draft/frozen
  lifecycle boundary.
- `tests/test_alphaforge_ui_part3.py` — Part 3 fixture, validation, catalogue,
  search, templates, knowledge, and inert-command coverage.
- `docs/development_state.md` — created before Part 3 and updated after
  verification as the living restart checkpoint.

### Part 4 — Simulation Campaigns, Cockpit, Queue, Quartermaster

Implemented the complete fixture-backed Part 4 simulation/capacity surface:

- Campaigns list and campaign detail with campaign state, parent/child counts,
  quota reserved/accepted, last event, batch list, reservation state, and
  monitoring timeline.
- Simulation Cockpit rendering one parent with independent children, including
  a partial batch (`COMPLETE`, `COMPLETE`, `ERROR`, `TIMEOUT`). Child expression,
  alpha ID, settings, progress, metrics readiness, evidence state, gate state,
  and syntax error location are shown independently.
- Explicit parent-terminal/child-fetch-pending fixture state. Parent `COMPLETE`
  does not imply child evidence is complete; the UI states that child IDs still
  require individual reads.
- Queue view with keyboard-navigable Treeview rows for `QUEUED`, `RESERVED`,
  `FAILED`, and `UNKNOWN_EXTERNAL_STATE`, including lease, worker, retry count,
  capacity cost, and error classification.
- Quartermaster Control Room with separate platform parent maximum (`8`),
  project ceiling (`6`), active/reserved/available parents, child counts,
  sequential execution semantics, rate-limit header fields, header timestamp,
  source, staleness, project safety floor, reservation ledger, reconciliation
  queue, and universe restrictions.
- State-aware controls for all 11 documented simulation states. Consequential
  controls remain inert and visibly marked `BACKEND REQUIRED`.
- `UNKNOWN_EXTERNAL_STATE` is persistent, quarantined, and offers no blind retry
  or manual slot release. Reconciliation is inspection-only in the fixture.

Exact files added or changed for Part 4:

- `gui/alphaforge_ui/part4.py` — campaign, cockpit, queue, Quartermaster,
  state-aware controls, and display helpers.
- `gui/alphaforge_ui/fixtures.py` — single-provider campaign, parent/child,
  queue, Quartermaster, reservation, reconciliation, and rate-limit fixtures.
- `gui/alphaforge_ui/components.py` — expanded simulation/queue state labels and
  parent/child detail rendering used by Part 4.
- `gui/alphaforge_ui/contracts.py` — permits an explicitly labelled unknown or
  policy-description safety floor in fixture `QuartermasterDTO` snapshots.
- `gui/alphaforge_ui/shell.py` — Part 4 route registration and dispatch.
- `gui/alphaforge_ui/part2.py` — required seam fixes: Control Tower capacity
  now consumes the shared Quartermaster fixture, and the workspace Campaigns
  tab dispatches to Part 4.
- `tests/test_alphaforge_ui_part4.py` — Part 4 acceptance coverage.
- `docs/development_state.md` — updated with the actual Part 4 result.

### Part 5 — Results, Evidence, Model Council, Judges, Governance

Implemented the complete fixture-backed evidence and verdict surfaces:

- Results table includes candidate/hypothesis context, configuration, status,
  consequential metrics, gate, evidence, and submission state.
- Every metric carries immutable packet ID/hash, source, timestamp, and
  availability. Child errors remain `INCOMPLETE EVIDENCE` and cannot render as
  passed or approved.
- The read-only Evidence Drawer shows packet parents, source artifacts,
  simulation IDs, raw-response reference, facts, derived metrics, exact PnL
  window/sample count, `smoothing: NONE`, configuration/rule hashes, model
  identities, review timestamps, missing evidence, provenance, and diagnostics.
- Model Council renders eight independent seats: Defender, Skeptic, Prosecutor,
  Explainer, Second Opinion, Experiment Statistician, Family Historian, and
  Trial Judge. Completed/running/failed/unavailable states, disagreement, and
  human-review requirements remain separate.
- Contextual Defender, Skeptic, Prosecutor, and Explainer views consume only the
  evidence/council fixtures. Defender is labelled `non-calibrated diagnostic`;
  no `probability_of_real` or combined confidence score is displayed.
- Trial Judge exposes deterministic precedence, counterevidence, missing
  evidence, disagreements, severity, human-review state, and distinct `KEEP`,
  `REJECT`, and `UNRESOLVED` verdicts without mutating a Trial Record.
- Hypothesis Judge exposes attempts, failed attempts, family size, budget,
  G2/G3/G4 insufficiency, evidence references, reason, consequences, and the
  fixture recommendation `PAUSE_FOR_HUMAN`.
- Statistical Governance shows budget accounting, all attempt categories,
  confirmation protection, frozen `testPeriod`, DSR/PBO insufficiency, family
  selection adjustment, and explicit failed/rejected loser records.
- `RETRY_MODEL_REVIEW`, `RUN_DEEP_REVIEW`, `MARK_HUMAN_REVIEW`, and
  `AUTHORIZE_SWEEP` remain disabled with `BACKEND REQUIRED`. `Open Evidence` is
  the only functional action and is a read-only fixture query.
- Existing workspace Results and Council tabs now render Part 5. Legacy
  Workflow remains unchanged.

Exact files added or changed for Part 5:

- `gui/alphaforge_ui/part5.py`
- `gui/alphaforge_ui/contracts.py`
- `gui/alphaforge_ui/fixtures.py`
- `gui/alphaforge_ui/shell.py`
- `gui/alphaforge_ui/part2.py`
- `tests/test_alphaforge_ui_part5.py`
- `docs/development_state.md`

### Part 6 — Frontier, Pyramid, Submission Board, Chat, Health, UI Security

Implemented every remaining navigation and workspace decision surface inside the
existing miner, using the same fixture provider and preserving Legacy Workflow:

- Experiment Graph renders the documented ResearchProgram → Hypothesis →
  HypothesisVersion → ExperimentRound/TemplateFamily → Candidate → Simulation
  → EvidencePacket → GateDecision hierarchy as a read-only graph with filters.
- Research Frontier shows tested/untested dimensions, STRONG/PROMISING/
  UNEXPLORED/WEAK/DEAD/UNKNOWN branches, failure/crowding context, evidence
  quality, and a human-selected next experiment rather than a Sharpe leaderboard.
- Pyramid Strategy shows region/delay/category rows, multiplier, submitted vs
  required counts, completion, alpha-type fit, coverage, evidence source, state,
  and the explicit `>2 dataset categories receive zero credit` rule.
- Submission Board exposes the exact eight-check order from both authoritative
  Part 6 sources: Weight → Correlation → Fitness → D0-suited-for-D1 (delay
  suitability) → Sub-universe → Region-specific → Alpha-type-specific →
  Pyramid impact. Each check carries result, metric, threshold, source, rule
  version, evidence, and explanation.
- Approval preview binds all seven security fields: user identity, candidate ID,
  expression hash, configuration hash, rule version, evidence packet hash, and
  timestamp. Changed candidate/config/evidence hashes invalidate the old binding.
  Approval is preview-only and never submits to WorldQuant.
- Research Chat is available as a persistent right-side drawer and full route.
  Read answers require citations within the retrieved evidence packet. Proposed
  state-changing requests become typed command previews and require confirmation;
  they cannot execute arbitrary commands, URLs, shell code, model-generated code,
  or approval/submission.
- Provider/Credential Health exposes provider state, cooldown/rate/fallback/
  circuit information, spend status, and credential fingerprints only.
- Failure Intelligence keeps syntax, provider, statistical, platform, timeout,
  provenance, and other failure categories visible and distinct; infrastructure
  failure is not research rejection.
- System Health renders non-empty component states, heartbeats, errors, affected
  entities, recovery action, and dependency chain. Empty health is UNKNOWN, never
  silently healthy.
- Audit Log renders fixture and session-preview audit events. Destructive command
  previews use a typed `CommandEnvelope`, explicit precondition checks, stable
  command/audit IDs, and `accepted=False` with `BACKEND_REQUIRED`.
- Settings, Policies, Model Routing, Permissions, Dataset Catalogue, and Operator
  Semantics are explicit read-only/security surfaces; no Rule Book files or
  credential material are editable.
- Existing workspace Experiment Graph, Frontier, Failures, and Audit tabs now
  connect to Part 6. All navigation routes are covered; no route remains an
  accidental placeholder. Legacy Workflow remains reachable.

Exact files added or changed for Part 6:

- `gui/alphaforge_ui/part6.py`
- `gui/alphaforge_ui/contracts.py`
- `gui/alphaforge_ui/fixtures.py`
- `gui/alphaforge_ui/components.py`
- `gui/alphaforge_ui/__init__.py`
- `gui/alphaforge_ui/shell.py`
- `gui/alphaforge_ui/part2.py`
- `tests/test_alphaforge_ui_part6.py`
- `docs/development_state.md`

## Important Integrations

- `AlphaForgeShell` is mounted by `gui/main_window.py` beside the existing
  workflow panel. The `legacy_workflow` route calls the existing wizard callback.
- `Part2Screens` consumes the existing Part 1 `FixtureReadModelProvider`.
  `Part2FixtureData` is only a compatibility adapter; it is not a second source
  of mock truth.
- Part 2 uses the existing DTO layer and shared components rather than reading
  SQLite or internal backend classes.
- Fixture data carries the marker
  `MOCK DATA — NOT CONNECTED TO CONTROL PLANE`.
- The global Attention header opens the Part 2 attention drawer.
- `Part3Screens` is dispatched by the existing `AlphaForgeShell` and is also
  embedded into the existing Part 2 Hypothesis Workspace tab structure.
- Dataset Intelligence reuses `SmartSearchEngine`; it does not introduce a
  second search subsystem.
- The dataset fixture derives from the local USA/D1/TOP3000 cache and adds only
  clearly mock decision/provenance annotations required for the UI.
- Part 3 supports both `generation_two.gui` package imports and the miner's
  legacy top-level `gui` import style.
- `Part4Screens` is dispatched by the existing shell for `campaigns`, `queue`,
  and `quartermaster`, and is embedded into the Part 2 workspace Campaigns tab.
- Part 4 reuses the same `FixtureReadModelProvider` as Parts 1–3. There is no
  second campaign or capacity truth source.
- Control Tower and Quartermaster now read the same fixture capacity/quota
  snapshot, preventing inconsistent capacity displays between routes.
- `Part5Screens` is dispatched by the existing shell for Results, Model Council,
  and Statistical Governance, and is embedded in the existing workspace
  Results/Council tabs.
- Part 5 evidence, council, and governance all query the single
  `FixtureReadModelProvider`; no second mock source or UI backend adapter exists.
- Part 6 read models (graph, frontier, pyramid, submission board, provider
  health, failure intelligence, system health, audit, and chat) are typed DTOs
  from the same provider. No raw SQLite or internal backend object is exposed.
- The Chat header button opens the persistent fixture drawer; the full Chat
  route uses the same read model and citation validator.
- All destructive Part 6 controls follow precondition → confirmation preview →
  typed inert command envelope → audit preview. No state transition is accepted.
- Non-live fixture states render an `UnknownStateBanner`; stale data is not
  presented as live.
- No AlphaForge UI code calls WorldQuant, model providers, SQLite, or backend
  command handlers.

## Architecture Decisions Actually Implemented

- Existing miner preserved; AlphaForge lives inside it, not as a separate app.
- UI consumes DTO/read models only.
- Fixture-first UI is allowed by the specification, but every fixture surface is
  explicitly labelled and never claims real quota, approval, simulation, model,
  or statistical validity.
- Consequential commands remain inert until their backend contracts exist.
- `FAILED` means infrastructure failure, not research rejection.
- `KILLED` can only offer revival through a new immutable version.
- `UNKNOWN_EXTERNAL_STATE` is shown for simulation/attention context and is not
  invented as a fifteenth hypothesis lifecycle state; the authoritative
  hypothesis list has 14 states.
- Provider/shell state is kept separate from research lifecycle state.
- Legacy Workflow remains accessible during migration.
- Preregistration lifecycle is implemented as `DRAFT` for hypothesis states
  `DRAFT` and `SCOUTING`, and `FROZEN` from `PLAN_READY` onward. This is the
  smallest state connection that satisfies Part 3 without inventing a backend.
- Dataset selection decisions are fixture annotations only; they are not claims
  of real platform eligibility or statistical validity.
- Local Knowledge and Rule Book files are displayed as
  `AVAILABLE LOCALLY — INGESTION REQUIRED`; Part 3 does not ingest or edit them.
- SmartSearch uses positive smoothed weighting for present terms. The prior
  negative IDF formula could rank non-matches above matches, which made the
  documented Dataset Intelligence search behavior incorrect.
- Part 4 treats platform parent capacity (`8`), project parent ceiling (`6`),
  child count, daily rate-limit headers, and the safety floor as distinct
  concepts. No local counter is presented as platform quota truth.
- Parent completion and child evidence completion are separate read-model
  states. Child results are always rendered independently, including partial
  failure and child-fetch-pending states.
- Deterministic evidence is binding over model opinion. Positive advisory
  reviews cannot convert an error, failed gate, or incomplete packet into an
  approval.
- Provider/model failure renders as incomplete evidence; agreement is advisory;
  disagreement requires human review; no combined alpha-confidence number is
  implemented.
- Part 1 `all_models()` remains a DTO-only round-trip registry. Part 5 result and
  governance read models remain methods on the same provider instead of adding
  undocumented DTO contracts.
- Part 6 added typed DTOs for the remaining read models rather than returning
  untyped dictionaries through `all_models()`. This preserves the Part 1
  round-trip invariant while completing the documented UI contract.
- The Submission Board check is named `D0-suited-for-D1` in the implementation
  parts document and carries `Delay suitability` as its display explanation in
  the detailed UI specification; both authoritative labels are preserved.
- Fixture event IDs now include a monotonically increasing sequence suffix, so
  repeated events are distinguishable while payloads remain replay-stable.

## Verification Evidence

At the end of Part 6 on 2026-08-22:

- Focused Part 1 + Part 2 + Part 3 + Part 4 + Part 5 + Part 6 tests: `50 passed`.
- Focused Part 6 tests alone: `16 passed`.
- Full `generation_two` regression suite: `582 passed, 5 warnings`.
- Python compilation of AlphaForge UI and `gui/main_window.py`: passed.
- Headless Tk render smoke for every route, all Part 6 workspace surfaces,
  Dataset Catalogue, Operator Semantics, approval modal, Chat drawer, and
  Legacy Workflow navigation: passed.
- Route-conformance audit: all registered routes are handled by Parts 1–6 or
  the explicit Legacy Workflow compatibility route; no uncovered route remains.
- Part 6 all-25 acceptance sweep: passed in `test_full_25_acceptance_criteria_have_direct_evidence`.
- Legacy top-level `gui` import compatibility was exercised by the full suite
  after fixing the Part 3 SmartSearch import boundary.
- Scoped `git diff --check` for the AlphaForge Part 1–5 files: passed.
- The five full-suite warnings are pre-existing `PytestReturnNotNoneWarning`
  warnings in Ollama/simulation tests.
- Repository-wide whitespace checks still report unrelated pre-existing issues
  in `BUILD.md`, `core/credential_manager.py`, and `core/template_generator.py`.

## Deviations And Boundary Notes

- The authoritative docs are stored at `generation_two/docs/` in this checkout;
  there is no repository-root `docs/` directory.
- Part 1’s fixture provider was extended for Part 2 because the split requires a
  single mock read-model source. This was a necessary connection fix, not a
  redesign.
- Part 2 added explicit timeline/notification fixture metadata because the
  original split needed those fields for functional filtering and source links.
- Part 3 required a small Part 2 correction: Part 2 had initially frozen
  preregistration in every lifecycle state. The authoritative Part 3 draft form
  requires `DRAFT`/`SCOUTING` to stay editable, so only `PLAN_READY` and later
  are frozen.
- Part 3 exposed a real `SmartSearchEngine` defect: its former IDF calculation
  returned a negative weight for matching terms. The calculation was corrected
  because Dataset Intelligence is the first UI surface depending on ranked
  search results.
- The Part 3 SmartSearch import includes a legacy fallback because existing
  regression tests import `gui` as a top-level package, while installed-package
  tests import `generation_two.gui`.
- Part 4 required two small Part 2 connection fixes: capacity text was changed
  from hardcoded values to the shared Quartermaster read model, and the existing
  workspace Campaigns tab now renders the Part 4 campaign surface. These fixes
  were necessary to keep the vertical path connected and do not enable backend
  behavior.
- Part 5 required one Part 1 compatibility correction found by the focused
  regression: raw result/governance list/dict read models were removed from
  `all_models()` because that mapping is a round-trippable DTO registry. The
  methods remain on the same fixture provider.
- Part 5 required the expected Part 2 seam connection: the pre-existing Results
  and Council workspace tabs now dispatch to Part 5 instead of placeholders.
- Part 6 required the remaining earlier-part workspace seam: Experiment Graph,
  Frontier, Failures, and Audit tabs now dispatch to Part 6 instead of later-part
  placeholders. This does not enable backend behavior.
- Part 6 exposed two correctness details during final review: approval-modal
  title handling was corrected for actual Tk interaction, and the duplicate
  fixture event ID pattern was replaced with sequence-suffixed IDs for replay and
  idempotency clarity.
- No backend functionality was inferred from the UI requirements.

## Known Limitations And Open Issues

- AlphaForge remains largely fixture-backed and is not production-ready.
- AlphaForge Parts 1–6 remain read-only UI, and no consequential backend route is
  connected — there is still no path from a click to an irreversible action. What changed
  at B8 is the *read* path: `LiveReadModelProvider` feeds the Submission Board, the result
  rows and global state from real B8 read models. Screens those read models do not cover
  are still fixtures.
- Part 3 draft edits are intentionally session-only and disappear when the UI
  process exits; there is no preregistration write backend.
- Dataset decisions, provenance, rule conflicts, template approval state, and
  knowledge availability remain fixtures and must not be treated as platform
  truth.
- Campaign states, child results, queue leases, reservation state, rate-limit
  values, and reconciliation items are fixtures. `X-Ratelimit-*` values remain
  `UNKNOWN` until the real header triple open item is resolved.
- No UI reservation, submission, retry, cancellation, reconciliation, or queue
  pause is functional. Part 4 is not a Quartermaster implementation.
- Part 5's consequential commands all remain inert, but the backends behind several of
  them now exist. B7 built the evidence store; B8 built the nine-seat council and its
  reducer, the four judges and the decision journal, the gate ladder, and the sweep
  authorisation ledger with its three capped rounds. Still absent: a judge mutation
  reachable from the UI, a deep review, and a human-review write.
- B8 built the durable Submission Board engine, the pyramid ranking, the distinct
  submission-day rule and post-submission tracking, and the Board reads from them. There
  is still no WorldQuant submit path: `APPROVE_FINAL_SUBMISSION` is inert by design, has no
  button, and produces a human checklist. No chat model execution, provider credential
  pool, policy mutation, audit store, health worker or event replay service exists — the
  Sentinel watches and cannot act. Part 6's other previews remain `BACKEND REQUIRED`.
- The Knowledge screen does not perform ingestion. Rule Book content remains
  read-only and the six open questions remain unresolved.
- The six authoritative open questions remain unresolved:
  `ace_lib.py`, a completed multisim response, the ATOM threshold conflict,
  Power Pool region/delay eligibility, real `X-Ratelimit-*` headers, and the
  first campaign bucket.
- Durable `Hypothesis`/`ResearchProgram`/`TemplateFamily` backend entities exist as of B4,
  and B8 adds the template family factory on top of them. This bullet is kept because the
  UI still does not create one: no Part 3 write path reaches them.
- B0 pre-flight is complete. Shared thresholds live in
  `core/worldquant/thresholds.py`; `core/worldquant/sdk_probe.py` safely detects
  the BRAIN Labs-only SDK without importing it at module load.
- The `simulation_path` contract field is already present from Part 7; backend
  enforcement and promotion semantics remain owned by B2.
- Crowding is still a structural per-field scalar; platform `user_count` and
  `alpha_count` scoped by `(region, delay, universe)` remain owned by B6.
- Local BrainLabs trials consume statistical budget exactly like remote ones.
  Free compute is free quota, not free statistics. Statistical accounting remains
  owned by B5/B7.
- Candidate-generation randomness remains load-bearing and is not yet seedable
  with durable candidate persistence; B6 owns the complete determinism contract.
- Existing repository work outside the AlphaForge UI track is intentionally not
  summarized here; inspect the worktree before modifying it.

## B0 Checkpoint — 2026-08-23

B0 verified all G1–G13 before making changes. Fixed G1 (shared 10% IS and 8% OS
threshold constants plus UI exposure), G2 (explicit B1 markers), G6 (both
sub-universe forms and conflict), G10 (safe BrainLabs detector), and G11 (the
statistical-budget warning). G4 and G5 remain explicitly marked for B3; G8 and G9
for B6; G12 for B1; G3 was already correct from Part 7; G7 was already correct;
G13 is deferred because unrelated pre-existing whitespace remains in the dirty
worktree. Exact evidence is in `docs/backend/B0_RESULTS.md`.

Files changed for B0:

- `core/worldquant/__init__.py`
- `core/worldquant/thresholds.py`
- `core/worldquant/sdk_probe.py`
- `core/simulation_counter.py`
- `core/slot_manager.py`
- `core/credential_manager.py`
- `core/template_generator.py`
- `gui/components/workflow_steps/step6_mining_modules/mining_engine.py`
- `gui/alphaforge_ui/contracts.py`
- `gui/alphaforge_ui/fixtures.py`
- `gui/alphaforge_ui/part6.py`
- `tests/test_b0_gap_closure.py`
- `docs/backend/B0_RESULTS.md`
- `docs/development_state.md`

Verification: focused B0/Part 6/7 tests `23 passed`; full regression `589 passed,
5 warnings`; compilation passed; scoped B0 diff check passed. No WorldQuant API
call, credential, or `.env` change was made. A top-level `gui` import used by
Legacy Workflow exposed an import-mode seam for the new threshold module; the
fixture now has a package/top-level fallback, preserving both launch modes.

## Exact Next Task at B0 acceptance — SUPERSEDED

**Historical.** This was the next task recorded when B0 was accepted. B1 has since
been implemented and audited. The current next task is B2 — see the B0/B1 Audit
Checkpoint at the end of this file. Retained for the dependency ordering only.

The UI implementation plan Parts 1–6 is complete. The next work must not add
another UI part. Read the authoritative Foundation/Architecture roadmap and
implement the first backend stage only, in dependency order:

1. ~~B1 only: capability profile, response-header quota facts, and the documented
   authentication interaction state.~~ **Done and audited.**
2. After B1 acceptance: Quartermaster with atomic reservation/reconciliation semantics.
   **B3 — not next; B2 comes first.**
3. Durable entities and queue/leases.
4. Statistical preregistration/budget wiring.

Before changing the UI, replace fixture read models incrementally with typed
control-plane adapters and preserve every Part 1–6 acceptance invariant. Keep
all real submission, approval, policy, provider, and audit actions behind their
documented backend contracts.

## Part 7 Final UI Revision — 2026-08-22

Current stage: final UI revision complete; backend/Foundation work has not started.

Completed Part 7 in place over Parts 1–6:

- Added `NOT_EVALUATED`, simulation `WARNING`, `AUTH INTERACTION REQUIRED`, split simulation/submission quota contracts, four submission buckets, campaign path/quota-cost fields, tier availability, 19 evidence record sets, and additive Part 7 DTOs.
- Replaced the Dataset Intelligence route with a truthful `_index.csv` funnel. Missing catalogue paths show `CATALOGUE NOT AVAILABLE — path not configured`; the legacy 240-row cache is never used by this route. Added lazy survivor constraints, vector reduction notes, low-coverage state, and 30%/15% usage hysteresis fixture policy.
- Added the nine-step ordered Submission Board ladder with graded 0.75x/0.85x/1.0x display, conditional-gate notes, remedies, RankSharpe/SuperUniverse backend-required rows, conflicting sub-universe formulas, and PowerPoolSelected checklist/rationale metadata. Legacy eight-check DTO compatibility remains for existing Part 6 tests; the UI renders `ladder_checks`.
- Added Alpha Portfolio and Compliance routes under the documented navigation groups. Compliance renders the local automation rule summary and the critical human-authorship restriction.
- Extended Chat read-model metadata for provider/model, latency, packet hash, fixture fallback, and inert state-changing proposals. Corrected ConsultantChat to preserve the actual `RoutingResult.model` from ProviderStack.
- Added pure Part 7 helpers and focused contract tests in `gui/alphaforge_ui/part7.py` and `tests/test_alphaforge_ui_part7.py`.

Files changed for Part 7: `gui/alphaforge_ui/contracts.py`, `components.py`, `fixtures.py`, `part2.py`, `part3.py`, `part4.py`, `part5.py`, `part6.py`, `part7.py`, `shell.py`, `__init__.py`, `core/consultant/consultant_chat.py`, `tests/test_alphaforge_ui_part7.py`, and this state file. No `.env`, credential, WorldQuant API, SQLite, or control-plane implementation was changed.

Verification for this stage: focused Parts 1–7 tests `53 passed`; full regression `585 passed, 5 warnings`; Python compilation passed; headless Tk route smoke rendered all 30 registered routes and preserved the Legacy Workflow callback; route-conformance passed. The five warnings are pre-existing PytestReturnNotNoneWarning cases.

Part 7 dependencies discovered: the existing ProviderStack/ConsultantChat seam was sufficient; only the actual routed model field needed preserving. The existing Part 6 eight-check DTO was retained as a compatibility alias while the new UI contract uses the nine-step ladder.

Known limitations: all non-chat screens remain fixture/read-model backed; the chat fixture fallback is used when no gateway is reachable; no real quota headers, dataset catalogue, RankSharpe, SuperUniverse, submission, approval, portfolio tracking, or compliance enforcement exists yet. These wait for backend/Foundation implementation.

The historical Part 7 next-task note is superseded by the B0-B8 checkpoints below. For current work, follow `docs/backend/INDEX.md`, the active B-stage checkpoint, and `docs/ARCHITECTURE.md`.

## PF-1 Pre-Foundation Capability Probe — 2026-08-22

PF-1 Q1–Q3 was attempted with the required disposable
`tests/_probe_worldquant_capability.py`; the script was deleted after execution.
The active quant environment has no importable BrainLabs SDK (`ModuleNotFoundError:
No module named 'brain'`), so no HTTP request, simulation, field query, or quota
measurement occurred. Q4 was not run and no quota was spent. Evidence and
conclusions are preserved in `docs/archive/completed_tasks/PROBE_RESULTS.md`:

- Q1 local-pipeline quota: `UNRESOLVED`; retain `quota_cost=UNKNOWN`.
- Q2 FASTEXPR string support: `PARTIAL`; documentation shows Python function and
  raw Python source paths, but runtime signatures and `language='FASTEXPR'` were
  not testable.
- Q3 field metadata population: `PARTIAL`; the documented schema includes
  turnover, user_count, alpha_count, pyramid_multiplier, themes, and server-side
  search, but account-returned values were not testable.

No Foundation or permanent code was modified for PF-1. Required next action is
to expose the actual BrainLabs SDK and authenticated session, then rerun only
Q1–Q3 with the same guardrails before changing B1, B6, or B7 capability design.

Part 7 historical references are preserved under `docs/archive/completed_tasks/`. Current authoritative references are `docs/ARCHITECTURE.md`, `docs/FOUNDATION.md`, `docs/UI_DESIGN_SPECIFICATION.md`, `docs/backend/INDEX.md`, the relevant `docs/backend/B<n>.md`, and `docs/worldquant_knowledge/compliance/automation_rules.md`.

## Authoritative References

- System and research invariants: `docs/FOUNDATION.md`, especially Parts 5,
  9–12, 15, 16, 17, and 18.
- Build ordering and stage dependencies: `docs/ARCHITECTURE.md`, especially
  Sections 2–5 and Stage 4.
- Completed backend scope and next part: use the B-stage checkpoints in this file
  and the relevant file under `docs/backend/`.
- Preregistration: `docs/UI_DESIGN_SPECIFICATION.md`, §9.
- Dataset Intelligence: `docs/UI_DESIGN_SPECIFICATION.md`, §10.
- Template Lab: `docs/UI_DESIGN_SPECIFICATION.md`, §11.
- Knowledge / WorldQuant Rules: `docs/UI_DESIGN_SPECIFICATION.md`, §28 and §44.
- Global mock/stale/accessibility/security rules:
  `docs/UI_DESIGN_SPECIFICATION.md`, §§36–42.
- Results, immutable evidence, council, contextual roles, judges, and
  governance: `docs/UI_DESIGN_SPECIFICATION.md`, §§16–21.
- Global mock/stale/accessibility/security and Part 6 approval rules:
  `docs/UI_DESIGN_SPECIFICATION.md`, §§32–43.

## B2 Checkpoint — 2026-08-23

Current stage: backend/control-plane implementation, B2 complete.

B2 implemented `docs/backend/B2.md` as types and validation only. Backend DTOs
mirror all 18 current UI read-model DTOs and add mandatory provenance, three-way
availability, simulation path/quota/promotion fields, scoped crowding, nineteen
evidence record sets, daily-PnL correlation basis, and explicit submission weight
verdicts. The existing fixture provider satisfies the backend `ReadModelProvider`
protocol by structural runtime check.

The command matrix contains the 24 commands actually listed by B2 and UI §32. Each
has a target entity, preconditions, legal states, reversibility and compliance
metadata. Validation rejects unknown commands, wrong entity types, illegal states,
missing preconditions, and prohibited AI authorship/submission actions. No command
handler or persistence was added; proposal results remain `accepted=False` previews.

The event contract contains the 34 baseline UI event names plus seven B2 additions
for 41 total. Replay is a pure fold, idempotent by event ID, and ordered per
aggregate. Eight state machines expose legal transitions, including
killed-as-new-version, frozen preregistration, reconciliation quarantine, and
terminal `NOT_EVALUATED` gates.

The AI interface exposes READ, PROPOSE, and immutable DENY classes. READ queries use
`QuerySpec` and reject SQL/code fields; proposals produce inert human-confirmation
previews; every call is audited; `describe_repository` only accepts a safe
`RepositoryDescription` and rejects arbitrary content mappings. No model, network,
WorldQuant, credential, or `.env` wiring was added.

Exact B2 files created:

- `core/contracts/__init__.py`
- `core/contracts/identifiers.py`
- `core/contracts/dtos.py`
- `core/contracts/commands.py`
- `core/contracts/events.py`
- `core/contracts/states.py`
- `core/contracts/read_models.py`
- `core/ai_interface/__init__.py`
- `core/ai_interface/tool_result.py`
- `core/ai_interface/permissions.py`
- `core/ai_interface/tools.py`
- `tests/test_contracts_dtos.py`
- `tests/test_contracts_commands.py`
- `tests/test_contracts_events.py`
- `tests/test_contracts_states.py`
- `tests/test_ai_tool_surface.py`
- `docs/backend/B2_RESULTS.md`

Exact B2 files modified:

- `gui/alphaforge_ui/contracts.py` — additive UI seam fields required by B2.
- `docs/development_state.md` — this checkpoint.

Verification:

- B2 focused tests: **36 passed**.
- B0/B1/UI compatibility tests: **59 passed**.
- Compilation: **passed** (`python -m compileall -q generation_two`).
- Full regression: **671 passed, 5 pre-existing warnings**.
- Repository-wide `git diff --check`: run after documentation update.

Spec/repository reconciliations recorded in `docs/backend/B2_RESULTS.md`: B2's
"28 commands" prose conflicts with its normative 24-command list; baseline events
are 34 rather than the prose's 35; seven named additions produce 41 total; fixture
provider method names are `research_frontier`, `pyramid_strategy`, and `audit_log`.
The fourth reconciliation as originally written was wrong: `simulation_path` was
*not* present from UI Part 7 — `git show HEAD:gui/alphaforge_ui/contracts.py` has no
occurrence of it, and B2's own diff adds `SimulationPath` plus two `simulation_path`
fields. The change is still additive-only (99 insertions, 0 deletions), so §2's
authority direction holds; only the attribution was incorrect.

Known limitations/open issues: B2 deliberately has no handlers, persistence,
durable entities, queue, Quartermaster, field funnel, simulation engine, council,
or real read-model adapter. BrainLabs local evidence remains non-promotable and
quota cost remains UNKNOWN until a later platform-backed part measures it.

## B2 Audit Checkpoint — 2026-08-23

An independent audit re-verified every B2 claim against the code. The headline
numbers held (671 passed; 19 record-set names match
`docs/worldquant_knowledge/platform/api_surface.md:47-56`; weight limits 0.10/0.08
match `core/worldquant/thresholds.py`; 53 READ / 23 PROPOSE / 15 DENY with no class
overlap; UI contract diff additive-only). The audit's substantive finding was that
the original tests were self-confirming — DTO round-trips ran backend→backend only,
so **nothing crossed the real UI↔backend seam**, which is B2's entire purpose.
Crossing it broke two authoritative DTOs and exposed a third collision.

Eleven defects were found and fixed; full table in `docs/backend/B2_RESULTS.md`
under "Post-Implementation Audit". Summary:

1. `correlation_basis` demanded exact equality, rejecting the UI's own label.
2. Optional `CrowdingRef` was constructed from the UI's empty `{}` default.
3. `record_sets` conflated two different 19-item concepts; the evidence-completeness
   sections now live in `evidence_sections` with `EVIDENCE_SECTION_NAMES`.
   **Recorded seam divergence — resolve in B8.**
4. Seven commands claimed after-states the transition tables forbade.
5. `replay()` treated `entity_version` as a sequence number and rejected legal
   histories.
6. The human-only final-submission path was unreachable by *any* actor.
7. The I7 credential denylist matched literal basenames, so `.env.staging` and
   `credential.txt.backup` — shapes that exist in this repo — passed.
8. `QuerySpec.model` was free text.
9. `propose()` discarded its audit records.
10. `stable_hash` used `default=str`, allowing silent collisions.
11. `from core.contracts import *` exported neither DTOs nor states.

Files added by the audit:

- `tests/test_contracts_seam.py` — the crossing itself: UI defaults and all 18
  fixture read models rebuilt as backend DTOs, scope preservation, record-set
  partitioning, JSON projectability, protocol arity, command↔state agreement,
  killed/frozen lineage reachability.
- `tests/test_ai_tool_surface_hardening.py` — permission-class partitioning,
  shape-based credential refusal, audited `propose`, narrow-only READ config.

Post-audit verification: B2 focused **97 passed**; UI regression **50 passed**;
`python -m compileall -q core gui tests` **passed**; full regression **732 passed,
5 pre-existing warnings** (no drop from 671); `git diff --check` **clean**. No
WorldQuant API call, credential read, or `.env` access.

Exact next task: implement **B3 only** (`docs/backend/B3.md`), after rereading the
INDEX order. Do not begin B4–B8.

## B1 Checkpoint — 2026-08-23

Current stage: backend/control-plane implementation, B1 complete.

B1 implemented the deterministic Capability Profile & Compliance Gate described by
`docs/backend/B1.md` and preserved all B0/UI/Legacy behavior. Platform facts now
live in `core/worldquant/capability_profile.py` and `thresholds.py` with citations;
simulation quota is header-authoritative and unknown until an actual
`X-Ratelimit-*` observation; submission buckets, permissions, hashed knowledge
bundles, untrusted-text handling, structural output validation, policy decisions,
coordinated backoff, and the non-retryable biometric authentication state are
implemented.

Important connections created:

- `SimulationCounter` keeps `increment_count`, `can_simulate`, and `get_status`, but
  delegates limit/remaining truth to `SimulationQuotaModel`.
- `SimulatorTester` and `TemplateGenerator.make_api_request()` capture returned
  rate-limit headers and propagate `AuthInteractionRequired` without retrying a
  `401 + Location` response.
- The legacy scheduler handles an unknown quota explicitly; it does not convert
  `None` into a fabricated platform limit. Live reservation/submission remains B3.

Exact B1 files changed are listed in `docs/backend/B1_RESULTS.md`. New focused
tests cover the 48 B1 acceptance areas in grouped form. Verification completed:
35 B1 tests passed, 57 relevant B0/UI/Legacy/simulator tests passed, compilation
passed, scoped B1 diff check passed, and the full suite passed with `624 passed,
5 pre-existing warnings`. No credentials, `.env`, or WorldQuant API call was used.

Known limitations remain intentionally deferred: Quartermaster atomic
reservation/reconciliation and the single WorldQuant submission path (B3),
durable entities/queue/lessons (B4), statistical governance (B5), field funnel
(B6), simulation/multisim engine (B7), and council/gates/integration (B8).

Exact next task: implement `docs/backend/B2.md` only, after rereading the INDEX
order and inspecting the repository. Preserve B0 and B1; do not begin B3–B8.

## B0/B1 Audit Checkpoint — 2026-08-23

Current stage: backend/control-plane implementation. B0 and B1 are complete **and
audited**. B2 has not started.

An independent audit re-verified every B0 and B1 claim against the code before B2.
All B0 gap statuses hold; B1's platform facts, threshold values, verbatim ladder
remedies, and biometric handling hold. Seven defects were fixed. Full detail and
citations are in `docs/backend/B1_RESULTS.md` under "B0/B1 Audit and Corrections";
the corrections summarised:

- **C1** Header capture never reached the quota the counter reported.
  `SimulationCounter` built a private quota model while every capture site wrote to
  `GLOBAL_RATE_LIMIT_STORE`, so `can_simulate()` was permanently `False` in
  production. `SimulationQuotaModel(store=...)` now adopts process-wide
  observations. Fail-closed-until-observed is preserved.
- **C2** A partial header observation (reset-only) erased a known limit/remaining.
  Absent fields now inherit the previous snapshot.
- **C3** `Reservation` lacked `.allowed`, which `Refusal` had. B3 would have crashed
  on the success branch.
- **C4** `no_limit_probing` had an operator-precedence bug: it refused legitimate B6
  work and allowed real probing. Refusal now needs a limit subject **and** an
  empirical method.
- **C5** `documented_endpoints_only` refused `/data-fields`, `/data-sets`,
  `/operators`, and `/authentication/persona` — i.e. B6's own mandated paths. Three
  named tiers now: `DOCUMENTED`, `OBSERVED_WORKING` (`api_surface.md:96`), refused.
- **C6** `MULTI_SIMULATION` was never asserted at startup despite B1 §6.
  `check_multi_simulation_at_startup()` now runs from `setup_auth()` and degrades
  loudly instead of silently.
- **C7** B1 §4.1's `counts_every_child` / `counts_duplicates` /
  `counts_only_successful` / reset semantics were missing. B3 needs
  `COUNTS_ONLY_SUCCESSFUL` for release-on-pre-acceptance-failure.

Two latent crash sites were fixed while wiring C1: `mining_coordinator.py` compared
an unknown (`None`) quota to an int, and `step6_mining.py` rendered `None` into the
quota label instead of `UNKNOWN`.

B0 G13 is now `FIXED` rather than `DEFERRED`. The remaining `git diff --check`
whitespace was in `generation_two/BUILD.md`, which this project rewrote itself — it
was not "unrelated pre-existing" as originally reported. `git diff --check` is now
clean repository-wide.

Verification: B1 focused **46 passed** (35 before, +11 new); B0/UI/Legacy/scheduler
compatibility **33 passed**; full regression **635 passed, 5 pre-existing warnings**;
compilation passed. No credential, `.env`, or WorldQuant API call was involved.

Still deferred by design, unchanged: Quartermaster atomic
reservation/reconciliation and the single submission path (B3), durable
entities/queue/lessons (B4), statistical governance (B5), field funnel (B6),
simulation/multisim engine (B7), council/gates/Sentinel/AI interface (B8).
`CoordinatedBackoff`, the knowledge bundle, untrusted-text wrapping, and the output
validators remain caller-free on purpose — they are library surfaces B2/B6/B8 consume.

Exact next task: implement `docs/backend/B2.md` only — typed contracts, read models,
command validation, event replay, and the typed AI tool surface. Preserve B0 and B1;
do not begin B3–B8.

## Post-B2 Launch/Auth Correction — 2026-08-23

The B2-complete repository had one usability seam: `gui/run_gui.py` always entered
the legacy authenticated `CyberpunkGUI` path, so users could not inspect the
fixture-backed AlphaForge shell without WorldQuant credentials. The live auth path
also swallowed `AuthInteractionRequired` as a generic validation failure.

Implemented fixes:

- `gui/run_gui.py` — added explicit `--fixture`/`--demo` mode. It disables credential
  discovery, generator setup, and all WorldQuant calls while exposing the complete
  AlphaForge UI over its existing fixture provider.
- `gui/main_window.py` — added fixture-mode construction and Persona browser handoff.
  The exact challenge URL is opened in a new browser tab and shown to the user.
- `core/credential_manager.py` — preserves the original Persona inquiry/session and
  confirms it once through `/authentication/persona`; it no longer starts a new
  `/authentication` challenge after browser verification. The B1 marker
  `AUTH_INTERACTION_REQUIRED` remains intact.
- `tests/test_gui_auth_boundary.py` — verifies fixture launch intent, Persona state
  propagation, and same-session inquiry confirmation.

Verification after this correction:

- Auth/fixture focused tests: **14 passed**.
- Full regression: **735 passed, 5 pre-existing warnings**.
- `python -m compileall -q generation_two`: passed.
- `xvfb-run` fixture UI smoke: passed; AlphaForge shell initializes with the
  `MOCK DATA — NOT CONNECTED TO CONTROL PLANE` marker and no credentials.
- `git diff --check`: clean.

How to inspect the UI without credentials:

```bash
cd /home/ratan/Documents/Projects/worldquant-miner/generation_two
python gui/run_gui.py --fixture
```

Live authenticated mode remains:

```bash
cd /home/ratan/Documents/Projects/worldquant-miner/generation_two
python gui/run_gui.py credential.txt
```

No credential file, `.env`, or WorldQuant API response was read by the fixture
smoke. B3 remains the exact next backend task; this correction did not begin B3.

## B3 Checkpoint — 2026-08-23

B3 (the Quartermaster) is complete and verified. Full results, including the
acceptance-evidence table and the file inventory, are in
`docs/backend/B3_RESULTS.md`. This checkpoint records only what a restarting agent
needs.

### What now exists

`core/quartermaster/` is the sole owner of everything irreversible that touches
WorldQuant — slots, quota, submission identity, idempotency:

- `schema.py` — `qm_slots`, `qm_reservations`, `qm_simulation_hash_cache`,
  `qm_attempt_ledger`, created by an idempotent `migrate()`.
- `reservation_store.py` — the only writer of slot state. Every claim and every
  release runs inside one `BEGIN IMMEDIATE` transaction.
- `quartermaster.py` — `reserve()` / `submit()` / `complete()` / `release()` /
  `capacity()` / `reconcile()` / `quartermaster_dto()`.
- `reconciler.py` — startup and periodic recovery. It has no submit path at all;
  `Reconciler.submit()` raises `ResubmissionAttempted` and `_poll()` can only `GET`.
- `capacity_ledger.py` — header-authoritative quota. It holds no local counter, so a
  crash cannot desynchronize it from the platform.
- `idempotency.py`, `universe_limits.py`, `submission_buckets.py`, `errors.py`.
- `core/compliance/backoff.py` — `CoordinatedBackoff`, process-global and jittered.

The live quota-burn bug is gone: `mining_engine.py` no longer increments a counter
before checking capacity. `increment_count()` has **zero callers repo-wide** and
`tests/test_b0_gap_closure.py` fails if one reappears.

### Rules a future agent must not break

1. **Nothing reaches WorldQuant except through the Quartermaster** (invariant I2).
   Do not add a direct `requests` call to `/simulations` anywhere.
2. **A refusal costs nothing.** Quota is spent only against a request the platform
   accepted. 4xx releases slots *and* quota; 201 releases neither; 5xx and timeouts
   release *nothing* and set `UNKNOWN_EXTERNAL_STATE`.
3. **`remaining() is None` refuses.** Never assume 5000, and never reintroduce a local
   simulation counter as an authorization input.
4. **The reconciler never resubmits, on any branch.** Quarantine is a real outcome: a
   `QUARANTINED` row keeps its slot until a human resolves it, and every pass must keep
   surfacing it.
5. **UNKNOWN is not a number.** `UNIVERSE_CONCURRENCY` leaves MINVOL1M and
   ILLIQUID_MINVOL1M as `None`, rendered `"UNKNOWN"`. B3 §15 forbids limit probing, so
   these values may only narrow by observation.
6. **`SlotManager` and `SimulationCounter` keep their public method names.** That
   compatibility is what let B3 land without rewriting the GUI. Route new work through
   the Quartermaster; do not extend the legacy in-memory `SlotManager` path, which
   still has the FOUNDATION.md Part 4.2 race and survives only for callers that have no
   Quartermaster.

### Divergences resolved during B3

Six near-misses were found on a second pass and fixed: `idle_slots()` ignored its
`universe` argument; `request_digest` was byte-identical to `batch_hash`, so B3 §4's
comparison field carried no information; `CapacityLedger` carried dead in-memory
accounting that a crash would lose; `reserved_parents` was hardcoded to `0`; the
reconciler only set a report flag instead of raising `HumanReviewRequired`; and
`human_review_required` was set by any young `RESERVED` row while `QUARANTINED` rows
were excluded from `rows_nonterminal()` despite holding slots. Details in
`docs/backend/B3_RESULTS.md`.

### Verification at B3 acceptance

- Full regression: **782 passed, 0 failed** (5 pre-existing warnings).
- B3 focused (`-k quartermaster`): **50 passed**.
- B0/B1/B2 + UI compatibility, 15 files: **133 passed**.
- Scheduling and pipeline: **22 passed**.
- `python -m compileall -q core gui tests`: passed. `git diff --check`: clean.
- No credential file, `.env`, or live WorldQuant call was used. Every test drives a
  stubbed session (B3 §14), including the crash, `Retry-After`, and credential-leak
  tests.

### B3 hardening addendum — 2026-08-24

An additional adversarial pass fixed all known review findings (`C1`, `C2`, `H1`,
`H2`, `M1`, `M2`, `M3`, and valid `L1`–`L5`) and found three more B3 defects:

1. accepted-submission timestamp mismatch could double-subtract quota,
2. `record_simulation_result()` had non-atomic writes,
3. UNKNOWN→200 reconcile could leak slot/pending cache state.

All three are fixed and pinned with regression tests:

- `tests/test_quartermaster_completion.py::test_record_simulation_result_is_atomic_on_failure`
- `tests/test_quartermaster_reconciler.py::test_unknown_progress_200_releases_slot_and_pending_cache`

Production fallback hardening also now fails closed if internal Quartermaster creation
fails in `EnhancedTemplateGeneratorV3`, so Step 5 cannot silently drop to legacy submit
behavior through that path.

### Known nits, recorded not fixed

The `qm_*` tables live inside `generation_two_backtests.db` alongside legacy tables,
and `step5_simulation.py` constructs `SlotManager(max_slots=8)` while the
Quartermaster's project parent ceiling is 6. Neither is a correctness bug — the
Quartermaster refuses past its own ceiling regardless — but the two numbers should
agree at one source.

### Exact next task at B3 acceptance

Implement `docs/backend/B4.md` only. Read `docs/backend/INDEX.md` first. Preserve
B0–B3 behaviour; do not begin B5–B8. B0.5 remains untouched and independently
parallelizable.
