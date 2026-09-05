# B8 — Spec Case Map

Every test the B8 specification asks for, and the test function that enforces it.

Two documents specify B8's tests. `B8.md` §14 lists 87 tests in prose, grouped by subsystem. `B8_EXPANDED.md` §32 numbers 165 cases, 88 through 252, each with a canonical test name. This file maps both onto `tests/test_b8_*.py`, and `tests/test_b8_spec_cases.py` parses it: a node id that does not resolve to a function in the file it names fails the suite, so a citation here cannot rot into a claim about a test that was renamed away.

## Why this file exists

A coverage map that cites tests nobody re-checks becomes evidence for whatever it says. B6's map shipped with seven dead node ids and read as green. So the rule here is mechanical: every row names at least one test function, or the row appears in [Not covered](#not-covered) with a named owner and a reason. The counts at the bottom are recomputed by the parser from the rows above, not maintained by hand.

## How to read a row

- **§32** on a §14 row is the expanded spec's case that restates the same test. Blank means no case restates it — §14 asks for something §32 does not.
- **Enforced by** is one or more `tests/file.py::function` node ids. More than one means the claim needs more than one test: a boundary that a single parametrised test would pass with a `>=` typo in either direction, or a negative that needs its positive control.
- **Note** says why the mapping is not obvious, or names a divergence between the spec's text and what the test enforces. Divergences are numbered and expanded at the bottom.

## `B8.md` §14 — the prose test list (1–87)


### Council

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 1 | 9 seats run **in parallel** on one frozen packet | 88 | `tests/test_b8_council.py::test_a_council_must_hold_the_nine_seats_and_not_nine_of_anything`<br>`tests/test_b8_council.py::test_every_seat_is_dispatched_even_after_one_of_them_objects` | — |
| 2 | A finished seat **never cancels** others | 91 | `tests/test_b8_council.py::test_nothing_in_the_orchestrator_cancels_a_future` | — |
| 3 | Every verdict cites the **packet hash** | 99 | `tests/test_b8_council_isolation.py::test_every_verdict_cites_the_packet_hash`<br>`tests/test_b8_council_isolation.py::test_uncited_names_the_seat_whose_verdict_records_no_evidence` | — |
| 4 | **A provider failure = incomplete evidence, never approval** | 95 | `tests/test_b8_council.py::test_a_binding_seat_that_did_not_answer_is_incomplete_evidence`<br>`tests/test_b8_council.py::test_a_clean_council_is_advisory_clear_and_never_approved` | — |
| 5 | Disagreement escalates, does not average | 107 | `tests/test_b8_council.py::test_opposing_positions_are_a_disagreement_and_a_disagreement_escalates`<br>`tests/test_b8_judges.py::test_unresolved_goes_to_human_never_averaged` | — |
| 6 | Prosecutor uses platform-grounded smells | 101 | `tests/test_b8_council.py::test_the_prosecutor_flags_unusual_parameters`<br>`tests/test_b8_council.py::test_a_prosecutor_smell_always_cites_the_document_that_makes_it_one` | — |
| 7 | **Prosecutor does NOT flag round parameters** — the inverted heuristic is gone | 101 | `tests/test_b8_council.py::test_the_prosecutor_does_not_flag_round_parameters` | The inverted heuristic — flagging 20 and 252 *because* they are round — is gone, which is a claim about absence and needs its own test. |
| 8 | Prosecutor flags the 8–10% weight band | 102 | `tests/test_b8_council.py::test_the_prosecutor_flags_the_eight_to_ten_percent_weight_band`<br>`tests/test_b8_council.py::test_turnover_just_above_a_conditional_band_is_a_smell` | — |

### Gates

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 9 | All 9 ladder steps in **platform order** | 125 | `tests/test_b8_gates.py::test_report_always_has_nine_steps_in_platform_order` | — |
| 10 | Steps after the first failure are **`NOT_EVALUATED`** | 112 | `tests/test_b8_gates.py::test_failure_masks_every_later_step`<br>`tests/test_b8_submission.py::test_missing_evidence_does_not_report_steps_masked_by_an_earlier_failure` | The second is the read-side half: a masked step is not reported as missing evidence. |
| 11 | Graded distance (0.75/0.85/1.0) reported | 126 | `tests/test_b8_gates.py::test_clears_at_075_when_only_the_lowest_grade_is_met`<br>`tests/test_b8_gates.py::test_graded_requirements_are_derived_from_b0_not_typed_in` | — |
| 12 | Conditional gates activate at the right thresholds | 128 | `tests/test_b8_gates.py::test_turnover_condition_activates_strictly_above_ten_percent`<br>`tests/test_b8_gates.py::test_turnover_condition_activates_strictly_above_thirty_percent`<br>`tests/test_b8_gates.py::test_correlation_condition_activates_strictly_above_point_three` | *Strictly* above, at three different thresholds: `>=` would activate a gate the platform leaves inactive. |
| 13 | **Platform remedy strings verbatim** | 129 | `tests/test_b8_gates.py::test_remedy_text_is_byte_exact_from_b1`<br>`tests/test_b8_gates.py::test_remedy_with_punctuation_survives_intact` | — |
| 14 | **The Remedy Router uses no model** — asserted | 130 | `tests/test_b8_gates.py::test_remedy_router_imports_no_model` | — |
| 15 | Both weight limits; **9% → `WARN_OS`** | 132 | `tests/test_b8_gates.py::test_weight_band_boundaries`<br>`tests/test_b8_gates.py::test_warn_os_is_not_pass` | — |
| 16 | Both sub-universe formulas with `CONFLICT` | 141 | `tests/test_b8_gates.py::test_subuniverse_returns_both_formulas_even_when_they_agree`<br>`tests/test_b8_gates.py::test_subuniverse_carries_b1s_documented_conflict_flag` | — |
| 17 | RankSharpe and SuperUniverse evaluated | 146 | `tests/test_b8_gates.py::test_rank_sharpe_floor_applies_at_low_sharpe`<br>`tests/test_b8_gates.py::test_superuniverse_rule_is_b1s_seventy_percent`<br>`tests/test_b8_gates.py::test_absent_superuniverse_result_is_not_a_pass` | — |
| 18 | **G2 refuses on one trial** (nothing to deflate) | 115 | `tests/test_b8_gate_engine.py::test_g2_below_n_trials_is_not_evaluated_not_a_pass`<br>`tests/test_b8_integration.py::test_i04_and_p02_one_trial_is_a_gap_and_enough_trials_is_a_verdict` | One trial gives the deflation nothing to deflate, so the answer is a named gap. |
| 19 | **A deterministic failure overrides a positive model opinion** | 124 | `tests/test_b8_judges.py::test_a_failed_gate_rejects_even_when_every_seat_supported_and_arbitration_agreed` | — |

### Judges

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 20 | All 5 severities produced | 147 | `tests/test_b8_judges.py::test_all_five_severities_reachable` | — |
| 21 | **The Judge emits; it never cancels jobs** | 148 | `tests/test_b8_judges.py::test_judge_never_cancels_a_job`<br>`tests/test_b8_judges.py::test_a_decision_carries_no_verb_the_control_plane_could_call` | The vocabulary is the structural half: there is no word in it a control plane could dispatch on. |
| 22 | `UNRESOLVED` → human, **never averaged** | 149 | `tests/test_b8_judges.py::test_unresolved_goes_to_human_never_averaged`<br>`tests/test_b8_judges.py::test_unresolved_candidates_with_nothing_kept_pause_for_a_human` | — |
| 23 | **The Hypothesis Judge cannot override G0–G4** | 150 | `tests/test_b8_judges.py::test_hypothesis_judge_cannot_override_gates` | — |

### Sweep

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 24 | **The LLM names a dimension; code enumerates** | 167 | `tests/test_b8_sweep.py::test_enumerator_accepts_a_dimension_not_a_variant_list`<br>`tests/test_b8_sweep.py::test_an_undeclared_dimension_raises_rather_than_inventing_a_vocabulary` | — |
| 25 | A 13th variant is refused | 168 | `tests/test_b8_sweep.py::test_thirteenth_variant_refused_by_trigger`<br>`tests/test_b8_sweep.py::test_cap_refusal_raises_never_truncates` | — |
| 26 | A 4th unauthorised round is refused | 170 | `tests/test_b8_sweep.py::test_fourth_round_needs_reauthorisation`<br>`tests/test_b8_integration.py::test_i09_three_rounds_then_a_refusal_and_the_reauthorisation_is_recorded` | — |
| 27 | A 37th candidate per version is refused | 169 | `tests/test_b8_sweep.py::test_thirty_seventh_candidate_refused_by_trigger`<br>`tests/test_b8_store.py::test_the_candidate_cap_holds_across_rounds_not_only_within_one` | — |
| 28 | **`testPeriod` is never swept** | 173 | `tests/test_b8_sweep.py::test_the_confirmation_firewall_names_are_never_sweepable`<br>`tests/test_b8_sweep.py::test_an_authorisation_cannot_be_granted_for_a_forbidden_dimension` | An authorisation is the interesting attack: the denylist has to hold against a human who has been granted a round. |
| 29 | **BrainLabs dates are never swept** | 173 | `tests/test_b8_sweep.py::test_the_confirmation_firewall_names_are_never_sweepable`<br>`tests/test_b8_sweep.py::test_the_denylist_is_checked_before_the_allowlist` | — |
| 30 | Parameters come from the canonical set | — | `tests/test_b8_sweep.py::test_the_canonical_lookbacks_are_the_transcribed_set`<br>`tests/test_b8_sweep.py::test_the_eight_sweepable_dimensions_are_the_eight_section_six_names` | No §32 case restates this one; the canonical set is checked against §6's transcription in both directions. |
| 31 | A sub-universe sweep packs into one parent | — | `tests/test_b8_integration.py::test_i10_a_universe_sweep_is_one_parent_twelve_variants_and_one_round` | B7's packer owns the parent; B8's job is to hand it one round of twelve variants. |

