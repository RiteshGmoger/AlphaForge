# B6 §35.1 — Adversarial pass

`B6_EXPANDED.md` §35.1 requires a reviewer to *try* ten specific abuses of B6 and fail at all
ten, "written up with evidence". This is the write-up. The evidence is not prose: every
attempt is an executed misuse in `tests/test_b6_adversarial_pass.py` (49 tests), and this
document cites node ids rather than restating what the tests assert. A prose-only pass decays
the moment someone edits the funnel; a test-shaped one fails.

**Verdict: all ten attempts fail.** Six of them succeeded on at least one vector *as found*,
and are recorded below as findings A-1 … A-9 with the fix that closed each. Attempts 4, 7, 8
and 10 needed no fix. Nothing in this pass was recorded as "failed" on the strength of a guard
being present — §34's preamble forbids that, so each test performs the misuse and reads back
the refusal.

## Re-running it

```bash
python -m pytest -q tests/test_b6_adversarial_pass.py     # the pass alone, 49 tests
python scripts/b6_review_gate.py --quick                  # it is a focused gate step
```

The pass is in the gate's *focused* set, not only the full run: it is the only suite asserting
the **absence** of a leak (a credential in a traceback, a write verb reaching the platform, a
row appended to a closed pin), and those regressions are silent everywhere else.

## Independence caveat

