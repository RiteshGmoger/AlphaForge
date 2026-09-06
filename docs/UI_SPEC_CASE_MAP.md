# UI Spec Case Map — §43's 25 acceptance criteria

`docs/UI_DESIGN_SPECIFICATION.md` §43 opens with "The UI specification is satisfied only when:"
and then lists twenty-five numbered criteria. That is an acceptance bar in the same shape as
`B6_EXPANDED.md` §36.1, `B7_EXPANDED.md` §36.1 and `B8_EXPANDED.md` §36.1 — and unlike those three,
it had no evidence index. This document is that index, and
`tests/test_ui_spec_case_map.py` parses it, so a citation here resolves to a real test function or
the suite fails.

The reason it is worth the file: before this map existed, **nothing in the repository named
`docs/UI_DESIGN_SPECIFICATION.md` except `scripts/doc_code_audit.py`'s own list of documents to
audit**, and no review gate names a single `gui/` test. Any of the 114 UI tests could have been
renamed and all three gates would still have reported green — the whole-suite floor notices a
deleted test because the count drops, and notices a renamed one not at all. That is exactly the
failure the three backend maps are resolved against the cited module's **AST** to prevent, and the
surface it was missing from is the one the target UX runs through.

## Substrate, and why the column exists

Every criterion below is either BOTH or FIXTURE:

- **FIXTURE** — the evidence runs against `FixtureReadModelProvider` in
  `gui/alphaforge_ui/fixtures.py`,
  which answers every question with a plausible measured value. This proves *a screen holding data
  presents it correctly*.
- **BOTH** — there is also evidence on `LiveReadModelProvider` over empty real stores, which
  answers `UNKNOWN`, `""` and `[]`. This proves the second, different thing: *a screen holding
  nothing does not claim something*.

The distinction is not pedantry. Six defects in this repository lived in precisely that gap and none
was visible from a fixture — S-2 (a research line ordered to `CONTINUE` because "nobody looked" was
not in the pause set), S-3 (a fixture identifier printed on a live screen), S-4 (a screen that raised
before rendering), S-5 (a fixture packet id printed beside a human-review order), S-6 (six
`KeyError`/`TypeError` raises on every live session), and F17 (the owner's real account figures
printed as literals on a store that had measured nothing). See `docs/REVIEW_PASSES.md` role 5 and
`docs/DOC_CODE_RECONCILIATION.md` F17.

`tests/test_alphaforge_ui_part6.py::test_full_25_acceptance_criteria_have_direct_evidence` asserts
all twenty-five in one function, and every assertion in it is on the fixture provider. That test is
not weakened by this map; it is the FIXTURE half of every row, and this map records which rows have
only that half.

## The twenty-five

