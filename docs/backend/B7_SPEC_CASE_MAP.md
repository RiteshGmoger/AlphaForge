# B7 spec case map — §14's 1–60 and §32's 61–168

## What this is

Every numbered test case in the B7 specification, mapped to the test function that
actually enforces it. `B7.md` §14 numbers 1–60; `B7_EXPANDED.md` §32 continues at 61 and
ends at 168. §36.1's bar is *"Every test in B7.md §14 (1–60) passes unchanged, plus tests
61–168 here"* — this file is how that sentence is checked instead of asserted.

## Why it exists

§32 names each case with a canonical `test_*` identifier. Most of B7's tests were written
under descriptive names instead (`test_a_five_hundred_quarantines_the_attempt_and_queues_a_reconcile`
rather than `test_5xx_holds_resources_and_journals_unknown`), which is better prose and
worse bookkeeping: with 928 test functions across twenty B7 files, "case 78 is covered
somewhere" is not a claim anyone can check by reading. Eighty-eight of §32's 108 names do
not appear verbatim in the suite. Without this file the honest statement about §36.1 would
be *"we believe so"*.

The file is **parsed by a test**, so it cannot rot quietly:
`tests/test_b7_spec_cases.py::test_every_spec_case_has_a_named_home` walks every row,
requires cases 1–168 with no gaps and no extras, resolves every `tests/<file>.py::<name>`
citation against the AST of that file, and re-derives the four counts at the bottom. A
renamed test breaks the map's test, not just the map.

## How to read it

- **Case** — the spec's own words, trimmed. §32's canonical name is given in backticks when
  the suite uses it verbatim.
- **Enforced by** — one or more `tests/<file>.py::<function>` node ids. More than one means
  the case has more than one edge and each edge has its own test, not that the coverage is
  duplicated.
- **Note** — only where the implementation reads differently from the case text, or where
  the mapping is not obvious. A note containing the word *divergence* points at a numbered
  entry in `## Divergences`.

---

## §14 Multisim client (1–6)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 1 | A 2-child batch POSTs a JSON array | `tests/test_multisim_client.py::test_a_two_child_batch_posts_an_array_and_a_one_child_batch_posts_an_object`, `tests/test_b7_fixtures.py::test_the_array_request_shape_matches_the_documented_post_body` | The fixture test checks the body against `platform/api_surface.md`'s documented shape, so the array is right and not merely an array. |
| 2 | A 1-child batch POSTs a single object | `tests/test_multisim_client.py::test_a_two_child_batch_posts_an_array_and_a_one_child_batch_posts_an_object`, `tests/test_batch_packer.py::test_single_candidate_uses_single_path` | One test asserts both halves because the point is the *difference* between them. |
| 3 | An 11-child batch is split into two parents | `tests/test_batch_packer.py::test_eleven_split_ten_plus_one_single`, `tests/test_multisim_client.py::test_an_eleven_child_batch_is_never_posted` | The split is the packer's; the client's job is to refuse an over-sized parent that reached it anyway. |
| 4 | `Location` is captured from a 201 | `tests/test_multisim_client.py::test_a_201_with_a_location_is_the_only_thing_that_counts_as_landed`, `tests/test_multisim_client.py::test_a_201_without_a_location_may_have_created_something_we_cannot_name` | The second is the case that matters operationally: a 201 with no `Location` is `UNKNOWN`, not a success. |
| 5 | A `400` surfaces field-scoped validation errors | `tests/test_multisim_client.py::test_a_400_releases_nothing_that_b3_has_not_already_released`, `tests/test_parent_poller.py::test_an_error_carries_the_field_scoped_location_through_to_the_state`, `tests/test_child_fanout.py::test_an_error_child_carries_the_location_the_platform_gave` | **divergence 1** — the field-scoped `location{property,line,start,end}` arrives on the ERROR *status read*, not on the POST reply. |
| 6 | Every submission goes through the Quartermaster; a direct POST is refused | `tests/test_b7_expanded_contracts.py::test_no_module_can_post_except_submitter`, `tests/test_b7_security.py::test_quartermaster_is_the_only_http_caller`, `tests/test_multisim_client.py::test_no_http_library_is_reachable_from_this_module` | I2. Three tests because there are three ways to break it: a second POST site, an HTTP import, a private-transport reach-through. |

## §14 Batch packer (7–13)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 7 | Grouping by the 5 shared settings is enforced | `tests/test_batch_packer.py::test_the_group_key_has_one_spelling`, `tests/test_batch_packer.py::test_n04_n05_n06_a_mixed_shared_setting_is_refused_and_named` | The refusal names *which* setting differed; a refusal that did not would be unactionable. |
| 8 | Mixed regions never share a parent | `tests/test_batch_packer.py::test_mixed_regions_never_share_a_parent` | |
| 9 | A sub-universe sweep (TOP500/1000/2000/3000) packs into ONE parent | `tests/test_batch_packer.py::test_universe_sweep_packs_into_one_parent`, `tests/test_batch_packer.py::test_n07_universe_is_not_a_shared_setting` | U-5. The whole reason `universe` is absent from the group key. |
| 10 | A 5-child parent covers sub- and super-universe together | `tests/test_batch_packer.py::test_universe_sweep_packs_into_one_parent`, `tests/test_batch_packer.py::test_the_shared_settings_report_answers_which_setting_split_my_batch` | The sweep test's docstring names §14 tests 9 and 10 together: five universes across the sub/super boundary are one parent by the same rule. |
| 11 | Parents in flight capped at 6 | `tests/test_batch_packer.py::test_parents_in_flight_are_capped_without_truncating_the_work` | The cap emits more parents and lets the reservation decide how many go now; a cap that dropped candidates would lose trials (§5.1). |
| 12 | A group of 1 uses the single-object path | `tests/test_batch_packer.py::test_single_candidate_uses_single_path`, `tests/test_batch_packer.py::test_eleven_split_ten_plus_one_single` | The remainder of a split takes the same path, which is where a naive packer sends a one-element array. |
| 13 | Each child gets a stable correlation id | `tests/test_batch_packer.py::test_each_child_gets_a_stable_correlation_id`, `tests/test_batch_packer.py::test_a_correlation_id_without_a_hypothesis_is_refused` | §5.2 derives the id from `(hypothesis_version_id, config_hash, child_index)`, which is why the packer takes a hypothesis id §9.1's signature does not. |

## §14 Resource shrink (14–18)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 14 | A resource error triggers 10 → 5 | `tests/test_resource_shrink.py::test_a_ten_child_batch_shrinks_to_two_fives`, `tests/test_simulation_jobs.py::test_a_resource_error_shrinks_one_rung_and_both_halves_are_sent` | Both halves are sent — a shrink that dropped the second half would lose five trials. |
| 15 | The full ladder 10 → 5 → 2 → 1 is walked | `tests/test_resource_shrink.py::test_the_full_ladder_walks_ten_five_two_one_and_then_reclassifies`, `tests/test_simulation_jobs.py::test_the_full_ladder_descends_to_one_child_and_records_every_rung` | Seventeen submissions for ten candidates: 1 + 2 + 4 divisions and 2 + 8 floors. |
| 16 | A failure at 1 child is reclassified, not shrunk further | `tests/test_resource_shrink.py::test_a_one_child_resource_error_reclassifies_rather_than_shrinking`, `tests/test_simulation_jobs.py::test_a_resource_error_on_one_child_reclassifies_instead_of_dividing` | F-3. No shrink to zero and no loop. |
| 17 | Every shrink is recorded | `tests/test_simulation_jobs.py::test_every_shrink_is_recorded_with_the_phrase_match_it_was_made_on`, `tests/test_b7_sim_store.py::test_a_shrink_writes_its_event_and_the_new_intents_together` | The recorded row carries the B1 phrase the decision was made on, so the licence for a second POST is auditable. |
| 18 | Re-reservation happens at the new cost | `tests/test_simulation_jobs.py::test_the_shrink_re_reserves_at_the_new_cost` | |

