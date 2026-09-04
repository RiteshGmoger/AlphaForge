# Doc/code reconciliation

Every place an authoritative document under `docs/` names something the code does not have,
with what the code has instead and why. Phase 1's instruction was to **record** each
discrepancy, not to quietly edit the document until it agreed with the code: the documents are
evidence of what was specified, and a specification edited to match the implementation stops
being able to tell you the implementation is wrong.

Nothing here is a claim about live WorldQuant behaviour. Every figure below was measured
against this repository.

## How the list was produced

```bash
python scripts/doc_code_audit.py          # RESULT + a finding per line, evidence JSON written
```

`scripts/doc_code_audit.py` reads 45 documents, extracts every backticked token that *looks
like* a reference to this repository — a path, a `CONSTANT`, a `Class.member`, a `call()`, a
`prefix_table` — and resolves it against the code's AST plus every string literal in `core/`,
`gui/`, `scripts/` and `tests/`. Last run:

| | |
|---|---|
| documents audited | 45 |
| claims resolved | 3,977 |
| unresolved, counted | 127 |
| unresolved, forward-looking (not counted) | 65 |
| documents that failed to parse | 0 |

`MAX_UNRESOLVED` in that script is a **ceiling that only comes down**. It is `0`, so the script
exits non-zero today; that is deliberate and is the reason this document exists. The two
forward-looking documents (`docs/FOUNDATION.md`, `docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md`)
say in their own status lines that they precede the code, so their unresolved names are
vocabulary declared for unbuilt work; they stay audited and are reported separately.

### What the instrument cannot tell you

A name that resolves is a name that **exists somewhere**, not a name that means what the
document says. Three of B7 §11's rows are the clearest example: `QUOTA_EXHAUSTED` resolves
against `core/model_chain.py:112`, an LLM **provider fault code**, and `RESERVATION_REFUSED`
against `core/simulation/jobs.py:123`, a **job status**. Neither is an event, which is what the
document claims. `SUPERSEDED` and `UNKNOWN` in the UI specification's preregistration state list
resolve the same accidental way, against unrelated enums. F4's `REPLAY_MISMATCH` is the same trick
in reverse — it resolves as an error `code` at `core/readmodels/errors.py:90`, which is why an
audit that counted it as fine and a results document that calls it a registered event can both be
wrong about the same word. So the 127 is a **floor** on the real divergence count, and the tables
below say which side of that line each row sits on.

## Classification

Every finding is one of eight kinds. The kind decides the action, and for six of the eight the
correct action is *record it and change nothing*.

| | Kind | Meaning | Action |
|---|---|---|---|
| **A** | reconciled at the divergence | a comment in the code already states the spec name and why the code differs | none; verify the comment is still true |
| **B** | transliteration | the same concept, spelled in a different case convention | record; renaming either side breaks greps |
| **C** | undocumented rename | the code chose a different word and no results document said so | record here; a rename is cheap to document and expensive to guess |
| **D** | folded into another surface | the state exists, carried as a field, a row, or a return value rather than its own event | record; the doc's shape is not the only correct one |
| **E** | genuinely absent | nothing implements it | record; **implementing it is a scope decision, not a tidy-up** |
| **F** | missing artefact | a document names a file that is not in the tree | record; some are fixtures never checked in, some are deleted probes |
| **G** | forward-looking vocabulary | declared in a document that says it precedes the code | not counted against the ceiling |
| **H** | audit noise | the token was never a reference to this repository | fix the instrument, not the document |

## F1 — §11 EVENTS CONSUMED names events that no registry has (class C/D/E)

The largest single class, and the one with an operational cost. B6, B7 and B8 each have a §11
table listing the events they react to from *other* parts, in SCREAMING_SNAKE. Nine of those
names are in no event registry at all, under any spelling:

| Named in §11 | Source claimed | In `ALL_EVENT_TYPES`? | What the code has | Class |
|---|---|---|---|---|
| `PREREG_FROZEN` | B5 | no | `PreregistrationFrozen` | B |
| `PREREG_FORKED` | B5 | no | `PreregistrationForked` | B |
| `BUDGET_REFUSED` | B5 | no | `BudgetRefused` | B |
| `BUDGET_RESERVED` | B5 | no | `BudgetReserved` (in `NEW_EVENT_TYPES`, not `B5_EVENT_TYPES`) | B |
| `RATE_LIMIT_OBSERVED` | B2 | no | rows in `qm_rate_limit_observations`; no event | D |
| `SESSION_EXPIRED` | B2 | no | nothing; `AUTH_REQUIRED` is the nearest | E |
| `JOB_CANCEL_REQUESTED` | B4 | no | `jobs.cancel_requested` flag, polled by `cancel_if_requested()` | D |
| `JOB_LEASE_EXPIRED` | B4 | no | a reclaim `UPDATE` at `job_store.py:193` that returns the job to `QUEUED` and writes no record of having done so | D/E |
| `DATASET_DECOMMISSIONED` | B6/manual | no | nothing; `DatasetCategoryThrottled` is a different fact | E |
| `FAMILY_DISCOUNT_APPLIED` | B5 | no | `FamilyHistorian.adjust()` return value, unpersisted (see F5) | D |
| `SLOT_RESERVED` / `SLOT_RELEASED` | B3 | no | `qm_slots.state` transitions; no event | D |
| `JOB_STATE_CHANGED` | B4 | no | the `jobs.state` column; no event | D |
| `MISTAKE_RECORDED` | B4 | no | `AgentMistakeRecorded` | B |
| `PACKET_SEALED` | B7 | no | `PACKET_BUILT` | C |
| `UNKNOWN_EXTERNAL_STATE_ENTERED` | B7 | no | `SUBMISSION_UNKNOWN`, `LIFECYCLE_STATE_UNKNOWN` | C |
| `RECORD_SET_UNAVAILABLE` | B7 | no | nothing; the gate reaches `NOT_EVALUATED` by another route | D |
| `FIELD_CATEGORY_DISABLED` | B6 | no | `fld_category_usage_transition` rows | D |
| `PYRAMID_MULTIPLIER_READ` | B6 | no | `PYRAMID_SCORED` carries the read | D |

Why it matters, concretely: a §11 row is a **contract between two parts**, and a reader
implementing the consuming side greps for the name in the table. Nine of these greps return
nothing, and four more return a name that means something else. Nobody can currently write a
subscriber from §11 alone.

Not fixed here. Rewriting nine rows in three specifications is a documentation change to
authoritative evidence, and the right form of it (rename the doc to match the code, rename the
code to match the doc, or add a translation table) is a call for a human.

## F2 — B5 §10 is transliterated; B6 and B7 §10 are exact (class B)

`core/contracts/events.py` states the rule in its own comment: the SCREAMING_SNAKE spelling is
kept because "the name in an event row is the name a human greps for … and silently translating
it here would break that link". B6 and B7 obeyed it — every name in their §10 EVENTS EMITTED
tables is registered under exactly the declared spelling, with extra operational names beside
them, which is what `B6_OPERATIONAL_EVENT_TYPES` and `B7_OPERATIONAL_EVENT_TYPES` are for.

B5 did the thing that comment forbids. Sixteen of its seventeen §10 names exist as concepts and
none of them under the declared spelling:

| `B5_EXPANDED.md` §10 | `B5_EVENT_TYPES` |
|---|---|
| `PREREGISTRATION_DRAFTED` | `PreregistrationDrafted` |
| `PREREGISTRATION_FROZEN` | `PreregistrationFrozen` |
| `PREREGISTRATION_FORKED` | `PreregistrationForked` |
| `BUDGET_ALLOCATED` | `BudgetAllocated` |
| `BUDGET_CONSUMED` | `BudgetConsumed` |
| `BUDGET_RESERVATION_EXPIRED` | `BudgetReservationExpired` |
| `BUDGET_REFUSED` | `BudgetRefused` |
| `BUDGET_REAUTHORISED` | `BudgetReauthorised` |
| `CONFIRMATION_VIOLATION_BLOCKED` | `ConfirmationViolationBlocked` |
| `INTERPRETABILITY_ASSESSED` | `InterpretabilityAssessed` |
| `FAMILY_ADJUSTMENT_COMPUTED` | `FamilyAdjustmentComputed` |
| `CALIBRATION_SEEDED` | `CalibrationSeeded` |

