# B6 Expanded Coverage Map (I/N/SEC)

## What this is

This is a reviewer signoff sheet that maps each B6 expanded contract ID to the exact
pytest function(s) that enforce it.

It is designed to answer, quickly:

1. **Is a required ID covered at all?**
2. **Where is the enforcing test?**
3. **Is the coverage direct or grouped?**

## Why this exists

`B6_EXPANDED.md` defines an explicit I/N/SEC matrix. The test suite now passes, but review
still benefits from a one-page index so a human can jump from spec ID to executable proof
without scanning every test module.

## How to use

- Find the ID in the tables below.
- Open the listed test function.
- If multiple IDs share one function, the function explicitly asserts all listed IDs.
- For legacy IDs already covered before this pass (I-12, N-23..N-26), the pre-existing
  test reference is kept as primary evidence.

This document covers the **I/N/SEC matrix only**. §32's 78 numbered spec cases (52–129) have
their own index, built the same way and parsed by its own test:
[`B6_SPEC_CASE_MAP.md`](B6_SPEC_CASE_MAP.md). Neither map subsumes the other — an I/N/SEC id
is a contract, a §32 case is a scenario, and several scenarios exercise no id at all
(cancellation, lost compare-and-swap, a `PRAGMA foreign_keys` that did not take).

---

## Integration IDs (I-01..I-16)

| ID(s) | Primary test evidence |
|---|---|
| I-01, I-02, I-03 | `tests/test_b6_expanded_contracts.py::test_i01_i02_i03_end_to_end_run_determinism_and_partition` |
| I-04 | `tests/test_b6_expanded_contracts.py::test_i04_b5_frozen_thresholds_flow_into_funnel_config` |
| I-05 | `tests/test_b6_expanded_contracts.py::test_i05_forked_prereg_still_allows_replay_of_completed_run` |
| I-06, I-08, I-09 | `tests/test_b6_expanded_contracts.py::test_i06_i08_i09_paging_handles_retry_budget_and_drift` |
| I-07 | `tests/test_b6_expanded_contracts.py::test_i07_auth_required_is_terminal_and_no_cache_fallback` |
| I-10 | `tests/test_b6_expanded_contracts.py::test_i10_and_sec17_manifest_tamper_refused` |
| I-11 | `tests/test_b6_expanded_contracts.py::test_i11_injection_payload_is_fingerprinted_not_echoed` |
| I-12 | `tests/test_dataset_usage_monitor.py::test_i12_full_hysteresis_path_records_transitions_and_events` |
| I-13 | `tests/test_b6_expanded_contracts.py::test_i13_decommission_risk_is_reported_without_mutating_completed_run` |
| I-14 | `tests/test_b6_expanded_contracts.py::test_i14_and_n38_startup_reconcile_marks_running_snapshot_unavailable` |
| I-15 | `tests/test_b6_expanded_contracts.py::test_i15_model_outage_paths_stay_deterministic_and_non_enforcing` |
| I-16 | `tests/test_b6_expanded_contracts.py::test_i16_replay_detects_tampered_snapshot_material` |

## Negative IDs (N-01..N-40)

