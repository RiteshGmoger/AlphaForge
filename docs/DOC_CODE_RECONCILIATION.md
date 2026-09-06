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

`scripts/doc_code_audit.py` reads 47 documents, extracts every backticked token that *looks
like* a reference to this repository — a path, a `CONSTANT`, a `Class.member`, a `call()`, a
`prefix_table` — and resolves it against the code's AST plus every string literal in `core/`,
`gui/`, `scripts/` and `tests/`. Last run:

| | |
|---|---|
| documents audited | 47 |
| claims resolved | 4,466 |
| unresolved, counted | 127 |
| unresolved, forward-looking (not counted) | 67 |
| documents that failed to parse | 0 |

`MAX_UNRESOLVED` in that script is a **ceiling that only comes down**, and it is `127` — the
triaged baseline every row below accounts for. The two forward-looking documents
(`docs/FOUNDATION.md`, `docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md`) say in their own status
lines that they precede the code, so their unresolved names are vocabulary declared for unbuilt
work; they stay audited and are reported separately.

F1–F12 are what that instrument found. **F13–F16 are what reading the ten `B*_RESULTS.md`
documents, `AGENTS.md`, and `docs/system_architecture.md` in prose found**, and none of the four
could have been produced by a name resolver: one is about numbers, one is about the scope of a
guard, one is about who owed whom a piece of work, and one is about the tense of a sentence. That
is the evidence for the sentence below about 127 being a floor rather than a total.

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

Every finding is one of thirteen kinds. The kind decides the action, and for seven of the thirteen
the correct action is *record it and change nothing*.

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
| **I** | stated wider than enforced | the sentence claims a repository-wide guarantee; the check that holds it is scoped to a directory | record, then widen the **check** — the sentence is the one that is right |
| **J** | stale figure | a number that counts something in the code, published as prose, with nothing comparing the two | correct the number **only where it is stated in the present tense**; a dated measurement is evidence |
| **K** | stale status | a sentence says a module is unbuilt, deferred, or future, and the file exists — usually with the same document describing the implementation further down | correct the tense; the document is arguing with itself and the later half agrees with the code |
| **L** | the document's rule, unenforced | the document states a rule about the running system and the code breaks it | **fix the code**; the sentence is the requirement, and it is the only reason the defect was found |
| **M** | the code's check, unrequired | a check exists in the tree and the document that governs the agent who must run it never names it | **fix the document**; the check is right, and an unnamed check is a review that skips it and still signs off. (A class letter; the `M-n` finding prefix in `docs/REVIEW_PASSES.md` is a different series) |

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

Every row above is resolved against the `CREATE TABLE` statements in `core/` by
`tests/test_doc_code_reconciliation.py`, so this table cannot rot. Nothing does the same for a
table inventory published in a *results* document, and F13's `qm_*` row is the other half of this
same finding read from the other side: `B3_RESULTS.md:45` names four of the seven tables
`core/quartermaster/schema.py` creates. One document over-claims and one under-claims, from the
same missing check — which is why the fix is inventory-shaped rather than a corrected sentence.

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
| `_probe_b4.py` | `B4_RESULTS.md:75` | a probe script, deleted after use — and `B4_RESULTS.md:75-76` is the sentence that *says so* ("The disposable root `_probe_b4.py` was removed"), so this row is a resolver artefact, not a discrepancy: the document names the file in order to record its deletion. Kept in the table because the audit will keep reporting it |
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

The prose read added one thing to this. `B5_RESULTS.md:22` offers the dead helper as *acceptance
evidence*:

> | Confirmation cannot be shopped | `ConfirmationFirewall` freezes `testPeriod` and BrainLabs
> start/end dates and exposes forbidden sweep axes |

"Freezes `testPeriod`" is true and load-bearing — `ConfirmationFirewall.FIELDS` is what B5's
preregistration hash covers. "Exposes forbidden sweep axes" is the half with no caller, cited on an
acceptance row as though it were the thing enforcing the claim. The claim is in fact enforced, by
B8's `NEVER_SWEEPABLE`, which that document could not have cited because B8 did not exist yet. This
is what makes F12 worth acting on rather than merely recording: the duplicate is not dormant code
sitting harmlessly beside the real check, it is the citation a reviewer is pointed at.

## F13 — the counts (class J)

Twelve documents publish numbers that count something in the code. Nothing compares any of them
to the thing they count, and `scripts/doc_code_audit.py` structurally cannot: it resolves
backticked *names*, and a number is not a name. So this is the one class of divergence the
instrument is blind to by construction, which is why it is the largest finding produced by reading
in prose.

Three kinds, and only the first is a defect.

**(a) Stated in the present tense, and now false.** Each of these tells a reader what the
repository *is*, and each is wrong today.

| Where | Says | Corrected to | Why it matters |
|---|---|---|---|
| `B6_RESULTS.md:50` | "It is `4237` **now** that B7 and B8 have landed, and the gate's floor was raised with it" | 5,005 | the sentence's whole purpose is to be current |
| `B6_RESULTS.md:51` | "`python scripts/b6_review_gate.py` (baselines `62 / 344 / 4237`)" | `62 / 344 / 5005` | a claim about three constants in a named file |
| `B6_REVIEW_RUNBOOK.md:35` | "Expected baseline: `4237 passed, 5 warnings`" | 5,005 | a **runbook**: a reviewer who sees the real figure must decide whether the run or the instruction is wrong |
| `B7_RESULTS.md:92` | "It is `4237 passed, 1 skipped, 5 warnings` **now** that B8 has landed" | 5,005 | same sentence, second copy |
| `B7_RESULTS.md:93` | "the gate's `full` floor was raised from `2900` to `4237`" | 5,005 | and the next clause is the argument against its own staleness: "a floor that sits thousands of tests below the real suite reports green while most of the repository has stopped being collected" |
| `development_state.md:664` | "Current real numbers, measured this pass: `4237 passed`" | 5,005 | "current" |
| `B8_RESULTS.md:87` | "The suite has **992** functions in `tests/test_b8_*.py`, and **719** are cited by no spec row" | there are **1,008** functions; 992 is the number of distinct *names* | the numbers are right and the noun is wrong — see the note below, because this row is a trap and not a drift |
| `B3_RESULTS.md:45` | `core/quartermaster/schema.py` creates `qm_slots`, `qm_reservations`, `qm_simulation_hash_cache`, `qm_attempt_ledger` — four | **seven**: also `qm_meta`, `qm_rate_limit_observations`, `qm_submission_ledger` | the same document depends on the fifth at `:149`, so it contradicts itself rather than the code |
| `B5_RESULTS.md:62` | "`__all__` rewritten to **46** verified names" | 54 | four of the eight were added by this pass; the other four predate it |
| `B6_RESULTS.md:69` | "`register_b6_handlers` is still not wired into a runtime registrar in this repository checkout" | wired at `core/runtime/wiring.py:595` | stale in the *good* direction — the sentence names a gap a later part closed, and nothing told this document |