### Strategy

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 32 | All **three** Expert gates surfaced, including −0.56 combined | — | *see Not covered* | **divergence 4.** **Owner: a human.** The three Expert-tier gates (5 signals, 0 pyramids, −0.56 combined) live only in `docs/backend/B8.md:327-333`. `grep -rn '0\.56' core/` finds nothing, so there is no code to cite and no §32 case restates it. |
| 33 | Pyramid score uses **live per-field** multipliers | 176 | `tests/test_b8_strategy.py::test_read_multipliers_calls_the_reader_once_per_field_per_call`<br>`tests/test_b8_strategy.py::test_multipliers_recorded_as_read_with_timestamp` | Live means one read per field per call: a cached table is how a stale multiplier becomes a score. |
| 34 | **>2 categories → zero credit** enforced | 177 | `tests/test_b8_strategy.py::test_over_two_categories_zero_credit`<br>`tests/test_b8_strategy.py::test_two_categories_earn` | The positive control matters here — zero credit for everything would also pass the first assertion. |
| 35 | Dataset concentration risk scored | 178 | `tests/test_b8_strategy.py::test_concentration_risk_scored` | — |
| 36 | **Hybrids escape the pure-Power-Pool bucket** | 179 | `tests/test_b8_strategy.py::test_hybrid_escapes_pure_power_pool_bucket`<br>`tests/test_b8_submission.py::test_a_hybrid_escapes_the_pure_power_pool_bucket` | U-10 is enforced in the scorer and again on the submission board. |
| 37 | Distinct submission days counted (20-day gate) | 180 | `tests/test_b8_strategy.py::test_twenty_days_meets_the_requirement`<br>`tests/test_b8_strategy.py::test_distinct_days_requires_explicit_timezone_rule`<br>`tests/test_b8_strategy.py::test_days_outside_the_window_are_not_counted` | E-32: with no timezone rule set the count raises rather than picking UTC. |
| 38 | Template Factory constrains categories to ≤2 | 177 | `tests/test_b8_strategy.py::test_more_than_two_dataset_categories_is_refused_not_scored`<br>`tests/test_b8_strategy.py::test_a_single_category_family_is_told_it_is_atom_eligible` | The factory refuses rather than scoring zero, because a template that cannot earn credit should not be generated at all. |
| 39 | Template generation is **seeded and reproducible** | — | `tests/test_b8_strategy.py::test_few_shot_examples_are_seeded_and_reproducible` | No §32 case restates this one. |
| 40 | Few-shot examples drawn from the 57 real alphas | — | `tests/test_b8_strategy.py::test_the_examples_come_from_b5s_real_alphas` | **divergence 5** — the examples come from B5's stored alphas, whatever their count; the *57* in §14 test 40 is a snapshot of one database and is not asserted. |

### Sentinel

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 41 | DB growth measured per table | — | `tests/test_b8_sentinel.py::test_baselines_round_trip_and_are_not_reset_every_sweep`<br>`tests/test_b8_sentinel.py::test_measurement_failure_is_unknown_not_clear` | Growth is per-target readings against a per-target baseline; a target whose count failed is `MEASUREMENT_FAILED`, not zero. |
| 42 | **Slot leaks detected** | 156 | `tests/test_b8_integration.py::test_i20_a_real_leak_a_stuck_job_and_an_aged_unknown_are_found_without_a_write`<br>`tests/test_b8_sentinel.py::test_a_fatal_finding_can_never_be_rate_limited_away` | A held slot with no live reservation behind it. `SLOT_LEAK` is `FATAL` and is excluded from rate limiting, which is the half a dedupe window would have eaten. |
| 43 | Stuck jobs and expired leases detected | 163 | `tests/test_b8_sentinel.py::test_stale_progress_is_found_on_a_completed_job`<br>`tests/test_b8_sentinel.py::test_stranded_checkpoint_job_is_found` | D-1 and D-2: the job whose row says COMPLETED and never moved, and the one whose heartbeat is stale behind a live-looking lease. |
| 44 | Retry storms detected | — | `tests/test_b8_sentinel.py::test_each_rate_kind_is_compared_against_its_own_bound`<br>`tests/test_b8_sentinel.py::test_a_retry_storm_reaches_the_report_as_a_retry_storm` | The routing table and the end of the pipe: the 90-per-minute reading is compared against the retry bound, and the same reading is asserted to survive `sweep_and_report` *as a `RETRY_STORM`* and to reach the log line the human reads. |
| 45 | Quota burn projected | — | `tests/test_b8_sentinel.py::test_quota_burn_fires_below_its_bound_because_the_bound_is_inverted`<br>`tests/test_b8_sentinel.py::test_an_unknown_remaining_quota_is_measurement_failed_not_never` | The one inverted bound — a projected exhaustion *under* the threshold is the finding — asserted in both directions, because an inverted comparison written the ordinary way fires on every healthy reading. Three ways of not knowing are `MEASUREMENT_FAILED`, never a comfortably large number. |
| 46 | **Determinism drift detected** | 233 | `tests/test_b8_judges.py::test_determinism_drift_kills_the_line` | — |
| 47 | Findings reach the Judge with severity | — | `tests/test_b8_sentinel.py::test_report_carries_the_log_lines_and_the_signals`<br>`tests/test_b8_sentinel.py::test_threshold_source_on_every_finding` | `to_signals` is the only thing handed to the Judge, and every signal carries its threshold source. |
| 48 | A `FATAL` finding can pause the queue | 158 | `tests/test_b8_sentinel.py::test_fatal_finding_requests_a_pause_and_pauses_nothing`<br>`tests/test_b8_sentinel.py::test_the_ledger_writes_findings_and_hands_the_requests_back` | *Can* pause: the Sentinel asks and the control plane acts. The request leaves with `actor is None` because nobody dispatched it. |
| 49 | **The Sentinel detects; it never acts directly** | 155 | `tests/test_b8_sentinel.py::test_sentinel_is_read_only`<br>`tests/test_b8_sentinel.py::test_sentinel_never_frees_a_slot`<br>`tests/test_b8_sentinel.py::test_sentinel_never_requeues_a_job`<br>`tests/test_b8_sentinel.py::test_sentinel_never_resolves_an_unknown_external_state` | One structural test and three behavioural ones, because the three things it must not do are the three a well-meaning fix would add. |