## §14 Polling (19–25)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 19 | `Retry-After` is honoured; a shorter interval is never used | `tests/test_parent_poller.py::test_the_interval_is_never_shorter_than_the_last_one_the_platform_asked_for`, `tests/test_b7_spec_cases.py::test_polling_faster_than_the_platform_asked_for_is_refused` | F-12. The floor is read back from the row, so it survives a resume. |
| 20 | Absent `Retry-After` → conservative default, logged | `tests/test_parent_poller.py::test_an_absent_retry_after_is_the_fallback_and_is_logged`, `tests/test_parent_poller.py::test_a_present_retry_after_is_not_logged_as_absent` | The negative half matters: an event that fires on every poll stops meaning anything. |
| 21 | All 8 statuses mapped | `tests/test_b7_fixtures.py::test_all_eight_documented_statuses_appear_in_the_fixture`, `tests/test_parent_poller.py::test_every_documented_status_is_polled_without_a_refusal` | |
| 22 | `WARNING` is terminal-success with a complaint, never a clean pass | `tests/test_parent_poller.py::test_warning_is_a_terminal_success_with_a_complaint_and_never_a_clean_pass` | |
| 23 | `ERROR` extracts `location{line,start,end}` | `tests/test_parent_poller.py::test_an_error_carries_the_field_scoped_location_through_to_the_state`, `tests/test_b7_fixtures.py::test_error_is_the_only_status_that_requires_a_location` | `requires_location` is a property of the status, so a missing location on an ERROR is a fixture failure rather than a silent absence. |
| 24 | A 404 on the progress URL releases the reservation | `tests/test_parent_poller.py::test_a_404_on_a_held_progress_url_releases_the_reservation`, `tests/test_parent_poller.py::test_a_404_is_the_only_status_that_proves_absence` | One of the two eager conclusions §20.1 permits, and only on a url the platform gave us. |
| 25 | A crash mid-poll resumes without resubmitting | `tests/test_parent_poller.py::test_a_crash_mid_poll_resumes_without_resubmitting` | |

## §14 Child fan-out (26–31)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 26 | `children[]` empty before terminal → child-fetch-pending state, not an error | `tests/test_child_fanout.py::test_a_running_parent_is_refused_before_a_single_child_is_read`, `tests/test_simulation_jobs.py::test_a_terminal_parent_with_no_children_array_is_a_state_and_not_an_error`, `tests/test_simulation_jobs.py::test_fetch_child_re_queues_a_poll_when_the_children_are_not_trustworthy_yet` | U-13. The job re-queues a poll rather than failing, which is what makes "pending" a state instead of a word. |
| 27 | Each child fetched individually | `tests/test_child_fanout.py::test_each_child_is_fetched_individually_and_in_index_order` | |
| 28 | A partial batch resolves per child — `COMPLETE, COMPLETE, ERROR, TIMEOUT` | `tests/test_child_fanout.py::test_a_partial_batch_resolves_per_child` | |
| 29 | A parent is never flattened to one boolean | `tests/test_child_fanout.py::test_a_parent_is_never_flattened_to_one_boolean`, `tests/test_child_fanout.py::test_the_tally_counts_statuses_and_refuses_to_add_them_up` | FOUNDATION Part 17 (8). The tally reports per status and offers no total, because a total is a flattening with extra steps. |
| 30 | A crash after 6 of 10 fetches resumes at 7 | `tests/test_child_fanout.py::test_a_crash_after_six_of_ten_children_resumes_at_seven`, `tests/test_child_fanout.py::test_a_checkpoint_is_written_before_the_first_child_and_after_every_one` | |
| 31 | Each child produces its own evidence packet and attempt-ledger row | `tests/test_child_fanout.py::test_every_child_gets_a_ledger_row_keyed_by_the_platforms_own_id`, `tests/test_simulation_jobs.py::test_fetch_child_fans_out_one_row_per_child_and_queues_the_evidence` | I3. Only children carrying an `alpha_id` get a `FETCH_RECORD_SETS` job, so ten ledger rows do not imply ten packets — see **divergence 9**. |

## §14 Record sets (32–38)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 32 | All 19 enumerable | `tests/test_record_sets.py::test_there_are_exactly_nineteen_names_and_the_profile_agrees`, `tests/test_b7_fixtures.py::test_the_fixture_names_all_nineteen_record_sets` | The names are B1's, in the platform's own listing order. |
| 33 | Availability is per set, four states | `tests/test_record_sets.py::test_the_fixture_scenario_produces_all_four_availability_states`, `tests/test_b7_sim_store.py::test_four_availability_states_stay_four` | |
| 34 | `MISSING` ≠ `NOT_FETCHED` ≠ `UNKNOWN` | `tests/test_record_sets.py::test_a_5xx_is_retried_and_then_reported_as_unknown_not_missing`, `tests/test_record_sets.py::test_nothing_else_in_the_module_can_produce_a_missing` | F-21. `MISSING` is licensed by a 404 and by nothing else — the second test is a source sweep proving there is no other writer. |
| 35 | `daily-pnl` is the correlation input; cumulative is refused at construction | `tests/test_packet_builder.py::test_the_daily_series_becomes_the_packets_correlation_input`, `tests/test_packet_builder.py::test_the_cumulative_set_is_refused_as_a_basis_before_a_value_is_read` | F-23. Refused before a value is read, so a cumulative series can never produce a number that looks like a correlation. |
| 36 | `yearly-stats` supplies IS-ladder inputs without derivation | `tests/test_packet_builder.py::test_yearly_stats_goes_in_verbatim_because_its_columns_are_undocumented`, `tests/test_b7_read_models.py::test_yearly_stats_arrives_with_a_documented_gap_beside_it` | The columns are undocumented, so the packet carries them verbatim and records the gap rather than guessing a schema. |
| 37 | `coverage` computes the <60% rule | `tests/test_packet_builder.py::test_a_failing_coverage_is_evidence_and_not_missing_evidence`, `tests/test_b7_fixtures.py::test_the_coverage_sample_fails_the_sixty_percent_rule_computably` | A failing coverage is a *fact*, not a gap: recording it as missing evidence would hide the failure. |
| 38 | `sharpe-by-capitalization` available as a sub-universe pre-check | `tests/test_record_sets.py::test_the_decision_sets_are_the_four_that_change_a_verdict` | It is one of the four decision sets, so its absence is enumerated in `missing_evidence` rather than shrugged off. |

## §14 Packets (39–43)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 39 | Immutable — an UPDATE is rejected by a trigger | `tests/test_b7_sim_store.py::test_packets_and_their_evidence_rows_are_immutable` | Six statements under `pytest.raises(sqlite3.IntegrityError)`: UPDATE and DELETE on `ev_packet`, `ev_record_set`, `ev_packet_missing`. |
| 40 | Hash covers all contents | `tests/test_packet_builder.py::test_every_claim_a_packet_makes_is_inside_the_hash`, `tests/test_b7_fixtures.py::test_one_changed_field_changes_the_hash` | Sixteen fields asserted present in `hash_material()`, and the timestamp deliberately absent. |
| 41 | `simulation_path` present on every packet | `tests/test_packet_builder.py::test_a_child_with_an_unknown_simulation_path_cannot_produce_a_packet`, `tests/test_b7_read_models.py::test_a_packet_reads_its_path_quota_and_promotion_off_the_row` | F-24. I8 depends on this field, so an absent path is a refusal rather than a default. |
| 42 | Exact PnL window and sample count recorded; `smoothing: NONE` | `tests/test_packet_builder.py::test_the_window_comes_from_the_daily_series_when_there_is_one`, `tests/test_packet_builder.py::test_the_only_smoothing_a_packet_can_carry_is_none`, `tests/test_b7_read_models.py::test_the_window_is_measured_from_the_series_and_names_its_source` | The window names its source, so a fallback window is visible as a fallback. |
| 43 | Missing evidence enumerated, not silently omitted | `tests/test_packet_builder.py::test_every_set_that_is_not_available_is_listed_whatever_the_reason`, `tests/test_b7_sim_store.py::test_an_unstated_missing_evidence_is_refused` | `missing_evidence=None` is a refusal, not a default — an unstated gap is the one thing a packet may not do. |