| # | §43 criterion | Evidence | Substrate |
|---|---|---|---|
| 1 | Active hypotheses visible without multiple windows | `tests/test_alphaforge_ui_part6.py::test_full_25_acceptance_criteria_have_direct_evidence`, `tests/test_alphaforge_ui_part2.py::test_part2_uses_the_part1_provider_and_exposes_all_attention_severities`, `tests/test_alphaforge_ui_live_provider.py::test_every_screen_renders_on_a_live_store_with_nothing_in_it` | BOTH |
| 2 | `KILLED`, `FAILED`, `PAUSED`, `UNKNOWN_EXTERNAL_STATE` visually distinct | `tests/test_alphaforge_ui_part2.py::test_terminal_and_infrastructure_states_are_distinct`, `tests/test_alphaforge_ui_part4.py::test_all_simulation_interaction_states_are_explicit`, `tests/test_alphaforge_ui_live_provider.py::test_no_control_is_offered_for_a_lifecycle_state_nobody_measured` | BOTH |
| 3 | A multisim is one parent with independent children | `tests/test_alphaforge_ui_part4.py::test_multisim_is_one_parent_with_independent_partial_children`, `tests/test_alphaforge_ui_live_provider.py::test_the_two_list_guards_agree_that_an_unnamed_store_has_nothing_to_table` | BOTH |
| 4 | Parent completion does not imply child evidence | `tests/test_alphaforge_ui_part4.py::test_parent_complete_does_not_claim_child_evidence_complete`, `tests/test_alphaforge_ui_part5.py::test_incomplete_child_never_looks_passed_or_approved` | FIXTURE |
| 5 | Quota, slots and safety floor are separate | `tests/test_alphaforge_ui_part4.py::test_quartermaster_separates_slots_rate_limit_and_safety_floor`, `tests/test_alphaforge_ui_part4.py::test_control_tower_consumes_the_same_quartermaster_fixture` | FIXTURE |
| 6 | Rate-limit headers are sourced and timestamped | `tests/test_alphaforge_ui_part4.py::test_quartermaster_separates_slots_rate_limit_and_safety_floor` | FIXTURE |
| 7 | Every metric links to evidence | `tests/test_alphaforge_ui_part5.py::test_every_result_metric_has_immutable_evidence_link`, `tests/test_alphaforge_ui_live_provider.py::test_the_two_list_guards_agree_that_an_unnamed_store_has_nothing_to_table` | BOTH |
| 8 | No fabricated probability is displayed | `tests/test_alphaforge_ui_part5.py::test_ui_does_not_expose_probability_of_real` | FIXTURE |
| 9 | Completed / running / failed seats counted separately | `tests/test_alphaforge_ui_part5.py::test_council_counts_keep_failure_unavailable_and_disagreement_separate`, `tests/test_alphaforge_ui_live_provider.py::test_an_unnamed_council_says_which_silence_it_is_rather_than_counting_zero_failures` | BOTH |
| 10 | Model agreement is not shown as proof | `tests/test_alphaforge_ui_part5.py::test_provider_failure_is_incomplete_evidence_not_approval`, `tests/test_alphaforge_ui_part5.py::test_trial_judge_unresolved_is_distinct` | FIXTURE |
| 11 | Unknown external state prevents blind retry | `tests/test_alphaforge_ui_part4.py::test_unknown_external_state_is_quarantined_and_never_blind_retried` | FIXTURE |
| 12 | Submission requires explicit human approval | `tests/test_alphaforge_ui_part6.py::test_submission_has_no_auto_path_and_worldquant_submit_command_is_absent`, `tests/test_alphaforge_ui_live_provider.py::test_an_approval_cannot_be_bound_to_a_candidate_nobody_named` | BOTH |
| 13 | Approval binds exact expression/config/evidence hashes | `tests/test_alphaforge_ui_part6.py::test_approval_binds_all_seven_fields_and_changed_candidate_invalidates_it`, `tests/test_alphaforge_ui_live_provider.py::test_an_approval_cannot_be_bound_to_a_candidate_nobody_named` | BOTH |
| 14 | Failed and rejected attempts appear in governance | `tests/test_alphaforge_ui_part5.py::test_governance_preserves_losers_selection_adjustment_and_frozen_confirmation`, `tests/test_alphaforge_ui_live_provider.py::test_an_unmeasured_research_line_is_paused_for_a_human_and_not_told_to_continue` | BOTH |
| 15 | Test period appears frozen | `tests/test_alphaforge_ui_part3.py::test_preregistration_draft_and_frozen_states_are_distinct`, `tests/test_alphaforge_ui_part5.py::test_governance_preserves_losers_selection_adjustment_and_frozen_confirmation` | FIXTURE |
| 16 | Pyramid strategy visible alongside research quality | `tests/test_alphaforge_ui_part6.py::test_pyramid_progress_multiplier_and_more_than_two_category_zero_credit`, `tests/test_alphaforge_ui_live_provider.py::test_the_pyramid_panel_reads_the_read_model_that_was_already_there` | BOTH |
| 17 | Dataset selections and rejections have reasons | `tests/test_alphaforge_ui_part3.py::test_catalogue_uses_real_240_row_cache_and_traces_decisions` | FIXTURE |
| 18 | Template family and concrete candidate are distinct | `tests/test_alphaforge_ui_part3.py::test_template_family_and_concrete_candidates_are_not_blurred`, `tests/test_alphaforge_ui_live_provider.py::test_a_screen_with_no_rows_says_so_where_the_rows_would_be` | BOTH |
| 19 | Chat state-changing commands require confirmation | `tests/test_alphaforge_ui_part6.py::test_chat_state_change_requires_typed_confirmation_and_cannot_be_arbitrary`, `tests/test_alphaforge_ui_part6.py::test_chat_grounding_rejects_missing_or_out_of_packet_citations` | FIXTURE |
| 20 | Backend failure is never an empty successful screen | `tests/test_alphaforge_ui_part6.py::test_empty_or_invalid_system_health_is_unknown_not_healthy`, `tests/test_alphaforge_ui_live_provider.py::test_a_live_health_row_has_every_key_its_screen_reads_by_name`, `tests/test_alphaforge_ui_live_provider.py::test_a_screen_with_no_rows_says_so_where_the_rows_would_be` | BOTH |
| 21 | Current features reachable by a legacy route | `tests/test_alphaforge_ui_navigation.py::test_the_legacy_workflow_route_delegates_out_and_changes_no_shell_state`, `tests/test_alphaforge_ui_part6.py::test_all_part6_routes_are_implemented_and_workspace_connections_exist` | FIXTURE |
| 22 | The UI consumes read models rather than raw SQLite | `tests/test_alphaforge_ui_part1.py::test_fixture_dtos_round_trip_and_are_marked_mock`, `tests/test_alphaforge_ui_live_provider.py::test_the_adapter_accepts_every_call_a_screen_already_makes` | BOTH |
| 23 | Events are idempotent and replay-safe | `tests/test_alphaforge_ui_part6.py::test_event_ids_are_unique_for_repeated_events_and_replay_payload_is_stable`, `tests/test_alphaforge_ui_part1.py::test_all_event_names_and_global_states_are_reachable` | FIXTURE |
| 24 | Every destructive command has an audit event | `tests/test_alphaforge_ui_part6.py::test_destructive_command_preview_has_typed_envelope_and_audit_event`, `tests/test_alphaforge_ui_part6.py::test_command_preconditions_are_checked_before_preview` | FIXTURE |
| 25 | No UI action can bypass the Quartermaster | `tests/test_alphaforge_ui_part6.py::test_submission_has_no_auto_path_and_worldquant_submit_command_is_absent`, `tests/test_alphaforge_ui_part2.py::test_part2_commands_are_inert_and_explain_backend_requirement`, `tests/test_alphaforge_ui_part3.py::test_all_part3_backend_commands_remain_inert`, `tests/test_alphaforge_ui_part4.py::test_all_required_part4_commands_remain_inert`, `tests/test_alphaforge_ui_part5.py::test_part5_commands_are_inert_and_dto_round_trip`, `tests/test_alphaforge_ui_part7.py::test_part7_routes_are_fixture_only` | FIXTURE |

