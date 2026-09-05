# B7 Results — Simulation Engine & Multisim

## Status

Implementation and automated verification are complete for the B7 code scope, and §36.1's
acceptance bar is now machine-checked rather than asserted: both evidence maps are parsed by
tests, so a case or identifier with no real test behind it fails the suite.

The human-only acceptance items in `B7_EXPANDED.md` §36 remain explicitly open below. They are
not represented as complete merely because code tests pass.

## Implemented

- Deterministic batch packing by the five platform-shared settings, including the
  single-object path, 2..10 array path, stable child correlation ids, and the fixed
  10 -> 5 -> 2 -> 1 resource-shrink ladder.
- Write-ahead submission journal, idempotent replay keys, unknown-state quarantine,
  conservative 4xx/5xx/timeout handling, startup reconciliation, and no resubmission
  during reconciliation.
- Checkpointed `SUBMIT_BATCH`, `POLL_PARENT`, `FETCH_CHILD`, `FETCH_RECORD_SETS`,
  `LOCAL_SCREEN`, and `RECONCILE` handlers. Polling honours `Retry-After` and detects
  stale progress from B7 rows rather than queue state.
- Per-child fan-out with distinct `WARNING`, `ERROR`, `TIMEOUT`, `FAIL`, and `UNKNOWN`
  outcomes; one statistical ledger row per child, including unresolved outcomes.
- All 19 record sets with per-set `AVAILABLE`, `MISSING`, `NOT_FETCHED`, and `UNKNOWN`
  states. Correlation is based on `daily-pnl`; cumulative PnL is refused.
- Immutable, deterministically hashed evidence packets with explicit simulation path,
  quota cost, promotion eligibility, missing evidence, coverage verdict, and provenance.
- Optional BrainLabs local screening with lazy SDK detection. SDK absence is an explicit
  unavailable state; local rows are `BRAINLABS_LOCAL`, `quota_cost=UNKNOWN`, and never
  promotion-eligible.
- Narrow Quartermaster submission/read boundary with no HTTP client reachable from B7
  modules, credential-safe redaction, bounded response ingestion, and machine-actor
  rejection for human quarantine resolution.
- Additive Trial Record migration 10: nullable `simulation_path`, `quota_cost`,
  `parent_simulation_id`, and `child_index`, with a plain unique child-slot index.

## Evidence index

§36.1's bar is a list of identifiers — "tests 1–60 unchanged, plus 61–168, plus I-01…I-22,
P-1…P-6, N-01…N-52, SEC-01…SEC-24, A-1…A-10" — and a passing suite cannot show that any
*particular* one of those 282 rows was considered. Two documents close that gap, and both are
parsed by tests so a citation cannot rot behind a rename:

| Document | Covers | Guarded by |
|---|---|---|
| [`B7_SPEC_CASE_MAP.md`](B7_SPEC_CASE_MAP.md) | §14's cases 1–60 and §32's cases 61–168 | `tests/test_b7_spec_cases.py::test_every_spec_case_has_a_named_home` |
| [`B7_EXPANDED_COVERAGE_MAP.md`](B7_EXPANDED_COVERAGE_MAP.md) | I-01…I-22, P-1…P-6, N-01…N-52, SEC-01…SEC-24, A-1…A-10, §35.2 | `tests/test_b7_expanded_contracts.py::test_every_expanded_identifier_has_a_named_home`, `::test_every_paired_id_lists_both_halves`, `::test_every_node_id_in_the_coverage_map_exists` |

The guards resolve every `tests/<file>.py::<function>` citation against the cited module's
**AST**, not against a text search: a text search finds the name in a docstring and calls a
deleted test covered. Both guards also re-derive the maps' own closing counts from their
tables, because a tally maintained by hand beside a machine-readable table drifts.

Case 1–168 coverage, computed by the guard rather than claimed: **146 pre-covered** by tests
that already existed, **22 newly cited** in `tests/test_b7_spec_cases.py` (of which **7** had
no other home at all), **11** rows carrying a recorded divergence. `146 + 22 = 168`.

## Review gate

