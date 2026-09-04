# B8 Results — Research Council, Gate Ladder & the Governed AI Boundary

## Status

Implementation and automated verification are complete for the B8 code scope. §36.1's acceptance
bar is machine-checked rather than asserted: both evidence maps are parsed by tests, so a case or
identifier with no real test behind it fails the suite, and `scripts/b8_review_gate.py` performs the
three §36 checks that cannot be written as test functions.

`B8_EXPANDED.md` §36 items 13–17 are human-only by construction and remain **open**, listed below.
They are not represented as complete because code tests pass. Item 18's live-UI clause is done
(§11's substitution runs on real read models); items 19 and 20 are held by the review gate's
whole-suite floor and by the submission tests respectively.

## Implemented

- **The nine-seat council**, its quorum reducer and its ledger. A `CouncilResult` carries nine seat
  outcomes or none; eight is not a state the type can hold. A binding or deterministic seat may
  never name a model (I1), asserted structurally and behaviourally.
- **The gate chain G0–G4 and the IS-status ladder**, with `NOT_EVALUATED` as a distinct third state
  that raises on `bool()` and that no path converts to a pass. G2 under N trials is
  `INSUFFICIENT_TRIALS`, verified at N−1, N, N+1.
- **Judges** — severity, trial, hypothesis, and the decision journal, with `DECIDED` and `ACTED`
  kept as separate rungs so a decision nobody acted on is visible rather than assumed.
- **The bounded sweep**, its three caps (candidates, variants, authorisation) and the authorisation
  ledger. The caps are database triggers as well as application checks.
- **The strategy layer** — pyramid ranking, distinct submission days, and the template family
  factory.
- **The submission layer and post-submission tracking.** `APPROVE_FINAL_SUBMISSION` is inert, has no
  button, and produces a human checklist; there is no `submit()` anywhere in the package.
- **The Sentinel** — eight watches and no way to act. No writer is reachable in its transitive
  import closure, and a watch that could not measure reports that it could not measure (F-26) rather
  than reporting nothing found.
- **The security layer** — key handles, one backoff row, and no credential in any surface: not in a
  table, an event payload, a log line, a traceback, an exception message, a context packet, or the
  sqlite file read as bytes.
- **The AI boundary** — a capability wall asserted at import, a typed query, a context packet with
  citations, and retrieved text treated as evidence rather than instruction (I5). No WorldQuant
  capability exists in B8 at all (I2).
- **The read models** — a fold that invents nothing and says so: `UNKNOWN` renders as the word,
  never as 0 or a blank (R-8), and every number on a screen is a reading (U-1).
- **`core/b8_store.py`** — the §7.1 tables, seven §7.2 triggers re-verified after every migration, no
  partial indexes, and a `rowcount` guard on every conditional UPDATE (D-1).

Eleven packages holding 99 files, plus three top-level modules — 102 in all: `core/council`, `core/gates`, `core/judges`,
`core/sweep`, `core/strategy`, `core/submission`, `core/tracking`, `core/sentinel`,
`core/ai_interface`, `core/readmodels`, `core/security`, plus `core/b8_store.py`, `core/b8_hash.py`
and `core/b8_errors.py`.

## Evidence index

§36.1's bar is a list of identifiers — "§14 tests 1–87 unchanged, plus 88–252, plus I-01…I-32,
P-1…P-8, N-01…N-84, SEC-01…SEC-24, A-1…A-12" — and a passing suite cannot show that any *particular*
one of those 412 rows was considered. Two documents close that gap, and both are parsed by tests so a
citation cannot rot behind a rename:

| Document | Covers | Guarded by |
|---|---|---|
| [`B8_SPEC_CASE_MAP.md`](B8_SPEC_CASE_MAP.md) | §14's cases 1–87 and §32's cases 88–252 | `tests/test_b8_spec_cases.py::test_every_spec_row_has_a_named_home_or_a_named_owner`, `::test_the_stated_counts_are_recomputed_from_the_tables`, `::test_the_section_32_column_names_cases_that_exist` |
| [`B8_EXPANDED_COVERAGE_MAP.md`](B8_EXPANDED_COVERAGE_MAP.md) | I-01…I-32, P-1…P-8, N-01…N-84, SEC-01…SEC-24, A-1…A-12, §35.2 | `tests/test_b8_spec_cases.py::test_the_coverage_map_claims_exactly_the_ids_the_spec_defines`, `::test_every_coverage_map_id_names_a_test_or_an_owner`, `::test_the_coverage_maps_counts_are_recomputed_from_its_tables` |

Both guards resolve every `tests/<file>.py::<function>` citation against the cited module's **AST**,
not against a text search: a text search finds the name in a docstring, in a comment, and in the
map's own prose, so it would call a renamed test covered. B6's coverage map shipped with seven node
ids pointing at functions that no longer existed and read as green evidence for months — that is the
failure these guards are built against, not incompleteness, which is visible.

Four properties are asserted, and the fourth is what makes the other three worth trusting:

1. **No gaps and no extras.** §14's rows are 1–87 and §32's are 88–252, exactly. The coverage map's
   claimed id set is compared in both directions against §36.1's ranges *and* against §33–§35.1's own
   tables. An id the spec defines and a map omits is a gap; an id a map claims and the spec never
   defined is worse, because it reads as coverage of something nobody asked for.
2. **Every row names a test, or names an owner.** A row with no citation must appear in that map's own
   *Not covered* table with an owner and a reason, and the two sets must match in both directions — an
   uncited row missing from the table fails, and an exemption for a row that is in fact covered fails
   too, because a stale exemption is how a real gap hides. Where the owner is a script, the script is
   asserted to exist.
3. **Every node id resolves**, through the AST.
4. **The stated counts are recomputed** from the rows above them, so neither document can claim a
   number its own tables do not support. A tally maintained by hand beside a machine-readable table
   drifts within one change.

Counted by the guards rather than claimed: **252** spec rows, of which 246 name at least one test and
**6** name an owner; **273** distinct functions carry them. **160** expanded ids, of which 158 name at
least one test and **2** name the review gate; **200** distinct functions carry those. The suite has
**992** distinct test function *names* in `tests/test_b8_*.py` — 1,008 functions, thirteen names
defined in two modules each — and **719** of those names are cited by no spec row; that gap is neither
slack nor coverage, it is the other half of the claim: the invariant, negative-path and security tests
are indexed by id in the coverage map rather than by case number. Read the two documents together;
neither is the coverage claim on its own.

## Review gate

`scripts/b8_review_gate.py` is the one command that answers "is B8 still green":

```bash
python scripts/b8_review_gate.py --quick   # the three checks + expanded + focused
python scripts/b8_review_gate.py           # + full regression
```

It writes machine-readable evidence to `docs/backend/b8_review_last_run.json` and exits non-zero on
any failure, any count below a baseline, or any warning above the ceiling. `min_passed` is a **floor**,
not an equality: it catches tests silently ceasing to be collected — a renamed file, a broken import, a
`-k` left in a config — without failing every time somebody adds one. Raise the floors when the suite
grows; never lower one to make a run go green.

B8's gate has something B6's and B7's did not: **three steps that are not pytest runs**. They are there
because §36 item 4 and §34's N-83/N-84 describe checks that would be *wrong* as test functions.

| Check | Answers | Why it is not a test |
|---|---|---|
| `inventory` | every `tests/test_b8_*.py` on disk is named by the focused step | Also asserted from the suite, but the gate's copy runs before pytest, so a module nobody runs is legible in the gate's own output. |
| `frozen_paths` | §36 item 4's first clause, N-84, §14 row 83 — `core/defender/`, `core/queue/job_store.py` and `core/slot_manager.py` unmodified, by a pinned sha256 over path *and* content | A test hashing another part's package fails on every legitimate change to B4, whose scope this is not. Pinned in a review gate, a legitimate change costs one deliberate line. Pinning also catches a *committed* edit, which `git diff HEAD` does not — and a commit is the only form of this edit anybody would actually make. |
| `test_tree` | §36 item 4's second clause, N-83 — `git diff tests/` shows added files only | A test asserting the suite is unmodified against `HEAD` fails for anyone with work in progress, including the person adding the test. |

The gate's own parser is tested (`tests/test_b8_review_gate.py`, 31 tests), including the three defects
B6's gate shipped and B8's would have inherited: a hardcoded `"python"` that does not exist on
`python3`-only hosts; repo-relative paths that report a clean "0 passed" when invoked from a
subdirectory; and `warnings`/`warning` counted separately and summed so every run doubled its warning
count. Each check is exercised against a known input **including the input it must reject** — the
frozen check against a mismatched pin, the tree check against eight classifications — because
`B8_EXPANDED_COVERAGE_MAP.md` names this script as the owner of N-83 and N-84, and an owner that
silently stops checking is worse than an unowned row: the map still reads as covered.

## Verification

Real numbers, this pass, on this interpreter:

| Step | Result |
|---|---|
| `inventory` | 19 B8 modules, all named |
| `frozen_paths` | 11 files, digest matches |
| `test_tree` | 6 added, 2 B8 modules modified, nothing else under `tests/` touched |
| expanded (`test_b8_spec_cases.py` + `test_b8_determinism_and_boundaries.py`) | **18 passed** |
| focused (19 B8 modules including the gate's own tests) | **1277 passed** |
| full repository regression | **4237 passed, 1 skipped, 5 warnings** in 110.76s |

The `test_tree` row was read against the working tree before B8 was committed, which is the only
state where it has a number to report. Once B8 is in a commit the same check reads `0 added, 0 B8
modules modified` and still passes: it is a claim about *what kind* of change is present under
`tests/`, and no change is a permitted kind. What it never permits is a modification outside B8's
own modules, which is the route R-12 exists to close, and that clause is live on every run.

The 5 warnings are pre-existing `PytestReturnNotNoneWarning`s in `tests/test_ollama.py` and
`tests/test_simulation_fix.py`; neither is B8's, and the ceiling is set at 5 so a sixth fails the run.

The full-run row is **U-17's number**, and it is here rather than in an assertion for the reason
`tests/test_b8_integration.py:2337` gives: "the whole pre-B8 suite still passes — run it, read the
number" cannot be honestly claimed by a test inside that same suite. What that test does check is the
mechanism the number would confirm — the pre-B8 code path still reads and writes its own rows after B8
has migrated the file underneath it, with `NULL`, `0` and a schema default kept distinguishable.

No live WorldQuant endpoint, credential file, `.env`, or SDK was used, and B8 has no capability that
could reach one. §36 item 6's determinism claim is measured across **two real processes** rather than
by monkeypatching a set in one: same candidate, identical `result_hash` and `LadderReport`.

## Deviations from the spec as written

Twenty-six lines in `core/` and `tests/` say "recorded in `docs/backend/B8_RESULTS.md`". They
collapse to the nineteen rows below. Three rows are cited from both sides of the seam they describe
— `b8_hash` and the determinism test, the packet→`Metrics` adapter and its test, the cooldown
vocabulary's enum and the schema tuple generated from it; the store's support-table row is cited
from three places; the board's unfillable fields split into two rows because the weight verdict has
a different cause from the other three; and `tests/test_b8_integration.py:2337` is answered by the
full-run row in *Verification* above. None of these is a defect discovered late, and none was fixed
by editing the part it deviates from.

| Where | Spec as written | As built, and why |
|---|---|---|
| `core/b8_hash.py:11` | §40 check 3 expects exactly one `sha256(` call site in B8 | **Zero.** B8 delegates to B2's `core.contracts.identifiers`, because S-16 wants one hash implementation and B2 already is it. Two consequences are visible: B8 stores a `"sha256:"`-prefixed digest where B7 stores bare hex, and B8 normalises floats before hashing (E-16) and refuses `NaN` outright. §32 case 229 is therefore satisfied by the *absence* of the thing it counts, which is why the spec map records it as a divergence rather than a pass. |
| `tests/test_b8_determinism_and_boundaries.py:211` | B8's digest equals `stable_hash(canonical(value))` | True except where a value contains `-0.0`: B8 normalises first (E-16), B2 does not, so the two disagree on exactly that input. This is the price of the stored column and the digest agreeing with each other, and the test asserts the disagreement rather than papering over it. |
| `core/sweep/limits.py:19` | U-5 — read the caps, never retype them | The three caps are **transcribed** into B8, because `core/worldquant/capability_profile.py` does not carry them. Editing B1 from inside B8's scope is the worse of the two options (R-12), so the caps are also enforced by `trg_sweep_cap_candidates` and `trg_sweep_cap_variants` — a transcription that drifts fails a write, not a review. |
| `core/gates/subuniverse.py:25` | §5.4's two forms of the sub-universe threshold | Form B's `threshold2` is read as algebraically identical to form A. That reading is **UNVERIFIED** and marked so in the module: I-08's formulae are not computed anywhere in B8. No `0.5` default is supplied, because a default here is a fabricated threshold (§0.2). |
| `core/gates/is_ladder.py:320` | region-aware IS thresholds | `region` is recorded on every evaluation and does not vary a threshold. `SHARPE_MIN` has a delay dimension and no region dimension; inventing a region axis would be inventing numbers. |
| `core/gates/is_ladder.py:362`, `core/gates/engine.py:365` | a weight verdict on the board | `LADDER_EVALUATED` carries `weight_band` and not `weight_observed`, so the read model has a band but no observation. The DTO refuses a verdict without the observation behind it, and the board shows `UNKNOWN` — the WARN_OS the ladder computed reaches the screen only as rung 1's metric. |
| `core/b8_store.py:33`, `:275`, `tests/test_b8_store.py:86` | §7.1's nineteen tables | Twenty-two. `b8_schema_version` is the migration marker; `b8_event_outbox` exists because §23.1 boundaries 7 and 8 need a companion row and the repo has an `EventEnvelope` contract but no event table; `sec_backoff` exists because §23.5's backoff is process-global across workers, which needs shared storage. |
| `core/b8_store.py:147` | §6.3's `weight_band` is a three-value `Literal` | Four values — `UNKNOWN` is one. An unmeasured weight is not a passing weight (N-24), and a three-value column forces the fold to pick one of the three. |
| `core/b8_store.py:231`, `core/tracking/contracts.py:128` | §8.4 spells the third post-submission state `PROD_DATE_SET` | B1 spells it `PRODUCTION`, and **B1 wins**: `tr_post_submission`'s `CHECK` clause is generated from B1's tuple, so the spec's spelling would be a constraint that disagrees with the contract it was generated from. |
| `core/b8_store.py:316` | §7.2's seven triggers | Seven, plus `EXTRA_TRIGGERS` — additive immutability guards the section does not name (`trg_gate_eval_immutable`, `trg_sweep_round_immutable`, `trg_sweep_round_nodelete`). All seven named ones are re-verified after every migration. |
| `core/readmodels/readmodel_ledger.py:26`, `core/readmodels/contracts.py:22` | one definition of the freshness states | `FRESHNESS_STATES` is a deliberate **copy** of `b8_store.PROJECTION_STATES`. §32 case 198 forbids a DB module in `apply`'s import graph and importing `core.b8_store` brings `sqlite3` with it. Equality is asserted at import in `readmodel_ledger` and again in a test, so the copy cannot drift silently. |
| `core/readmodels/provider.py:418` | the fold reads what it needs | Some facts — a council's seat outcomes, a candidate's ladder rungs — live in tables the outbox payload does not repeat, so they are **handed in** rather than read. That keeps the module free of a connection, which is what §5.10 asks for. |
| `core/readmodels/provider.py:372`, `:630`, `:760`, and `tests/test_b8_integration.py:2937` | the board screen's fields all have a source | Four do not, and each renders as an absence rather than a plausible value, asserted as one: `evidence_packet_hash` is `UNKNOWN` because **no candidate event payload carries `packet_hash`** (the gate and council *rows* do, and §33.2 asserts them, but the fold never sees it); `rule_version` is empty because no B8 source supplies it and empty refuses approval; cooling keys read `key_state=UNKNOWN`; and `missing_evidence` answers "were gate evaluations supplied", not "which record sets are absent" — the board's thirteen-set gap has no field on this screen. |
| `core/readmodels/contracts.py:94` | `UI_UNKNOWN` is a `GlobalState` member | It travels as the **string** `"UNKNOWN"`, because `gui/alphaforge_ui/contracts.py`'s `GlobalState` has `STALE` and no `UNKNOWN`. §15 rule 4 is why it travels at all instead of being flattened into `STALE`: unmeasured and stale are different facts about a screen. |
| `core/readmodels/contracts.py:122` | §10 lists `REPLAY_MISMATCH` among the events | Registered, emitted nowhere, on purpose. F-31 says a replay mismatch makes every projection suspect, so it raises `ReplayMismatch` and blocks command enabling per §24 step 7 — appending it to the log would make it one entry among many. |
| `tests/test_b8_readmodels.py:963` | §9.9 writes `staleness(aggregate_id)` | The signature takes state first. The spec's would have to reach for state it was not given, and §5.10 puts everything derived from `apply` under "no connection". The return type is the spec's literal exactly. |
| `tests/test_b8_integration.py:2711` | §33.2's slice runs a B7 packet into the ladder | **One link was a fixture, and the gap was in the code.** B8's gates take `gates.contracts.Evidence`; a B7 packet carries the same figures in `facts["yearly_stats"]` under the platform's own undocumented column names. When this row was written no packet→`Metrics` adapter existed in `core/`, so the ladder's metrics came from §3.2's fixture while the packet crossed the seam for real — `packet_hash` is what the council binds to and what the gate ledger cites, and both are asserted against the hash B7 computed. Writing the adapter inside the test would have hidden the gap behind a green assertion. The adapter now exists at `core/runtime/metrics_adapter.py` (outside B8's scope, since it is the runtime layer's call-site narrowing that `Evidence`'s own docstring asks for); this test is left reading the fixture, because §33.2's subject is the packet-hash binding and not the column mapping, and `tests/test_runtime_metrics_adapter.py` proves the mapping against a real `EvidencePacket` end to end. |
| `core/security/contracts.py:103`, `core/b8_store.py:174` | §6.8's `cooldown_reason` vocabulary is "`HTTP403` / `HTTP429` — never a response body", six members | **Seven.** `HTTP402` was added after a live gateway answered `402 Budget pool quota has been exhausted` and this ledger had no word for it: `cooldown_reason_for` returned `None`, so the one credential failure with an unambiguous cause was the one failure never recorded, and every worker re-presented the drained key on the next request. The two alternatives were both worse — spending `HTTP429` on it records "too fast" for "out of budget", two conditions with different remedies; leaving it unrecorded is what was already happening. It satisfies what §6.8 actually asks of a member (a status code, never a body), it cools rather than disables (`DISABLING_REASONS` is unchanged: a spent balance is not a revoked credential), and its 300s is `UNMEASURED` with the reason stated, because a refill is a billing action this process cannot observe. Enum order and `COOLDOWN_REASONS` order are compared at import and raise `ScopeMalformed` on drift — which is how the first attempt at this row was caught, having widened one and not the other. |
| `core/b8_store.py:1649` | §4.3 — schema changes are additive | Honoured, and **a `CHECK` cannot be widened additively.** Every table is `CREATE TABLE IF NOT EXISTS`, so a database created before `HTTP402` joined the vocabulary keeps the six-member constraint forever, and the symptom would be an `IntegrityError` from `cool_down` at the moment a gateway is already in trouble. `stale_cooldown_vocabulary()` reports that instead of leaving it to be discovered: empty for a database this code created, and otherwise the `table.reason` pairs an older file would refuse. It is read-only and migrates nothing — a `SCHEMA_VERSION` bump that rebuilt two security tables is a larger decision than this row, and `PooledLink._refuse` already degrades to `PROVIDER_COOLDOWN_NOT_RECORDED` rather than failing the request. |

### Smaller recorded choices

- **`checks_in_order` cannot carry `part6.SUBMISSION_CHECK_ORDER`'s eight names** (`core/contracts/dtos.py:412`,
  documented at `core/readmodels/provider.py:582`). B8 evaluates five research gates and a nine-rung
  platform ladder; those are not the eight things that list names, and mapping them onto it would be a
  relabelling.