`BUDGET_RESERVED` is the seventeenth and the only one that is not a straight transliteration:
`BudgetReserved` is registered in `NEW_EVENT_TYPES` (`core/contracts/events.py:25`) rather than
in `B5_EVENT_TYPES`, so B5's own vocabulary does not contain the event B5 emits most often.

`B5_RESULTS.md` is 103 lines and records **none** of this.

Four members of `B5_EVENT_TYPES` are not in §10 at all: `BudgetExhausted`, `BudgetStateCorrupt`,
`ProgramBudgetExhausted` and `LedgerSourcesDisagree`. The last three are §8.3 and §6.3 states
that §10 forgot to give an event, and two of them acquired their emitter in this pass (see F7).

B5's §11 EVENTS CONSUMED has the same problem as F1 — `SIMULATION_COMPLETED`,
`SIMULATION_FAILED`, `SIMULATION_PRE_ACCEPTANCE_FAILED`, `LOCAL_SCREEN_COMPLETED`,
`CANDIDATE_PRE_SCREEN_REJECTED`, `HYPOTHESIS_VERSION_CREATED` are in no registry — with one
difference that softens it: §11's own text says B5 "consumes little and depends on nothing
arriving on time", and the reactions in the table are named as *method calls*
(`record_local_screen()`, `consume()`, `record_pre_screen_rejection()`) which all exist. The
event names are how the doc describes the caller's situation, not a subscription B5 registers.
Class D, and the least urgent row in this document.

Three further B5 names resolve to nothing anywhere in `core/`, and are not §10 or §11 rows:
`WAIT_FOR_QUARTER` (§5.1), `NON_FINITE_STATISTIC` (§20) and `GOVERNANCE_RECONCILED` (§35).
Class E.

## F3 — B8 §10 renamed fifteen events without recording it (class C)

Fifteen names in `B8_EXPANDED.md` §10 are absent, and a differently-named event carries the same
fact. This is worse than F2: a transliteration is guessable, a rename is not.