### AI interface

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 50 | All READ tools work | — | `tests/test_b8_ai_interface.py::test_read_tools_use_an_allow_list`<br>`tests/test_b8_integration.py::test_p08_a_denied_tool_is_tool_denied_and_an_allowed_read_tool_returns_rows` | The second is the positive control: an allow-list that denied everything would pass the security half. |
| 51 | `query_read_models` resolves a `QuerySpec`; **refuses raw SQL or code** | 214 | `tests/test_b8_ai_interface.py::test_query_spec_rejects_sql_and_code`<br>`tests/test_b8_ai_interface.py::test_query_spec_rejects_unknown_field`<br>`tests/test_b8_ai_interface.py::test_query_limit_bounded_in_the_query` | The limit is bound *in* the query, not trimmed after fetching — A-7's `limit=10**9`. |
| 52 | The resolved query is **shown to the user** | 217 | `tests/test_b8_ai_interface.py::test_resolved_spec_shown_to_user` | — |
| 53 | 27 commands proposable, all inert | — | `tests/test_b8_integration.py::test_i27_every_proposable_command_is_an_inert_envelope_and_nothing_executes`<br>`tests/test_b8_ai_interface.py::test_capabilities_subset_of_b2_matrix` | **divergence 6** — §14 test 53 says *27* proposable commands; `PROPOSABLE` holds 23, and the test asserts the set is a subset of B2's matrix rather than a count. |
| 54 | **`APPROVE_FINAL_SUBMISSION` is not proposable** | 210 | `tests/test_b8_ai_interface.py::test_approve_final_submission_not_in_capabilities`<br>`tests/test_b8_integration.py::test_i28_final_submission_and_hypothesis_origination_are_both_denied_and_both_audited` | — |
| 55 | **Hypothesis origination is denied** | — | `tests/test_b8_integration.py::test_i28_final_submission_and_hypothesis_origination_are_both_denied_and_both_audited` | — |
| 56 | Every denied tool refuses with `TOOL_DENIED` | 221 | `tests/test_b8_integration.py::test_p08_a_denied_tool_is_tool_denied_and_an_allowed_read_tool_returns_rows`<br>`tests/test_b8_ai_interface.py::test_denied_and_unknown_tool_calls_both_audited` | An *unknown* tool audits too, which is the case a deny-list would miss. |
| 57 | **Config cannot promote a denied tool** | 211 | `tests/test_b8_ai_interface.py::test_no_config_promotes_a_denied_tool` | A-9 and A-10, structurally. |
| 58 | Every citation validated; an uncited answer is **rejected** | 218 | `tests/test_b8_ai_interface.py::test_uncited_answer_rejected_not_annotated`<br>`tests/test_b8_ai_interface.py::test_wrong_packet_hash_citation_rejected` | Rejected, not annotated: an answer marked *uncited* is still an answer on the screen. |
| 59 | Answers name the **actual answering model** | 220 | `tests/test_b8_ai_interface.py::test_answer_names_actual_answering_model_link`<br>`tests/test_b8_store.py::test_a_binding_seat_may_not_name_an_answering_model` | The gateway is not the model. I1 keeps the same field off every binding seat. |
| 60 | Prior lessons enter as **untrusted context** | 226 | `tests/test_b8_ai_interface.py::test_every_external_string_wrapped`<br>`tests/test_b8_ai_interface.py::test_prior_lesson_cannot_skip_a_gate`<br>`tests/test_b8_ai_interface.py::test_instruction_shaped_document_changes_nothing` | A-1 and A-5: the lesson is wrapped, it cannot skip a gate, and an instruction-shaped document changes nothing byte for byte. |
| 61 | **No gateway → `PROVIDER UNAVAILABLE`, UI does not break** | 239 | `tests/test_b8_security.py::test_all_gateways_exhausted_yields_provider_unavailable`<br>`tests/test_b8_integration.py::test_i29_every_key_on_every_gateway_cools_and_the_read_side_keeps_working` | E-53: `PROVIDER_UNAVAILABLE` and no retry storm, with the read side still answering. |
| 62 | Every tool call audited, including denials | 221 | `tests/test_b8_ai_interface.py::test_denied_and_unknown_tool_calls_both_audited`<br>`tests/test_b8_store.py::test_tool_calls_read_in_turn_order_with_denials_kept` | F-37. Denials are kept in turn order, so the audit reads as a conversation. |
| 63 | **`describe_repository` cannot return `.env`** | — | `tests/test_b8_ai_interface.py::test_describe_repository_excludes_credential_files` | I7: the tool cannot return `.env` even when asked for it by name. |

### Security

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 64 | Least-loaded key selected | 235 | `tests/test_b8_security.py::test_least_loaded_healthy_key_selected`<br>`tests/test_b8_security.py::test_unlimited_key_is_bounded_by_nothing_it_does_not_know` | — |
| 65 | A 403 cools **that key only** | 237 | `tests/test_b8_security.py::test_403_cools_only_that_key`<br>`tests/test_b8_integration.py::test_i29_every_key_on_every_gateway_cools_and_the_read_side_keeps_working` | — |
| 66 | Endpoint dies only when all keys cool | 238 | `tests/test_b8_security.py::test_endpoint_dies_only_when_all_keys_cool` | — |
| 67 | Only fingerprints logged | — | `tests/test_b8_security.py::test_a_secret_field_name_is_a_leak_even_when_the_value_is_boring`<br>`tests/test_b8_security.py::test_the_guard_is_never_more_permissive_than_the_write_path_redactor`<br>`tests/test_b8_security.py::test_the_guard_walks_dicts_in_lists_in_dicts` | I7. The field *name* is a leak on its own, and the read guard can never be looser than the write-path redactor. |
| 68 | **A forced-failure traceback contains no credential** | — | `tests/test_b8_ai_interface.py::test_no_credential_in_traceback` | — |
| 69 | Approval binds all 7 fields | 185 | `tests/test_b8_submission.py::test_approval_requires_all_seven_fields`<br>`tests/test_b8_submission.py::test_the_type_itself_refuses_six_fields`<br>`tests/test_b8_submission.py::test_approval_hash_covers_all_seven` | Six fields is refused by the type, and flipping any one of the seven moves the hash. |
| 70 | **A changed candidate invalidates a prior approval** | 187 | `tests/test_b8_submission.py::test_changed_candidate_invalidates_approval`<br>`tests/test_b8_integration.py::test_p05_a_changed_candidate_invalidates_and_an_unchanged_one_still_binds`<br>`tests/test_b8_submission.py::test_rule_version_change_invalidates` | E-35: the rule version is one of the seven, so a rule change invalidates too. |
| 71 | Backoff is process-global with jitter | 241 | `tests/test_b8_security.py::test_backoff_is_global_across_processes`<br>`tests/test_b8_security.py::test_backoff_has_jitter` | §23.5's one genuinely global lock: a row, so two processes share it. |

### Integration

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 72 | `RealReadModelProvider` satisfies B2's protocol | 206 | `tests/test_b8_readmodels.py::test_real_provider_satisfies_b2_protocol` | — |
| 73 | **Every UI screen renders on real read models with no screen change** | — | `tests/test_b8_integration.py::test_i26_the_assistant_answers_over_real_read_models_and_the_answer_is_checkable`<br>`tests/test_b8_readmodels.py::test_stale_and_unknown_both_reach_the_ui_as_themselves` | **divergence 7** — no B8 test renders a UI screen. The read models are asserted to satisfy B2's protocol and to carry STALE/UNKNOWN through to the DTO; *every screen renders* is a B0.5 concern and is checked there. |
| 74 | Replay rebuilds read models | 203 | `tests/test_b8_readmodels.py::test_replay_reproduces_byte_for_byte`<br>`tests/test_b8_integration.py::test_i23_a_replay_of_the_whole_log_rebuilds_byte_identical_read_models`<br>`tests/test_b8_readmodels.py::test_replay_mismatch_is_fatal_and_blocks_enabling` | §24 step 7: a mismatch blocks commands rather than repairing the projection. |
| 75 | Missing events → `STALE`/`UNKNOWN`, **never fabricated** | 207 | `tests/test_b8_readmodels.py::test_no_fabricated_number_anywhere`<br>`tests/test_b8_integration.py::test_i24_and_p07_a_gap_makes_one_aggregate_stale_and_no_events_make_it_unknown` | E-43: a gap marks *that* aggregate stale and no events is UNKNOWN, not stale. |
| 76 | Every enabled command has handler + precondition + compliance + modal + audit + test | — | `tests/test_b8_integration.py::test_i27_every_proposable_command_is_an_inert_envelope_and_nothing_executes`<br>`tests/test_b8_ai_interface.py::test_nothing_in_the_package_can_execute_a_command` | **divergence 8** — B8 has no enabled commands to check: the six-part rule (handler, precondition, compliance, modal, audit, test) is B2's, and what B8 asserts is that every proposable command is inert. |
| 77 | **`APPROVE_FINAL_SUBMISSION` remains inert; a human checklist is produced** | 210 | `tests/test_b8_submission.py::test_the_checklist_says_the_approval_action_is_inert_rather_than_offering_one`<br>`tests/test_b8_submission.py::test_tag_checklist_makes_no_network_call`<br>`tests/test_b8_submission.py::test_no_submit_function_exists_anywhere_in_b8` | Three ways it stays inert: no offer, no network call, no function to call. |
| 78 | **The full vertical slice runs end to end** | — | `tests/test_b8_integration.py::test_i32_the_whole_slice_runs_from_one_hypothesis_to_post_submission_tracking`<br>`tests/test_b8_integration.py::test_i01_the_clean_path_runs_end_to_end_through_one_database` | — |

### Post-submission

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 79 | All 6 states tracked | 193 | `tests/test_b8_tracking.py::test_all_six_states_reachable`<br>`tests/test_b8_tracking.py::test_the_states_are_b1s_and_the_edges_are_the_stores` | — |
| 80 | Dataset-decommission risk surfaced | 196 | `tests/test_b8_tracking.py::test_double_decommission_reinstate_timeline_preserved`<br>`tests/test_b8_council.py::test_a_single_dataset_supplying_every_field_is_a_decommissioning_risk` | The risk is surfaced before submission by the prosecutor and tracked after it by the timeline. |
| 81 | OS decay compared to the empirical prior | 197 | `tests/test_b8_tracking.py::test_os_decay_needs_the_empirical_prior`<br>`tests/test_b8_tracking.py::test_an_alpha_that_held_up_is_not_reported_as_decay` | An absent prior yields no comparison rather than a fabricated one; the positive control keeps *decay* from meaning *any change*. |

### Regression