## §14 Local screening (44–52)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 44 | Every test passes with the SDK absent | `tests/test_brainlabs_screen.py::test_no_sdk_module_is_imported_when_this_module_loads`, `tests/test_b7_spec_cases.py::test_the_suite_is_at_least_the_size_the_spec_asked_for` | The suite runs on a machine with no BrainLabs SDK; the size test is the one that would notice a file quietly skipping itself. |
| 45 | Absence reports `UNAVAILABLE`, does not raise | `tests/test_brainlabs_screen.py::test_an_absent_sdk_returns_an_outcome_and_emits_unavailable`, `tests/test_brainlabs_screen.py::test_an_absent_sdk_is_a_verdict_and_not_an_error` | |
| 46 | Import is lazy, never at module load | `tests/test_brainlabs_screen.py::test_no_sdk_module_is_imported_when_this_module_loads`, `tests/test_brainlabs_screen.py::test_asking_for_a_version_never_imports_on_a_machine_without_the_sdk` | Asserted via `sys.modules`, including on the version probe — the place a lazy import usually leaks. |
| 47 | A local run sets `simulation_path=BRAINLABS_LOCAL` | `tests/test_brainlabs_screen.py::test_the_ledger_row_names_the_screen_the_trial_belongs_to`, `tests/test_brainlabs_screen.py::test_a_local_result_has_no_field_that_could_make_it_promotable` | The path is on the ledger row and on the result, because I8's refusals read it from both. |
| 48 | `quota_cost` is `UNKNOWN`, never `NONE` | `tests/test_brainlabs_screen.py::test_the_quota_cost_is_the_word_unknown_and_never_the_number_zero`, `tests/test_b7_sim_store.py::test_local_evidence_carries_an_unknown_quota_cost` | The word, not the number: a zero would make local compute look free, which is the trap §16 names. |
| 49 | `promotion_eligible` is `False` | `tests/test_brainlabs_screen.py::test_a_local_result_has_no_field_that_could_make_it_promotable`, `tests/test_b7_sim_store.py::test_local_evidence_may_never_promote` | |
| 50 | A local-only candidate cannot be promoted — the gate refuses | `tests/test_b7_sim_store.py::test_a_promotable_local_screen_is_refused_at_the_insert`, `tests/test_b7_adversarial_pass.py::test_a_local_packet_claiming_promotability_is_refused_by_the_dto` | I8, enforced twice: a database trigger and the DTO. Neither trusts the other. |
| 51 | A local run records a statistical attempt (B5) | `tests/test_simulation_jobs.py::test_a_screen_is_recorded_and_counted_as_a_trial`, `tests/test_brainlabs_screen.py::test_the_trial_is_counted_before_the_screen_row_is_written` | Counted *first*: a crash between the two leaves an over-count, which is the safe direction for B5's accounting. |
| 52 | Remote multisim works identically whether the SDK is present or not | `tests/test_brainlabs_screen.py::test_the_remote_path_behaves_identically_whether_the_sdk_is_there_or_not`, `tests/test_simulation_jobs.py::test_an_absent_sdk_is_a_state_and_not_a_failure` | |

## §14 Integration (53–57)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 53 | Reserve → pack → submit → poll → fan out → packets, end to end | `tests/test_b7_integration.py::test_reserve_submit_poll_fanout_packets_and_read_models_end_to_end` | Real SQLite in `tmp_path`, fake Quartermaster, fixture responses, SDK absent, no network. |
| 54 | A refused reservation consumes no quota and submits nothing | `tests/test_simulation_jobs.py::test_budget_refusal_blocks_before_the_post`, `tests/test_simulation_jobs.py::test_submit_batch_with_no_handle_refuses_without_touching_the_store` | Asserts `RESERVATION_REFUSED`, `refusal_code == "NO_CAPACITY"`, zero POSTs and zero journal rows. |
| 55 | A cache hit skips HTTP entirely | `tests/test_simulation_jobs.py::test_cache_hit_costs_no_quota_and_still_counts_the_trial`, `tests/test_simulation_jobs.py::test_a_replayed_cache_hit_derives_the_same_ledger_key` | Skips HTTP and still writes the ledger row: a free answer is still a trial (I3). |
| 56 | Budget refusal blocks the batch before reservation | `tests/test_simulation_jobs.py::test_budget_refusal_blocks_before_the_post`, `tests/test_b7_spec_cases.py::test_quota_exhausted_mid_campaign_stops_submissions_and_strands_nothing` | **divergence 2** — B7 makes no direct `BudgetGate` call; a budget refusal reaches it as B3's `RESERVATION_REFUSED`. |
| 57 | `SimulationCampaignDTO` and `EvidencePacketDTO` populate from real state | `tests/test_b7_read_models.py::test_the_public_surface_is_exactly_two_read_models`, `tests/test_b7_read_models.py::test_neither_dto_is_ever_marked_mock_when_it_came_from_rows` | |

## §14 Regression (58–60)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 58 | Migration 10 additive; existing records load with `NULL` | `tests/test_b7_spec_cases.py::test_the_migration_is_additive_and_runs_twice_over_a_populated_database` | Run twice over a populated database, because an additive migration that is not idempotent is a migration that breaks the second boot. |
| 59 | `simulator_tester`'s existing signatures still work | `tests/test_b7_spec_cases.py::test_the_simulator_testers_public_signatures_still_work` | |
| 60 | Full suite ≥585 plus the new tests | `tests/test_b7_spec_cases.py::test_the_suite_is_at_least_the_size_the_spec_asked_for` | Counted by parsing `def test_` out of the sources rather than by asking pytest, so the count cannot be inflated by parametrisation. |

---

## §32 Packing (61–72)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 61 | `test_packer_is_pure` | `tests/test_batch_packer.py::test_packer_is_pure`, `tests/test_batch_packer.py::test_batch_hash_stable_across_processes` | Verbatim name. The cross-process half runs a subprocess, because a same-process comparison cannot see `PYTHONHASHSEED`. |
| 62 | `test_child_order_is_deterministic` | `tests/test_batch_packer.py::test_child_order_is_deterministic` | Verbatim name. **divergence 3** — sorted by `(config_hash, original position)`, not `(config_hash, correlation_id)`. |
| 63 | `test_packer_loses_no_candidate` | `tests/test_batch_packer.py::test_packer_loses_no_candidate` | Verbatim name. §9.1's postcondition, checkable at runtime through `PackResult.accounted`. |
| 64 | `test_unpackable_has_a_reason_code` | `tests/test_batch_packer.py::test_unpackable_has_a_reason_code` | Verbatim name. Every reason is a fact about the input; there is deliberately no `PACKER_FULL`. |
| 65 | `test_single_candidate_uses_single_path` | `tests/test_batch_packer.py::test_single_candidate_uses_single_path` | Verbatim name. E-1. |
| 66 | `test_two_candidates_use_array_path` | `tests/test_batch_packer.py::test_two_candidates_use_array_path` | Verbatim name. E-2. |
| 67 | `test_eleven_split_ten_plus_one_single` | `tests/test_batch_packer.py::test_eleven_split_ten_plus_one_single` | Verbatim name. E-4. Straight chunking, not a rebalance to six and five. |
| 68 | `test_zero_candidates_is_not_an_error` | `tests/test_batch_packer.py::test_zero_candidates_is_not_an_error` | Verbatim name. E-5. |
| 69 | `test_mixed_delay_never_shares_a_parent` | `tests/test_batch_packer.py::test_mixed_delay_never_shares_a_parent` | Verbatim name. E-9. |
| 70 | `test_universe_sweep_packs_into_one_parent` | `tests/test_batch_packer.py::test_universe_sweep_packs_into_one_parent` | Verbatim name. U-5 / E-8. |
| 71 | `test_duplicate_config_not_deduped_by_packer` | `tests/test_batch_packer.py::test_duplicate_config_not_deduped_by_packer`, `tests/test_simulation_jobs.py::test_two_identical_configs_are_two_children_and_not_one` | Verbatim name. E-7. Two children, two indices, two correlation ids, two trials for B5 to count. |
| 72 | `test_batch_size_invariants_enforced_in_constructor` | `tests/test_batch_packer.py::test_batch_size_invariants_enforced_in_constructor` | Verbatim name. The refusal is at construction, so an illegal `Batch` cannot exist to be posted. |