The floor those five rows are measured against moved *again* inside this pass: 4,996 when the eleven
rows were found, 5,005 once the checks described below were added — nine new tests, so nine more
passing — and **5,011** after F16's six. Three moves in one pass, and six more since: **5,014**, when
the distributed-systems review pass gave the Quartermaster's journal mode the three tests
`docs/REVIEW_PASSES.md` D-1 describes, **5,017** for the three that role 2's Q-1 and Q-2 added, and
**5,022** for role 3's A-1 — two new functions plus three more cases of a parametrized test, because
the deny-list it walks grew by three names — **5,025** for A-2's three, **5,036** for A-3's
eleven: one run on the rig plus ten rows of a table that pins which characters a filter may
remove from a model's expression — and **5,037** for role 4's R-1, which is one test rather than
several because the claim needs both halves of a discrimination in one place: an unreachable
platform and a drained queue, both ending with an empty shortlist and required to report different
states.

The ninth move is the largest and the last: **5,052** for role 5's fifteen — fourteen in one new
module, `tests/test_alphaforge_ui_live_provider.py`, and one in `tests/test_b8_security.py`. The
single one is a perimeter rather than a case: no module in B8 scope reads the environment, asserted
over the whole scope, because a rule of that shape is only worth having if nothing has to remember
to apply it. The fourteen exist because that role drove the shell over a *live* provider instead of
reading the adapter, and four of the thirty screens raised before they rendered anything — so eight
hold the shapes a screen subscripts and the six S-6 added hold the empty-collection branch that the
shape checks never reached (`docs/REVIEW_PASSES.md` S-1…S-6). Nine moves across two passes is the
argument for reading the floor out of the gate rather than out of a document: the paragraph above
had already miscounted its own list — "three more since" was written when there were three and grew
to six without anybody re-counting — and the number that decides whether a gate passes was never in
either sentence.

That is why the third column says
"corrected to" and not "is": these rows are the record of a completed correction, and the live
number is the one `FULL.min_passed` holds, which the check below reads out of the gate instead of
comparing a document against a literal. Correcting the five by hand was worth doing exactly once. A
number nobody checks is wrong again within one commit of somebody adding a test, and this table
proves it twice over.

Row 7 is worth its own paragraph, because it is the one I got wrong first and it is the shape of
mistake this document exists to prevent. An AST walk over `tests/test_b8_*.py` counts **1,008**
`test_` functions. The map's own guard,
`tests/test_b8_spec_cases.py::test_the_stated_counts_are_recomputed_from_the_tables`, computes
**992** — and it is not stale, it is measuring something else: `_b8_test_functions()` returns
`dict[str, set[str]]` and the count unions the *name* sets across modules, so a function name
defined in two modules counts once. Thirteen names are, all of them structural tests shared by
`tests/test_b8_ai_interface.py` and `tests/test_b8_readmodels.py`
(`test_no_clock_in_the_package`, `test_exactly_one_module_touches_the_store`, …), accounting for
exactly the 16 difference. `719` versus `735` is the same 16.

No coverage claim is inflated by this: none of the thirteen colliding names is cited by any spec
row, so `distinct test functions cited | 273` is 273 under either unit, and citations resolve
per-module (`_resolve` looks up `suite[f"{module}.py"]`) so a citation cannot be satisfied by a
same-named test in a different file. The defect is one word: a row labelled "test functions in
`tests/test_b8_*.py`" holding a count of distinct names. Corrected in the label rather than in the
number, in the map, its guard and `B8_RESULTS.md` together — the number was measured and is real,
and the next person to check it with a naive AST walk should find a document that says which unit
it used.

**(b) Traceable drift — leave it.** A number that was true when a part shipped, in a sentence that
says which part shipped it, is a record of that part. The three below read as wrong only if you
mistake a history for a status.

| Where | Says | Is now | Why the document is still right |
|---|---|---|---|
| `B2_RESULTS.md` | "24 normative commands" | `len(COMMANDS) == 27` | B2 normalised 24; B6 and B8 added three |
| `B2_RESULTS.md` | "34 baseline + 7 additions = 41 events" | `len(ALL_EVENT_TYPES) == 143` | the arithmetic is B2's own, and `BASE_EVENT_TYPES` is still 34 and `NEW_EVENT_TYPES` still 7 — the growth is in `EVENT_TYPES`, which B2 did not own |
| `B2_RESULTS.md` | "Eight transition tables" | `len(states.TRANSITIONS) == 12` | four lifecycles were added after B2 |

**(c) Dated measurements — never rewrite.** `B0_RESULTS.md`'s "Full regression: **589 passed**",
`B5_RESULTS.md:81`'s "900 passed", and `B8_RESULTS.md:136`'s `4237` inside a table with a date
column are *evidence that a run happened*. Editing one to today's figure destroys the only record
that the suite was that size then, and replaces it with a measurement nobody took. The rule this
document follows: **correct a number only where the surrounding sentence claims the present.**

### The instrument gap behind F13

The three review gates each hold the same whole-suite floor as a private constant:

| File | Constant |
|---|---|
| `scripts/b6_review_gate.py` | `FULL = GateStep(..., min_passed=5122, max_warnings=5)` |
| `scripts/b7_review_gate.py` | same |
| `scripts/b8_review_gate.py` | same |

Each gate's own test asserts its floor against a *historical* baseline with `>=`, and those three
baselines differ by design — `tests/test_b6_review_gate.py:159` allows `>= 1326`,
`tests/test_b7_review_gate.py:192` allows `>= 2900`, `tests/test_b8_review_gate.py:197` allows
`>= 4237`. Every one of the three passes if a single gate's floor is quietly dropped to its own
historical baseline, because **nothing compares the three current floors to each other**. Three
copies of one number, three tests that each check a copy against a different weaker number.

Two checks close it, in `tests/test_doc_code_reconciliation.py` rather than in any one gate's test,
because a check that lives inside one of the three things it is comparing can be defeated by
editing that thing:

- the three `FULL.min_passed` values are equal (loaded by path, so the test names the files it
  compares and cannot be satisfied by importing whichever gate is convenient);
- every place a document states the floor **as the current one** cites that same number, driven by
  an explicit list of `(path, pattern)` pairs — so a reworded sentence fails the test loudly
  instead of slipping out of its scope, which is exactly how the eleven rows above got there.

That second check is the answer to "why not just fix the numbers": the numbers were right once.
What was missing was anything that would notice when they stopped being right.

## F14 — one POST path, stated wider than it is enforced (class I)

`B7_RESULTS.md:131-134` states I2 as a property of the system:

> under B7 exactly one module may call the Quartermaster's `submit`, and under B3 exactly one
> module besides the Quartermaster itself may — `core/quartermaster/b7_boundary.py` […] If either
> count becomes two, I2 is gone.

The check that holds it is `tests/test_b7_expanded_contracts.py:250-273`, and it walks two
directory trees:

```python
b7 = dict(submit_call_sites("core/simulation"), **submit_call_sites("core/evidence"))
assert list(b7) == ["core/simulation/multisim_client.py"], b7
boundary = submit_call_sites("core/quartermaster")
assert set(boundary) - {"core/quartermaster/quartermaster.py"} == {
    "core/quartermaster/b7_boundary.py"
}, boundary
```

Both assertions are true. Neither is repository-wide, and the sentence is: `core/simulator_tester.py:488`
does `self.quartermaster.submit(reserved)` and lies outside all three scanned directories. A
repository-wide AST walk finds **three** modules that post a reservation —
`core/simulation/multisim_client.py:227`, `core/quartermaster/b7_boundary.py:135`, and that one.

The third caller is not a defect. `B3_RESULTS.md:70` declares it: the legacy
`core/simulator_tester.py` reserve→submit path is B3's own wiring, older than B7, and B7's I2 is a
claim about *B7's* packages, which is what its test measures. What is wrong is the sentence, in the
only way that matters — a reader who takes it literally believes a fourth caller would be caught,
and it would not be, anywhere except under those three directories.

Two things follow, and the first is the smaller one:

- **Widen the check, not the sentence.** A repo-wide scan is the guarantee I2 describes, and it is
  cheap. It is added here rather than to B7's contract file because it spans B3, B7 and B8 scope,
  and because a scan that lives in the part it audits gets narrowed by whoever is trying to land a
  change in that part.
- **The helper counts more than it says.** `submit_call_sites` matches any `node.func.attr ==
  "submit"`, so `executor.submit(...)` counts: `core/council/orchestrator.py:251` and
  `core/simulator_tester.py:1104` are thread-pool submits, not posts. Today B7's two directories
  happen to contain no thread pool, so the assertion is accidentally correct — the day somebody
  adds a `ThreadPoolExecutor` to `core/evidence/`, I2's test fails and nothing is wrong. The
  repo-wide check therefore classifies by receiver and pins both sets, so the two failure modes
  stay distinguishable.

## F15 — a handoff nobody caught (class E)

Two documents assign the same piece of work to B6, and two comments in the code still say B6 owns
it:

| Where | What it says |
|---|---|
| `docs/backend/B0_RESULTS.md:81-88` | "## G9 — determinism / seed threading — **Status: MARKED FOR B6**. […] B0 did not remove load-bearing randomness or add a partial seed parameter because durable candidate-seed persistence is required for byte-identical regeneration. Added B6 ownership markers" |
| `docs/backend/B3_RESULTS.md:224` | "**Left for B6:** seed threading in `template_generator.py`." |
| `core/template_generator.py:866` | `# OS tests. B6 owns seed threading and durable candidate-seed persistence.` |
| `core/template_generator.py:883` | the same comment, above the second helper |