| ID(s) | Primary test evidence |
|---|---|
| N-01, N-02, N-32 | `tests/test_b6_expanded_contracts.py::test_n01_n02_and_n32_prereg_and_signature_guards` |
| N-03, N-31 | `tests/test_b6_expanded_contracts.py::test_n03_n31_stage_order_is_fixed_and_clock_free` |
| N-04, N-05, N-06 | `tests/test_b6_expanded_contracts.py::test_n04_n05_n06_rejection_reason_constraints` |
| N-07, N-08 | `tests/test_b6_expanded_contracts.py::test_n07_n08_snapshot_immutability_triggers` |
| N-09, N-11 | `tests/test_b6_expanded_contracts.py::test_n09_n11_stage_uniqueness_and_count_check` |
| N-10 | `tests/test_b6_expanded_contracts.py::test_n10_run_closure_keeps_shortlist_consistent_with_stage_outputs` |
| N-12, N-13, N-14 | `tests/test_b6_expanded_contracts.py::test_n12_n13_n14_paging_invariants` |
| N-15, N-17 | `tests/test_b6_expanded_contracts.py::test_n15_n17_no_reauth_and_no_session_reachable_from_b6` |
| N-16 | `tests/test_b6_expanded_contracts.py::test_sec02_and_n16_no_credential_file_or_env_read_at_runtime` |
| N-18, N-19, N-20 | `tests/test_b6_expanded_contracts.py::test_n18_n19_n20_scrubber_blocks_credentials_urls_and_bodies` |
| N-21, N-22 | `tests/test_b6_expanded_contracts.py::test_n21_n22_no_hidden_coverage_or_multiplier_defaults_in_scouts` |
| N-23 | `tests/test_vector_validator.py::test_13_vector_fields_are_flagged_requires_reduction_and_survive` |
| N-24 | `tests/test_crowding_reader.py::test_24_a_scope_cannot_be_constructed_with_a_missing_dimension` |
| N-25 | `tests/test_dataset_usage_monitor.py::test_n25_there_is_no_api_to_re_enable_a_disabled_category` |
| N-26 | `tests/test_dataset_usage_monitor.py::test_n26_no_configuration_key_overrides_a_category_state` |
| N-27, N-28 | `tests/test_b6_expanded_contracts.py::test_n27_n28_rule_activation_requires_human_and_bundle` |
| N-29, N-30 | `tests/test_b6_expanded_contracts.py::test_n29_n30_semantic_grounding_and_no_schema_retry` |
| N-33, N-34 | `tests/test_b6_expanded_contracts.py::test_n33_n34_no_thread_or_dangerous_eval_paths` |
| N-35 | `tests/test_b6_expanded_contracts.py::test_n35_and_sec11_field_ids_cannot_be_path_like_or_injection_like` |
| N-36 | `tests/test_b6_expanded_contracts.py::test_n36_an_over_long_description_is_refused_and_never_truncated`, `tests/test_b6_expanded_contracts.py::test_n36_sibling_an_over_sized_record_is_refused_by_byte_cap` |
| N-37 | `tests/test_b6_expanded_contracts.py::test_n37_snapshot_unavailable_never_becomes_a_survivor_set` |
| N-38 | `tests/test_b6_expanded_contracts.py::test_i14_and_n38_startup_reconcile_marks_running_snapshot_unavailable` |
| N-39 | `tests/test_b6_expanded_contracts.py::test_n39_no_b6_imports_from_b7_surfaces` |
| N-40 | `tests/test_b6_expanded_contracts.py::test_n40_no_transaction_is_held_across_a_model_call` |

## Security IDs (SEC-01..SEC-18)

| ID(s) | Primary test evidence |
|---|---|
| SEC-01 | `tests/test_b6_expanded_contracts.py::test_sec01_no_networking_imports_in_scouts` |
| SEC-02 | `tests/test_b6_expanded_contracts.py::test_sec02_and_n16_no_credential_file_or_env_read_at_runtime`, `tests/test_b6_expanded_contracts.py::test_sec02_grep_companion_no_credential_literals_in_scouts` |
| SEC-03, SEC-04, SEC-07 | `tests/test_b6_expanded_contracts.py::test_sec03_sec04_sec07_event_log_payloads_are_scrubbed` |
| SEC-05, SEC-18 | `tests/test_b6_expanded_contracts.py::test_sec05_sec18_exception_surface_is_reason_code_only` |
| SEC-06 | `tests/test_b6_expanded_contracts.py::test_sec06_checked_in_fixtures_have_no_credentials` |
| SEC-08 | `tests/test_b6_expanded_contracts.py::test_sec08_fingerprints_are_six_hex_chars_and_no_full_hash_is_logged` |
| SEC-09 | `tests/test_b6_expanded_contracts.py::test_sec09_wrap_happens_at_ingest_boundary` |
| SEC-10 | `tests/test_b6_expanded_contracts.py::test_sec10_injection_payloads_change_nothing_a_caller_can_observe` |
| SEC-11 | `tests/test_b6_expanded_contracts.py::test_n35_and_sec11_field_ids_cannot_be_path_like_or_injection_like` |
| SEC-12 | `tests/test_b6_expanded_contracts.py::test_sec12_sql_statements_in_scouts_are_not_fstring_built` |
| SEC-13 | `tests/test_b6_expanded_contracts.py::test_sec13_no_dangerous_eval_family_calls` |
| SEC-14 | `tests/test_b6_expanded_contracts.py::test_sec14_scouts_never_open_a_file_for_writing` |
| SEC-15 | `tests/test_b6_expanded_contracts.py::test_sec15_single_hash_implementation_callsite` |
| SEC-16 | `tests/test_b6_expanded_contracts.py::test_sec16_no_override_switches_in_b6_surface` |
| SEC-17 | `tests/test_b6_expanded_contracts.py::test_i10_and_sec17_manifest_tamper_refused` |