## §32 Journal, idempotency, unknown state (73–88)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 73 | `test_intent_written_before_post` | `tests/test_simulation_jobs.py::test_submit_batch_commits_the_intent_before_the_post`, `tests/test_multisim_client.py::test_a_submit_without_an_intent_row_is_refused` | §23.2: txn 1 commits, then the POST happens outside any transaction. |
| 74 | `test_intent_transaction_is_atomic` | `tests/test_b7_atomicity.py::test_intent_transaction_is_atomic`, `tests/test_b7_atomicity.py::test_the_intent_lock_row_does_not_survive_a_rollback` | Verbatim name. The lock row is the `attempt_ordinal` lock (§23.4); if it survived a rollback the next attempt would be refused forever. |
| 75 | `test_second_intent_same_key_refused` | `tests/test_b7_sim_store.py::test_a_second_open_attempt_for_one_key_is_refused`, `tests/test_b7_spec_cases.py::test_a_second_attempt_while_the_first_is_still_live_is_refused_as_a_lock` | §23.3: the race is decided by a `UNIQUE` constraint, not by a lock in Python. |
| 76 | `test_post_blocked_when_journal_already_sent` | `tests/test_simulation_jobs.py::test_a_re_run_of_a_sent_attempt_polls_instead_of_posting_again`, `tests/test_simulation_jobs.py::test_a_re_run_of_a_resolved_attempt_is_already_settled` | FOUNDATION Part 17 (6): a monitoring failure never causes a duplicate submission. |
| 77 | `test_400_releases_resources_and_journals_rejected` | `tests/test_simulation_jobs.py::test_a_validation_failure_rejects_the_attempt_and_queues_nothing`, `tests/test_multisim_client.py::test_a_400_releases_nothing_that_b3_has_not_already_released` | F-1. B3 releases before it raises, so B7 releasing again would double-release. |
| 78 | `test_5xx_holds_resources_and_journals_unknown` | `tests/test_simulation_jobs.py::test_a_five_hundred_quarantines_the_attempt_and_queues_a_reconcile`, `tests/test_b7_sim_store.py::test_an_unknown_holds_its_reservation` | F-5. Quota and slots stay held: the simulation may be running. |
| 79 | `test_timeout_holds_resources` | `tests/test_multisim_client.py::test_every_answer_that_might_have_landed_becomes_unknown`, `tests/test_b7_sim_store.py::test_an_unknown_quarantine_holds_its_resources_from_the_first_row` | F-6. |
| 80 | `test_unknown_opens_quarantine` | `tests/test_b7_sim_store.py::test_a_second_unknown_for_one_attempt_is_the_same_unknown` | One open quarantine per key: a second `UNKNOWN` finds the first rather than opening a rival. |
| 81 | `test_quarantine_has_no_auto_expiry` | `tests/test_b7_spec_cases.py::test_nothing_expires_a_quarantine_on_a_clock`, `tests/test_b7_sim_store.py::test_a_quarantine_has_no_expiry`, `tests/test_reconciler.py::test_the_module_has_no_expiry_vocabulary_at_all` | Three angles: the behaviour, the schema, and a source sweep for the vocabulary that would let it creep back. |
| 82 | `test_quarantine_resolution_requires_reason` | `tests/test_b7_sim_store.py::test_a_blank_resolution_reason_is_refused_twice`, `tests/test_b7_spec_cases.py::test_a_quarantine_cannot_be_resolved_without_evidence` | Refused twice: `NULL` and empty string are both blank. |
| 83 | `test_human_resolution_requires_human_id` | `tests/test_b7_sim_store.py::test_a_human_resolution_names_a_human_and_not_a_machine` | I4. |
| 84 | `test_inconclusive_reconciliation_holds` | `tests/test_reconciler.py::test_an_inconclusive_read_never_releases_the_hold`, `tests/test_b7_sim_store.py::test_a_read_that_concludes_nothing_is_still_recorded` | The attempt row is written even though nothing changed — otherwise the reconciler looks idle while working. |
| 85 | `test_404_on_held_progress_url_is_definitive` | `tests/test_reconciler.py::test_a_404_on_a_held_progress_url_is_the_one_eager_negative`, `tests/test_parent_poller.py::test_a_404_on_a_held_progress_url_releases_the_reservation` | F-10 / §30.3. A 404 on a *derived* id concludes nothing (P-2's other half). |
| 86 | `test_reconciliation_never_resubmits` | `tests/test_reconciler.py::test_no_recovery_path_leads_to_a_submission`, `tests/test_b7_spec_cases.py::test_the_reconciler_cannot_resolve_an_unknown_by_resubmitting_it`, `tests/test_reconciler.py::test_the_module_names_no_submission_job_and_no_post_seam` | The structural test is the strong one: the module names no POST seam, so the capability is absent rather than unused. |
| 87 | `test_correlation_ids_are_recomputable` | `tests/test_batch_packer.py::test_each_child_gets_a_stable_correlation_id`, `tests/test_child_fanout.py::test_a_child_row_carries_the_correlation_id_it_was_submitted_under` | §5.2. Recomputable is what makes §24's sweeps able to recognise a batch from surviving state. |
| 88 | `test_attempt_ordinal_increment_requires_audit` | `tests/test_b7_spec_cases.py::test_a_programmatic_attempt_ordinal_increment_is_refused`, `tests/test_b7_spec_cases.py::test_an_audited_attempt_ordinal_increment_is_allowed`, `tests/test_b7_spec_cases.py::test_a_first_attempt_labelled_three_needs_no_audit` | **divergence 4** — the audit row is the `RESOLVED_BY_HUMAN` quarantine resolution, and the refusal is reachable only past a terminal predecessor. |

## §32 Classification and shrink (89–98)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 89 | `test_classifier_default_is_unknown` | `tests/test_b7_spec_cases.py::test_the_classifier_default_is_unknown_and_never_retryable` | A fabricated response is `UNKNOWN`. `RETRYABLE` would license a second POST on a reply nobody understood. |
| 90 | `test_classifier_is_pure` | `tests/test_b7_spec_cases.py::test_the_classifier_is_pure` | |
| 91 | `test_unmatched_error_message_is_unknown_not_resource` | `tests/test_simulation_jobs.py::test_an_unmatched_platform_message_is_a_validation_failure_and_never_a_shrink`, `tests/test_b7_fixtures.py::test_a_resource_shaped_message_that_does_not_match_is_not_a_shrink` | **divergence 5** — U-12's *"never a shrink"* holds; an unmatched **400** classifies as `VALIDATION`, and `UNKNOWN` is reserved for the unmatched status and the unmatched 5xx. |
| 92 | `test_resource_error_shrinks_one_step` | `tests/test_resource_shrink.py::test_a_ten_child_batch_shrinks_to_two_fives`, `tests/test_resource_shrink.py::test_the_ladder_index_is_the_position_and_not_the_size` | `ladder_index` is the rung's position, so a ladder whose sizes change does not silently renumber history. |
| 93 | `test_shrink_creates_new_key_and_hash` | `tests/test_b7_sim_store.py::test_a_shrunk_batch_gets_a_new_idempotency_key`, `tests/test_simulation_jobs.py::test_each_replacement_gets_a_new_key_a_new_hash_and_a_nested_batch_id` | N-29. A shrink is a new submission, not a retry of the old one. |
| 94 | `test_shrink_rereserves_at_new_cost` | `tests/test_simulation_jobs.py::test_the_shrink_re_reserves_at_the_new_cost`, `tests/test_simulation_jobs.py::test_the_original_attempt_is_closed_before_the_replacements_are_reserved` | Closed first, so the old and new reservations never overlap. |
| 95 | `test_shrink_at_size_one_reclassifies` | `tests/test_resource_shrink.py::test_a_one_child_resource_error_reclassifies_rather_than_shrinking`, `tests/test_resource_shrink.py::test_the_floor_payload_names_the_new_classification_and_no_size_to_go_to` | F-3. The payload has no next size at all, which is stronger than having one that happens to be 1. |
| 96 | `test_ladder_never_moves_upward` | `tests/test_resource_shrink.py::test_the_ladder_only_ever_descends`, `tests/test_simulation_jobs.py::test_the_ladder_never_moves_upward` | Including after a success: a recovery that grew the batch would re-enter the failure it just escaped. |
| 97 | `test_every_shrink_recorded` | `tests/test_simulation_jobs.py::test_every_shrink_is_recorded_with_the_phrase_match_it_was_made_on`, `tests/test_b7_sim_store.py::test_the_same_ladder_step_twice_is_a_replay` | Append-only, and a replayed step is a replay rather than a second row. |
| 98 | `test_remainder_of_one_uses_single_path` | `tests/test_resource_shrink.py::test_a_five_child_batch_divides_into_two_twos_and_a_one` | §30.4. The lonely one goes out on the single-object path. |

## §32 Polling (99–110)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 99 | `test_retry_after_honoured_exactly` | `tests/test_record_sets.py::test_a_retry_after_above_the_floor_is_honoured_exactly`, `tests/test_parent_poller.py::test_the_interval_is_never_shorter_than_the_last_one_the_platform_asked_for` | Exactly, not "at least": rounding up would be politeness the platform did not ask for and a slower campaign. |
| 100 | `test_never_polls_faster_than_last_retry_after` | `tests/test_parent_poller.py::test_progress_never_shortens_the_interval`, `tests/test_b7_fixtures.py::test_the_poll_sequence_never_asks_for_a_shorter_wait_than_the_platform_did` | F-12. The floor is monotone across a whole poll sequence, not per response. |
| 101 | `test_retry_after_zero_uses_minimum` | `tests/test_b7_adversarial_pass.py::test_the_loop_never_sleeps_zero_however_negative_the_header_is`, `tests/test_record_sets.py::test_a_retry_never_waits_less_than_the_platforms_floor` | E-14, extended to negatives by A-4. |
| 102 | `test_large_retry_after_not_clamped` | `tests/test_b7_spec_cases.py::test_a_long_retry_after_is_honoured_and_never_clamped` | E-15. A clamp would be B7 deciding it knows the platform's load better than the platform does. |
| 103 | `test_absent_retry_after_logs_and_uses_fallback` | `tests/test_parent_poller.py::test_an_absent_retry_after_is_the_fallback_and_is_logged`, `tests/test_b7_sim_store.py::test_last_retry_after_is_none_when_we_were_never_given_one` | The column distinguishes "never given" from "given as zero", which N-20 and A-5 both depend on. |
| 104 | `test_progress_one_but_simulating_keeps_polling` | `tests/test_b7_spec_cases.py::test_a_parent_at_full_progress_but_still_simulating_keeps_being_polled`, `tests/test_b7_fixtures.py::test_a_terminal_parent_whose_progress_reads_low_is_still_terminal` | E-10 in both directions: progress is not a terminality signal either way. |
| 105 | `test_status_regression_is_legal` | `tests/test_b7_spec_cases.py::test_a_status_that_goes_backwards_is_recorded_rather_than_refused` | E-11. The platform's own report is evidence; refusing it would lose the observation. |
| 106 | `test_unknown_status_string_raises` | `tests/test_b7_fixtures.py::test_a_ninth_status_raises_rather_than_being_guessed`, `tests/test_parent_poller.py::test_a_ninth_status_is_quarantined_rather_than_mapped_to_a_failure` | F-13. `map_status` raises; the poller turns the raise into a quarantine rather than a failure. |
| 107 | `test_all_eight_statuses_mapped` | `tests/test_b7_fixtures.py::test_all_eight_documented_statuses_appear_in_the_fixture`, `tests/test_b7_fixtures.py::test_every_parent_state_maps_as_the_fixture_says` | |
| 108 | `test_poll_observation_and_status_are_one_transaction` | `tests/test_b7_atomicity.py::test_poll_observation_and_status_are_one_transaction` | Verbatim name. |
| 109 | `test_poll_resume_never_resubmits` | `tests/test_parent_poller.py::test_a_crash_mid_poll_resumes_without_resubmitting`, `tests/test_reconciler.py::test_a_sent_row_is_polled_and_not_resent` | |
| 110 | `test_max_poll_duration_yields_unknown_not_failure` | `tests/test_parent_poller.py::test_running_out_of_patience_is_an_unknown_and_never_a_failure` | Our patience running out is a fact about us, not about the simulation. |

## §32 `WARNING` handling (111–114)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 111 | `test_warning_is_terminal_success_with_alpha` | `tests/test_b7_fixtures.py::test_warning_is_a_terminal_success_with_a_complaint`, `tests/test_child_fanout.py::test_a_warning_child_is_a_success_with_its_complaint_attached` | |
| 112 | `test_warning_never_equals_complete` | `tests/test_b7_fixtures.py::test_a_warning_packet_is_not_interchangeable_with_a_complete_one`, `tests/test_b7_read_models.py::test_an_error_outranks_a_warning` | No comparison, mapping, or set membership treats them as the same, and the campaign's precedence order keeps a warning visible under an error. |
| 113 | `test_warning_text_preserved_on_packet` | `tests/test_b7_spec_cases.py::test_a_warnings_full_text_reaches_the_packet`, `tests/test_b7_spec_cases.py::test_the_warning_event_carries_a_fingerprint_and_never_the_text`, `tests/test_parent_poller.py::test_a_warnings_message_is_stored_wrapped_and_never_bare` | The packet gets the full text wrapped (I5); the event gets `warning_fp6` only, because events are the surface that leaks. |
| 114 | `test_warning_without_alpha_is_malformed` | `tests/test_child_fanout.py::test_a_success_with_no_alpha_id_quarantines_and_stops`, `tests/test_simulation_jobs.py::test_a_successful_child_without_an_alpha_is_malformed` | E-17. Quarantines *and stops*: continuing the fan-out past a malformed success would write children under a parent we do not understand. |

## §32 Child fan-out (115–124)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 115 | `test_children_not_read_until_terminal` | `tests/test_child_fanout.py::test_children_cannot_be_attached_to_a_parent_that_is_still_running`, `tests/test_parent_poller.py::test_children_are_read_only_from_a_terminal_parent`, `tests/test_b7_adversarial_pass.py::test_ten_children_under_a_running_parent_are_not_read` | U-13. A-6 is the adversarial form: a running parent that volunteers a full `children[]` is still not read. |
| 116 | `test_children_none_vs_empty_distinguished` | `tests/test_child_fanout.py::test_a_terminal_parent_with_no_children_at_all_is_the_same_mismatch`, `tests/test_b7_fixtures.py::test_a_non_terminal_parent_listing_children_is_still_non_terminal` | Two different facts: "not told yet" and "told, and it was empty". The second is a mismatch. |
| 117 | `test_children_count_mismatch_quarantines` | `tests/test_child_fanout.py::test_a_children_count_mismatch_quarantines_before_anything_is_written`, `tests/test_b7_fixtures.py::test_the_child_count_mismatch_trap_is_a_mismatch_and_not_a_partial` | F-17/F-18 both directions. Before anything is written, so a mismatch cannot leave half a fan-out behind. |
| 118 | `test_each_child_fetched_individually` | `tests/test_child_fanout.py::test_each_child_is_fetched_individually_and_in_index_order` | Index order is what makes the resume checkpoint meaningful. |
| 119 | `test_partial_batch_resolves_per_child` | `tests/test_child_fanout.py::test_a_partial_batch_resolves_per_child`, `tests/test_child_fanout.py::test_only_the_two_statuses_that_carry_an_alpha_are_promotable` | Five outcome kinds in one parent; only `COMPLETE` and `WARNING` carry an alpha. |
| 120 | `test_parent_never_flattened` | `tests/test_child_fanout.py::test_a_parent_is_never_flattened_to_one_boolean`, `tests/test_child_fanout.py::test_the_tally_counts_statuses_and_refuses_to_add_them_up` | A source-level check that no API offers a single bool or status for a parent. |
| 121 | `test_child_404_is_unknown_not_error` | `tests/test_child_fanout.py::test_a_child_404_past_its_retry_bound_is_unknown_and_not_an_error`, `tests/test_child_fanout.py::test_a_404_that_resolves_on_a_later_attempt_is_a_normal_child` | F-19. P-4's pair: the same status is definitive for a record set and inconclusive for a child. |
| 122 | `test_child_fetch_idempotent` | `tests/test_child_fanout.py::test_a_replayed_child_is_a_no_op_rather_than_a_second_research_record`, `tests/test_b7_spec_cases.py::test_two_workers_racing_one_child_fetch_write_one_child_row` | `UNIQUE(parent, child_index)` decides the race (§23.3). |
| 123 | `test_crash_after_six_resumes_at_seven` | `tests/test_child_fanout.py::test_a_crash_after_six_of_ten_children_resumes_at_seven`, `tests/test_b7_sim_store.py::test_the_fanout_resumes_at_the_lowest_gap` | The resume point is read from the rows, so a lost checkpoint costs nothing. |
| 124 | `test_duplicate_alpha_across_children_quarantines` | `tests/test_b7_adversarial_pass.py::test_duplicate_alpha_across_children_quarantines`, `tests/test_b7_adversarial_pass.py::test_a_duplicate_alpha_makes_no_ledger_claim_that_two_trials_produced_one_alpha` | Verbatim name. E-37 / A-7, enforced at the method boundary and scoped to one parent — see **divergence 10**. |

## §32 Ledger and budget (125–130)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 125 | `test_every_child_gets_a_ledger_row` | `tests/test_child_fanout.py::test_every_child_gets_a_ledger_row_keyed_by_the_platforms_own_id`, `tests/test_b7_spec_cases.py::test_every_child_including_the_loser_reaches_b5_as_its_own_trial`, `tests/test_child_fanout.py::test_an_unknown_child_is_still_a_counted_trial` | I3. The loser is the whole point: a suite that only counted winners would flatter every multiple-comparison correction downstream. |
| 126 | `test_child_resolve_and_ledger_are_one_transaction` | `tests/test_b7_atomicity.py::test_child_resolve_and_ledger_are_one_transaction`, `tests/test_b7_atomicity.py::test_a_ledger_that_raises_leaves_no_child_row_behind` | Verbatim name. |
| 127 | `test_budget_refusal_blocks_before_reservation` | `tests/test_simulation_jobs.py::test_budget_refusal_blocks_before_the_post` | **divergence 2** — the same divergence as §14 case 56: quota is B3's to answer, so this arrives as `RESERVATION_REFUSED`. |
| 128 | `test_cache_hit_makes_no_http_and_no_quota` | `tests/test_simulation_jobs.py::test_cache_hit_costs_no_quota_and_still_counts_the_trial`, `tests/test_simulation_jobs.py::test_a_cache_hit_without_a_ledger_records_nothing_and_does_not_raise` | And still records an attempt. The second test documents the wired-without-a-ledger case rather than pretending it cannot happen. |
| 129 | `test_local_screen_records_a_statistical_attempt` | `tests/test_simulation_jobs.py::test_a_screen_is_recorded_and_counted_as_a_trial`, `tests/test_brainlabs_screen.py::test_the_trial_is_counted_before_the_screen_row_is_written` | The free-compute trap: local compute costs no quota and still costs a trial. |
| 130 | `test_local_screen_rerun_counts_again` | `tests/test_brainlabs_screen.py::test_screening_the_same_config_twice_counts_twice`, `tests/test_b7_sim_store.py::test_screening_the_same_alpha_again_is_a_new_trial` | Deliberately not idempotent — the ordinal is part of the screen identity. |

## §32 Evidence packets (131–144)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 131 | `test_packet_immutable_by_trigger` | `tests/test_b7_sim_store.py::test_packets_and_their_evidence_rows_are_immutable` | One test carries cases 131 and 132: it runs UPDATE *and* DELETE against all three packet tables, each under `pytest.raises`. |
| 132 | `test_packet_undeletable_by_trigger` | `tests/test_b7_sim_store.py::test_packets_and_their_evidence_rows_are_immutable` | Shares its home with case 131 — see that row. |
| 133 | `test_packet_hash_covers_every_schema_field` | `tests/test_packet_builder.py::test_every_claim_a_packet_makes_is_inside_the_hash`, `tests/test_b7_fixtures.py::test_the_hashed_material_is_the_documented_field_list_and_nothing_else` | Sixteen fields in, and the `created_at` and `schema_version` deliberately out (`tests/test_packet_builder.py::test_the_timestamp_is_deliberately_outside_the_hash`). |
| 134 | `test_packet_hash_covers_missing_evidence` | `tests/test_packet_builder.py::test_every_claim_a_packet_makes_is_inside_the_hash`, `tests/test_packet_builder.py::test_a_caller_supplied_entry_is_added_and_never_substituted` | `missing_evidence` is one of the sixteen asserted members of `hash_material()`, so a packet cannot gain or lose a gap without changing its hash. |
| 135 | `test_packet_requires_simulation_path` | `tests/test_packet_builder.py::test_a_child_with_an_unknown_simulation_path_cannot_produce_a_packet` | F-24. |
| 136 | `test_smoothing_is_literal_none` | `tests/test_packet_builder.py::test_a_smoothed_packet_is_refused_rather_than_recorded`, `tests/test_b7_sim_store.py::test_a_smoothed_packet_is_not_a_packet` | Refused by the builder and by the column, so a hand-written INSERT cannot get one in either. |
| 137 | `test_cumulative_pnl_refused_at_construction` | `tests/test_packet_builder.py::test_the_cumulative_set_is_refused_as_a_basis_before_a_value_is_read`, `tests/test_packet_builder.py::test_a_basis_smuggled_in_through_extra_facts_is_refused_too` | F-23. The second closes the obvious way round the first. |
| 138 | `test_correlation_basis_recorded_as_daily_pnl` | `tests/test_packet_builder.py::test_the_daily_series_becomes_the_packets_correlation_input`, `tests/test_b7_read_models.py::test_the_derived_correlation_flag_follows_the_series` | Every correlation figure carries its basis, so a figure computed from the wrong series is visible rather than merely wrong. |
| 139 | `test_record_set_availability_four_states` | `tests/test_b7_sim_store.py::test_four_availability_states_stay_four`, `tests/test_b7_fixtures.py::test_availability_is_per_set_and_all_four_states_appear` | All four distinct and all four reachable. |
| 140 | `test_missing_only_on_platform_evidence` | `tests/test_record_sets.py::test_nothing_else_in_the_module_can_produce_a_missing`, `tests/test_record_sets.py::test_a_5xx_is_retried_and_then_reported_as_unknown_not_missing` | F-21. A fetch failure is `UNKNOWN`; only the platform's 404 licenses `MISSING`. |
| 141 | `test_all_nineteen_record_sets_enumerable` | `tests/test_record_sets.py::test_there_are_exactly_nineteen_names_and_the_profile_agrees`, `tests/test_packet_builder.py::test_a_packet_always_carries_nineteen_refs_however_few_were_fetched` | Nineteen refs whatever happened, so a thin packet is thin *visibly*. |
| 142 | `test_coverage_unknown_when_set_unavailable` | `tests/test_packet_builder.py::test_a_coverage_set_the_platform_says_it_lacks_is_unknown_with_its_own_reason`, `tests/test_packet_builder.py::test_an_unmeasured_coverage_is_unknown_and_is_missing_evidence` | F-22, never `PASS`. An unmeasured rule is also a gap in the evidence, not just an absent verdict. |
| 143 | `test_coverage_zero_final_count_is_unknown` | `tests/test_packet_builder.py::test_a_coverage_series_that_ends_at_zero_divides_by_nothing_and_says_so`, `tests/test_packet_builder.py::test_an_empty_coverage_set_is_unknown_rather_than_a_coverage_of_zero` | E-22. No division blow-up, and no zero masquerading as a measurement. |
| 144 | `test_new_record_set_creates_a_new_packet` | `tests/test_packet_builder.py::test_a_reordered_record_set_tuple_is_a_different_packet`, `tests/test_packet_builder.py::test_a_new_schema_version_is_a_new_packet_and_not_an_edit` | **divergence 6** — `packet_id` is `f(child_id, config_hash, schema_version)`, so a new record set changes the packet *hash*; the id changes only on a schema version. |

## §32 Local screening (145–152)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 145 | `test_suite_passes_with_sdk_absent` | `tests/test_brainlabs_screen.py::test_no_sdk_module_is_imported_when_this_module_loads`, `tests/test_b7_spec_cases.py::test_the_suite_is_at_least_the_size_the_spec_asked_for` | The 53 screening tests run on a machine with no SDK; `test_an_injected_runner_counts_as_available_on_a_machine_with_no_sdk` is how the present-SDK paths are exercised anyway. |
| 146 | `test_sdk_absence_reports_unavailable` | `tests/test_brainlabs_screen.py::test_an_absent_sdk_returns_an_outcome_and_emits_unavailable`, `tests/test_brainlabs_screen.py::test_an_unavailable_outcome_cannot_be_mistaken_for_a_screen` | No raise, and no chance of the outcome being read as a result. |
| 147 | `test_sdk_import_is_lazy` | `tests/test_brainlabs_screen.py::test_asking_for_a_version_never_imports_on_a_machine_without_the_sdk`, `tests/test_brainlabs_screen.py::test_no_sdk_module_is_imported_when_this_module_loads` | Asserted via `sys.modules`. |
| 148 | `test_local_quota_cost_unknown_by_trigger` | `tests/test_b7_sim_store.py::test_a_numeric_local_quota_cost_never_reaches_the_column`, `tests/test_brainlabs_screen.py::test_a_numeric_quota_cost_is_refused_by_the_database_not_rounded_away` | The DB raises rather than the writer rounding it away, so a future writer inherits the guarantee. |
| 149 | `test_local_not_promotable_by_trigger` | `tests/test_b7_sim_store.py::test_a_promotable_local_screen_is_refused_at_the_insert`, `tests/test_brainlabs_screen.py::test_a_promotable_local_row_is_refused_at_the_insert` | |
| 150 | `test_local_only_evidence_cannot_promote` | `tests/test_b7_sim_store.py::test_local_evidence_may_never_promote`, `tests/test_b7_adversarial_pass.py::test_a_local_packet_claiming_promotability_is_refused_by_the_dto` | I8, and A-3's four adversarial variants sit behind the same rows. |
| 151 | `test_local_window_comes_from_prereg` | `tests/test_b7_spec_cases.py::test_a_shorter_is_window_is_a_different_run_and_never_a_silent_substitution`, `tests/test_brainlabs_screen.py::test_a_different_window_is_a_different_series_of_ordinals` | The local path cannot shorten the IS period; a different window is a different screen identity, not the same screen cheaper. |
| 152 | `test_remote_unaffected_by_sdk_presence` | `tests/test_brainlabs_screen.py::test_the_remote_path_behaves_identically_whether_the_sdk_is_there_or_not`, `tests/test_brainlabs_screen.py::test_the_module_has_no_route_to_the_remote_path` | The structural half is the stronger one: the screening module cannot reach the remote path at all. |

## §32 Determinism, crash, staleness (153–164)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 153 | `test_single_hash_implementation` | `tests/test_b7_expanded_contracts.py::test_single_hash_implementation` | Verbatim name. **divergence 7** — B7 has *zero* `sha256(` call sites; it calls B0's helper, which is stronger than §36.4's "exactly one". |
| 154 | `test_hash_canonicalisation_matches_b5` | `tests/test_b7_expanded_contracts.py::test_hash_canonicalisation_matches_b5` | Verbatim name. Byte-identical canonical form, so a hash computed either side of the seam agrees. |
| 155 | `test_batch_hash_stable_across_processes` | `tests/test_batch_packer.py::test_batch_hash_stable_across_processes` | Verbatim name. Subprocess comparison — the only way to catch a hash that depends on `PYTHONHASHSEED`. |
| 156 | `test_packet_hash_stable_across_processes` | `tests/test_b7_expanded_contracts.py::test_packet_hash_stable_across_processes` | Verbatim name. |
| 157 | `test_replay_hash_mismatch_raises_determinism_violation` | `tests/test_reconciler.py::test_a_packet_hash_that_no_longer_recomputes_is_reported_and_never_raised`, `tests/test_b7_expanded_contracts.py::test_a_stored_hash_is_never_repaired_only_compared`, `tests/test_reconciler.py::test_a_batch_hash_that_no_longer_recomputes_is_reported_and_left_alone` | **divergence 8** — the mismatch is reported and quarantined rather than raised, because a raise on boot would take the whole recovery sweep down with it. The stored hash is never touched either way. |
| 158 | `test_startup_intent_rows_become_unknown` | `tests/test_reconciler.py::test_a_crashed_intent_becomes_unknown_and_is_never_sent`, `tests/test_simulation_jobs.py::test_an_intent_row_with_no_deferral_becomes_unknown_rather_than_being_re_posted` | §24 step 3. |
| 159 | `test_startup_sent_rows_enqueue_poll_not_submit` | `tests/test_reconciler.py::test_a_sent_row_is_polled_and_not_resent`, `tests/test_reconciler.py::test_the_only_job_kinds_this_module_can_enqueue_are_reads` | §24 step 4. The second is structural: the reconciler's enqueue vocabulary contains no write job. |
| 160 | `test_startup_never_posts` | `tests/test_reconciler.py::test_the_boot_never_touches_the_platform_at_all`, `tests/test_reconciler.py::test_no_recovery_path_leads_to_a_submission` | Across all twelve steps. |
| 161 | `test_stale_poll_detected_from_last_progress_at` | `tests/test_reconciler.py::test_a_parent_that_has_never_reported_progress_counts_as_stale`, `tests/test_b7_sim_store.py::test_a_parent_never_polled_counts_as_stale` | D-2 / §30.7. |
| 162 | `test_stale_detection_independent_of_queue_state` | `tests/test_reconciler.py::test_staleness_is_detected_from_the_row_and_not_from_the_queue`, `tests/test_reconciler.py::test_a_parent_that_has_stopped_moving_is_looked_at_again_never_failed` | D-1. And staleness is a *look again*, never a verdict: a slow platform is not a failed simulation. |
| 163 | `test_reservation_released_only_on_proven_terminal` | `tests/test_reconciler.py::test_a_row_that_is_not_terminal_is_never_released_however_old`, `tests/test_reconciler.py::test_a_terminal_row_still_holding_quota_is_released_through_b3`, `tests/test_reconciler.py::test_b3_is_called_before_the_journal_row_is_marked_released` | §24 step 10. §8.1: `UNKNOWN` is not terminal, so age alone never releases. |
| 164 | `test_backoff_enforced_in_b7_rows` | `tests/test_simulation_jobs.py::test_the_backoff_gate_re_enqueues_instead_of_posting`, `tests/test_simulation_jobs.py::test_a_rate_limit_defers_the_attempt_without_moving_the_journal` | D-3. `next_attempt_not_before` is honoured without help from B4's queue. |

## §32 Cancellation (165–168)

| # | Case | Enforced by | Note |
|---|---|---|---|
| 165 | `test_cancel_before_post_releases` | `tests/test_b7_spec_cases.py::test_a_cancellation_between_the_intent_and_the_post_rejects_and_releases`, `tests/test_simulation_jobs.py::test_a_cancelled_job_stops_before_the_first_reservation`, `tests/test_b7_spec_cases.py::test_a_release_that_fails_leaves_the_cancelled_attempt_recoverable` | E-28. The third row is the case that matters after a crash: a failed release leaves recoverable state rather than a leaked reservation. |
| 166 | `test_cancel_after_post_quarantines` | `tests/test_parent_poller.py::test_a_cancelled_poll_stops_without_calling_the_parent_cancelled` | E-29. Never `CANCELLED`: once the POST has gone the platform may be running it, and our intent to stop is not evidence about the simulation. |
| 167 | `test_cancel_during_fanout_keeps_fetched_children` | `tests/test_child_fanout.py::test_a_cancelled_pass_checkpoints_the_index_it_stopped_at`, `tests/test_child_fanout.py::test_a_cancelled_fan_out_journals_nothing_and_reports_what_is_outstanding`, `tests/test_simulation_jobs.py::test_cancellation_between_two_parents_keeps_the_first_one_s_rows` | E-30. |
| 168 | `test_cancellation_checked_before_sleep_and_after_response` | `tests/test_parent_poller.py::test_cancellation_is_checked_after_the_response_and_before_the_sleep` | Both points, not one: checking only before the sleep loses the response we already paid for. |

---

## Divergences

Ten places where the implementation reads differently from the case text. Eight are design
choices with a reason; two are contract questions worth a human's attention, and they are
marked. None is a gap in coverage — every one has a test that asserts the behaviour the
implementation actually has.

**1. Case 5 / I-06 — where a field-scoped validation error comes from.** The case says a
`400` surfaces field-scoped validation errors. B7 never holds a POST response body: SEC-15
and §19 keep bodies inside B3, and `PlatformResponse` carries no body, header, or url
(`tests/test_multisim_client.py::test_the_platform_response_carries_no_body_header_or_url`).
What survives a `400` is B3's own `error_code` and, when it is prose, a fenced
`error_detail`. The `location{property,line,start,end}` machinery is real and tested — it
just runs on the ERROR *status read* (`status_map.requires_location`,
`child_fanout.location_from`), which is where the platform actually reports coordinates.
The user-visible outcome is the same; the seam is different.

**2. Cases 56 and 127 — "budget refusal blocks before reservation".** B7 makes no direct
call to B5's `BudgetGate` anywhere in the submit path; `_submit_one` goes backoff gate →
journal row → `self._handle.reserve(...)`. That is I2 and §18: quota is the Quartermaster's
to answer, and a second gate in B7 would be a second opinion about a number B7 does not
own. A budget refusal therefore reaches B7 as B3's `RESERVATION_REFUSED` with
`refusal_code="NO_CAPACITY"`, which is what the test asserts, alongside zero POSTs and zero
journal rows. B7's actual B5 seam is the *ledger* (R-5:
`research_pipeline.budget_ledger_sink`), not the gate.