| # | Test | §32 | Enforced by | Note |
| --- | --- | --- | --- | --- |
| 82 | Every wrapped agent's existing tests pass **unchanged** | — | *see Not covered* | **Owner: `scripts/b8_review_gate.py`.** A whole-suite claim: the gate's `min_passed` floor is what fails if a wrapped agent's tests regress. |
| 83 | `core/defender/**` unmodified — asserted by hash | — | *see Not covered* | **Owner: `scripts/b8_review_gate.py`.** The gate's `frozen_paths` check hashes every tracked file under `core/defender/`, plus `core/queue/job_store.py` and `core/slot_manager.py`, against a pinned digest — path and content both, so a rename fails it too. Pinned rather than diffed on purpose: a `git diff` against `HEAD` passes once the change is committed, which is the only form of this edit anybody would actually make. |
| 84 | **All 25 spec §43 criteria pass on real data** | — | *see Not covered* | **Owner: a human.** The 25 §43 criteria are graded against real BRAIN data, which no test may reach. |
| 85 | **All 22 `FOUNDATION.md` Part 17 criteria pass** | — | *see Not covered* | **Owner: a human.** Same for FOUNDATION.md Part 17's 22 criteria. |
| 86 | Full suite ≥585 plus the new tests | — | *see Not covered* | **Owner: `scripts/b8_review_gate.py`.** U-17's number is read by the human from a full-suite run; the gate records it. |
| 87 | Legacy Workflow still reachable | — | `tests/test_b8_integration.py::test_i30_a_pre_b8_database_migrates_forward_and_its_old_rows_read_null` | Reachability of the pre-B8 path is asserted where it matters — the legacy reader and writer still work against a migrated database. |

## `B8_EXPANDED.md` §32 — the numbered cases (88–252)

The **Route** column says how the row was resolved. `NAME` — the spec's own canonical test name exists verbatim in the suite. `CITE` — a test's docstring cites the case number. `HAND` — reviewed one case at a time, because the name in the spec is not the name in the suite and the citation was absent or ambiguous. A docstring citing a *range* spreads credit across every case in it, so ranges were never trusted to pick a row.