- **`STALE_PROGRESS` and `PROGRESS_STALLED`** are the same watch under two names
  (`core/sentinel/liveness.py:62`, `core/sentinel/thresholds.py:153`) — I-21's id is spelled one way in
  the liveness module and the other in the threshold table. Both resolve to the same watch; neither
  spelling was changed, because the id in the coverage map has to match one of them.
- **I-27 claims 27 proposable commands; `PROPOSABLE` holds 23** (spec-map divergence 6). The four
  missing are not silently added: a proposable command with no implementation behind it is a button
  that does nothing.
- **§14 test 40's *57 real alphas*** is one database's snapshot, not a property, so it is asserted as a
  shape rather than a number.
- **I-14's startup check has no owner** (§32 cases 248, 250, 251): three §24 startup steps are
  described and nothing in B8 runs them.
- **I-30's pre-B8 suite number** is a figure a human reads off a run, and U-17 is the reason it is
  recorded in `b8_review_last_run.json` rather than asserted.

## Divergences between a numbered case and its test

Twelve, all machine-checked: the eight in [`B8_SPEC_CASE_MAP.md`](B8_SPEC_CASE_MAP.md) and the four in
[`B8_EXPANDED_COVERAGE_MAP.md`](B8_EXPANDED_COVERAGE_MAP.md). Each is in the map's own divergence
section with its reasoning; in one line each:

| # | Case | Divergence |
|---|---|---|
| S1 | §32 case 134 | An out-of-sample weight-band warning has no event type to be carried on. |
| S2 | §32 case 229 | §40 check 3 counts `sha256(` sites and B8 has none — see the `b8_hash` row above. |
| S3 | §32 cases 248, 250, 251 | Three §24 startup steps have no owner in B8. |
| S4 | §14 test 32 | The three Expert-tier gates are not implemented; the row names a human owner. |
| S5 | §14 test 40 | *57 real alphas* is one database's snapshot. |
| S6 | §14 test 53 | *27 proposable commands* against `PROPOSABLE`'s 23. |
| S7 | §14 test 73 | No B8 test renders a UI screen — §11's substitution runs against read models. |
| S8 | §14 test 76 | The six-part command rule has nothing in B8 to apply to. |
| C1 | N-11 | Names a trigger the store does not have; the invariant is enforced by a different one. |
| C2 | N-83, N-84 | Review checks, not test functions — owned by `scripts/b8_review_gate.py`. |
| C3 | §35.2 | Names three tests; one of those names exists. |
| C4 | §35 | Names twenty-four tests; **nine** of those names exist. A naming divergence, not a gap — no SEC id is in *Not covered*, and e.g. `test_any_row_in_any_security_table_is_safe_to_paste` carries SEC-01 and SEC-02 together. The spec's names are kept and struck through rather than replaced, so a reviewer searching for the name they are holding finds the row. |