**3. Case 62 — child ordering.** §5.1 asks for `(config_hash, correlation_id)`. The
correlation id is derived from the child index, which is derived from this sort, so the
second component does not exist until the first has already decided the order. The packer
sorts by `(config_hash, original position)`. The tie-break does fire — E-7 keeps two
identical configurations as two children, so `config_hash` is not unique within a group —
and position is the only remaining discriminator that is stable across processes. The
property the case is protecting (shuffling the input does not change `batch_hash`) holds.

**4. Case 88 — the audit row for an `attempt_ordinal` increment.** There is no separate
audit table. The audit row is the `RESOLVED_BY_HUMAN` quarantine resolution, which already
carries a human id and a non-blank reason under §18's rules, and the ordinal increment is
gated on it. One consequence is worth knowing: the refusal is reachable only past a
*terminal* predecessor, because §8.1 makes `UNKNOWN` non-terminal, so an ordinal bump on a
still-open unknown is refused earlier and for a different reason.

**5. Case 91 — an unmatched failure message.** U-12's requirement is that an unrecognised
message never licenses a shrink, and that holds: `is_resource_error` returns `False` on
anything B1's phrase list does not match, and `test_only_a_resource_classification_shrinks`
closes the other side. What differs is the *state*: an unmatched **400** classifies as
`VALIDATION` and journals `REJECTED`, not `UNKNOWN`. `UNKNOWN` is reserved for the cases
where something may still be running — an unmatched 5xx, a timeout, a ninth status
(`classify.py`'s `UnknownStatus` branch). Calling a definitive platform rejection `UNKNOWN`
would hold quota against a simulation that certainly does not exist.

**6. Case 144 — a new record set is a new packet.** `packet_id` is
`f(child_id, config_hash, schema_version)`, so fetching a nineteenth set does not mint a new
id; it changes the packet *hash*, and the old row cannot be edited (the triggers behind
cases 131/132). A new *schema version* is what produces a new id
(`test_a_new_schema_version_is_a_new_packet_and_not_an_edit`). E-26's guarantee — the old
packet is never edited — holds; the identity that changes is the hash rather than the id.

**7. Case 153 — "exactly one `sha256(` call site".** There are zero. B7 calls B0's hashing
helper, which is what §36.4 was reaching for; the test asserts the absence of any direct
`sha256(` in B7 plus the single delegation point. Stronger than the case text, in the same
direction.

**8. Case 157 — a replay hash mismatch.** §32 says the mismatch raises
`DeterminismViolation`. It is reported, fingerprinted, and quarantined instead, and the
stored hash is never rewritten. A raise belongs to a caller who can choose to stop; §24's
recovery sweep is not that caller — one tampered row would abort the boot for every other
campaign in the database. `test_a_settled_attempt_is_not_reopened_to_record_a_hashing_problem`
and `test_a_packet_violation_does_not_reopen_the_attempt_that_produced_it` bound the
blast radius the other way.

**9. Case 31 / I-13 — ten ledger rows, seven packets.** §30.5's 6/1/1/1/1 parent produces
ten attempt-ledger rows, one per child including every loser (I3). It does not produce ten
packets: `fetch_child` queues `FETCH_RECORD_SETS` only for children that carry an
`alpha_id`, and `ERROR`, `TIMEOUT`, and `UNKNOWN` children carry none. I-13's "10 packets"
is unreachable as written. The invariant I-13 exists to protect — every child is counted —
is enforced on the ledger, which is where B5 reads.

**10. Case 124 / E-37 — duplicate alpha detection.** The check lives at the method boundary
(`SimStore.child_claiming_alpha` consulted by `ChildFanout._refuse_duplicate_alpha`) rather
than in a database constraint, and it is scoped to one parent: the same `alpha_id` under a
*different* parent is not a duplicate
(`tests/test_b7_adversarial_pass.py::test_the_same_alpha_under_a_different_parent_is_not_a_duplicate`),
because the platform legitimately reuses ids across simulations. A `UNIQUE` index would
have been stronger and would also have been wrong. **Open for a human:** whether the scope
should be the hypothesis version rather than the parent.

---

## Where this leaves §36.1's first clause

Counted from the rows above by
`tests/test_b7_spec_cases.py::test_every_spec_case_has_a_named_home`, which fails if these
numbers stop matching the table:

- **pre-covered: 146** — cases whose home is a test that already existed, cited from a
  module other than `tests/test_b7_spec_cases.py`.
- **newly cited: 22** — cases whose home includes a test in `tests/test_b7_spec_cases.py`,
  the file written to close §32's gaps.
- **new-only: 7** — of those, the ones with no other citation at all: cases that had
  no home before that file existed.
- **divergences: 11** — rows whose Note cites one of the ten numbered divergences above.

`pre-covered + newly cited = 168`, with no case counted twice and none missing.