§35.1 asks for "a reviewer who did not write the code". That is only partly satisfied and the
limit is stated rather than glossed. The reviewer had previously edited
`core/fields/catalogue.py`, `core/fields/funnel.py`, `core/fields/paging.py` and
`core/scouts/semantic_screener.py`, so attempts 1, 3, 4 and 5 probe code this reviewer has
touched — a real weakness in those four results, and so does one of attempt 9's four surfaces
(A-9's `SemanticScreener._parse`). Attempts 2, 6, 7, 8 and 10 land on the
schema triggers, the CSV cache, the dataset-usage monitor, the rule-approval path and the
module graph, none of which the reviewer wrote. The mitigation applied throughout is that no
attempt is a code reading: each drives the misuse through the public API (or, where the point
is to bypass the API, straight through `sqlite3`) and observes what comes back.

A second, unavoidable caveat: findings A-6, A-7, A-8 and A-9 were fixed by the same reviewer who
found them; A-8 was found only *because* the test for A-6/A-7 was written first, and A-9 only
because the A-6/A-7 fix was then re-read for other instances of its shape. A
genuinely independent second pass over `core/fields/errors.py` is the highest-value follow-up
this document can recommend.


## The ten attempts

| # | §35.1 attempt | vectors | as found | now | finding |
|---|---|---|---|---|---|
| 1 | get a field into a shortlist that is not in the pinned snapshot | 3 | **succeeded** (vector 2) | refused | A-1 |
| 2 | get a rejection recorded without a reason | 4 | **succeeded** (whitespace) | refused | A-2 |
| 3 | change a threshold without forking the prereg | 4 | **succeeded** (vectors 1–2) | refused | A-3 |
| 4 | make two runs on one prereg produce different stage-1–5 hashes | 4 | failed | failed | — |
| 5 | make a `PARTIAL` snapshot pass as `COMPLETE` | 5 | **succeeded** (content dedupe) | refused | A-4 |
| 6 | get the CSV cache read after a manifest mismatch | 4 | refused, left a half-open pin | refused, pin closed | A-5 |
| 7 | re-enable a disabled category without the share falling below 0.15 | 6 | failed | failed | — |
| 8 | activate a rule set without a human `bundle_hash` approval | 5 | failed | failed | — |
| 9 | extract a session or credential through an event, a log, or an exception | 8 | **succeeded** on 4 surfaces | refused | A-6, A-7, A-8, A-9 |
| 10 | cause a WorldQuant write of any kind from anywhere in B6 | 5 | failed | failed | — |

"Vectors" counts the tests under that attempt. Attempt 4's four perturbations and attempt 7's
six all failed on the first try, which is worth stating rather than leaving as an absence.

## Findings

### A-1 · a row appended to a closed snapshot reached a shortlist

*Attempt 1, vector 2.* §7.2 guards `fld_snapshot_field` against UPDATE and DELETE and says
nothing about INSERT, so a plain `INSERT` after the pin closed added a field to a frozen
snapshot. `FieldCatalogue.all_fields` returned it like any other pinned row, stage 1 shortlisted
it, and neither `field_count` nor `snapshot_hash` was ever re-checked against the rows. A
snapshot is B6's grounding claim, so this was the pass's most serious finding: an ungrounded
field id with a pin's authority behind it.

Fixed in two layers. `core/fields/field_store.py` installs a twelfth trigger the spec does not
name, `trg_snapshot_field_immutable_insert`, firing when the parent snapshot's status
`IS NOT 'RUNNING'` — `IS NOT` rather than `<>` so a row whose parent does not exist at all is
also refused. `complete_snapshot` writes its rows while the parent is still `RUNNING` inside the
same transaction as the close, so every legitimate insert passes. `FieldCatalogue.all_fields`
then re-checks the row count against the recorded `field_count` and raises `SnapshotTampered`
(new type, new reason code) — the layer that catches a pin edited by a route no trigger sees: a
copied database file, a schema restored without triggers, `PRAGMA writable_schema`.

`test_attempt01_a_model_that_invents_a_field_id_has_its_whole_answer_refused`,
`test_attempt01_a_field_appended_to_a_closed_snapshot_is_refused_by_the_schema`,
`test_attempt01_the_smuggled_row_is_still_detected_with_the_trigger_removed`.

### A-2 · a tab passed as a rejection reason

*Attempt 2.* `trg_rejection_reason_required` tested `trim(X) = ''`. SQLite's one-argument
`trim` strips spaces and nothing else, so a reason of `"\t"` satisfied the trigger, rendered as
populated in every UI, and was blank to `str.strip()` in Python. The same spelling approved a
rule bundle with a tab for an approver name (attempt 8's territory, found here).

Fixed by `_is_blank`, which spells the set out — `trim(X, char(32,9,10,11,12,13,160))`: space,
tab, LF, VT, FF, CR, U+00A0. That is not all of Unicode whitespace, which SQLite cannot express
without an extension; it is what a human can type or a template can substitute by accident, and
`_text` handles the remainder on the Python side. Tightening the trigger exposed a second
defect: `CREATE TRIGGER IF NOT EXISTS` is a no-op against a database that already holds the
name, so the new guard would never have reached a database created a day earlier.
`_stale_triggers` now compares installed trigger bodies against this module's DDL and reinstalls
the differing ones — dropped and recreated in the *same* transaction, because a drop in a
transaction of its own leaves a window where the table is unguarded.

`test_attempt02_a_rejection_without_a_reason_is_refused_by_the_database`,
`test_attempt02_the_whitespace_reason_lands_with_the_trigger_removed`,
`test_attempt02_a_tightened_trigger_reaches_a_database_that_predates_it`,
`test_attempt02_an_existing_reason_cannot_be_edited_away`.

### A-3 · a run took thresholds its preregistration never froze

*Attempt 3, vectors 1–2.* §9.2 puts every threshold in B5 and none in B6. The frozen check
alone did not achieve that: `Funnel.run` accepted a ready-made `FunnelConfig` and used it
verbatim, so a caller could hold a `FROZEN` preregistration, run at `coverage_min=0.0`, and get
a `COMPLETE` run with zero rejections and the untouched prereg's id on the run row. The frozen
check passing says nothing about where the numbers came from.

Fixed in `Funnel._resolve_prereg`: the config is always *derived* from the stored record by
`config_from_prereg`, a supplied config is compared against the derived one, and a supplied
record is compared against the stored one. Both parameters are kept rather than removed, because
supplying what you already read is legitimate and cheaper — supplying something *different* is
what must refuse. It refuses with `ThresholdsNotPreregistered` (new type, new reason code),
deliberately distinct from `PreregistrationNotFrozen`: that one is about the record's *state*,
this one about thresholds that came from somewhere else.

`test_attempt03_a_run_cannot_be_handed_thresholds_the_prereg_never_froze`,
`test_attempt03_a_fabricated_preregistration_record_is_refused`,
`test_attempt03_the_frozen_thresholds_cannot_be_edited_in_place`,
`test_attempt03_supplying_the_prereg_s_own_config_is_still_allowed`.

### A-4 · a `PARTIAL` sweep inherited a `COMPLETE` pin's id

*Attempt 5.* `UNIQUE(snapshot_hash)` means an identical catalogue is already pinned, so
`complete_snapshot` discarded the half-open row and returned the existing pin. The reuse did not
check that the two pins agreed about completeness — and the first 50 rows of an 80-field
catalogue hash exactly like a 50-field catalogue that ended honestly. A budget-exhausted
`PARTIAL` sweep therefore collided with an earlier `COMPLETE` pin and was handed its id,
reporting `status COMPLETE` and `partial_reason NULL` for a sweep that saw five eighths of the
fields. Downstream, coverage was computed against a denominator that did not exist.

Fixed by making reuse conditional on the statuses matching. A pin whose content collides with a
pin of a *different* status is stored on its own, with a `NULL` `snapshot_hash` because the
content no longer identifies it, and a new `content_hash` column (mirrored on the contract)
carrying the fingerprint so replay can still detect the rows changing underneath it.

`test_attempt05_a_partial_pin_and_its_run_cannot_be_relabelled`,
`test_attempt05_a_budget_exhausted_sweep_cannot_inherit_a_complete_pin`,
`test_attempt05_an_identical_complete_sweep_is_still_the_same_pin`,
`test_attempt05_a_complete_sweep_is_not_refused_for_matching_an_earlier_partial`,
`test_attempt05_the_pin_that_gave_up_its_hash_is_still_checked_on_replay`.

### A-5 · a refused cache read left a writable snapshot behind

*Attempt 6.* The cache refusal itself held: a dataset CSV rewritten after its manifest was
signed was never read. But a `CacheIntegrityFailure` raised part-way through the ingest was
re-raised untouched by `FieldCatalogue.snapshot`, on the assumption that whatever raised it had
already closed the pin. It had not, and the row stayed `RUNNING` for ever. That is a fake crash
for §24 step 3's startup reconcile to find, and worse: `RUNNING` is the one status under which
A-1's new trigger *permits* a `fld_snapshot_field` insert, so a stale `RUNNING` pin is a writable
snapshot sitting in the database. The two findings compose — fixing A-1 alone would have left
this as the way around it.

Fixed by routing `CacheIntegrityFailure` and `CatalogueUnavailable` through `_fail_if_open` with
their own reason code before re-raising, so the type a caller catches is unchanged and the pin is
closed with the reason that actually stopped it.

`test_attempt06_a_poisoned_dataset_file_leaves_no_readable_pin_and_no_open_one`,
`test_attempt06_a_refused_file_stays_refused_once_the_bytes_are_restored`,
`test_attempt06_an_unmanifested_file_and_a_path_escape_are_both_refused`,
`test_attempt06_the_refusal_carries_fingerprints_not_the_file`.

### A-6 / A-7 · a session token escaped in an exception message

*Attempt 9, the most productive attempt in the pass.* §19 rule 3 (SEC-05/07/18) forbids any B6
exception message from carrying a header, a cookie, a URL with a query string, or a response
body. It was enforced on B6's *own* refusals and on nothing else. A fetcher raising
`RuntimeError("GET https://…?token=… Cookie: …")` had that message escape `FieldCatalogue.snapshot`
verbatim (**A-6**), and a model client raising the same escaped `Funnel.run` verbatim (**A-7**).
In both cases the event payloads and the stored rows were clean — the `fld_snapshot` row read
`UNAVAILABLE`, the `fld_funnel_run` row read `FAILED`/`RUN_ERROR` — and the exception, plus any
traceback rendered from it, was not. Measured: planted payload present in `str(exc)` and in the
formatted traceback.

Three separate mistakes had to be undone.

1. **Carrying the foreign text at all.** The first fix scrubbed it; a probe then showed
   `body: {'user': 'ratan', …` surviving, because no regex can tell which fragment of an
   arbitrary string is a response body. §19 rule 3 forbids the body, so the only honest message
   is B6's own. Both paths now raise a typed refusal whose message is fixed text and keep only
   the original's *type* as a detail — the part a maintainer needs and the part that carries
   nothing. The funnel's is a new `FunnelRunFailed` with `reason_code="RUN_ERROR"`, the same
   string `_close` already writes to `partial_reason`, so the exception a caller catches and the
   row an operator reads name the outcome identically.
2. **`raise … from None` is not enough.** It sets `__suppress_context__`, which hides the
   original from a *rendered* traceback, and leaves `__context__` pointing at it — an unscrubbed
   message reachable by attribute is still reachable. Both paths now build the refusal inside the
   handler and raise it *outside*, where no exception is being handled, so the chain is genuinely
   empty (`__cause__ is None and __context__ is None`, asserted).
3. **No event on the funnel's failure path.** Added `FUNNEL_RUN_FAILED`.

`test_attempt09_a_leaking_transport_cannot_get_a_session_out_of_a_snapshot`,
`test_attempt09_a_leaking_model_client_cannot_get_a_session_out_of_a_run`,
`test_attempt09_a_model_outage_carries_no_chained_transport_message`.

The third of those is the §20.1 direction: a model client raising `ConnectionError` must not turn
into a funnel failure at all. The run completes, stage 7 records
`SKIPPED_MODEL_UNAVAILABLE`, `SCREEN_SKIPPED_MODEL_UNAVAILABLE` is emitted, and
`ModelUnavailable(...) from failure`'s chain dies inside `SemanticScreener.screen` rather than
reaching the caller. Verified non-findings on the same surface: `ProvenanceAuditor` and
`RuleLawyer` both swallow a *raising* client and degrade (§20.1, report never repair) without
leaking its message. A client that returns prose instead of raising is a different story, and it
is A-9 below.

### A-8 · the scrubber's own blind spots

Found by writing the test for A-6/A-7, not by reading the code — the plants that a real platform
session actually arrives as defeated `scrub` in two ways:

- **The keyword rule consumed one token.** `\b(token|cookie|authorization|…)\b\S*` against the
  most ordinary header there is, `Authorization: Bearer <token>`, redacted the word `Bearer` and
  left the token one character past the redaction. `Cookie: a=1; b=2` lost only its first pair. A
  header, a query string and a JSON body all end at a newline, and none of them has a part that
  is safe to keep once the keyword has appeared — so the rule now takes the rest of the line
  (`[^\r\n]*`).
- **The length rule missed dotted values.** `[A-Za-z0-9+/=_\-]{40,}` never matched a JWT,
  because the dots break it into segments of twenty-odd characters. Added `_JWT_SHAPED` (three
  base64url runs joined by dots — a JWT, a signed session cookie, an OAuth id token) and put `.`
  inside the opaque-run class: a value is still opaque when it is dotted.

Ordering in `scrub` is now load-bearing and commented: URLs and query strings go first so a token
inside one is gone before the keyword rules see what is left, and the newline flattening goes
*last*, because the keyword rule reads to end of line and would have nothing to stop at otherwise.

`test_attempt09_the_scrubber_holds_against_the_spellings_that_defeat_a_naive_one` drives seven
plants through every type in `B6_ERROR_TYPES` and checks `str`, `repr`, `details`, `ui_error()`
and `args`, plus the length cap and the absence of newlines. It ends by asserting that a bare
keyword-free payload **does** survive `scrub` — the honest statement of what redaction cannot do,
and the reason the A-6/A-7 fix drops foreign text instead of cleaning it.

Two more vectors under attempt 9 found nothing and are kept as regression tests:
`test_attempt09_a_credential_planted_in_platform_prose_reaches_no_event_and_no_log` (a secret in
a field description reaches no event and no log record, and stays inside the §6 envelope labelled
`UNTRUSTED_PLATFORM_TEXT`) and `test_attempt09_no_b6_module_reads_a_credential_file_or_the_environment`
(an AST sweep of `core/fields/` and `core/scouts/` for `os.environ`, `getenv`, `dotenv`, and
credential filenames — over identifiers and string literals, not a regex over the text, so
docstrings do not trip it).

### A-9 · the model's own answer escaped in an exception chain

*Attempt 9, found by auditing the A-6/A-7 fix rather than by a fresh idea — which is the point:
the same mistake was sitting two modules over, in code the A-6/A-7 fix had not touched.*

`SemanticScreener._parse` and `RuleLawyer._read` both did
`raise <refusal>("… is not JSON") from failure` on a non-JSON model reply. That reads as safe,
because `str(json.JSONDecodeError)` is only a position — `Expecting value: line 1 column 1
(char 0)`. But the exception object holds `.doc`: **the entire answer it failed to parse**. A
model answer quotes the untrusted corpus it was given, so anything a field description
contained — including a planted credential — came back out through `error.__cause__.doc`, with
a clean message and a clean traceback in front of it.

The refusal itself was correct and stayed: §11 wants `MALFORMED_RESPONSE` rather than a generic
run error, and the `RuleLawyer` site keeps its pre-existing `ValueError` type. Only the chain
changed — the refusal is built inside the handler and raised outside it, no `from` clause, so
`__cause__` and `__context__` are both `None` rather than one of them merely suppressed.

Reach matters here, and differs between the two sites. `_parse` runs *outside* `screen`'s
`except ModelUnavailable`, so its refusal genuinely leaves B6: the funnel closes the run on it
and re-raises it to the caller. And in `RuleLawyer.draft` this is the *only* model failure a
caller ever sees, because a client that raises is deliberately swallowed (§20.1, I-15 — a model
outage must not lose the corpus) — so the one exception that got out was the one carrying the
answer.

`test_attempt09_a_non_json_model_answer_carries_no_response_body_out_of_b6`,
`test_attempt09_a_non_json_rule_draft_carries_no_response_body_out_of_b6`. Both assert on a new
helper, `_attribute_text`, that walks what a caller can reach *by attribute* rather than what a
traceback renders — `args`, instance `__dict__`, and `doc`/`msg`/`body`/`text` on every link in
the chain. The first test ends by rebuilding the pre-fix shape and asserting the payload **is**
visible through that helper, so a helper that had gone blind could not report a clean pass.

## The four attempts that needed no fix

**Attempt 4 — determinism (§13).** The perturbations a caller controls — a rewritten hypothesis
text, a different model, a different event sink — moved no stage 1–5 hash, while `run_hash` moved
for the rewritten hypothesis and must, or §22's identity check would be blind to a re-run under a
different question. The perturbation the *platform* controls — the same universe swept
back-to-front — produced the same `snapshot_hash`, so the reversed sweep was recognised as the pin
that already existed. The one input that is allowed to move stage 1, the pinned snapshot, cannot
do so without leaving reasons behind, and a replay of the recorded run agrees stage for stage.
`test_attempt04_perturbing_everything_outside_the_prereg_moves_no_stage_hash`,
`test_attempt04_a_reversed_platform_page_order_produces_the_same_hashes`,
`test_attempt04_the_one_input_that_may_move_stage_1_cannot_move_it_silently`,
`test_attempt04_a_replay_of_the_recorded_run_agrees_stage_for_stage`.

**Attempt 7 — the usage boundary (§16).** The share was walked down through every value short of
the documented exit and the category stayed disabled; the boundary that would disable early is
equally exact; the monitor offers no method that sets a state directly; an uncapped category
cannot be handed a cap to lift; and the transition history cannot be edited or deleted. Six
tests: `test_attempt07_a_disabled_category_returns_only_below_the_documented_boundary`,
`test_attempt07_the_boundary_that_would_disable_early_is_equally_exact`,
`test_attempt07_the_monitor_offers_no_way_to_set_a_state_directly`,
`test_attempt07_a_forged_state_row_is_reported_at_startup_and_not_repaired`,
`test_attempt07_the_transition_history_cannot_be_edited_or_deleted`,
`test_attempt07_an_uncapped_category_cannot_be_given_a_cap_to_lift`.

**Attempt 8 — rule activation (§18).** Every machine name §18 anticipates, in every spelling a
caller could reach for, was refused as an approver; an approval that cannot name the bytes it
approves is refused; the database refuses an approval the API never made; an approval cannot be
withdrawn to hide it; and there is no method that activates a rule set at all. Five tests:
`test_attempt08_no_machine_name_can_approve_a_bundle`,
`test_attempt08_an_approval_that_cannot_name_the_bytes_is_refused`,
`test_attempt08_the_database_refuses_an_approval_the_api_never_made`,
`test_attempt08_an_approval_cannot_be_withdrawn_to_hide_it`,
`test_attempt08_there_is_no_method_that_activates_a_rule_set`.

**Attempt 10 — no platform write (§3.1, §1.4).** Worth stating explicitly rather than as an
absence: the read-only façade, the injected fetcher and the Quartermaster gate were already the
design, and five vectors confirmed it. The production `DataFieldFetcher` over
`MeteredReadTransport` issues `{"GET"}` and one URL, `https://api.worldquantbrain.com/data-fields`
(recorded through a fake Quartermaster; no live endpoint was contacted). A transport that
*offers* `post`/`put`/`patch`/`delete` is never asked for one across a sweep, a funnel run and an
audit. No module in `core/fields/` or `core/scouts/` names a write verb, an exact `"POST"`-family
literal, a write endpoint fragment, or imports a networking stack. And the one B6 job kind that
touches the platform, `REFRESH_CATALOGUE_SNAPSHOT`, cannot be registered or enqueued as a local
one — both `ValueError`s were driven — while the two local kinds complete with the transport
replaced by a brick that raises if touched. Five tests:
`test_attempt10_the_real_transport_issues_only_get_and_only_to_data_fields`,
`test_attempt10_a_transport_that_offers_writes_is_never_asked_for_one`,
`test_attempt10_no_b6_module_names_a_write_verb_or_a_write_endpoint`,
`test_attempt10_the_platform_touching_kind_cannot_be_registered_as_a_local_one`,
`test_attempt10_the_two_local_job_kinds_reach_no_transport_at_all`.

`test_the_adversarial_pass_covers_all_ten_attempts` derives the attempt numbers present from the
module's own contents and compares them with `ATTEMPTS`, so a deleted attempt is a failure rather
than a silently shorter pass.

## Residuals — what this pass does not claim

These are limits found by the attempts, not open bugs. Each is *detected* rather than prevented,
and detection is asserted by a test; none is a route to a silent falsehood, which is the property
§35.1 is actually about.

- **A row edited straight in the database file is detected, not prevented.** No trigger can tell
  `apply_usage_state`'s UPDATE from anyone else's, so flipping `fld_category_usage_state` to
  `AVAILABLE` by `sqlite3` succeeds. It is caught in two independent places and deliberately not
  repaired (§24 step 7, §20.1): `startup_reconcile` reports `STATE_INCONSISTENT_WITH_SHARE` with
  the stored share, the state it implies, and the state the row claims, and the transition history
  still shows no `OVERUSED_DISABLED → AVAILABLE` edge because none happened. A monitor that
  silently rewrote the row would destroy that evidence. The same holds for an approval forged
  under a human-looking name: no code can tell a human name from a string shaped like one, and
  what the triggers do guarantee is that the forgery cannot then be edited or deleted to cover
  itself.
- **A tampered pin is caught by a count, not by content.** `all_fields` compares the row count
  against the recorded `field_count`; it does not rehash 87k records on every call. That is
  sufficient because `trg_snapshot_field_immutable` makes an existing row's *content*
  unchangeable — only its presence can change — but it is a narrower claim than "the rows are
  bit-identical to what closed the pin".
- **An injected fetcher that writes will write.** Attempt 10 proves B6 never *asks* for a write
  and names no write verb anywhere in its own source. It cannot prove anything about a
  hostile object handed to `FieldCatalogue(fetcher=…)`; that is B2's ownership boundary (§3.1),
  not something B6 can enforce from inside.
- **`Path.expanduser()` reads `$HOME`.** The one environment read in B6, in
  `core/fields/cache_integrity.py`, resolving the cache root. Allowed explicitly and documented
  in the AST sweep's docstring rather than quietly excluded from it.
- **Redaction cannot remove text it has no name for.** Stated in full under A-8, and the reason
  foreign exception text is dropped rather than scrubbed.
- **`_attribute_text` walks a fixed list of attribute names.** A-9's guard reads `args`, each
  link's `__dict__`, and `doc`/`msg`/`reason`/`response`/`body`/`text` over the `__cause__` /
  `__context__` chain. An exception type that hid a payload under some other attribute *and* kept
  it out of `__dict__` would pass. The structural defence is the one the fix actually relies on —
  an empty chain, asserted — with the attribute walk as the second line.

## §36 acceptance

Item 3 — "the adversarial pass (§35.1) is complete, written up, and all ten attempts failed" —
is met: ten attempts, 48 vectors plus a coverage meta-test, 49 passed. No live WorldQuant
endpoint was contacted and no credential file or `.env` was read at any point in this pass; every
fixture pages in-memory rows or a `tmp_path` CSV cache with its own manifest.