## Open human acceptance items

`B8_EXPANDED.md` §36 items 13–17 cannot be closed by code, and are **open**. They are listed rather
than dropped because a passing suite says nothing about any of them.

| Item | What a human has to do | Owner |
|---|---|---|
| 13 | Confirm in writing each row of §1.4, or leave it `UNVERIFIED` with a named owner — U-4's two weight limits and U-5's three transcribed ratios | unassigned |
| 14 | Measure, or explicitly accept as unmeasured, every `[UNMEASURED]` figure in §27 and every threshold in `thresholds.py` | unassigned |
| 15 | Own the `UNKNOWN` quarantine and the `DECIDED`-not-`ACTED` queue, with a stated maximum time-to-look | unassigned |
| 16 | Read the AI's capability set line by line | unassigned |
| 17 | Confirm the timezone rule for distinct submission days (U-6) | unassigned |

Item 18's live-UI clause is done. Items 19 and 20 are held by the gate's whole-suite floor and by the
submission tests. Three §14 rows also name a human rather than a test — 32 (the Expert-tier gates), 84
and 85 — and appear in the spec map's *Not covered* table with that owner recorded.

B7's six §36 human-only items and B6's open contract questions (including §5.4's `snapshot_hash`
material) are likewise still open; B8 closed none of them, and
`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md` C0–C21 remains specification with no implementation.