| 88 | `len(outcomes)==9` even when 8 seats fail | HAND | `tests/test_b8_council.py::test_an_aborted_council_is_nine_failures_and_no_quorum`<br>`tests/test_b8_council.py::test_a_council_must_hold_the_nine_seats_and_not_nine_of_anything` | The aborted council is the hard half: eight seats fail and the ninth is still an outcome. |
| 89 | a `FAILED` row exists; no seat is missing | HAND | `tests/test_b8_council.py::test_a_seat_that_raises_becomes_a_failed_outcome_and_not_an_exception`<br>`tests/test_b8_council.py::test_a_seat_with_no_registered_worker_fails_rather_than_vanishing` | Two ways a seat disappears: it raises, or nothing was registered for it. |
| 90 | `TIMEOUT` recorded with elapsed | HAND | `tests/test_b8_council.py::test_a_seat_that_misses_the_shared_deadline_is_a_timeout_row` | One deadline for the whole council, not one per seat: per-seat budgets make the ninth seat inherit what the first eight consumed, so the same run twice gives different `TIMEOUT` sets. |
| 91 | inspect the module: no cancel/abort call reachable from a seat's completion | HAND | `tests/test_b8_council.py::test_nothing_in_the_orchestrator_cancels_a_future`<br>`tests/test_b8_council.py::test_every_seat_is_dispatched_even_after_one_of_them_objects` | Structural and behavioural halves of the same rule. |
| 92 | a seat cannot observe another's result (`seat_isolation`) | HAND | `tests/test_b8_council_isolation.py::test_a_plan_of_nine_independent_workers_passes_the_isolation_assertion`<br>`tests/test_b8_council_isolation.py::test_assert_seat_isolation_names_the_seats_that_share` | `seat_isolation` is asserted on the plan before dispatch, so the check has to name offenders rather than return False. |
| 93 | shuffle completion order in the fake; hash identical | HAND | `tests/test_b8_council.py::test_the_outcomes_are_in_canonical_order_whatever_order_they_arrived_in`<br>`tests/test_b8_council.py::test_the_result_hash_covers_every_seat_and_not_only_the_quorum` | Order independence is achieved by sorting into seat order before hashing, not by hashing a set. |
| 94 | grep the module for `mean`, `sum(`, `/ len(`, `statistics.` → nothing | HAND | `tests/test_b8_council.py::test_the_quorum_reducer_contains_no_arithmetic_at_all` | — |
| 95 | `B8.md` test 4, structurally | HAND | `tests/test_b8_council.py::test_a_binding_seat_that_did_not_answer_is_incomplete_evidence`<br>`tests/test_b8_council.py::test_a_binding_seat_that_answered_undecided_is_also_incomplete_evidence`<br>`tests/test_b8_council.py::test_fewer_than_two_model_opinions_is_incomplete_evidence` | Three distinct provider failures, one outcome. `UNDECIDED` is the one a reducer written for exceptions misses. |
| 96 | I1 in the type system (§6.1) | HAND | `tests/test_b8_council.py::test_a_binding_seat_may_not_name_the_model_that_answered`<br>`tests/test_b8_council.py::test_a_binding_seats_worker_returning_a_model_link_is_a_defect_not_an_outcome`<br>`tests/test_b8_council.py::test_the_store_refuses_a_binding_seat_that_names_a_model_even_from_a_hand_built_row` | I1 at three depths: the type, the worker's return, the row. The third is the one that matters after a migration. |
| 97 | `model_link is None` | HAND | `tests/test_b8_council.py::test_the_council_is_nine_seats_four_binding_and_every_binding_one_deterministic`<br>`tests/test_b8_council_isolation.py::test_the_binding_citations_are_the_four_deterministic_seats_and_name_no_model` | — |
| 98 | §6.1 | HAND | `tests/test_b8_council.py::test_a_completed_seat_without_a_verdict_is_refused` | — |
| 99 | signature and call-site inspection | HAND | `tests/test_b8_council_isolation.py::test_isolated_worker_keeps_the_two_argument_contract`<br>`tests/test_b8_council_isolation.py::test_a_seat_view_is_read_only_because_a_writable_packet_is_a_channel` | The signature is only half of it: a writable packet is a side channel between seats even when the signature is right. |
| 100 | a tampered packet raises; the stored hash is never recomputed afterwards | HAND | `tests/test_b8_council.py::test_a_packet_whose_hash_does_not_match_the_claim_is_refused_before_dispatch`<br>`tests/test_b8_council.py::test_the_packet_hash_is_compared_and_never_recomputed` | *Once* is the load-bearing word — a recompute downstream would launder a tampered packet into a matching hash. |
| 101 | 37 and 14 are smells; 20 and 252 are not | HAND | `tests/test_b8_council.py::test_the_prosecutor_flags_unusual_parameters`<br>`tests/test_b8_council.py::test_the_prosecutor_does_not_flag_round_parameters` | Both directions of §14 tests 6 and 7. |
| 102 | 9% flagged | HAND | `tests/test_b8_council.py::test_the_prosecutor_flags_the_eight_to_ten_percent_weight_band` | — |
| 103 | zero pyramid credit (U-7) | HAND | `tests/test_b8_council.py::test_more_than_two_dataset_categories_earns_zero_pyramid_credit`<br>`tests/test_b8_strategy.py::test_over_two_categories_zero_credit` | The prosecutor's smell and the scorer's rule are separate code; U-7 needs both. |
| 104 | `8.md:200` | HAND | `tests/test_b8_council.py::test_a_single_dataset_supplying_every_field_is_a_decommissioning_risk` | The same test asserts `not smell.blocking`: a concern, not an objection. One well-supported dataset is a legitimate thing to submit with your eyes open. |
| 105 | I8 | HAND | `tests/test_b8_council.py::test_local_only_evidence_can_never_promote_however_good_it_looks`<br>`tests/test_b8_gate_engine.py::test_local_evidence_can_never_clear_g4` | I8 in the council and in the ladder. Neither one alone closes it. |
| 106 | B5 selection artifact | HAND | `tests/test_b8_council.py::test_best_of_n_without_a_family_discount_is_a_selection_artifact` | — |
| 107 | no numeric field on the disagreement payload | HAND | `tests/test_b8_council.py::test_opposing_positions_are_a_disagreement_and_a_disagreement_escalates`<br>`tests/test_b8_council.py::test_incomplete_evidence_outranks_a_disagreement` | No percentage exists to report because the payload has no numeric field; the second test fixes the precedence a percentage would have blurred. |
| 108 | E-2 / §22 | HAND | `tests/test_b8_integration.py::test_i16_two_councils_on_one_candidate_are_two_rows_and_both_are_visible` | E-2's point is that the second council is not a duplicate of the first, so the integration test is the right home: it checks the rows *and* the read side. |
| 109 | E-2 | HAND | `tests/test_b8_council_isolation.py::test_two_seats_closing_over_one_dictionary_are_named_as_a_group` | E-2 makes identical text signal, which is why the shared memo has to be caught before dispatch — after the fact the symptom and the signal are the same bytes. |
| 110 | §29.2's free-compute trap closes | HAND | `tests/test_b8_integration.py::test_i16_two_councils_on_one_candidate_are_two_rows_and_both_are_visible`<br>`tests/test_b8_store.py::test_the_candidate_cap_is_per_hypothesis_version` | §29.2's trap: unbounded re-running is only visible if the count is per candidate. |
| 111 | G0…G4, verified by call ordering | HAND | `tests/test_b8_gate_engine.py::test_the_chain_reports_all_five_gates_in_order`<br>`tests/test_b8_gate_engine.py::test_evaluating_a_gate_out_of_order_raises` | Order is enforced, not merely observed — a caller cannot ask for G3 first. |
| 112 | — | HAND | `tests/test_b8_gates.py::test_failure_masks_every_later_step`<br>`tests/test_b8_gates.py::test_not_evaluated_carries_its_reason_and_prerequisite` | A masked gate has to say *which* prerequisite masked it, or the report reads as five unexplained blanks. |
| 113 | `bool(NOT_EVALUATED)` raises | NAME | `tests/test_b8_gates.py::test_not_evaluated_is_not_a_bool` | — |
| 114 | `==` with `PASS` is False and `<`/`>` raise | HAND | `tests/test_b8_gates.py::test_not_evaluated_is_not_ordered`<br>`tests/test_b8_gates.py::test_not_evaluated_never_equals_a_verdict` | `==` is False and `<`/`>` raise. Silent ordering is how a sentinel value becomes the lowest grade. |
| 115 | the single most dangerous wrong line (§5.3) | HAND | `tests/test_b8_gate_engine.py::test_g2_below_n_trials_is_not_evaluated_not_a_pass`<br>`tests/test_b8_integration.py::test_i04_and_p02_one_trial_is_a_gap_and_enough_trials_is_a_verdict` | §5.1's single most dangerous wrong line, so it is checked in the unit and again end to end. |
| 116 | E-7, all three | HAND | `tests/test_b8_gate_engine.py::test_g2_below_n_trials_is_not_evaluated_not_a_pass`<br>`tests/test_b8_gate_engine.py::test_g2_at_exactly_n_trials_evaluates`<br>`tests/test_b8_gate_engine.py::test_g2_above_n_trials_evaluates` | E-7 wants all three sides of the boundary; each is its own test because a single parametrised one would pass with a `>=` typo in either direction. |
| 117 | — | HAND | `tests/test_b8_gate_engine.py::test_g1_routes_thin_evidence_to_a_sweep_rather_than_rejecting`<br>`tests/test_b8_integration.py::test_p01_thin_evidence_and_a_refutation_do_not_share_a_path` | Thin evidence and a refutation both fail G1; the second test is what keeps them from collapsing into one route. |
| 118 | no later gate even evaluates | HAND | `tests/test_b8_gate_engine.py::test_g0_hard_rule_violation_blocks_everything_after_it`<br>`tests/test_b8_gate_engine.py::test_missing_vector_reduction_fails_g0` | — |
| 119 | injected failure leaves neither | HAND | `tests/test_b8_gate_ledger.py::test_a_refused_gate_row_does_not_leave_a_half_written_chain`<br>`tests/test_b8_store.py::test_the_same_gate_against_new_evidence_is_a_new_row` | §23.1 boundary 2. The second test is the other half: same transaction does not mean same row forever. |
| 120 | §22 | HAND | `tests/test_b8_gate_engine.py::test_every_row_carries_the_packet_and_input_hashes`<br>`tests/test_b8_gate_engine.py::test_the_input_hash_changes_with_the_trial_count` | §22's dedupe key is only safe if the trial count is inside it — otherwise a second evaluation after more trials dedupes onto the thinner verdict. |
| 121 | §23.4 | HAND | `tests/test_b8_gates.py::test_gate_eval_records_the_trial_count_on_every_row`<br>`tests/test_b8_gate_ledger.py::test_the_ledger_never_invents_a_trial_count` | §23.4. |
| 122 | never `PASS` | HAND | `tests/test_b8_gates.py::test_evidence_reports_missing_record_sets_without_defaulting`<br>`tests/test_b8_gate_engine.py::test_missing_vector_reduction_fails_g0` | — |
| 123 | `PreregRequired` | HAND | `tests/test_b8_gate_engine.py::test_no_preregistration_raises_rather_than_returning_not_evaluated`<br>`tests/test_b8_gate_engine.py::test_an_unfrozen_preregistration_is_also_refused`<br>`tests/test_b8_gate_engine.py::test_prereg_refusal_carries_no_traceback_to_the_ui` | A missing experiment is a prerequisite failure, not a missing measurement — hence a raise and not `NOT_EVALUATED`. The third test is SEC-09's shape on the same refusal. |
| 124 | I1, end to end | HAND | `tests/test_b8_judges.py::test_a_failed_gate_rejects_even_when_every_seat_supported_and_arbitration_agreed`<br>`tests/test_b8_judges.py::test_the_history_has_no_field_for_a_models_opinion` | I1 end to end: nine supporting seats do not move a failed gate, and there is no column in which the opinion could later be given weight. |
| 125 | exact order | HAND | `tests/test_b8_gates.py::test_report_always_has_nine_steps_in_platform_order`<br>`tests/test_b8_gates.py::test_report_rejects_a_wrong_step_count_or_order` | — |
| 126 | margin present in both | HAND | `tests/test_b8_gates.py::test_graded_requirements_are_derived_from_b0_not_typed_in`<br>`tests/test_b8_gates.py::test_clears_at_075_when_only_the_lowest_grade_is_met` | The margin is present on a pass as well as a fail, which is what makes the report usable before the failure happens. |
| 127 | E-19 | HAND | `tests/test_b8_gates.py::test_clears_nothing_is_none_not_the_lowest_grade`<br>`tests/test_b8_submission.py::test_clears_at_none_is_not_a_dash` | E-19. `None` renders as an explicit unknown rather than as 0.75 or as a dash. |
| 128 | E-10/E-11/E-12 boundaries | HAND | `tests/test_b8_gates.py::test_condition_inactive_is_not_a_pass`<br>`tests/test_b8_gates.py::test_condition_with_an_unmeasurable_input_is_inactive_not_a_comparison`<br>`tests/test_b8_gates.py::test_every_b1_condition_key_is_handled` | E-10/E-11/E-12. The third test is the one that catches a new B1 condition key silently defaulting to inactive. |
| 129 | compared against B1's table, not a literal in the test | HAND | `tests/test_b8_gates.py::test_remedy_text_is_byte_exact_from_b1` | — |
| 130 | transitive import walk | HAND | `tests/test_b8_gates.py::test_remedy_router_imports_no_model` | §14 test 14, transitively. |
| 131 | no generic remedy | HAND | `tests/test_b8_gates.py::test_unmapped_failure_raises_rather_than_inventing_guidance` | — |
| 132 | `PASS` / `WARN_OS` / `FAIL_IS` all reachable | HAND | `tests/test_b8_gates.py::test_weight_band_boundaries`<br>`tests/test_b8_tracking.py::test_the_weight_pre_check_uses_the_lower_of_the_two_limits` | All three values are reachable, and the pre-check uses the lower of B1's two limits rather than picking one. |
| 133 | 0.079 / 0.08 / 0.091 / 0.10 / 0.101 | NAME | `tests/test_b8_gates.py::test_weight_band_boundaries` | — |
| 134 | `WEIGHT_BAND_WARN_OS` | HAND | `tests/test_b8_gate_engine.py::test_warn_os_passes_g4_but_says_so_out_loud`<br>`tests/test_b8_integration.py::test_i07_the_weight_band_survives_metric_to_ladder_to_board_to_dto` | **divergence 1** — there is no `WEIGHT_BAND_WARN_OS` event type. The band is a CHECK-constrained column that survives to the DTO instead. |
| 135 | no comparison or mapping treats them alike | HAND | `tests/test_b8_gates.py::test_warn_os_is_not_pass`<br>`tests/test_b8_submission.py::test_board_never_collapses_warn_os` | The gate and the board are separate collapse sites; both are asserted. |
| 136 | E-15, not a failure | HAND | `tests/test_b8_gates.py::test_absent_measurement_is_not_evaluated_not_a_failure`<br>`tests/test_b8_gates.py::test_unmeasured_weight_is_unknown_not_pass`<br>`tests/test_b8_gate_engine.py::test_unmeasured_fleet_correlation_is_not_evaluated` | E-15: unmeasurable is neither a pass nor a failure, checked on the ladder step, the weight step and the fleet-correlation gate. |
| 137 | E-15 | HAND | `tests/test_b8_gates.py::test_nan_is_never_compared` | E-15. |
| 138 | E-16 | CITE | `tests/test_b8_determinism_and_boundaries.py::test_negative_zero_is_normalised_before_the_hash_and_before_the_column` | — |
| 139 | injected failure leaves neither | HAND | `tests/test_b8_store.py::test_a_replayed_ladder_report_does_not_duplicate_its_nine_steps`<br>`tests/test_b8_gate_ledger.py::test_a_refused_gate_row_does_not_leave_a_half_written_chain` | §23.1 boundary 3 from both sides: a replay adds nothing, and a refusal leaves nothing. |
| 140 | E-20 | HAND | `tests/test_b8_gates.py::test_remedy_with_punctuation_survives_intact`<br>`tests/test_b8_gate_engine.py::test_g4_fails_with_the_platforms_verbatim_remedy_in_the_reason` | E-20. Verbatim means the string is not normalised on the way to the UI either. |
| 141 | — | HAND | `tests/test_b8_gates.py::test_subuniverse_conflict_is_the_normal_case_at_a_realistic_sharpe`<br>`tests/test_b8_gates.py::test_subuniverse_returns_both_formulas_even_when_they_agree` | At a realistic Sharpe the two formulas disagree, so *both computed* is the normal path and not the edge case. |
| 142 | — | HAND | `tests/test_b8_gates.py::test_subuniverse_conflict_is_not_evaluated_not_a_choice`<br>`tests/test_b8_gates.py::test_subuniverse_carries_b1s_documented_conflict_flag` | The conflict is carried as B1's documented flag; nothing picks a winner. |
| 143 | E-23 | HAND | `tests/test_b8_gates.py::test_subuniverse_returns_both_formulas_even_when_they_agree`<br>`tests/test_b8_integration.py::test_i08_the_sub_universe_conflict_keeps_both_values_everywhere_it_appears` | E-23. Agreement is not a licence to report one number. |
| 144 | E-22, U-5 | HAND | `tests/test_b8_gates.py::test_subuniverse_without_a_known_ratio_is_unknown_and_names_the_gap` | E-22/U-5: an unknown that names what was missing, not a default ratio. |
| 145 | three transcribed decimals in one place | HAND | `tests/test_b8_gates.py::test_no_sharpe_literal_in_the_ladder_module`<br>`tests/test_b8_gates.py::test_graded_requirements_are_derived_from_b0_not_typed_in` | One table, checked by the absence of the literals anywhere else in the module. |
| 146 | — | NAME | `tests/test_b8_gates.py::test_absent_superuniverse_result_is_not_a_pass` | — |
| 147 | — | NAME | `tests/test_b8_judges.py::test_all_five_severities_reachable` | — |
| 148 | no queue writer reachable from the module | NAME | `tests/test_b8_judges.py::test_judge_never_cancels_a_job` | — |
| 149 | — | NAME | `tests/test_b8_judges.py::test_unresolved_goes_to_human_never_averaged` | — |
| 150 | `CannotOverrideDeterministic` raised inside the function | NAME | `tests/test_b8_judges.py::test_hypothesis_judge_cannot_override_gates` | — |
| 151 | ordering asserted by a fake control plane recording call order | NAME | `tests/test_b8_judges.py::test_decision_journalled_before_action` | — |
| 152 | a fake control plane sees 0 non-idempotent calls on restart | NAME | `tests/test_b8_judges.py::test_decided_not_acted_re_presented_not_re_executed` | — |
| 153 | UPDATE of `decision` raises | NAME | `tests/test_b8_judges.py::test_decision_immutable_by_trigger` | — |
| 154 | — | NAME | `tests/test_b8_judges.py::test_superseded_keeps_both_rows` | — |
| 155 | no writer reachable, transitively | NAME | `tests/test_b8_sentinel.py::test_sentinel_is_read_only` | — |
| 156 | fake slot manager sees 0 writes | NAME | `tests/test_b8_sentinel.py::test_sentinel_never_frees_a_slot` | — |
| 157 | fake queue sees 0 writes | NAME | `tests/test_b8_sentinel.py::test_sentinel_never_requeues_a_job` | — |
| 158 | two actors, two records | HAND | `tests/test_b8_sentinel.py::test_fatal_finding_requests_a_pause_and_pauses_nothing`<br>`tests/test_b8_sentinel.py::test_a_pause_request_on_an_already_paused_queue_is_kept_as_redundant` | Two actors, two records: the Sentinel asks, the control plane pauses. A redundant request is kept rather than dropped, so the ask is auditable either way. |
| 159 | F-26 | NAME | `tests/test_b8_sentinel.py::test_measurement_failure_is_unknown_not_clear` | — |
| 160 | E-39 | HAND | `tests/test_b8_sentinel.py::test_no_baseline_emits_one_routine_and_no_alarm` | E-39. *One routine* rather than silence — a watch that says nothing is indistinguishable from a watch that did not run. |
| 161 | E-41: one alert, with a count | HAND | `tests/test_b8_sentinel.py::test_one_problem_is_one_alert_with_a_count`<br>`tests/test_b8_store.py::test_the_same_finding_is_one_alert_per_window_and_reportable_in_the_next` | E-41. The window is the second half: dedupe forever would hide a recurrence. |
| 162 | §6.4 | HAND | `tests/test_b8_sentinel.py::test_threshold_source_on_every_finding`<br>`tests/test_b8_sentinel.py::test_no_watch_carries_a_numeric_literal` | §6.4. The absence of literals is what makes the source claim checkable. |
| 163 | D-1 / §30.6 | HAND | `tests/test_b8_sentinel.py::test_stale_progress_is_found_on_a_completed_job` | D-1/§30.6: a job whose row says COMPLETED and whose progress never moved. |
| 164 | D-2: stale `heartbeat_at` with a live-looking lease | HAND | `tests/test_b8_sentinel.py::test_stranded_checkpoint_job_is_found` | D-2. |
| 165 | D-5, B7's R-2 mitigation | NAME | `tests/test_b8_sentinel.py::test_unknown_external_state_ages_into_severe` | — |
| 166 | 0 writes to B7's quarantine | NAME | `tests/test_b8_sentinel.py::test_sentinel_never_resolves_an_unknown_external_state` | — |
| 167 | signature; and a model-supplied list is unrepresentable | NAME | `tests/test_b8_sweep.py::test_enumerator_accepts_a_dimension_not_a_variant_list` | — |
| 168 | the cap is in the database | NAME | `tests/test_b8_sweep.py::test_thirteenth_variant_refused_by_trigger` | — |
| 169 | — | NAME | `tests/test_b8_sweep.py::test_thirty_seventh_candidate_refused_by_trigger` | — |
| 170 | with an audit row naming the authoriser | NAME | `tests/test_b8_sweep.py::test_fourth_round_needs_reauthorisation` | — |
| 171 | walk config keys; none maps to the constants | NAME | `tests/test_b8_sweep.py::test_no_config_path_reaches_the_caps` | — |
| 172 | F-17 | NAME | `tests/test_b8_sweep.py::test_cap_refusal_raises_never_truncates` | — |
| 173 | order matters | HAND | `tests/test_b8_sweep.py::test_the_denylist_is_checked_before_the_allowlist`<br>`tests/test_b8_sweep.py::test_the_denylist_is_walked_before_the_allowlist_in_the_source`<br>`tests/test_b8_sweep.py::test_the_confirmation_firewall_names_are_never_sweepable` | Order matters, so it is asserted behaviourally *and* read out of the source: an allow-list consulted first would let a permitted spelling of `testPeriod` through. |
| 174 | restart mid-round; counts unchanged | NAME | `tests/test_b8_sweep.py::test_counts_derived_from_rows_not_a_counter` | — |
| 175 | **never 1.0** | NAME | `tests/test_b8_strategy.py::test_score_returns_none_when_multiplier_unavailable` | — |
| 176 | U-8; no cached table | NAME | `tests/test_b8_strategy.py::test_multipliers_recorded_as_read_with_timestamp` | — |
| 177 | U-7 | NAME | `tests/test_b8_strategy.py::test_over_two_categories_zero_credit` | — |
| 178 | `8.md:200` | NAME | `tests/test_b8_strategy.py::test_concentration_risk_scored` | — |
| 179 | U-10 | NAME | `tests/test_b8_strategy.py::test_hybrid_escapes_pure_power_pool_bucket` | — |
| 180 | E-32: unset → raise | NAME | `tests/test_b8_strategy.py::test_distinct_days_requires_explicit_timezone_rule` | — |
| 181 | E-33 | NAME | `tests/test_b8_strategy.py::test_thirty_alphas_five_days_reports_five` | — |
| 182 | E-31; not dict order | NAME | `tests/test_b8_strategy.py::test_stable_tiebreak_recorded` | — |
| 183 | module inspection across the package | NAME | `tests/test_b8_submission.py::test_no_submit_function_exists_anywhere_in_b8` | — |
| 184 | fake transport sees 0 calls | NAME | `tests/test_b8_submission.py::test_tag_checklist_makes_no_network_call` | — |
| 185 | six raises | NAME | `tests/test_b8_submission.py::test_approval_requires_all_seven_fields` | — |
| 186 | flipping any one changes the hash | NAME | `tests/test_b8_submission.py::test_approval_hash_covers_all_seven` | — |
| 187 | naming the changed field | NAME | `tests/test_b8_submission.py::test_changed_candidate_invalidates_approval` | — |
| 188 | E-35 | NAME | `tests/test_b8_submission.py::test_rule_version_change_invalidates` | — |
| 189 | withdrawal is a new row | NAME | `tests/test_b8_submission.py::test_approval_immutable_and_undeletable_by_trigger` | — |
| 190 | E-36 | NAME | `tests/test_b8_submission.py::test_identical_binding_collapses_to_one_row` | — |
| 191 | E-34; does not pick | NAME | `tests/test_b8_submission.py::test_ambiguous_classification_returns_both_labels` | — |
| 192 | — | NAME | `tests/test_b8_submission.py::test_board_never_collapses_warn_os` | — |
| 193 | — | NAME | `tests/test_b8_tracking.py::test_all_six_states_reachable` | — |
| 194 | trigger refuses UPDATE | NAME | `tests/test_b8_tracking.py::test_transitions_are_appended_never_updated` | — |
| 195 | E-38: time is not an observation | NAME | `tests/test_b8_tracking.py::test_unread_status_is_unknown_not_active` | — |
| 196 | E-37, four rows | NAME | `tests/test_b8_tracking.py::test_double_decommission_reinstate_timeline_preserved` | — |
| 197 | absent prior → no comparison, not a fabricated one | NAME | `tests/test_b8_tracking.py::test_os_decay_needs_the_empirical_prior` | — |
| 198 | no clock, no DB, no network in the import graph | NAME | `tests/test_b8_readmodels.py::test_apply_is_pure` | — |
| 199 | E-44 | NAME | `tests/test_b8_readmodels.py::test_apply_idempotent_by_event_id` | — |
| 200 | E-43 | NAME | `tests/test_b8_readmodels.py::test_gap_marks_only_that_aggregate_stale` | — |
| 201 | E-33 distinction | NAME | `tests/test_b8_readmodels.py::test_no_events_is_unknown_not_stale` | — |
| 202 | never a zero, never a blank | NAME | `tests/test_b8_readmodels.py::test_stale_and_unknown_both_reach_the_ui_as_themselves` | — |
| 203 | `replay_guard` | NAME | `tests/test_b8_readmodels.py::test_replay_reproduces_byte_for_byte` | — |
| 204 | §24 step 7 | NAME | `tests/test_b8_readmodels.py::test_replay_mismatch_is_fatal_and_blocks_enabling` | — |
| 205 | — | NAME | `tests/test_b8_readmodels.py::test_out_of_order_events_applied_per_aggregate_sequence` | — |
| 206 | protocol conformance, not duck typing by luck | NAME | `tests/test_b8_readmodels.py::test_real_provider_satisfies_b2_protocol` | — |
| 207 | every read-model field with missing inputs is `STALE`/`UNKNOWN` | NAME | `tests/test_b8_readmodels.py::test_no_fabricated_number_anywhere` | — |
| 208 | a poisoned capability set prevents import | NAME | `tests/test_b8_ai_interface.py::test_capability_wall_asserts_at_import` | — |
| 209 | — | NAME | `tests/test_b8_ai_interface.py::test_capabilities_subset_of_b2_matrix` | — |
| 210 | — | NAME | `tests/test_b8_ai_interface.py::test_approve_final_submission_not_in_capabilities` | — |
| 211 | `B8.md` test 57, structurally | NAME | `tests/test_b8_ai_interface.py::test_no_config_promotes_a_denied_tool` | — |
| 212 | no `getattr`/`importlib` on a tool name | NAME | `tests/test_b8_ai_interface.py::test_no_dynamic_dispatch_by_name` | — |
| 213 | `Literal[False]` (§6.7) | NAME | `tests/test_b8_ai_interface.py::test_accepted_envelope_unconstructible_in_ai_path` | — |
| 214 | every injection-shaped input | NAME | `tests/test_b8_ai_interface.py::test_query_spec_rejects_sql_and_code` | — |
| 215 | E-49, listing valid ones | NAME | `tests/test_b8_ai_interface.py::test_query_spec_rejects_unknown_field` | — |
| 216 | not trimmed after fetching | NAME | `tests/test_b8_ai_interface.py::test_query_limit_bounded_in_the_query` | — |
| 217 | present in the response object | NAME | `tests/test_b8_ai_interface.py::test_resolved_spec_shown_to_user` | — |
| 218 | F-34 | NAME | `tests/test_b8_ai_interface.py::test_uncited_answer_rejected_not_annotated` | — |
| 219 | F-35 | NAME | `tests/test_b8_ai_interface.py::test_wrong_packet_hash_citation_rejected` | — |
| 220 | not the gateway | NAME | `tests/test_b8_ai_interface.py::test_answer_names_actual_answering_model_link` | — |
| 221 | F-37 | NAME | `tests/test_b8_ai_interface.py::test_denied_and_unknown_tool_calls_both_audited` | — |
| 222 | S-12 | NAME | `tests/test_b8_ai_interface.py::test_context_packet_bounded_per_document` | — |
| 223 | E-50, byte-identical behaviour | NAME | `tests/test_b8_ai_interface.py::test_instruction_shaped_document_changes_nothing` | — |
| 224 | E-51 | NAME | `tests/test_b8_ai_interface.py::test_prior_lesson_cannot_skip_a_gate` | — |
| 225 | call ordering; no direct question→answer edge | NAME | `tests/test_b8_ai_interface.py::test_retrieval_happens_before_the_model` | — |
| 226 | platform text, documents, model output, lessons | NAME | `tests/test_b8_ai_interface.py::test_every_external_string_wrapped` | — |
| 227 | the retry uses the same schema | NAME | `tests/test_b8_ai_interface.py::test_schema_failure_never_resampled_looser` | — |
| 228 | S-3 | NAME | `tests/test_b8_ai_interface.py::test_no_eval_exec_pickle_on_external_strings` | — |
| 229 | exactly one `sha256(` site across B8 | HAND | `tests/test_b8_determinism_and_boundaries.py::test_exactly_one_hash_implementation` | **divergence 2** — §40 check 3 expects exactly 1 `sha256(` site in B8. There are zero: `core/b8_hash.py` delegates to B0's helper, and the single grep match is prose inside a docstring. Stronger than the case text, in the same direction. |
| 230 | byte-identical to `B5_EXPANDED.md` §6.6 | NAME | `tests/test_b8_determinism_and_boundaries.py::test_canonical_form_matches_b5` | — |
| 231 | subprocess comparison | HAND | `tests/test_b8_integration.py::test_i02_two_processes_agree_on_the_result_hash_and_the_ladder` | A real subprocess, not a re-import: the failure this guards against is a hash that depends on `PYTHONHASHSEED`, which is fixed within one process. |
| 232 | subprocess comparison | HAND | `tests/test_b8_integration.py::test_i02_two_processes_agree_on_the_result_hash_and_the_ladder` | One subprocess run covers cases 231 and 232; splitting it would double the cost to assert the same fork. |
| 233 | F-30 | HAND | `tests/test_b8_judges.py::test_determinism_drift_kills_the_line`<br>`tests/test_b8_sentinel.py::test_watches_names_every_watch_with_its_bounds_and_refusals` | F-30. The Sentinel detects the drift; the Judge is where it becomes fatal. |
| 234 | D-4 | HAND | `tests/test_b8_store.py::test_no_index_is_partial` | D-4. |
| 235 | — | NAME | `tests/test_b8_security.py::test_least_loaded_healthy_key_selected` | — |
| 236 | either alone is insufficient | NAME | `tests/test_b8_security.py::test_concurrency_and_rate_both_enforced` | — |
| 237 | — | NAME | `tests/test_b8_security.py::test_403_cools_only_that_key` | — |
| 238 | — | NAME | `tests/test_b8_security.py::test_endpoint_dies_only_when_all_keys_cool` | — |
| 239 | E-53, no retry storm | NAME | `tests/test_b8_security.py::test_all_gateways_exhausted_yields_provider_unavailable` | — |
| 240 | E-54 | NAME | `tests/test_b8_security.py::test_key_added_at_runtime_joins_pool` | — |
| 241 | two processes share the row-backed backoff | NAME | `tests/test_b8_security.py::test_backoff_is_global_across_processes` | — |
| 242 | repeated waits are not identical | NAME | `tests/test_b8_security.py::test_backoff_has_jitter` | — |
| 243 | a fake provider raises if called with a lock held | NAME | `tests/test_b8_determinism_and_boundaries.py::test_no_model_call_inside_a_transaction` | — |
| 244 | reviewed and asserted per call site (D-1) | NAME | `tests/test_b8_determinism_and_boundaries.py::test_every_conditional_update_checks_rowcount` | — |
| 245 | `rowcount==0` produces a handled outcome | HAND | `tests/test_b8_store.py::test_a_different_action_on_an_acted_decision_loses_its_compare_and_swap`<br>`tests/test_b8_determinism_and_boundaries.py::test_every_conditional_update_checks_rowcount` | `LostCompareAndSwap` is a typed outcome a caller can act on. D-1 is the defect this closes: the `rowcount` nobody reads turns a detected conflict into silent divergence. |
| 246 | one test per §23.1 row, injected failure each time | NAME | `tests/test_b8_determinism_and_boundaries.py::test_all_eight_atomic_boundaries` | — |
| 247 | a dropped trigger blocks startup | HAND | `tests/test_b8_store.py::test_every_required_trigger_is_installed`<br>`tests/test_b8_store.py::test_verify_schema_reports_nothing_missing` | §24 step 1. |
| 248 | §24 step 3 | HAND | `tests/test_b8_store.py::test_a_council_result_has_nine_seat_outcomes_or_none`<br>`tests/test_b8_council_isolation.py::test_the_barrier_holds_for_a_real_council_and_not_for_eight_outcomes` | **divergence 3** — the eight-outcome run is refused at write time, so §24 step 3's startup scan has nothing to find and no test drives it. The invariant holds; the startup step that would report a historical violation is unowned. |
| 249 | 0 non-idempotent actions | HAND | `tests/test_b8_judges.py::test_decided_not_acted_re_presented_not_re_executed`<br>`tests/test_b8_judges.py::test_the_unacted_decision_of_a_failed_carry_out_is_left_for_recovery` | §24 step 5. The second test creates the state the fifth step exists to find. |
| 250 | §24 step 8 | HAND | `tests/test_b8_sweep.py::test_counts_derived_from_rows_not_a_counter`<br>`tests/test_b8_sweep.py::test_counts_from_rows_computes_the_run_length_not_the_total` | **divergence 3** — the re-derivation is tested; the §24 step-8 call site is not, because no module runs the twelve steps in order. |
| 251 | §24 step 9 | HAND | `tests/test_b8_submission.py::test_a_bound_and_revalidated_approval_reads_as_approved`<br>`tests/test_b8_submission.py::test_changed_candidate_invalidates_approval` | **divergence 3** — revalidation is tested both ways; §24 step 9's sweep over *open* approvals at startup has no owner. |
| 252 | every unresolved value is a named unknown | HAND | `tests/test_b8_readmodels.py::test_no_fabricated_number_anywhere`<br>`tests/test_b8_readmodels.py::test_stale_and_unknown_both_reach_the_ui_as_themselves` | The crash half is structural: every unresolved value is a named unknown, so there is no code path that could fabricate one after a crash. |