B6 closed without it. `B6_RESULTS.md` contains the string "seed" zero times, and B6's own
specification never mentions `template_generator.py`: `B6.md:355` ("Deterministic and seeded: the
same input **must** produce the same ranking"), `B6.md:520` and `B6_EXPANDED.md:584`'s
`stage6_retrieval(..., seed: int, ...)` are all about seeding *B6's field ranking*, which B6 did
deliver as a pure-given-a-seed stage. The two parts were never the same job; a marker naming a part
was read as a marker naming a delivery.

So the code is unchanged and still random: `core/template_generator.py:725` and `:730` call
`random.randint(2, 4)`, `:873` and `:890` call `random.sample(...)`, and nothing anywhere persists a
candidate seed — `candidate_seed` appears in the repository only in those two comments.

**Bounded, and this is why it is recorded rather than fixed in passing.** The unseeded generator is
reached from the legacy path only: `gui/main_window.py`, `gui/components/workflow_panel.py`,
`core/mining/mining_coordinator.py`, `core/simulator_tester.py`,
`core/enhanced_template_generator_v3.py`. `core/runtime/` does not use it —
`core/runtime/proposer.py:352` sets `PROPOSER_ROLE = "template_generator"`, which is a *provider
role name* for the LLM router and not this module. The automated pipeline this pass is completing
therefore does not depend on the missing seed, and B0's own reason for deferring still holds: adding
a `seed=` parameter without durable candidate-seed persistence buys the appearance of determinism
without byte-identical regeneration, which is the property the OS-bias and checkpoint arguments in
`B0_RESULTS.md:87-88` actually need.

What is not acceptable is the state it is in now: two ownership markers pointing at a part that
finished, so the next reader concludes the work was done. **Open question 8 below asks a human to
re-assign it or retire it.** Whichever they choose, the comments at `:866` and `:883` must stop
naming B6.

## F16 — the architecture record argues with itself in five places (class K)

`docs/system_architecture.md` is 564 lines and its own §19 ends "Update this file and
`docs/development_state.md` whenever architecture changes." It carried five sentences saying a
module was unbuilt while the file existed — and in every one of the five, a later section of the
same document described the implementation:

| Early sentence | Later section of the same file | The file |
|---|---|---|
| §3 "roadmap Module 7.1's unified research funnel dashboard is not yet implemented" | §20 Module 7.1: "the existing Tkinter Dashboard tab uses `UnifiedDashboardPanel` as the Trial Research Workbench" | `gui/components/unified_dashboard.py:86` |
| §12 "**Future** 3.1 and 3.3 modules **will own** program-wide multiple-testing budget and simulation-slot negotiation" | §20 Modules 3.1 and 3.3, both with paths | `core/multiple_testing/budget_tracker.py`, `core/scheduling/slot_budget_negotiator.py` |
| §14 "2.7 **will own** joining regimes to alpha PnL" | §11's 2.7 subsection, six lines of built behaviour | `core/defender/regime_breakdown.py` |
| §17 "Sleep Mode remains deliberately deferred" | §20's "Sleep Mode 8.1 boundary": a fail-closed dry-run orchestrator, with the conditions on going live | `core/sleep_mode/sleep_mode.py` |
| §20's opening "Module 2.15 Judge AI **remains deferred** […] or implement a Judge placeholder" | §20's own Module 2.15 entry, 12 lines later: "Implementation is complete" | `core/judge/judge_ai.py` |

The last row is the sharpest: one section opens by forbidding a Judge placeholder and closes by
describing the finished Judge. Nothing was wrong when each half was written. §20 is an
append-only "Next Sequential Work" log, so every module that graduated out of it left the
sentence that had deferred it standing in the body above.

**Why the resolver scores this document perfectly.** Every repository name in it resolves —
`core/judge/judge_ai.py` exists, which is the whole problem. `scripts/doc_code_audit.py:54` audits
the file and finds nothing, because "will own" and "not yet implemented" are not names. This is
F13's blindness in a second dimension: a number is not a name, and neither is a **tense**. The
script does have a registry for a document out of step with the code — `FORWARD_LOOKING` at
`scripts/doc_code_audit.py:99`, for documents whose *own status line* says they precede the code —
but that is the opposite direction, and there was no slot for a document describing code that has
since been overtaken.

### The larger fact behind the five

`B0`–`B8` and `core/runtime/` appear in this document **zero times**. Not as a section, not as a
path, not as a word: no `core/fields/`, no `core/simulation/`, no `core/evidence/`, no
`core/council/`, no Quartermaster. The document was added in one commit (`1446fc6`, "two-plane
research architecture, B0-B5 backend, and the agent protocol") and has never been touched since;
**30 commits have modified `core/` after it**, including the whole of B6, B7 and B8.

Two authoritative documents give it two different maintenance contracts, and it fails both:

- Its own §5 and §19 make it the living record — under that reading it is 30 commits stale.
- `docs/ARCHITECTURE.md:16` registers it as *"Describes the existing miner as built | Authoritative
  for the current system; will be superseded stage by stage"* — under that reading the absence of
  B0–B8 is correct by design, and the label "authoritative for the current system" is what went
  false, because the current system's entire backend is B0–B8.

### What changed and what did not

Fixed, because the document contradicted itself and its later half agreed with the code: the five
sentences above are now in the present tense, each pointing at the section that describes the
implementation. Added: a **Scope** paragraph under the header saying which generation the document
records, naming `docs/backend/INDEX.md` as the backend's record, and quoting `ARCHITECTURE.md`'s
"superseded stage by stage" so the label and the content agree.

Not fixed, deliberately:

- **No B0–B8 narrative was written into it.** Extending it to cover eight backend parts, or
  retiring it in favour of `docs/backend/INDEX.md`, is a documentation-ownership decision about an
  authoritative file. It is **open question 11** below, and the Scope paragraph says so in the
  document itself rather than only here.
- **§17's first bullet** — "All six real sub-check implementations 2.3–2.8 are constructed together
  by the canonical production pipeline and verified end to end" — is a true sentence filed under
  the heading "Important **incomplete** boundaries". The sentence is right and the placement is
  wrong; moving it means restructuring §17, which is more than a tense fix.
- **§20 is still called "Next Sequential Work"** and holds twenty subsections, every one of them a
  finished module. That heading is the mechanism behind all five rows above, and renaming it would
  invalidate every "§20" cross-reference in the document, including the five this pass just added.
  It belongs with open question 11: whoever decides extend-or-retire decides this.

`STALE_STATUS_CLAIMS` in `tests/test_doc_code_reconciliation.py` now holds the five phrases with
the module each one denies. If a phrase comes back while the file exists, the test fails; if the
module is legitimately deleted, the test fails too, naming the row to delete — a row whose module
has vanished proves nothing and would sit there reading as coverage. The check is written as
*absence of the stale phrase* rather than presence of the corrected one, so rewording the fix does
not fail a gate. That is the lesson from F13's six registered figure citations, which do fail on a
rewording.

### A sixth, found later, of a different subtype — and one of the five fixes was wrong

`docs/REVIEW_PASSES.md`'s role 2 found a sixth false status claim in the same document, and it is
recorded here because the *reason it was invisible* belongs with F16 rather than in a review pass
nobody reads twice.

The five rows above are **self**-contradictions: a deferral left standing while a later section of
the same file described the implementation, so the document convicted itself and a hunt for
deferral wording found all five. §17's "atomic reservation at submission remains future work" is
neither. Nothing else in the document contradicts it, only the code does, and it is phrased as a
*completed state* rather than as a deferral — so no search for "will own" or "not yet implemented"
would ever have surfaced it. It has been in the file since `1446fc6`.

Worse, the §12 fix listed in the table above **replaced one false sentence with another**. The
correction asserted that 3.1 and 3.3 are both read-only; `core/multiple_testing/budget_tracker.py:105`
delegates `reserve`/`consume` to B5's gate, so a call through 3.1 spends real program budget. F16's
own mechanism produced the error: §20's Module 3.1 entry describes only the read-only `status()`
half, and I trusted the document's later half instead of reading the module.

`STALE_STATUS_CLAIMS` now holds six rows, and a seventh check of a different shape sits below it.
An absence row cannot notice that a replacement is also false — it asserts only that particular old
words are gone — so `test_the_multiple_testing_tracker_still_reserves_bindingly` pins the behaviour
the corrected prose asserts, per method and via the AST, and fails if 3.1's binding half or either
production reservation call site disappears. That is the general remedy for this class: an absence
check protects a fix from regressing, and only a behaviour check protects a *reader* from a fix that
was wrong when it landed.

## F17 — two screens stated an account figure the read model never measured (class L, fixed)

`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md` §18.1: "Account state and multipliers are live
readings, never constants. Current documentation shows 5 signals, 0 pyramids, and combined
performance -0.56; those values must be refreshed rather than embedded." The three figures are a
real reading of a real account — `docs/internal_details_of_worldquant/6.md:11-18`, the owner's Q3
2026 consultant page — and two shipped screens had embedded them:

| Where | What it printed | What its provider said |
|---|---|---|
| `gui/alphaforge_ui/part2.py:279` (Control Tower) | `Combined Alpha Performance: -0.56 \| gap +1.06 \| Distinct submission days: 6 / 20`, in amber | `expert_gates == []`, `distinct_submission_days == {"count": "UNKNOWN", "days": [], "state": "UNKNOWN"}` |
| `gui/alphaforge_ui/part6.py:470` (Alpha Portfolio) | the same figure, bold red | the same, and the loop on the next line rendered the empty list |
| `gui/alphaforge_ui/part2.py:286` (Pyramid progress) | `USA-D1-Value \| 0 / 3 submitted \| Multiplier UNVERIFIED` | `pyramid_strategy().rows == []` live; `multiplier: 1.1` on the fixture |

Three things make this worse than a stale number.

**The data was in hand.** `part2.py:277` read `portfolio = self.shell.provider.alpha_portfolio()`
into a local that appeared exactly once in the file — fetched, never used, and the literal printed
below it. `AlphaPortfolioDTO` carries `expert_gates` and `distinct_submission_days`, which are the
two readings the sentence stated. The panel one frame up renders `simulation_capacity` and
`quota_state` from the same snapshot, so the screen was half wired.

**The fixture is why nobody saw it.** `FixtureReadModelProvider.alpha_portfolio` returns
`current: -0.56, gap: "+1.06"` and `current: 6, target: 20`, so on the fixture the literal agreed
with the DTO. On `part6`'s screen it agreed *and duplicated*: the literal, then the same row from
the loop. Substituting the live provider deletes the loop's output and leaves the literal alone in
the panel — and `mock_marker` is `""` there, so the UI's own "MOCK DATA — NOT CONNECTED TO CONTROL
PLANE" banner was not shown either. A figure with no provenance, on a screen that declares itself
live.

**The pyramid line contradicted its own source.** It said `Multiplier UNVERIFIED` for a bucket
whose fixture row says `1.1`, and it showed one of three buckets — `CHN-D1-Fundamental` at
multiplier `1.8`, the highest the fixture knows, was not on the screen. It was hand-copied from row
0 of a read model that has existed all along on all three providers
(`gui/alphaforge_ui/fixtures.py:520`, `gui/alphaforge_ui/provider_adapter.py:225`,
`core/readmodels/provider.py:723`), down to the row's own `evidence_source` string.

**Fixed.** `gui/alphaforge_ui/portfolio.py` (new) folds both read models for display and nothing
else; both screens now render from the DTO, and an empty projection is named — `NO EXPERT GATE READ
MODEL`, `NO PYRAMID READ MODEL` — in the panel where the numbers would be, per §15's rule that the
absence is what shows. A module rather than an f-string in each screen because the two providers
share no key: the live calendar is `{count, days, state}` and the fixture's is
`{current, target, status, note}`, so `dto["current"]` raises on every live store and
`.get("current", 0)` reports *zero* submission days for a quarter nobody measured. Emphasis is read
off the provider's own status word (`FAILING`, not `INCOMPLETE`) rather than by comparing `current`
against `target`, because on the live path both sides of that comparison are the string `UNKNOWN`.

Five tests in `tests/test_alphaforge_ui_live_provider.py`, the module written for exactly this class
of defect (S-2 to S-6, "a fixture identifier on a live screen"). This is that class one layer out:
the value never passed through a DTO, so no DTO sweep could see it, and the two rendered-text tests
read the figures off the widget tree with the fixture screens as the control. Mutation-proved by
restoring the literal — `test_no_screen_states_an_account_figure_the_read_model_never_measured` and
`test_neither_screen_carries_the_figure_as_source_text_any_more` both fail.

## F18 — §3.9 describes an in-process code-execution path that does not exist (class E, corrected)

`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md` §3.9 read: "The existing self-evolution path executes
generated Python in-process. Static substring scoring is not a sandbox. It must remain disabled."

Measured 2026-09-06 and false in both halves. No module under `generation_two/` or
`generation_one/` calls `exec`, `eval`, or `compile` on generated source; the only textual match in
`core/` is `core/ai_interface/contracts.py:258`, a docstring naming `__import__('os')` as a string
its validator must refuse. No file in the repository matches `*evolv*` or `*self_improv*`.
`core/plugins/plugin_system.py:117` loads through `importlib.metadata.entry_points()` — installed
distributions, not generated text.

The static-substring mechanism that does exist is not a would-be sandbox. `_STATEMENT_MARKERS` at
`core/ai_interface/contracts.py:233` refuses a `TypedQuery` field whose *name or value* is
statement-shaped; its annotation says it is "deliberately not a sanitiser" and explains why
stripping would be worse than refusing; and `_column_shaped` at `:254` is a positive ASCII-identifier
allowlist added precisely because "a marker list catches what somebody thought of, and this catches
everything else". Its docstring records that "§6.6 has no interpreter". Nothing executes what it
inspects.

Why this mattered enough to correct rather than record: "It must remain disabled" sends a reader
looking for a kill switch, and finding no switch is indistinguishable from finding it switched on.
The paragraph now states the measurement and keeps the forward constraint, which is the half that
was always the point.

## F19 — §25 numbered three edge cases twice (class F-adjacent, corrected)

`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md` §25 ran 1–55, then a paragraph on oscillation
protection, then three more items numbered 31, 32, 33 — the §15A Builder-worktree, `INTENT_DRIFT`
and green-tests-worse-objective cases, which are not the subjects of the first 31–33. Renumbered
56–58. A proposal's edge-case list is cited by number in §26 and §27, and two items per number is a
citation that resolves to whichever one the reader reaches first.

## F20 — the Defender's charter names one of the three review gates (class M, fixed)

`AGENTS.md` is the collaboration charter for Codex sessions, whose declared role is **Defender**:
"validate seams, contracts, determinism and safety". Its signoff checklist ends with the sentence
that makes the role worth having — "Green tests on a contract whose mandated tests do not exist is
not a pass". It carried one auto-gate section, for B6. `grep -n "B7\|B8" AGENTS.md` returned
nothing.

`CLAUDE.md`, the sibling charter for the Builder, names all three.

| | B6 | B7 | B8 |
|---|---|---|---|
| gate in the tree | `scripts/b6_review_gate.py` | `scripts/b7_review_gate.py` | `scripts/b8_review_gate.py` |
| named by `CLAUDE.md` | yes | yes | yes |
| named by `AGENTS.md` | yes | **no** | **no** |

### What a Defender following the document literally would not run

The b6 and b7 gates are three pytest steps each, so a reviewer who ran `python -m pytest -q`
by hand would measure most of what they measure. The b8 gate is not: three of its six steps
execute no tests at all, and nothing else in the repository performs them.

- `inventory` — asserts every `tests/test_b8_*.py` on disk is named by the focused step (19
  modules today). This is the checklist's own "mandated tests do not exist" clause, mechanised, and
  it was absent from the checklist's document.
- `frozen_paths` — a pinned sha256 over `core/defender/`, `core/queue/job_store.py` and
  `core/slot_manager.py`, 11 files. B8 wraps B4's arithmetic; the digest is the only check in the
  tree that catches a scope made green by editing somebody else's maths (R-12). A Defender is
  precisely the reader that check exists for.
- `test_tree` — `git diff tests/` must show added files only outside B8's own modules. A reviewer
  cannot reproduce this from a suite run, because a weakened assertion passes.

So the omission is not cosmetic: the role defined as "validate … determinism and safety" was never
told to run the three safety checks that a test run cannot substitute for.

### The floor rule was in neither gate section

Separately, and more sharply: `AGENTS.md` never stated that `min_passed` is a floor. The three
gates hold one whole-suite number — stated once in F13's table above, and equal in all three by
`tests/test_doc_code_reconciliation.py::test_the_three_review_gates_hold_one_whole_suite_floor` —
and lowering it is the cheapest way in this repository to make a red run go green while measuring
less. A Defender is the role most likely to be handed a failing gate and asked to unblock it.

### Fix

`AGENTS.md` gained a floor paragraph in the B6 section and two new sections, B7 and B8, mirroring
`CLAUDE.md`'s scopes and evidence indexes and written in the Defender's terms — `inventory` framed
as the checklist clause it mechanises, `frozen_paths` as the review's own guarantee, `test_tree`
with the note that an uncommitted diff reports as the reviewer's own change. Additive: no existing
sentence was removed or reworded, and the file's protected status is why. Both open contract
questions carried over unclosed (B7 divergence 10 and §30.2's fifth rung; B8's §36 items 13–17),
because a charter that tells a reviewer to close an open question is worse than one that omits the
gate.

`scripts/doc_code_audit.py:49` audits `AGENTS.md` and does not treat it as forward-looking, so
every name added resolves: unresolved stayed at 127 with no `AGENTS.md` findings.

## F21 — the UI specification says it describes nothing built, and its acceptance bar had no index (class K/L, fixed)

`docs/UI_DESIGN_SPECIFICATION.md` is 2,331 lines and 44 sections. Two things were wrong with it, and
the second is the one that mattered.

### The stale half (class K)

Line 3 read **"Status: Design only. No code, UI files, or repository changes were made."**
`gui/alphaforge_ui/` holds eighteen modules that implement this exact document — `shell.py`,
`part2`–`part7`, `contracts.py`, `fixtures.py`, `provider_adapter.py`, `attention.py`, `portfolio.py`,
`components.py`, `palette.py`, `density.py`, `layout_state.py`, `search.py`, `__init__.py` — and 114
tests across ten modules measure them. The sentence is the worst kind of stale status: it tells a
reader that everything below it is a proposal, and under that reading not one of §43's twenty-five
acceptance criteria is anybody's obligation.

§2's "Repository Reality" table has the same shape of error, fourteen times. Every row it marks
`Missing` / `BACKEND REQUIRED` now resolves to a module, measured row by row rather than inferred
from B0–B8 having shipped: Hypothesis entity → `core/entities/hypothesis.py`; Durable queue →
`core/queue/job_store.py`; Quartermaster → `core/quartermaster/quartermaster.py`; Multisim adapter →
`core/simulation/multisim_client.py`; Atomic capacity reservation → `core/slot_manager.py`;
Preregistration → `core/entities/preregistration.py` and `core/governance/preregistration.py`;
Evidence packet entity → `core/entities/evidence.py` and `core/evidence/`; Template family entity →
`TemplateFamily` in `core/entities/models.py`; Provider credential pools →
`core/security/credential_pool.py`; Prosecutor → `core/council/prosecutor.py`; Family Historian →
`core/governance/family_historian.py`; Experiment Statistician decision gate →
`core/governance/experiment_statistician.py`; Submission Board → `core/submission/board.py`;
Research Frontier → `ResearchFrontierDTO`, projected in `core/readmodels/provider.py`. The table's ten
`Exists` rows were re-checked in the same sweep and are unchanged. Two of the fourteen are
`FROZEN_PATHS` members of B8's gate, which is a second, independent confirmation that they exist.

The document is correctly **not** in `scripts/doc_code_audit.py`'s `FORWARD_LOOKING` set. That set's
own docstring says a promoted document's row must be deleted "and the ceiling rises to meet it — which
is the intended failure", so the audit was right and the status line was the thing that was wrong.

### The half that mattered (class L)

§43 opens "The UI specification is satisfied only when:" and lists twenty-five criteria. That is an
acceptance bar in the same shape as B6/B7/B8 §36.1 — and it was the only one in this repository with
no evidence index. Measured: **nothing in the tree named `docs/UI_DESIGN_SPECIFICATION.md` except
`scripts/doc_code_audit.py`'s own list of documents to audit**, and no review gate names a single
`gui/` test module. B8's gate declares `gui/alphaforge_ui/provider_adapter.py` to be B8 scope
(`CLAUDE.md`), yet its focused step is nineteen `tests/test_b8_*.py` modules and its `inventory` check
globs `test_b8_*.py`, so the module that tests `provider_adapter.py` —
`tests/test_alphaforge_ui_live_provider.py` — cannot be added to the gate that governs it under the
naming convention as it stands.

The consequence is precise: **any of the 114 UI tests could have been renamed and all three gates
would still have reported green.** The whole-suite floor notices a *deleted* test, because the count
drops; it notices a *renamed* one not at all. Resolving citations against the AST is exactly what the
three backend maps do to prevent this, and the surface it was missing from is the one the target UX
runs through.

### Fix

New `docs/UI_SPEC_CASE_MAP.md`, parsed by new `tests/test_ui_spec_case_map.py` (5 tests). Every one of
§43's twenty-five criteria maps to the test functions that measure it, each resolved against the cited
module's AST. The count is read out of §43's own numbering rather than written as `25`, so renumbering
the specification fails the guard instead of silently shrinking the bar; both directions are checked,
because an invented row reads as coverage of a requirement nobody wrote.

The map carries a **substrate** column, and it is the part worth a reviewer's time. Twelve criteria
have evidence on both the fixture provider and `LiveReadModelProvider` over empty real stores;
thirteen have fixture evidence only. That distinction is not pedantry — six defects in this repository
lived in exactly that gap (S-2 … S-6 and F17), and none was visible from a fixture.
`tests/test_alphaforge_ui_part6.py::test_full_25_acceptance_criteria_have_direct_evidence` asserts all
twenty-five in one function and every assertion in it is on the fixture provider; the map does not
weaken that test, it records which rows have only that half.

Three divergences are recorded in the map. Two are correct by construction: for ten of the thirteen
fixture-only rows a live assertion would be vacuous or does not apply (they are read off source and
route tables, not off a provider), and criterion 13 cannot be asserted in §43's own form on an empty
store because `approval_binding` *refuses* rather than returning a binding. **Criteria 10, 19 and 23
are the real residue** — model agreement not shown as proof, chat confirmation, event replay — where a
live-store assertion would say something the fixture one does not and none exists. Recorded, not
fixed: building them means building live council seats, a live chat read model and a live event
emitter, which is implementation rather than reconciliation.

Divergence 3 is the third, and it is an open question rather than a divergence to close — see open
question 13 below.

### The new document is audited, and one word in it had to change spelling to keep it honest

`docs/UI_SPEC_CASE_MAP.md` is in `scripts/doc_code_audit.py`'s `AUDITED_DOCS`. The three backend spec
case maps are audited only because they happen to match `BACKEND_GLOB`, and leaving the fourth out
would have made it the one evidence index whose *prose* nothing checks: its citations are resolved
against the AST by its own test, but `approval_binding`, `LiveReadModelProvider` and the fifteen
command names are claims that test never reads. Measured after adding it: 47 documents, 4,466 claims
resolved, unresolved unchanged at 127 — the map contributed **no** unresolved name.

It cost one spelling change. The substrate words were first written as `` `BOTH` `` and
`` `FIXTURE` ``, and a backticked ALL-CAPS token is read by the audit as a claim that a constant of
that name exists. `FIXTURE` does exist — `gui/alphaforge_ui/contracts.py:358` defaults `actor_type` to
it — but `BOTH` exists nowhere except as a string literal inside
`tests/test_ui_spec_case_map.py`, the module that parses the map. That is the circularity
`NON_DEFINING_MODULES` was added to refuse, arriving from the other end: documentation satisfied by
the test whose subject is that documentation. Both words are now **bold** rather than code-quoted in
the map, which is what they are — values in a column of this document, not names in the code — and the
tally guard anchors on the bold form. The alternative, listing the new test as non-defining, would have
pushed the unresolved count to 128 against a ceiling that only comes down.

## What changed in code during this pass

Everything else above is recorded, not fixed. These are the exceptions:

| Change | Why it was a fix and not a preference |
|---|---|
| `core/governance/reason_codes.py` (new) | §6.3 requires distinct enum reasons; there were none |
| `PROGRAM_BUDGET_EXHAUSTED` + `ProgramBudgetExhausted` event | a program-scoped refusal told the operator to re-authorise the wrong ceiling |
| `BUDGET_STATE_CORRUPT` + `remedy=NONE` + `BudgetStateCorrupt` event | §8.3's `CORRUPT` row; the previous advice granted budget on top of an arithmetic error |
| `InterpretabilityVerdict.reason_codes` | appended and defaulted, so the two binding council seats that read `reasons` see an unchanged field |
| `gui/alphaforge_ui/portfolio.py` (new) + `part2.py` + `part6.py` | F17: two screens stated the owner's real account figures on a store that had measured nothing, and the read model carrying the true values was already fetched |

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
   was written for? Note that `B5_RESULTS.md:22` cites the dead half as acceptance evidence, so
   whichever is chosen, that row needs a new citation. (F12)
8. **Seed threading in `core/template_generator.py`.** Two documents and two live code comments
   assign it to B6; B6 shipped without it and its specification never mentions the file. Re-assign
   it to a named part, or retire G9 on the record — B0's stated reason for deferring (no durable
   candidate-seed persistence, so a `seed=` parameter buys the appearance of determinism without
   byte-identical regeneration) still holds, and "the legacy generator stays random" is a
   defensible answer now that `core/runtime/` does not use it. What is not an answer is leaving two
   comments that name a finished part. (F15)
9. **I2's true scope.** Is "exactly one module may call the Quartermaster's `submit`" a claim about
   B7's packages, which is what its test measures, or about the repository, which is what
   `B7_RESULTS.md:131-134` says? `core/simulator_tester.py:488` is the difference. This pass widens
   the *check* to the repository and pins the three real posters, which is the reading that makes
   the sentence true; a human should confirm that is the intended contract rather than a fourth
   caller being legitimate. (F14)
10. **Which figures are allowed to be prose.** Eleven present-tense numbers had drifted, in seven
    documents, and the only reason any of them was found is that somebody read them. The three
    checks added this pass cover the whole-suite floor and two inventories. Everything else —
    "eleven packages holding 99 files", "§7.1's nineteen tables | Twenty-two", every `passed=`
    figure in every runbook — is still a hand-maintained tally next to machine-readable state,
    which `B8_RESULTS.md:80` says "drifts within one change". The question is whether the remaining
    ones get registered checks or get rewritten as dated measurements, which need none. (F13)
11. **`docs/system_architecture.md`: extend it, or retire it.** It records the operational miner
    and the module 1.x–8.x research-OS layer and names `B0`–`B8` and `core/runtime/` zero times,
    while 30 commits have modified `core/` since the only commit that ever touched it. Its own §19
    makes it the living record of the whole system; `docs/ARCHITECTURE.md:16` makes it the record
    of "the existing miner as built", to be "superseded stage by stage". Both cannot be true. The
    answer is either a section per backend part — which duplicates ten `B*_RESULTS.md` documents
    that are already the evidence, and that this pass therefore did not write — or a formal
    retirement pointing at `docs/backend/INDEX.md`. This pass added a Scope paragraph that states
    the boundary truthfully in the meantime. (F16)
12. **May a private alpha expression leave the machine?**
    `docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md` §19.2 states it as the owner's decision — "before
    real council traffic sends full private expressions to third-party gateways, the owner must make
    and record the compliance decision" — and the decision is unrecorded while the code path is live
    behind one flag. `AdvisoryBrief` carries `expression` and `hypothesis`
    (`core/runtime/council_plan.py:18` and `:17`), `as_text` at `:200` emits both as labelled lines,
    and `core/runtime/controller.py:1147-1148` fills them from the request and the configuration. So
    each of the three model-backed advisory seats sends the full expression and the operator's own
    hypothesis prose to the configured gateway, scrubbed of credentials by `scrub_document` and
    fenced by `wrap_external` — neither of which is an abstraction, which is what §19.2 asks for.

    What holds today is a default, not a decision: the seats are off on both production entry points
    (`core/runtime/__main__.py:1050` builds a chain only for `--models`;
    `gui/components/research_panel.py:83` `use_models: bool = False`). Passing `--models` is the
    whole of the change in posture. Worth deciding alongside the asymmetry M-1 recorded in
    `docs/REVIEW_PASSES.md`: the runtime refuses to echo `hypothesis_text` onto a *local* rendered
    surface and two registered tests hold that refusal, while the same string is egressed here.
    Different threat models, defensible either way — but only one of the two has been ruled on.
13. **§42's gate has opened and nobody has decided whether the UI walks through it.**
    `docs/UI_DESIGN_SPECIFICATION.md` §42 lists fifteen commands under "Do not make these functional
    in the UI until their contracts exist." Measured 2026-09-06: all fifteen contracts exist under
    `core/` — `START_RESEARCH`, `FREEZE_PREREGISTRATION`, `GENERATE_TEMPLATES`,
    `APPROVE_TEMPLATE_SET`, `START_CAMPAIGN`, `PAUSE_HYPOTHESIS`, `RESUME_HYPOTHESIS`,
    `STOP_HYPOTHESIS`, `KILL_HYPOTHESIS`, `REVIVE_HYPOTHESIS`, `CANCEL_QUEUED_JOB`,
    `RETRY_FAILED_JOB`, `RECONCILE_EXTERNAL_STATE`, `APPROVE_FINAL_SUBMISSION`, `AUTHORIZE_SWEEP` —
    each in at least three modules, pinned by
    `tests/test_ui_spec_case_map.py::test_every_command_contract_divergence_3_names_really_exists`.
    The AlphaForge shell's commands are nonetheless still inert, held there by six tests
    (`UI_SPEC_CASE_MAP.md` row 25).

    This is a scope decision, not a defect, and it is stated here rather than acted on because it is
    the one question in this pass whose answer changes what the product *is*. The executable path
    today is the legacy route (§43 criterion 21) and `core/runtime/wiring.py`; the target UX's START
    therefore lives on the legacy screen while the cockpit that documents it is a viewer.
    `APPROVE_FINAL_SUBMISSION` must stay inert whatever is decided — §32's own rule is that approval
    does not submit, and a live WorldQuant submission is human-owned. The question is about the other
    fourteen.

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