## Residual engineering risks

- **The packet→`Metrics` seam is built, and it reports that the platform fixture cannot fill it.**
  `core/runtime/metrics_adapter.py` maps a B7 packet to `gates.contracts.Evidence` through a declared
  three-entry alias table (`sharpe`, `fitness`, `turnover`) and computes no aggregate ever. Run against
  `tests/fixtures/record_sets_sample.json` — the only real platform response in this repository — it
  fills **nothing**: both `yearly-stats` rows are per-year rows (2019, 2020), the set carries no
  whole-period row, and all three ladder metrics come back `NOT_EVALUATED` with reason
  `NO_SUMMARY_ROW`. The adapter identifies the whole-period row structurally (a row whose `year` cell
  does not parse as a year), because `RecordSetTable` does not store the declared column types and the
  alpha `is`-block field names are documented nowhere here. **A human has to answer which source
  supplies the IS figures** — a whole-period row this fixture omits, or `read_alpha`'s `is` block —
  and until then the honest output is an absence. Averaging the per-year rows would erase the question,
  and a test pins that it is not done.
- **Three caps live in two places.** `core/sweep/limits.py` and the two database triggers agree today.
  The triggers are what make a drift loud, so they must not be relaxed to `WARN`.
- **The frozen digest invites a lazy fix.** When B4 legitimately changes, `frozen_paths` fails and the
  tempting repair is to paste the new digest. The gate cannot prevent that; the test asserting the pin
  is live can only prove it is not a placeholder. Read the diff, then update the constant in the same
  commit that made the change.
- **`FRESHNESS_STATES` is a copy.** Import-time equality plus a test is the whole of its protection. If
  either is removed, a state added to the store will not reach the read models and the screen will
  render a state it does not know as `UNKNOWN` — quietly correct, and wrong.
- **Six spec rows and two expanded ids name an owner rather than a test.** They are the rows most
  likely to read as covered a year from now; the guards keep an exemption from going stale in one
  direction, but nothing makes an unassigned owner become assigned.