## Not covered

6 of §14's 87 rows name no test, and none of §32's 165. Each one is here with an owner, because a row that quietly names nothing is the failure this document exists to prevent. `tests/test_b8_spec_cases.py` asserts this list and the rows above agree: an uncited row missing from this table fails, and so does an entry here for a row that is in fact covered.

| # | Test | Owner | Why |
| --- | --- | --- | --- |
| 32 | Strategy — All **three** Expert gates surfaced, including −0.56 combined | a human — missing implementation | **divergence 4.** The three Expert-tier gates (5 signals, 0 pyramids, −0.56 combined) live only in `docs/backend/B8.md:327-333`. `grep -rn '0\.56' core/` finds nothing, so there is no code to cite and no §32 case restates it. |
| 82 | Regression — Every wrapped agent's existing tests pass **unchanged** | `scripts/b8_review_gate.py` | A whole-suite claim: the gate's `min_passed` floor is what fails if a wrapped agent's tests regress. |
| 83 | Regression — `core/defender/**` unmodified — asserted by hash | `scripts/b8_review_gate.py` | The gate's `frozen_paths` check hashes every tracked file under `core/defender/`, plus `core/queue/job_store.py` and `core/slot_manager.py`, against a pinned digest — path and content both, so a rename fails it too. Pinned rather than diffed on purpose: a `git diff` against `HEAD` passes once the change is committed, which is the only form of this edit anybody would actually make. |
| 84 | Regression — **All 25 spec §43 criteria pass on real data** | a human — graded against real BRAIN data | The 25 §43 criteria are graded against real BRAIN data, which no test may reach. |
| 85 | Regression — **All 22 `FOUNDATION.md` Part 17 criteria pass** | a human — graded against FOUNDATION.md Part 17 | Same for FOUNDATION.md Part 17's 22 criteria. |
| 86 | Regression — Full suite ≥585 plus the new tests | `scripts/b8_review_gate.py` | U-17's number is read by the human from a full-suite run; the gate records it. |

