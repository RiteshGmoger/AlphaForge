# B6 §32 Spec Case Map (52–129)

## What this is

`B6_EXPANDED.md` §32 numbers 78 new test cases, 52 through 129. §36's first acceptance item
is that they pass. This document says, for each one, **which test enforces it** — as a node
id you can run — and names the five places the implementation reads differently from the case
as written: four by design, and one because §32 and §5.4 contradict each other.

## Why it exists

Running the suite cannot verify "cases 52–129 pass": nothing in the suite knows that case 96
is about a manifest. Before this map, the claim was unsubstantiated in both directions — some
cases had a test under a name that never mentioned the number, and thirteen had no test
anywhere.

`tests/test_b6_spec_cases.py::test_every_spec_case_has_a_named_home` parses this file and
asserts every case 52–129 has a row, every row names at least one test, and every node id
resolves to a function that really exists. A stale citation here is a failing test, not a
comfortable sentence.

## How to read it

- **Enforced by** — run it. Where several tests share a case, the first is the primary.
- **Note** — empty when the test asserts the case as written. Where it says *divergence*, the
  implementation does something different on purpose and the reason is spelled out in
  [Divergences](#divergences) below.
- Tests whose names begin with the case number (`test_74_…`) were written against the case
  directly; the rest were written against the behaviour and were mapped here afterwards.

---

## Snapshot and paging (52–63)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 52 | content-addressed hash, order-independent | `tests/test_field_catalogue.py::test_two_identical_sweeps_pin_one_snapshot`, `tests/test_b6_adversarial_pass.py::test_attempt04_a_reversed_platform_page_order_produces_the_same_hashes` | |
| 53 | one changed byte changes the hash | `tests/test_b6_spec_cases.py::test_53_a_changed_description_moves_the_prompt_hash_not_the_pin_hash` | **divergence 5** — §5.4 excludes `description` from the hash material |
| 54 | a short page ends paging | `tests/test_field_catalogue.py::test_paging_honours_the_platform_limit_and_pages_explicitly` | |
| 55 | E-2: exactly `limit` rows triggers one confirming request | `tests/test_field_catalogue.py::test_paging_honours_the_platform_limit_and_pages_explicitly` | |
| 56 | drift → `DRIFTED`, no merge, event | `tests/test_b6_core.py::test_paging_reports_drift_and_refuses_a_duplicate`, `tests/test_b6_expanded_contracts.py::test_i06_i08_i09_paging_handles_retry_budget_and_drift` | |
| 57 | E-3: missing total → `PAGING_INCONSISTENT` | `tests/test_b6_expanded_contracts.py::test_n12_n13_n14_paging_invariants` | |
| 58 | F-5: duplicate ids across pages refused | `tests/test_b6_core.py::test_paging_reports_drift_and_refuses_a_duplicate`, `tests/test_b6_expanded_contracts.py::test_n12_n13_n14_paging_invariants` | |
| 59 | request budget is a hard stop | `tests/test_b6_expanded_contracts.py::test_i06_i08_i09_paging_handles_retry_budget_and_drift` | |
| 60 | a retry consumes budget | `tests/test_b6_expanded_contracts.py::test_i06_i08_i09_paging_handles_retry_budget_and_drift`, `tests/test_field_catalogue.py::test_a_transient_failure_is_retried_and_a_rate_limit_is_not` | |
| 61 | a snapshot is insert-only | `tests/test_b6_expanded_contracts.py::test_n07_n08_snapshot_immutability_triggers`, `tests/test_b6_adversarial_pass.py::test_attempt01_a_field_appended_to_a_closed_snapshot_is_refused_by_the_schema` | |
| 62 | page ingest is idempotent per `(snapshot_id, offset)` | `tests/test_field_catalogue.py::test_two_identical_sweeps_pin_one_snapshot`, `tests/test_b6_expanded_contracts.py::test_n12_n13_n14_paging_invariants`, `tests/test_b6_adversarial_pass.py::test_attempt05_an_identical_complete_sweep_is_still_the_same_pin` | **divergence 1** — pages are not rows in a table |
| 63 | E-1: a zero-field snapshot is `COMPLETE` | `tests/test_b6_spec_cases.py::test_63_a_zero_field_snapshot_is_complete_not_an_error` | |

## Deterministic stages (64–75)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 64 | a stage is pure and hashes equal | `tests/test_field_funnel.py::test_the_same_input_produces_the_same_output`, `tests/test_coverage_auditor.py::test_stage_four_is_pure_and_repeatable`, `tests/test_b6_adversarial_pass.py::test_attempt04_perturbing_everything_outside_the_prereg_moves_no_stage_hash` | |
| 65 | stage modules import nothing forbidden | `tests/test_b6_expanded_contracts.py::test_n03_n31_stage_order_is_fixed_and_clock_free`, `tests/test_b6_expanded_contracts.py::test_sec01_no_networking_imports_in_scouts` | |
| 66 | replay reproduces stage hashes | `tests/test_b6_adversarial_pass.py::test_attempt04_a_replay_of_the_recorded_run_agrees_stage_for_stage`, `tests/test_b6_expanded_contracts.py::test_i05_forked_prereg_still_allows_replay_of_completed_run` | |
| 67 | replay calls no model | `tests/test_b6_spec_cases.py::test_67_a_replay_makes_no_model_call` | |
| 68 | output never exceeds input, and the DB `CHECK` | `tests/test_b6_spec_cases.py::test_68_no_stage_emits_more_than_it_was_given`, `tests/test_b6_expanded_contracts.py::test_n09_n11_stage_uniqueness_and_count_check` | randomised over five seeds; the `CHECK` is the second test |
| 69 | every non-survivor has an enum reason | `tests/test_field_funnel.py::test_every_rejection_carries_a_reason`, `tests/test_coverage_auditor.py::test_survivors_and_rejections_partition_the_input` | |
| 70 | a free-string reason cannot be stored | `tests/test_b6_expanded_contracts.py::test_n04_n05_n06_rejection_reason_constraints`, `tests/test_b6_adversarial_pass.py::test_attempt02_a_rejection_without_a_reason_is_refused_by_the_database` | |
| 71 | `explain()` is total | `tests/test_field_funnel.py::test_explain_partitions_the_snapshot`, `tests/test_field_funnel.py::test_a_field_outside_the_snapshot_is_not_explained_away` | |
| 72 | `COVERAGE_UNKNOWN` is not `LOW_COVERAGE` | `tests/test_coverage_auditor.py::test_72_coverage_unknown_is_a_distinct_code_and_the_field_survives` | |
| 73 | `threshold=None` rejects nobody | `tests/test_coverage_auditor.py::test_73_a_none_threshold_rejects_nobody_and_never_substitutes_a_default` | |
| 74 | E-7: coverage == threshold passes | `tests/test_coverage_auditor.py::test_74_coverage_equal_to_the_threshold_passes` | |
| 75 | 3 categories reject, 0 categories survive | `tests/test_b6_core.py::test_more_than_two_categories_is_a_cliff_not_a_penalty`, `tests/test_dataset_usage_monitor.py::test_92_a_multi_category_field_cannot_walk_past_the_kill_switch` | |

## Vector and turnover (76–82)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 76 | refused in the validator, before B3 quota | `tests/test_vector_validator.py::test_76_vector_refusal_happens_in_the_validator_before_any_quota_is_touched` | |
| 77 | the refusal names field, wrapper and citation | `tests/test_vector_validator.py::test_77_vector_refusal_names_field_and_wrapper_and_cites_the_source` | |
| 78 | E-11: a matrix field in `vec_*` is refused | `tests/test_vector_validator.py::test_78_matrix_field_wrapped_in_vec_is_refused`, `tests/test_vector_validator.py::test_78_matrix_nested_inside_a_vec_argument_is_not_a_reduction_claim` | |
| 79 | E-10: an already-wrapped expression is not double-wrapped | `tests/test_vector_validator.py::test_79_already_wrapped_expression_is_accepted_whichever_reducer`, `tests/test_vector_validator.py::test_79_one_wrapped_and_one_bare_use_is_still_a_refusal` | |
| 80 | F-25: missing turnover is `UNKNOWN`, not `None` | `tests/test_vector_validator.py::test_80_turnover_missing_is_hazard_unknown_not_none` | |
| 81 | documented hazards carry their remedy | `tests/test_vector_validator.py::test_81_documented_turnover_hazards_are_flagged_with_their_remedy` | |
| 82 | paired vector evidence is labelled | `tests/test_vector_validator.py::test_82_paired_vector_evidence_is_labelled`, `tests/test_vector_validator.py::test_82_a_pair_is_never_reported_twice_and_half_a_pair_is_not_a_pair` | |

## Scope, crowding, category state (83–92)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 83 | an incomplete scope raises | `tests/test_crowding_reader.py::test_83_a_blank_dimension_is_refused_and_named`, `tests/test_crowding_reader.py::test_24_a_scope_cannot_be_constructed_with_a_missing_dimension` | |
| 84 | crowding is per scope, never cached across | `tests/test_crowding_reader.py::test_84_a_second_scope_is_not_served_from_the_first_scopes_numbers`, `tests/test_crowding_reader.py::test_25_same_field_different_universe_different_crowding` | |
| 85 | F-9: an absent multiplier is `None`, not 1 | `tests/test_crowding_reader.py::test_85_multiplier_absent_returns_none_not_one` | |
| 86 | no threshold → `None`, not `False` | `tests/test_crowding_reader.py::test_86_is_crowded_with_no_threshold_is_none_not_false`, `tests/test_crowding_reader.py::test_86_a_missing_alpha_count_is_unanswerable_even_with_a_threshold` | |
| 87 | `count_basis` is stored, default `UNKNOWN` | `tests/test_crowding_reader.py::test_87_count_basis_is_recorded_and_defaults_to_unknown` | |
| 88 | E-33: crowding outside the snapshot is refused | `tests/test_crowding_reader.py::test_88_a_field_outside_the_snapshot_is_refused`, `tests/test_crowding_reader.py::test_88_a_catalogue_that_answers_none_still_raises_e33` | |
| 89 | hysteresis thresholds are asymmetric | `tests/test_dataset_usage_monitor.py::test_89_hysteresis_thresholds_are_asymmetric`, `tests/test_dataset_usage_monitor.py::test_89_a_share_that_oscillates_across_one_line_does_not_oscillate_the_state` | |
| 90 | E-9: the boundaries are exclusive | `tests/test_dataset_usage_monitor.py::test_90_hysteresis_boundaries_are_exclusive`, `tests/test_b6_adversarial_pass.py::test_attempt07_a_disabled_category_returns_only_below_the_documented_boundary` | |
| 91 | every share row records its denominator | `tests/test_dataset_usage_monitor.py::test_91_share_stores_denominator_kind` | |
| 92 | F-23: a disabled category never reaches stage 2 | `tests/test_dataset_usage_monitor.py::test_92_a_disabled_category_never_reaches_stage_two`, `tests/test_dataset_usage_monitor.py::test_92_the_kill_switch_reason_is_distinct_from_coverage_and_tier` | |

## Cache integrity (93–98)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 93 | on a mismatch the file is never opened | `tests/test_b6_adversarial_pass.py::test_attempt06_a_poisoned_dataset_file_leaves_no_readable_pin_and_no_open_one`, `tests/test_field_catalogue.py::test_a_tampered_cache_file_is_refused_and_not_retried` | |
| 94 | E-24: an unmanifested file is never read | `tests/test_b6_adversarial_pass.py::test_attempt06_an_unmanifested_file_and_a_path_escape_are_both_refused` | |
| 95 | F-12: a missing manifest does not fall back | `tests/test_field_catalogue.py::test_a_cache_with_no_manifest_is_unavailable_rather_than_trusted` | |
| 96 | after a mismatch the manifest bytes are unchanged | `tests/test_b6_spec_cases.py::test_96_a_mismatch_never_rewrites_the_manifest` | |
| 97 | a programmatic update raises; a human one writes an audit row | `tests/test_b6_spec_cases.py::test_97_nothing_in_b6_can_write_a_manifest` | **divergence 2** — there is no update path at all |
| 98 | the cache is never written | `tests/test_b6_expanded_contracts.py::test_sec14_scouts_never_open_a_file_for_writing`, `tests/test_b6_spec_cases.py::test_97_nothing_in_b6_can_write_a_manifest` | |

## Model stages (99–108)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 99 | an ungrounded id refuses the whole answer | `tests/test_semantic_screener.py::test_a_hallucinated_field_id_refuses_the_whole_answer`, `tests/test_b6_expanded_contracts.py::test_n29_n30_semantic_grounding_and_no_schema_retry` | |
| 100 | the event carries a fingerprint, not the text | `tests/test_semantic_screener.py::test_the_refusal_logs_an_ungrounded_lesson_as_a_fingerprint`, `tests/test_b6_expanded_contracts.py::test_i11_injection_payload_is_fingerprinted_not_echoed` | |
| 101 | a free-text reason fails the schema | `tests/test_b6_spec_cases.py::test_101_a_free_text_rejection_reason_is_refused_and_never_mapped`, `tests/test_semantic_screener.py::test_a_transport_reason_code_is_not_a_semantic_judgement` | |
| 102 | a schema failure is not retried | `tests/test_semantic_screener.py::test_a_malformed_answer_is_not_retried`, `tests/test_b6_expanded_contracts.py::test_n29_n30_semantic_grounding_and_no_schema_retry` | |
| 103 | a transport error is retried at most once | `tests/test_semantic_screener.py::test_a_transport_failure_is_retried_once_then_becomes_a_skip` | |
| 104 | F-15: no model → stage 5 survivors, stage 6 skipped | `tests/test_semantic_screener.py::test_no_client_keeps_the_deterministic_survivors`, `tests/test_b6_expanded_contracts.py::test_i15_model_outage_paths_stay_deterministic_and_non_enforcing` | |
| 105 | the candidate cap is enforced before any call | `tests/test_semantic_screener.py::test_context_is_bounded_and_the_overflow_pages`, `tests/test_semantic_screener.py::test_a_field_past_the_batch_cap_is_not_rejected_for_a_reason_nobody_has` | **divergence 3** — batched and reported `PARTIAL`, not refused |
| 106 | an identical prompt makes no second call | `tests/test_semantic_screener.py::test_an_identical_prompt_makes_no_second_model_call`, `tests/test_semantic_screener.py::test_a_different_hypothesis_is_a_different_prompt` | |
| 107 | prose is wrapped at ingest, not at the call | `tests/test_b6_expanded_contracts.py::test_sec09_wrap_happens_at_ingest_boundary`, `tests/test_semantic_screener.py::test_candidate_descriptions_and_the_hypothesis_stay_inside_labelled_envelopes` | |
| 108 | the prompt carries no credential or URL | `tests/test_semantic_screener.py::test_the_prompt_never_carries_a_credential_shaped_value`, `tests/test_b6_adversarial_pass.py::test_attempt09_a_credential_planted_in_platform_prose_reaches_no_event_and_no_log` | |

## Rule lawyer and provenance (109–115)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 109 | the lawyer cannot write the rule book | `tests/test_rule_lawyer.py::test_the_module_has_no_write_path_into_the_rule_book`, `tests/test_rule_lawyer.py::test_no_model_is_reachable_from_any_read_path` | |
| 110 | nothing is active until a human approves | `tests/test_rule_lawyer.py::test_nothing_active_is_none_and_not_an_empty_rule_set`, `tests/test_rule_lawyer.py::test_a_draft_cannot_become_active_without_a_named_human` | |
| 111 | F-17: approval needs the matching bundle hash | `tests/test_rule_lawyer.py::test_an_approval_is_refused_after_the_stored_rules_change`, `tests/test_b6_expanded_contracts.py::test_n27_n28_rule_activation_requires_human_and_bundle` | |
| 112 | E-22: approved is terminal, no un-approve | `tests/test_b6_adversarial_pass.py::test_attempt08_an_approval_cannot_be_withdrawn_to_hide_it`, `tests/test_rule_lawyer.py::test_a_rejected_draft_cannot_be_approved_afterwards` | |
| 113 | E-21: unquantified findings are preserved | `tests/test_rule_lawyer.py::test_unquantified_prose_is_reported_rather_than_guessed`, `tests/test_rule_lawyer.py::test_a_prose_threshold_is_refused_rather_than_stored_as_a_string` | |
| 114 | `UNKNOWN` reaches the survivor record | `tests/test_provenance_auditor.py::test_unknown_outranks_ok_and_risk_outranks_both`, `tests/test_provenance_auditor.py::test_the_survivor_verdict_keeps_the_worst_of_the_seven` | |
| 115 | E-35: an empty corpus is `UNKNOWN` | `tests/test_provenance_auditor.py::test_an_empty_corpus_is_unknown_whatever_the_metadata_says`, `tests/test_rule_lawyer.py::test_a_corpus_with_no_checkable_rule_still_produces_a_stored_draft` | |

## Determinism, transactions, crash (116–126)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 116 | a draft preregistration is refused | `tests/test_b6_expanded_contracts.py::test_n01_n02_and_n32_prereg_and_signature_guards`, `tests/test_b6_adversarial_pass.py::test_attempt03_a_fabricated_preregistration_record_is_refused` | |
| 117 | F-20: two runs, one prereg → `RUN_IN_FLIGHT`, rebuilt from the DB | `tests/test_field_funnel.py::test_a_second_run_is_refused_while_the_first_is_open`, `tests/test_b6_expanded_contracts.py::test_i14_and_n38_startup_reconcile_marks_running_snapshot_unavailable` | |
| 118 | E-29: two runs, different preregs → allowed | `tests/test_b6_spec_cases.py::test_118_a_different_preregistration_may_run_while_another_is_in_flight` | |
| 119 | E-30: a fork keeps the original prereg id | `tests/test_b6_expanded_contracts.py::test_i05_forked_prereg_still_allows_replay_of_completed_run` | |
| 120 | a failure between survivors and rejections leaves neither | `tests/test_b6_spec_cases.py::test_120_a_stage_row_and_its_rejections_land_together_or_not_at_all` | |
| 121 | a second write for `(run_id, stage)` raises | `tests/test_b6_expanded_contracts.py::test_n09_n11_stage_uniqueness_and_count_check` | |
| 122 | a `reason_code` cannot be updated | `tests/test_b6_adversarial_pass.py::test_attempt02_an_existing_reason_cannot_be_edited_away`, `tests/test_b6_expanded_contracts.py::test_n04_n05_n06_rejection_reason_constraints` | |
| 123 | every guarded UPDATE checks its rowcount | `tests/test_b6_spec_cases.py::test_123_every_guarded_update_raises_on_a_stale_precondition` | |
| 124 | §24 step 3: a crash mid-snapshot marks it `UNAVAILABLE` | `tests/test_b6_expanded_contracts.py::test_i14_and_n38_startup_reconcile_marks_running_snapshot_unavailable`, `tests/test_b6_expanded_contracts.py::test_n37_snapshot_unavailable_never_becomes_a_survivor_set` | |
| 125 | §24 steps 4–5: a crash mid-run fails it and keeps stage rows | `tests/test_b6_spec_cases.py::test_125_a_crash_midrun_fails_the_run_and_keeps_its_stage_rows` | |
| 126 | §24 step 1: the `foreign_keys` pragma is read back | `tests/test_b6_spec_cases.py::test_126_a_database_whose_foreign_keys_pragma_did_not_take_is_refused` | |

## Cancellation (127–129)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 127 | E-27: cancel between stages, no `run_hash` | `tests/test_b6_spec_cases.py::test_127_a_cancel_between_stages_abandons_the_run_without_a_hash` | **divergence 4** — the status is `ABANDONED` |
| 128 | E-28: cancel during the model call → no `fld_screen_result` row | `tests/test_b6_spec_cases.py::test_128_a_cancel_during_the_model_call_discards_the_answer` | |
| 129 | cancel between pages → never `COMPLETE` | `tests/test_b6_spec_cases.py::test_129_a_cancel_between_pages_never_leaves_a_complete_pin` | |

---

## Divergences

Five cases describe a design B6 does not have. Four are deliberate choices, and one (5) is a
contradiction inside `B6_EXPANDED.md` itself that only a human can settle. In every case the
test asserts the behaviour that exists rather than the sentence in the table above.

**1 · case 62, page ingest idempotency.** The case assumes pages are rows in a table keyed by
`(snapshot_id, offset)`. They are not: `fetch_pages` holds a per-offset `PageReceipt` in
memory for the length of one sweep and the *snapshot* is what gets persisted, once, when the
sweep closes. So there is no second ingest of the same offset to be idempotent about. The two
properties the case is protecting are both asserted: the same offset returning different bytes
inside one sweep is a `PAGING_INCONSISTENT` refusal (`test_n12_n13_n14_paging_invariants`), and
two identical sweeps produce one pin rather than two (`test_two_identical_sweeps_pin_one_snapshot`).

**2 · case 97, manifest update.** The case asks for a gated update path: programmatic updates
raise, a human update writes an audit row carrying the old and new `fp6`. B6 has no update path
at all — `cache_integrity.py` opens no file for writing and calls no filesystem mutator — so
the programmatic half cannot raise because it cannot be written, and the audit half has nothing
to audit. A manifest changes when a human edits the checked-in file and commits it, where code
review and `git` are the audit trail. The test asserts the absence structurally, which is the
stronger property; if an update path is ever added, that test fails and case 97 must be
implemented as written.

**3 · case 105, candidate cap.** The case says an over-cap input raises before any call. The
screener batches instead: `max_candidates_per_call` sizes each prompt, `max_batches_per_run`
caps how many prompts a run may spend, and a run that could not reach every candidate within
that budget ends `PARTIAL` with the reason recorded rather than refusing outright. Refusing
would mean a large snapshot could not be screened at all, and silently screening a prefix
would be worse than both. What the case is really guarding — that no field is rejected for a
reason nobody produced, and that the context is bounded — is asserted by the two cited tests.

**4 · case 127, cancelled status.** The case names a `CANCELLED` run status. `RUN_STATES` has
five members and none of them is `CANCELLED`: a human-stopped run is `ABANDONED` with
`partial_reason='CANCELLED'`. A sixth status distinguished only by *who* stopped the run would
have to be understood by every reader of `fld_funnel_run`, and the cause is already recorded in
a column meant for exactly that. E-27's substantive requirement — no `run_hash` on a run that
did not finish — is asserted directly.

**5 · case 53, what the snapshot hash covers.** This one is not a design choice; it is two
parts of `B6_EXPANDED.md` disagreeing, and it is **open for a human decision**.

- §5.4 fixes the `snapshot_hash` material as sorted
  `(field_id, type, coverage, turnover, userCount, alphaCount, pyramidMultiplier, dataset,
  category, subcategory)`. `description` is not in that tuple, and `HASH_MATERIAL_KEYS` in
  `core/fields/snapshot.py` implements exactly it. `content_hash` is the same digest.
- §32 case 53 says "one changed byte changes the hash", illustrated with a description edit.

Both cannot hold. The implementation follows §5.4, so today a reworded description produces an
identical pin hash. The test named above asserts what is true in all four directions: identical
rows agree, a description edit does *not* move `snapshot_hash`, a `coverage` edit *does*, and
the description edit *does* move the stored `prompt_hash` — which is the consequence that
actually matters, because §22's idempotency key covers per-candidate description digests, so an
edited description can never inherit the model answer given for the old wording.

Why this was not simply "fixed" by adding `description` to the material: that tuple is a frozen
hash definition. Adding to it moves every stored `snapshot_hash` and `content_hash`, changes
`run_hash` and every determinism baseline, and changes which sweeps collide on
`UNIQUE(snapshot_hash)` — which is the exact reuse-vs-keep-own-row branch in
`complete_snapshot` that finding A-4 was about. It is also arguably wrong on the merits:
`description` is untrusted platform prose, and making the identity of a pin depend on it means a
vendor rewording a blurb re-pins the catalogue. Recording the conflict is the honest move; the
resolution belongs to whoever owns §5.4.

## Where this leaves §36 item 1

All 78 cases have a named, resolvable test. The counts, which
`test_every_spec_case_has_a_named_home` recomputes from the tables above and checks against this
sentence so they cannot drift:

- **pre-covered: 62** — enforced by the per-module suites before this pass.
- **newly cited: 16** — cases whose row names `tests/test_b6_spec_cases.py`.
- **new-only: 13** — of those 16, the ones that had no other evidence at all. The other three
  (68, 98, and 101) already had partial coverage that the new test extends rather than replaces.
- **divergences: 5** — where the test asserts the implemented behaviour and the difference is
  recorded above rather than papered over. Divergence 5 additionally remains an open contract
  question, tracked in `B6_RESULTS.md` and `B6_REVIEW_RUNBOOK.md`.

Cases 1–51 belong to `B6.md` §16 and are unchanged.