| `B8_EXPANDED.md` §10 | Registered instead |
|---|---|
| `COUNCIL_STARTED` | `COUNCIL_DISPATCHED` |
| `COUNCIL_SEAT_FAILED` | `SEAT_FAILED` |
| `COUNCIL_DISAGREEMENT` | `QUORUM_DISAGREEMENT` (and `CouncilDisagreement`) |
| `COUNCIL_INCOMPLETE_EVIDENCE` | `QUORUM_INCOMPLETE_EVIDENCE` |
| `LADDER_REPORTED` | `LADDER_EVALUATED` |
| `JUDGE_DECISION_ACTED` | `JUDGE_ACTED` |
| `SWEEP_CAP_REFUSED` | `SWEEP_CAP_REACHED` |
| `SUBMISSION_DAY_COUNTED` | `SUBMISSION_DAY_RECORDED` |
| `TAG_CHECKLIST_ISSUED` | `TAG_CHECKLIST_COMPLETED` |
| `POST_SUBMISSION_TRANSITION` | `POST_SUBMISSION_TRANSITION_OBSERVED` |
| `SENTINEL_FINDING` | `SENTINEL_FINDING_RAISED` |
| `AI_TOOL_CALLED` | `AI_TOOL_ALLOWED` (and `AI_TOOL_DENIED` — the doc's one name is two facts) |
| `READ_MODEL_STALE` | `PROJECTION_STALE` |
| `READ_MODEL_UNKNOWN` | `PROJECTION_UNKNOWN` |
| `KEY_COOLED_DOWN` | `KEY_COOLDOWN_STARTED` |

`COUNCIL_SEAT_COMPLETED` and `COUNCIL_SEAT_TIMEOUT` are **not** renames — neither `SEAT_COMPLETED`
nor `SEAT_TIMEOUT` is registered, and a seat that finishes or times out leaves no event of its
own. That is class E, and it is the pair that would matter in an incident: `SEAT_FAILED` exists,
so the failure path is recorded and the slow path is not.

Also class E in B8 §10, with no name and no mechanism anywhere: `THIN_EVIDENCE`,
`GATE_INSUFFICIENT_TRIALS`, `JUDGE_UNRESOLVED`, `SWEEP_DIMENSION_REFUSED`,
`PYRAMID_MULTIPLIER_UNAVAILABLE`, `AI_PROPOSAL_PREVIEWED`, `DETERMINISM_DRIFT_DETECTED`.
`DETERMINISM_DRIFT_DETECTED` is the one worth a second look: `DETERMINISM_VIOLATION` is
registered, so drift *detection* has a name; what is missing is the doc's spelling.

`B8_RESULTS.md` records exactly one of the twenty-two (line 184, `REPLAY_MISMATCH`, and it
records it as a deliberate non-registration).

## F4 — `B8_RESULTS.md:184` and the code it cites disagree about `REPLAY_MISMATCH` (class A, broken)

The one §10 divergence B8 *did* record is recorded wrongly, and this is the most instructive
finding in the document because it is what class A looks like when it decays.

`docs/backend/B8_RESULTS.md:184` says of `REPLAY_MISMATCH`: "Registered, emitted nowhere, on
purpose." `core/readmodels/contracts.py:118` — the line that row cites, give or take four lines —
says: "it is registered nowhere and emitted nowhere, on purpose." The code is right,
`REPLAY_MISMATCH` is not in `ALL_EVENT_TYPES`, and the two sentences are otherwise so similar that
one was clearly written from the other. One word apart, opposite claims.

Left as-is and recorded. Editing one word of an authoritative results document is exactly the
silent reconciliation phase 1 forbids, and the fix (which of the two is the intended contract:
register it and never emit, or never register it) decides whether `PROJECTION_EVENTS`' import-time
guard should cover a third name.

## F5 — B5 §7.1 declares ten tables; four exist (class D/E)

| §7.1 table | Exists | What holds the fact instead | Class |
|---|---|---|---|
| `gov_preregistration` | yes | — | — |
| `gov_budget_allocation` | yes | — | — |
| `gov_budget_reservation` | yes | — | — |
| `gov_reauthorisation` | yes | — | — |
| `gov_budget_consumption` | no | `gov_attempt_ledger.consumed` | D |
| `gov_local_attempt` | no | `gov_attempt_ledger` via `record_local_screen()` | D |
| `gov_prescreen_rejection` | no | `gov_attempt_ledger` via `record_pre_screen_rejection()` | D |
| `gov_interpretability_verdict` | no | nothing — the verdict is computed per call | E |
| `gov_family_adjustment` | no | nothing — `FamilyHistorian.adjust()` returns and forgets | E |
| `gov_calibration_prior` | no | nothing — `seed_calibration()` returns and forgets | E |

The code also creates three tables §7.1 does not name: `gov_attempt_ledger`, `gov_audit_event`
and `gov_budget_program`.

The three collapsed into `gov_attempt_ledger` are a **better** design than the doc's, and the
code should not be changed to match: one append-only ledger with an `outcome` column cannot
disagree with itself about a family's trial count, whereas three tables summed at read time can,
and a trial count that depends on which table you asked is the failure B5 exists to prevent.

The three class-E rows are a different matter and two of them are real:

- **`gov_family_adjustment`.** §3.1 says this table is "**never updated in place**", i.e. an
  append-only audit trail of every best-of-N discount. There is none. `FamilyHistorian` is pure
  computation, so the discount a gate decision used yesterday is not recorded anywhere and cannot
  be re-read — only recomputed, against a ledger that has since grown. Two runs can legitimately
  disagree and nothing will show why.
- **`gov_calibration_prior`.** Same shape: `seed_calibration()` derives a prior from
  `5.md` and returns it. §7.1 wanted `UNIQUE(source_sha256, method)` — a record of *which* source
  bytes produced the prior a decision used. Absent.
- **`gov_interpretability_verdict`.** Absent, and here the doc contradicts itself rather than the
  code: §3.1 declares `experiment_statistician.py` "**pure**", "may NOT perform I/O", so a table
  it writes could never have existed. The code followed §3.1.

§7.4 additionally requires "Record the applied version in a `gov_schema_version` row; refuse to
run against a database whose version is *higher* than the code's". There is no
`gov_schema_version` table in `core/governance/` — B6 has `fld_schema_version`, so the pattern
exists in the repository and B5 does not use it. **This one has teeth**: a downgrade would
"silently ignore columns that carry gate decisions", which is §7.4's own stated reason.

## F6 — B5 §3.2's three "additional files" were never created (class D/E)

| §3.2 path | Failure mode it was to close | Reality | Class |
|---|---|---|---|
| `core/governance/budget_store.py` | F-01 reservation lost on crash | the migrations, triggers and `BEGIN IMMEDIATE` all live *inside* `budget_reservation.py` | D |
| `core/governance/reauthorisation.py` | F-07 silent budget inflation | `BudgetGate.reauthorize()` plus the `gov_reauthorisation` table, same file | D |
| `core/governance/fork_guard.py` | F-04 two hash implementations disagree | `rule_bundle_hash` is computed in `preregistration.py`; `fork_guard.compute_rule_bundle_hash()` does not exist | D |
| `core/governance/labels.py` | F-12 a "% chance real" reaches the UI | exists | — |
| `core/governance/errors.py` | F-09 refusals indistinguishable from bugs | exists | — |
| `core/governance/contracts.py` | circular imports | exists | — |

The first three are the same story: the behaviour is present, in one file instead of four.
`B5_RESULTS.md` lists the filenames that were actually built and does not say that three of
§3.2's were folded in, which is why the audit finds them and a reader would too.

§3.2's "Directory rule" is the part worth flagging: "Nothing outside `core/governance/` may
import `core/governance/budget_store.py` … Enforce with a test that greps the tree (§35)." With
no `budget_store.py`, that test cannot exist and the boundary it protected — the store is not
the public face — is currently held only by convention.

`fork_guard.compute_rule_bundle_hash()` deserves its own line because F-04 is *two hash
implementations disagreeing*, and the mitigation was "single source of the hash algorithm". The
single source exists (`preregistration.py`), so F-04 is closed; only the filename is fictional.

## F7 — B5 §8's state machines, and what this pass changed (class A/E)

### §8.3 family budget: three of six `reserve()` behaviours

§8.3 tables six family-budget states against what `reserve()` must do. Before this pass, all
refusals reported `reason_code="BUDGET_EXHAUSTED"` and `remedy="REQUEST_REAUTHORISATION"` because
both were `Refusal` class defaults that no call site ever set.

| §8.3 state | Required `reserve()` behaviour | Now | Class |
|---|---|---|---|
| `UNALLOCATED` | refuse, `remedy=NONE` | raises `KeyError(family_id)` — **deliberate**, see below | A |
| `ACTIVE` | grant up to `available` | grants | — |
| `EXHAUSTED` | refuse, `remedy=REQUEST_REAUTHORISATION` | `BUDGET_EXHAUSTED` + `REQUEST_REAUTHORISATION` | — |
| `REAUTHORISED` | transient → `ACTIVE` in the same transaction | `reauthorize()` does this | — |
| `CLOSED` | refuse, `remedy=FORK_FAMILY` | no family is ever closed; `Remedy.FORK_FAMILY` has no emitter | E |
| `CORRUPT` | refuse everything, `remedy=NONE` | `BUDGET_STATE_CORRUPT` + `NONE` + a `BudgetStateCorrupt` event — **added this pass** | — |

`UNALLOCATED` is a deliberate divergence, pinned by
`tests/test_governance_reason_codes.py::test_an_unregistered_family_raises_instead_of_refusing_with_no_remedy`.
Returning a `Refusal` for an unknown family would make a mistyped `family_id` indistinguishable
from a real budget state, and a caller reading `remedy=NONE` would conclude a human must
reconcile a ledger that does not exist. `KeyError` names the actual fault.

`CLOSED` / `FORK_FAMILY` is genuinely absent and stays absent: adding a terminal family state is
a research-lifecycle decision, not a gap to fill while passing. The member is kept in the enum
and its absence is pinned by `test_fork_family_is_defined_and_has_no_emitter`.

`PROGRAM_BUDGET_EXHAUSTED` is a code §8.3 does **not** have, added this pass. §8.3 is a *family*
state machine and the program ceiling is orthogonal to it: a family can be `ACTIVE` with every
trial it was allocated still available and still be refused, because a sibling family spent the
program's. Reported as plain `BUDGET_EXHAUSTED` this sent an operator to re-authorise the family
that was not the constraint — they raise the wrong ceiling and are refused again.

### §8.1 preregistration: the database writes a state the enum does not have

| Source | States |
|---|---|
| `B5_EXPANDED.md` §8.1 | `DRAFT`, `FROZEN`, `SUPERSEDED`, `ABANDONED` |
| `docs/UI_DESIGN_SPECIFICATION.md:596` | `DRAFT`, `VALIDATING`, `FROZEN`, `SUPERSEDED`, `INVALID`, `UNKNOWN` |
| `core/contracts/states.py:27` `PreregistrationState` | `DRAFT`, `FROZEN` |
| `core/contracts/states.py:112` `TRANSITIONS["preregistration"]` | `DRAFT → FROZEN`; `FROZEN → ()` |
| written to `gov_preregistration.state` | `DRAFT`, `FROZEN`, **`SUPERSEDED`** |

`PreregistrationStore.fork()` (`core/governance/preregistration.py:315`) executes
`UPDATE gov_preregistration SET state='SUPERSEDED'` on the parent. So `SUPERSEDED` is a state this
system genuinely persists, and it is in neither the enum that names legal states nor the table
that names legal edges. `PreregistrationState("SUPERSEDED")` raises `ValueError`.

Inert today, and worth saying why rather than leaving it as a scare: nothing reads a
preregistration state back through the enum. `STATE_ENUMS["preregistration"]` appears only in
`tests/test_contracts_seam.py` and `tests/test_contracts_states.py`, and `can_transition` is
called for the `hypothesis` machine only. The cost is latent — the first read model or command
validator that resolves a preregistration state through `STATE_ENUMS` will raise on every forked
family, and forking is the operation B5 exists to make possible.

Also note what this does to §8.1's stated test: "Test 48 enumerates every ordered pair of states
and asserts exactly the four legal edges above." With two enum members there are four ordered
pairs and one legal edge, so whatever `test_frozen_preregistration_is_unreachable_from_itself`
checks — and it is a real check, that `FROZEN` is terminal — it is not §8.1's test 48.

`ABANDONED` is absent entirely, in the enum and in the database. Class E. Which of the three
lists is the contract is a **human decision**: the UI's `VALIDATING`/`INVALID` are screen states
that may not belong in a durable enum at all, while `SUPERSEDED` is already being written and
`ABANDONED` closes a real hole (a draft that is walked away from stays `DRAFT` forever).

## F8 — §6.3 declares ten interpretability reasons; `evaluate` can determine six (class E)

`B5_EXPANDED.md` §6.3 requires each refusal condition to produce "a **distinct enum reason**".
Before this pass there were no enum reasons at all — `ExperimentStatistician.evaluate` returned
English sentences. `core/governance/reason_codes.py` now defines all ten and
`InterpretabilityVerdict.reason_codes` carries them beside the unchanged `reasons`.

Four are defined and deliberately never emitted, because each needs something this repository does
not compute:

| Code | What it needs | Why it is not invented here |
|---|---|---|
| `DSR_MINIMUM_UNCONFIGURED` | a configured deflated-Sharpe minimum | §1.4's whole point is that "unknown" is not "passed"; nothing in `core/` configures the minimum, so firing this would fail *every* family |
| `PBO_MINIMUM_UNKNOWN` | a configured PBO threshold | same |
| `ALPHA_UNCONFIGURED` | a per-trial α on the family | α lives in the preregistration's frozen fields; whether an absent α is a refusal or a default is a research-policy call |
| `LEDGER_SOURCES_DISAGREE` | a cross-source comparison | `AttemptLedger.count` resolves the two sources by de-duplicating in favour of the governance rows, so a disagreement is currently *repaired* rather than detected |

Pinned by
`tests/test_governance_reason_codes.py::test_four_declared_reasons_are_defined_and_deliberately_never_emitted`,
which is an absence test on purpose: the day one of these is implemented, it fails and says so.

`LEDGER_SOURCES_DISAGREE` is the one with a live cost, and it connects to F9.

## F9 — the B3 → B5 attempt import has no budget check (class E, found this pass)

Not a doc/code divergence — a defect found while building the fixture for §8.3's `CORRUPT` state,
recorded here because it is why that state is reachable at all.

`BudgetGate.record_attempt` refuses past a family's allocation: it raises `BudgetExhausted`, so B5
cannot overspend itself. `BudgetGate._sync_quartermaster_attempts`
(`core/governance/budget_reservation.py:617`) imports B3's `qm_attempt_ledger` rows into
`gov_attempt_ledger` with `consumed=1` and **no budget check of any kind**, from inside both
`state()` and `_reserve_locked()`. B3 reserves against platform quota, not against B5's
statistical allocation, so when the two disagree the import wins silently and the family's
remainder goes negative.

That is the correct direction for the *evidence* — an attempt that happened must be counted, and
dropping it would fabricate a lower trial count, which is the one thing B5 must never do. What is
missing is that nothing announces it. Before this pass the resulting refusal advised
`REQUEST_REAUTHORISATION`, so the operator's fix was to grant more budget on top of a ledger that
disagreed with its own allocation, and the disagreement survived to be rediscovered at the new
ceiling. It now reports `BUDGET_STATE_CORRUPT` / `remedy=NONE` and writes a `BudgetStateCorrupt`
event, which is §8.3's answer.

Still open, and left open deliberately: the corruption is detected on the **next read**, not when
it is created. Emitting from inside the import would time-stamp the event at read time rather than
at overspend time, which is a worse record than the ledger rows themselves already are. The real
fix is `LEDGER_SOURCES_DISAGREE` from F8 — a comparison that reports the disagreement instead of
resolving it — and that is a research-policy change.

## F10 — missing artefacts (class F)

Files named in a document that are not in the tree. None is load-bearing; the list exists so a
reader stops looking.

| Path | Named by | Note |
|---|---|---|
| `tests/fixtures/defender_hashes.json` | `B5_EXPANDED.md:124`, §3.2 | the byte-hash baseline exists as `FROZEN_DIGEST` in `scripts/b8_review_gate.py`, not as a fixture |
| `tests/fixtures/five_md_expected.json` | `B5_EXPANDED.md:168` | 57 expected parse results, never checked in; `tests/test_calibration_seed.py` asserts against inline values |
| `tests/fixtures/catalogue_snapshot_small.json` | `B6_EXPANDED.md:164` | fixtures are built in-test |
| `tests/fixtures/paired_vectors_expected.json` | `B6_EXPANDED.md:166` | same |
| `BUILD.md` | `B0_RESULTS.md:125`, `B1_RESULTS.md:186`, `development_state.md:1103,1517` | never existed under `generation_two/`; `docs/backend/INDEX.md` is the entry point |
| `ace_lib.py` | `ARCHITECTURE.md:462`, `UI_DESIGN_SPECIFICATION.md:1541`, `development_state.md:1177` | WorldQuant's own helper library, not vendored — arguably class H |
| `project_tree.txt` | `ARCHITECTURE.md:444` | a generated listing, not checked in |
| `_probe_b4.py` | `B4_RESULTS.md:75` | a probe script, deleted after use |
| `tests/_probe_worldquant_capability.py` | `development_state.md:1279` | same |
| `tests/test_entities_store.py`, `tests/test_entity_lifecycle.py`, `tests/test_lessons_ledger.py` | `B4.md:78,81` | B4's tests were built under different names |

## F11 — stale names for behaviour that is fully present (class C)

| Document says | Code has | Note |
|---|---|---|
| `Funnel._resolve_prereg` (`B6_ADVERSARIAL_PASS.md:118`) | `Funnel._config_for` (`core/fields/funnel.py:504`) | the *behaviour* the paragraph describes is present line for line, and `_config_for`'s docstring cites the same §35.1 finding |
| `compile_rules()` (`B6_EXPANDED.md:305`) | no such function | class E |
| `brain.simulate()` (`B7.md:357`) | no such call | B7 submits through the Quartermaster; class E or H |
| `to_row()` (`B5_EXPANDED.md:275`) | nowhere in `core/` | §6 requires every data model to have one; every B5 dataclass instead has `to_dict()` or is read back through `_from_row` |
| `reauthorise()` (`B5_EXPANDED.md:1112`) | `BudgetGate.reauthorize()` | spelling; the doc is British throughout and the method is not |
| `assess()` (`B5_EXPANDED.md:1114`) | `ExperimentStatistician.evaluate()` | class C |
| `fld_funnel_survivor` (`B6_EXPANDED.md:808`) | `fld_funnel_run` + `fld_funnel_stage` | survivors are stage rows; class D |

## F12 — the confirmation-axis policy is implemented twice (class D)

`core/governance/confirmation_firewall.py` defines B5's `ConfirmationFirewall.FIELDS` with
`forbidden_sweep_axes` and `assert_sweep_axes_allowed`, and **neither helper has a caller**.
`core/sweep/contracts.py:92` independently defines B8's

```python
NEVER_SWEEPABLE: frozenset[str] = frozenset(
    {"testperiod", "startdate", "enddate", "insampleperiod", "outofsampleperiod"}
)
```

which is wider, is normalised "because the interesting attacks are spelling variants", is enforced
at `core/sweep/enumerator.py:141` *before* the `Dimension` allow-list, and is pinned by
`tests/test_b8_sweep.py:290`.

The sweep is protected — I checked this specifically, expecting a hole, and there is not one. The
finding is narrower and still real: one policy, two definitions, and the copy that B5 owns is the
dead one. A future axis added to B5's list would change nothing, which is the worst kind of
false comfort in a governance module.

## What changed in code during this pass

Everything else above is recorded, not fixed. These are the exceptions:

| Change | Why it was a fix and not a preference |
|---|---|
| `core/governance/reason_codes.py` (new) | §6.3 requires distinct enum reasons; there were none |
| `PROGRAM_BUDGET_EXHAUSTED` + `ProgramBudgetExhausted` event | a program-scoped refusal told the operator to re-authorise the wrong ceiling |
| `BUDGET_STATE_CORRUPT` + `remedy=NONE` + `BudgetStateCorrupt` event | §8.3's `CORRUPT` row; the previous advice granted budget on top of an arithmetic error |
| `InterpretabilityVerdict.reason_codes` | appended and defaulted, so the two binding council seats that read `reasons` see an unchanged field |

The English sentences are byte-identical to what they were, and `reasons` is still first in the
verdict. That was deliberate: the sentence is what a human reads and the code is what a caller
branches on, and replacing one with the other trades a real audience for a hypothetical one.

## Open questions for a human

None of these can be closed by reading more code.

1. **§11's vocabulary.** Rename nine rows in three specifications, rename the code, or publish a
   translation table? (F1)
2. **`REPLAY_MISMATCH`.** `B8_RESULTS.md:184` and `core/readmodels/contracts.py:117` contradict
   each other. Which is the contract? (F4)
3. **`gov_family_adjustment` and `gov_calibration_prior`.** Should a best-of-N discount and a
   calibration prior be append-only records, as §7.1 says, or recomputed values, as the code has
   it? This decides whether a past gate decision can be re-read or only re-derived. (F5)
4. **`gov_schema_version`.** §7.4 requires a version row and a refusal to run against a newer
   database. Absent. (F5)
5. **The preregistration state list.** Three documents, three vocabularies, and `SUPERSEDED` is
   already being written to a column whose enum does not contain it. (F7)
6. **§6.3's four unemitted codes**, of which `LEDGER_SOURCES_DISAGREE` also decides F9. (F8, F9)
7. **B5's dead confirmation-axis policy** — delete it in favour of B8's, or give it the caller it
   was written for? (F12)

## The ceiling

`MAX_UNRESOLVED = 127` in `scripts/doc_code_audit.py`. The rule for it is the rule for the three
review gates' `min_passed`, inverted: **it only ever comes down**. Every row above is a name a
reader could look for and not find; closing any of them lowers the number, and nothing in this
repository should ever raise it to make a run go green.

One thing to know before trusting a drop in that number. `tests/test_doc_code_reconciliation.py`
resolves the tables above against the live registries, and it pins the class-E absences by naming
each one — as a string. The audit indexes the string literals of every module under `tests/`, so
adding that file took the count from 127 to 113 without reconciling anything: fourteen references
started resolving against the test that asserts nothing implements them. `NON_DEFINING_MODULES` now
excludes that module's literals and the count is 127 again. This is class H, the instrument was
fixed rather than the document, and it is recorded because the next person to pin an absence by
quoting it will reproduce it exactly.