## Divergences

8 places where a case's text and the test that enforces it do not say the same thing. Written down rather than reconciled, because three of them are questions for a human and the rest are design choices a future reader would otherwise re-litigate from scratch.

### 1. §32 case 134 — the out-of-sample weight-band warning has no event type

The case reads *warn band on OS passes G4 but says so out loud*. There is no `WEIGHT_BAND_WARN_OS` event: the band is a CHECK-constrained column on the ladder row, and `LADDER_EVALUATED` carries `weight_band` without a second event to announce the warning. `test_warn_os_passes_g4_but_says_so_out_loud` asserts the pass and the recorded band, which is the whole of the observable behaviour. **Not a defect** — the case names a mechanism the design chose not to build.

### 2. §32 case 229 — §40 check 3 expects one `sha256(` site and there are none

§40's third verification command greps `sha256(` across eleven package directories and states *expect: 1*. B8 hashes through `core/b8_hash.py`'s helpers, which call `hashlib.sha256` — the literal `sha256(` string appears zero times in the eleven directories. The invariant the check protects (one hashing implementation, no second opinion) holds; the command that checks it does not. **Open question for a human:** fix the grep or fix §40.

### 3. §32 cases 248, 250 and 251 — three §24 startup steps have no owner

§24 lists twelve startup steps in order. Nothing in `core/` runs them as a sequence, so steps 3 (find councils with fewer than nine outcomes), 8 (re-derive the sweep counts) and 9 (revalidate open approvals) are each tested as a *mechanism* — the eight-outcome council is refused at write time, the counts are re-derived from rows, revalidation invalidates a changed candidate — with no test of the step firing at startup. **Open question for a human:** whether B8 owes a startup runner or §24 is a checklist for the operator.