`scripts/b7_review_gate.py` is the one command that answers "is B7 still green", in the same
three-step shape as B6's:

```bash
python scripts/b7_review_gate.py --quick   # expanded + focused
python scripts/b7_review_gate.py           # + full regression
```

It writes machine-readable evidence to `docs/backend/b7_review_last_run.json` and exits
non-zero on any failure, any count below a baseline, or any warning above the ceiling.
`min_passed` is a **floor**, not an equality: it catches tests silently ceasing to be
collected without failing every time somebody adds one. Raise the floors when the suite grows;
never lower one to make a run go green.

The gate's own parser is tested (`tests/test_b7_review_gate.py`), including the three defects
B6's gate shipped — a hardcoded `"python"` that does not exist on `python3`-only hosts,
repo-relative paths that report a clean "0 passed" when invoked from a subdirectory, and
`warnings`/`warning` counted separately and summed so every run doubled its warning count.
One assertion is B7's own: every `tests/test_b7_*.py` module on disk must be named by the
focused step, so a new B7 test file cannot quietly go unrun on `--quick`.

## Verification

Real numbers, this pass, on this interpreter:

| Step | Result |
|---|---|
| expanded (`test_b7_expanded_contracts.py` + `test_b7_spec_cases.py`) | **52 passed** |
| focused (20 B7 modules + the gate's own tests) | **1591 passed, 1 skipped** |
| full repository regression | **2921 passed, 1 skipped, 5 warnings** |

The full-repository row is the count on the day B7 shipped. It is `5117 passed, 1 skipped,
5 warnings` measured 2026-09-06, and the gate's `full` floor was raised from `2900` with it — a
floor that sits thousands of tests below the real suite reports green while most of
the repository has stopped being collected. The floor is one number held identically by all three
review gates; `tests/test_doc_code_reconciliation.py` fails if they diverge, and it fails if this
sentence stops naming the number they hold, which is how it came to be corrected here.

The 5 warnings are pre-existing `PytestReturnNotNoneWarning`s in `tests/test_ollama.py` and
`tests/test_simulation_fix.py`; neither is B7's, and the gate's ceiling is set at 5 so a sixth
fails the run.

No live WorldQuant endpoint, credential file, `.env`, or BrainLabs SDK was used. The job tests
exercise the real reserve → journal → submit → poll → fan-out → 19 record-set reads → packet
path, and separately cover budget refusal, cache hits, resource shrink, unknown external
state, restart reconciliation, local screening, and the read-model DTOs.

## Deviations from the spec as written

Eight modules carry a docstring saying a deviation is "recorded in `B7_RESULTS.md`". This is
that record. Each row is a place the implementation reads differently from `B7.md` /
`B7_EXPANDED.md`, with the reason and the test that pins the behaviour actually built. None is
a silent choice: the point of writing them here is that a reviewer can disagree with one.

| Where | Spec as written | As built, and why |
|---|---|---|
| `core/simulation/batch_packer.py` | §9.1's `pack()` signature | Takes `hypothesis_version_id` as well. §5.2 derives the child correlation id from it, and the ids are minted in the packer because they must exist *before* the POST — a correlation id assigned after the POST cannot be the thing the POST was recorded under. Pinned by `tests/test_batch_packer.py::test_batch_hash_stable_across_processes`. |
| `core/simulation/determinism.py` | S-11: "exactly one `sha256(` call site across B7" | **Zero** call sites. The canonical form and the digest come from B2's `core.contracts.identifiers`, which is already what B5 hashes with, so there is no second implementation to drift because there is no first one. This is S-11's guarantee held one level tighter, not relaxed. Pinned by `tests/test_b7_expanded_contracts.py::test_single_hash_implementation`. |
| `core/evidence/packet_builder.py` | §9.8's `build()` signature | Takes `tables`, `created_at` and `schema_version` in addition. A `RecordSetRef` is a name plus an availability and carries no rows, so the coverage ratio and the PnL series cannot be computed from the signature as written; reading a clock inside `build` would make the same inputs hash differently on every call; and E-26's late-arriving record set has to become a new packet at a version the caller chooses. `smoothing` and `missing_evidence` are parameters *only* so that a non-`"NONE"` smoothing and an explicit `None` are refusals with reason codes rather than impossible states. |
| `core/simulation/jobs.py` | §11's table: "reserve → pack → submit → record" | Packs first. The reservation is sized in children and the number of children per parent is what packing decides, so reserving first means reserving for a batch that does not exist yet. Everything after is §23.2 unchanged: the `INTENT` row commits, the POST happens with no transaction open, the journal edge is a second transaction. |
| `core/evidence/coverage_check.py` | §9.9's signature | Takes the decoded `table`. Same reason as the packet builder: availability and the arithmetic have to live in one function for "unavailable never reaches the arithmetic" to be checkable rather than a convention. Availability is checked *before* the data, so a stale table for a since-`MISSING` set still yields `UNKNOWN`. |
| `core/simulation/sim_store.py` (`SUPPORT_TABLES`) | §40.1 expects fourteen `sim_*`/`ev_*` tables; §23.4 of the same document mandates a fifteenth (`sim_journal_open`) | Both readings are kept true by naming the split: `REQUIRED_TABLES` is §7's fourteen, `SUPPORT_TABLES` is the machinery (`sim_journal_open`, `sim_schema_version`), and the verification script reports machinery as machinery. |
| `core/simulation/sim_store.py` (`EXTRA_TRIGGERS`) | §7.1 names thirteen guards | Additive guards for tables §7 marks insert-only or immutable but §7.1 does not name, including `trg_sim_journal_no_delete`. Each closes a direct-`INSERT`/`UPDATE` path an application check cannot, which is §7.1's own stated reason for preferring triggers. SQLite takes one event per trigger, so a guard written `BEFORE UPDATE OR DELETE` in prose is two triggers here (`_SPEC_DELETE_LEGS`). |
| `core/simulation/reconciler.py` | §30.2's fifth rung: "look up alphas by the 6 recomputed correlation ids" | **Open contract question, not a shortcut.** That rung needs an alpha *search*; the only documented alpha read is `GET /alphas/<alpha id>` by id (`2.md:4903-4912`). §29 permits documented endpoints only and §1.4 says an unresolved capability refuses rather than guesses, so rung 4 records `NO_DEFINITIVE_READ_AVAILABLE` and holds. An attempt whose POST outcome was never observed and which left no id behind can only be closed by a named human. |

### Where the security and shape scans are aimed

§35's SEC-17/18/19 and §35.2 all spell their sweep as "every module under
`core/quartermaster/`". That is B3's directory. B7's modules live under `core/simulation/` and
`core/evidence/`, so the scans as written would measure B3 and pass B7 vacuously. Every one is
aimed at B7's real packages, and §40/§40.1/§40.2's file-existence checks likewise.

§35.2's count is kept in both directions rather than one: under B7 exactly one module may call
the Quartermaster's `submit`, and under B3 exactly one module besides the Quartermaster itself
may — `core/quartermaster/b7_boundary.py`, the narrow seam that holds the session B7 is
forbidden to hold (S-3). If either count becomes two, I2 is gone.

A-8's redirect refusal lives in that same boundary, which is why the adversarial file asserts
both that a redirect is refused and that an on-platform answer stating its own url is *not*
refused: the check has to distinguish a host change from a self-reference.

### Smaller recorded choices

- **`ledger_row_key` is nullable at the column, and I3 is enforced at the method boundary.**
  A `NOT NULL` column would have made the migration non-additive over populated databases.
  `tests/test_b7_spec_cases.py::test_a_ledger_row_without_a_key_is_refused_rather_than_counted`
  is where the refusal lives.
- **A cache hit still writes a ledger row.** It costs no quota and it is still a trial; I3 says
  every attempt is counted, including the ones that cost nothing.
- **N-09 has a runtime guard as well as §23.2's structural one.** The structural test proves no
  module *can* POST inside a transaction; the runtime guard refuses if one somehow does. The
  first is the policy, the second is the backstop.
- **`record_reconciliation_attempt` carries a rowcount guard** (§23.1's `_guard`), like every
  other conditional UPDATE, so a lost compare-and-swap is `LOST_COMPARE_AND_SWAP` rather than a
  silent no-op.
- **§32's case text names 88 tests that the suite spells differently.** The names in §32 are
  descriptions, not identifiers; `B7_SPEC_CASE_MAP.md` is the mapping, which is why it is
  parsed by a test.
- **`batch_id_for`'s derivation changed** to avoid a real primary-key collision between two
  batches that shared every shared setting, and **`store=` was added to the tests' `build()`
  helper** so a test can supply its own store rather than reaching into a fixture's.

## Divergences between a numbered case and its test

Ten are recorded in `B7_SPEC_CASE_MAP.md`'s `## Divergences` section and cited inline from the
rows they affect; the coverage map cites the same numbers. Nine are design choices with the
reasoning written down. One is not:

**Divergence 10 (case 124 / E-37 / A-7) is open for a human.** The duplicate-alpha check runs
at the method boundary (`SimStore.child_claiming_alpha` + `ChildFanout._refuse_duplicate_alpha`)
and is scoped to one parent. Two children of *different* parents naming the same alpha is
therefore not caught, and whether that should be caught is a question about what the platform
can legitimately do, not a defect to fix in passing.

Two others worth a reviewer's eye, both about what a refusal *is*:

- **Divergence 8 (cases 157, N-42, N-52).** A replay hash mismatch on a *batch* is reported and
  quarantined, never raised — `determinism.py` returns the fact and the caller decides, because
  the caller is what also has to quarantine the artefact. On a *packet* it raises. Both are
  refusals; only one unwinds the stack.
- **Divergence 5 (case 91).** An unmatched **400** is `VALIDATION`/`REJECTED`. `UNKNOWN` is
  reserved for an unmatched 5xx, a timeout, and the ninth status string. A 400 we cannot parse
  is still the platform telling us it refused.

## Open human acceptance items

The following cannot be closed by an automated test and remain open until written down by the
owner, as required by `B7_EXPANDED.md` §36 (items 11 and 14 are human-only by construction):

1. Pager owner and maximum acceptable time-to-look for `UNKNOWN` quarantines.
2. Confirmation or named owner for the `[UNMEASURED]` figures in §27.
3. Walk-through of every `UNVERIFIED` platform fact in §1.4.
4. Written confirmation that no submission path exists that a human did not click.
5. A decision on divergence 10 above: whether the duplicate-alpha check should be scoped wider
   than one parent.
6. A decision on §30.2's fifth reconciliation rung, which has no documented endpoint to stand
   on.

The FASTEXPR-to-Python BrainLabs translator remains non-blocking and intentionally out of
scope. Platform facts explicitly marked `UNVERIFIED` or `[UNMEASURED]` remain marked.

## Residual engineering risks

- B3's legacy `qm_attempt_ledger` is reservation-granular; B7's per-child statistical ledger is
  supplied through the additive `BudgetGate.record_attempt` adapter
  (`research_pipeline.budget_ledger_sink`, the R-5 seam).
- The B7 boundary reaches B3's private `_http_request` seam for read-only calls; a B3 rename
  will fail at construction and must be updated together. Nothing under `core/simulation/` or
  `core/evidence/` may name it, and a test asserts that.
- Local screen row and B5 ledger writes are separate database transactions because the stores
  are owned by different modules; replay keys make the ledger write idempotent.
- The schema-version envelope is intentionally outside packet hash material, so a new packet
  schema over identical evidence can share the evidence hash while retaining a distinct packet
  id. `packet_id` is `f(child_id, config_hash, schema_version)`, which means a late-arriving
  record set changes the *hash*, not the id (divergence 6).
- §30.5's five-outcome parent yields 10 ledger rows but 7 packets: only a child carrying an
  `alpha_id` reaches `FETCH_RECORD_SETS`, so I-13's "10 packets" is 7 by construction
  (divergence 9). Nothing is flattened and nothing is lost; the ledger is still per-child.