## Inventory guard

To prevent future drift in this matrix, three guards live in
`tests/test_b6_expanded_contracts.py`:

- `test_every_expanded_identifier_resolves_to_a_real_test` — every I/N/SEC id must be claimed
  by a test *function name*, or by a named deferral to a function a parse of the sibling file
  can actually find. Prose and docstrings do not count as coverage.
- `test_the_static_scans_are_pointed_at_files_that_exist` — the AST sweeps must be aimed at a
  non-empty file set, so a renamed module cannot turn a scan into a vacuous pass.
- `test_n23_no_test_pins_a_documented_population_figure_as_an_equality` — N-23's "grep", done
  structurally over every test file.
- `test_every_node_id_in_the_coverage_map_exists` — parses **this document** and asserts every
  `tests/<file>.py::<function>` it cites resolves to a real test. Added because seven citations
  had gone stale behind renames, and a citation that resolves to nothing reads as evidence
  while proving nothing.

## Where §35.1's adversarial pass reinforces these IDs

The table above names each ID's *primary* evidence. `tests/test_b6_adversarial_pass.py`
(§35.1, `49 passed`) is a second, independent measurement of a subset of them, and it is the
suite that produced the nine findings in [`B6_ADVERSARIAL_PASS.md`](B6_ADVERSARIAL_PASS.md).
It is listed separately rather than folded into the table because these are not the IDs'
defining tests: an ID stays satisfied by its primary evidence if this pass is ever narrowed.

| ID(s) | Adversarial reinforcement |
|---|---|
| SEC-01, SEC-02 | `test_attempt09_no_b6_module_reads_a_credential_file_or_the_environment`, `test_attempt10_no_b6_module_names_a_write_verb_or_a_write_endpoint` — AST sweeps over identifiers and literals, not text greps |
| SEC-03, SEC-04, SEC-07 | `test_attempt09_a_credential_planted_in_platform_prose_reaches_no_event_and_no_log` |
| SEC-05, SEC-18 | `test_attempt09_a_leaking_transport_cannot_get_a_session_out_of_a_snapshot`, `test_attempt09_a_leaking_model_client_cannot_get_a_session_out_of_a_run`, `test_attempt09_a_model_outage_carries_no_chained_transport_message`, `test_attempt09_a_non_json_model_answer_carries_no_response_body_out_of_b6`, `test_attempt09_a_non_json_rule_draft_carries_no_response_body_out_of_b6` (findings A-6, A-7, A-9) |
| SEC-05 (scrubber) | `test_attempt09_the_scrubber_holds_against_the_spellings_that_defeat_a_naive_one` (finding A-8) |
| SEC-17 | `test_attempt06_a_poisoned_dataset_file_leaves_no_readable_pin_and_no_open_one`, `test_attempt06_an_unmanifested_file_and_a_path_escape_are_both_refused`, `test_attempt06_the_refusal_carries_fingerprints_not_the_file` (finding A-5) |
| N-40, SEC-14 | `test_attempt10_the_real_transport_issues_only_get_and_only_to_data_fields`, `test_attempt10_a_transport_that_offers_writes_is_never_asked_for_one`, `test_attempt10_the_two_local_job_kinds_reach_no_transport_at_all` |
| Immutability (§7.2) | `test_attempt01_a_field_appended_to_a_closed_snapshot_is_refused_by_the_schema`, `test_attempt02_an_existing_reason_cannot_be_edited_away`, `test_attempt07_the_transition_history_cannot_be_edited_or_deleted`, `test_attempt08_an_approval_cannot_be_withdrawn_to_hide_it` (findings A-1, A-2) |
| Determinism (§13, §22) | `test_attempt04_perturbing_everything_outside_the_prereg_moves_no_stage_hash`, `test_attempt04_a_reversed_platform_page_order_produces_the_same_hashes`, `test_attempt04_a_replay_of_the_recorded_run_agrees_stage_for_stage` |
| Preregistration (§9.2) | `test_attempt03_a_run_cannot_be_handed_thresholds_the_prereg_never_froze`, `test_attempt03_a_fabricated_preregistration_record_is_refused` (finding A-3) |
| Run/pin identity (§22) | `test_attempt05_a_budget_exhausted_sweep_cannot_inherit_a_complete_pin`, `test_attempt05_the_pin_that_gave_up_its_hash_is_still_checked_on_replay` (finding A-4) |