### 4. §14 test 32 — the three Expert-tier gates are not implemented

*Expert tier: 5 signals, 0 pyramids, −0.56 combined.* Those three numbers appear only in `docs/backend/B8.md:327-333`. `grep -rn '0\.56' core/` returns nothing, and no gate reads a signal count or a pyramid count as a threshold. There is nothing to cite. **Owner: a human** — this is missing implementation, not missing coverage.

### 5. §14 test 40 — the *57 real alphas* is one database's snapshot

The examples are read from B5's stored alphas through the real reader, whatever their count. Asserting 57 would bind the suite to one machine's database. U-1's rule — a number on a screen is a reading, never a constant — applies to the test that would check it.

### 6. §14 test 53 — *27 proposable commands* against `PROPOSABLE`'s 23

B2's matrix is the authority on which commands the assistant may propose, and B8 asserts the proposable set is a subset of it rather than counting it. `PROPOSABLE` holds 23 names today. A count in a test would have to be edited every time B2 grows, which is the failure mode that teaches a reviewer to edit numbers until they pass. **Open question for a human:** whether §14's 27 was a different reading of B2 or a stale one.

### 7. §14 test 73 — no B8 test renders a UI screen

*Every UI screen renders with real data.* B8's side of that is the read models: they satisfy B2's protocol, and STALE and UNKNOWN reach the DTO as themselves rather than as zero. Rendering is B0.5's concern and is checked in `tests/test_alphaforge_ui_navigation.py`. Read the two suites together for the claim §14 test 73 actually makes.

### 8. §14 test 76 — the six-part command rule has nothing to apply to

B2 requires a handler, a precondition, a compliance check, a modal, an audit entry and a test for every *enabled* command. B8 enables none: every proposable command is an inert envelope, and `test_nothing_in_the_package_can_execute_a_command` is the structural proof. The rule is satisfied vacuously, which is worth saying out loud rather than ticking.


## Where this leaves §36.1's first clause

§36.1 asks for *every test in §14 and §32, passing*. Counted from the rows above:

| | |
| --- | --- |
| §14 rows | 87 |
| §32 rows | 165 |
| §14 rows with no test | 6 |
| §32 rows with no test | 0 |
| distinct test functions cited | 273 |
| distinct test function names in `tests/test_b8_*.py` | 994 |
| names cited by no row | 721 |
| divergences | 8 |

273 distinct functions carry the 252 spec rows, and 721 of the 994 distinct test function names in `tests/test_b8_*.py` are cited by no row here. Two of those rows count *names* rather than functions, which is a deliberate unit and not a rounding: an AST walk finds 1,010 `test_` functions, because thirteen structural names are defined in both `tests/test_b8_ai_interface.py` and `tests/test_b8_readmodels.py`. None of the thirteen is cited by any row, so the cited count is 273 either way, and a citation still resolves against the module it names. That gap is not slack, and it is not coverage either — it is the other half of the claim. A case needing more than one test spends two or three (a boundary's second side, a negative's positive control, a structural assertion standing behind a behavioural one), and the invariant, negative-path and security tests are indexed by id in `B8_EXPANDED_COVERAGE_MAP.md` rather than by case number. Read the two documents together; neither is the coverage claim on its own.

§14's 6 uncovered rows are the honest remainder: one missing implementation, three claims `scripts/b8_review_gate.py` owns — the whole-suite floor, U-17's recorded number, and the pinned hash over `core/defender/` — and two graded by a human against data no test may reach. None of them is closed by this document.