## Closing counts

Re-derived from the table above by `tests/test_ui_spec_case_map.py`, because a tally kept by hand
beside a machine-readable table drifts:

- Criteria: **25**. Every number 1–25 appears exactly once.
- **BOTH** (fixture and live-store evidence): **12** — criteria 1, 2, 3, 7, 9, 12, 13, 14, 16, 18, 20, 22.
- **FIXTURE** (fixture evidence only): **13** — criteria 4, 5, 6, 8, 10, 11, 15, 17, 19, 21, 23, 24, 25.
- Distinct test functions cited: counted by the test, all resolved against their module's AST.

## Divergences

Three places where §43's text and the built behaviour do not line up. None is a defect to fix in
passing; each is recorded so a reviewer can disagree with it.

**Divergence 1 — thirteen criteria have no live-store evidence, and for most of them that is
correct.** Criteria 4, 5, 6, 15 and 17 assert that *present* data is presented correctly and
separately; on an empty store there is nothing to separate, so a live assertion would be vacuous.
Criteria 8, 11, 21, 24 and 25 are read off source, route tables or command tables rather than off a
provider, so the substrate does not apply. That leaves **criteria 10, 19 and 23** — model agreement
not shown as proof, chat confirmation, event replay — as the three where a live-store assertion
would say something the fixture one does not, and none exists. Recorded, not fixed: writing them
means building live council seats, a live chat read model and a live event emitter, which is
implementation rather than reconciliation.

**Divergence 2 — criterion 13 cannot be asserted in §43's own form on a live store.** §43 asks that
approval bind the exact hashes. On an empty store `approval_binding` *raises* rather than returning a
binding, because `candidate_id` is `""` and an approval bound to a candidate nobody named is not
consent (`tests/test_alphaforge_ui_live_provider.py::test_an_approval_cannot_be_bound_to_a_candidate_nobody_named`).
So the live half of row 13 is the refusal, not the binding. Both are the criterion being satisfied;
they are not the same assertion.

**Divergence 3 — §43 criterion 25 and §42 now disagree about what the UI is allowed to do.** §42
lists fifteen commands and says "Do not make these functional in the UI until their contracts
exist." Measured 2026-09-06: all fifteen contracts exist in `core/` — `START_RESEARCH`,
`FREEZE_PREREGISTRATION`, `GENERATE_TEMPLATES`, `APPROVE_TEMPLATE_SET`, `START_CAMPAIGN`,
`PAUSE_HYPOTHESIS`, `RESUME_HYPOTHESIS`, `STOP_HYPOTHESIS`, `KILL_HYPOTHESIS`, `REVIVE_HYPOTHESIS`,
`CANCEL_QUEUED_JOB`, `RETRY_FAILED_JOB`, `RECONCILE_EXTERNAL_STATE`, `APPROVE_FINAL_SUBMISSION` and
`AUTHORIZE_SWEEP` each resolve to at least three modules. The shell's commands are nonetheless still
inert, asserted by six tests in row 25. **This is an open question for the owner, not a defect:**
§42's precondition has been satisfied and nobody has decided whether the shell's buttons should walk
through it. The executable path today is the legacy route (criterion 21) and `core/runtime/wiring.py`;
`APPROVE_FINAL_SUBMISSION` remaining inert is separately required by §32's own rule that approval
does not submit. Recorded as open question 13 in `docs/DOC_CODE_RECONCILIATION.md`.
