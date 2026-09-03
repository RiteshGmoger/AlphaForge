# Agent Decisions

Durable multi-agent decisions, newest last. Written by
`python agent_coord.py decide --text "..." --rationale "..."`, and safe to edit
by hand. Keep step-by-step chatter out of here — that belongs in the journal
(`agent_coord.py log`).

## Decision Log

- 2026-08-27: Adopt a shared file-lease protocol with Defender signoff.
- 2026-08-27: Use `docs/agent_sync.md` as the live board.
- 2026-08-27: Use `docs/agent_log_archive.md` for compaction receipts.
- 2026-08-27T11:19:47Z [claude-builder] docs/agent_sync.md is machine-generated above the HUMAN marker; agent_coord.py is the only writer of machine state.
  - Why: Two agents hand-editing one markdown table is last-writer-wins: a full board revision was silently lost on 2026-08-27.
- 2026-08-27T11:19:47Z [claude-builder] File leases survive a lapsed heartbeat and expire only on their own lease clock (1h default).
  - Why: v1 released an agent's locks after 300s of silence, so a long build handed its files to the other agent mid-edit.
- 2026-08-27T11:19:47Z [claude-builder] Every mutation of docs/agent_state.json happens under flock and lands via os.replace.
  - Why: Measured on v1: 1 in 15 concurrent lock-adds granted the same path to both agents, and 1 in 20 concurrent boots lost a session so both agents were told SOLO.
- 2026-08-28T14:56:45Z [claude-builder] B6 is contract-complete: §35.1 adversarial pass executed as tests, all ten attempts fail, eight findings fixed, residuals documented.
  - Why: The pass is tests/test_b6_adversarial_pass.py (47 passed) plus docs/backend/B6_ADVERSARIAL_PASS.md, and it is a focused gate step so the no-leak assertions run on every review. Gate green on 61/321/1303. §36 acceptance item 3 is met; the stated gap is independence - attempts 1/3/4/5 probe code the reviewer had edited, and A-6/A-7/A-8 were fixed by their finder.
- 2026-08-28T16:33:46Z [claude-builder] B6 keeps §5.4's snapshot_hash material (no description); §32 case 53 is recorded as divergence 5 rather than implemented
  - Why: §5.4 and §32 case 53 contradict each other. Adding description to HASH_MATERIAL_KEYS would move every stored snapshot_hash/content_hash, every determinism baseline, and the UNIQUE(snapshot_hash) reuse branch behind finding A-4 - and would make a pin's identity depend on untrusted vendor prose. A description edit already moves prompt_hash, so no memoised model answer survives a rewording. Open for the owner of §5.4; stated in B6_SPEC_CASE_MAP.md divergence 5, B6_RESULTS.md and B6_REVIEW_RUNBOOK.md.
- 2026-08-28T21:12:01Z [claude-builder] A 401/403 on a B7 child GET raises AuthRequired and is never recorded as an UNKNOWN child
  - Why: SS19 rule 7 says B7 never re-authenticates and an AUTH_REQUIRED becomes a hold surfaced to the operator. An UNKNOWN child row is a permanent claim about a simulation that in fact finished, and every remaining child in the batch would get one. Raising leaves the fetched children as real rows and the journal in SENT, so the job re-runs once B2 fixes the session. No quarantine is opened: nothing about the simulation is in doubt, and a quarantine would block a resubmission that was never needed.
- 2026-08-28T21:16:00Z [claude-builder] B7 writes the B5 ledger row before the sim_child row, and uses the child's own platform simulation id as the ledger key
  - Why: SS23.1 wants one transaction but B5's governance store and B7's store are two databases, so one write goes first. A counted trial with no child row is repaired by the resume because BudgetGate.record_attempt is idempotent on attempt_key. A child row with no ledger row is a permanently uncounted trial (I3) because next_child_index skips a resolved index. The key is the platform's child id rather than a fresh uuid because a uuid would make every FETCH_CHILD replay a new trial and loosen B5's multiple-comparison correction.
- 2026-08-28T21:16:00Z [claude-builder] UNKNOWN is a ninth child status admitted only by status_map.map_child_status; map_status still raises on it
  - Why: F-19 and SS30.5 require a child whose GET 404s past its retry bound to be recorded UNKNOWN rather than ERROR, because the two license opposite decisions. Widening map_status itself would make a platform response literally carrying the string UNKNOWN look routine, and F-13 requires that to be news. sim_child.status has no CHECK constraint, so the database already allowed the value.
- 2026-09-02T12:36:34Z [claude-builder] B6's and B7's review-gate 'full' floors track the whole repository, not the part; raised from 1326 and 2900 to 4237.
  - Why: A floor thousands of tests below the real suite reports green while most of the repository has stopped being collected, which is the one failure the step exists to catch. Both gates' own tests assert >= and the ordering expanded < focused < full, so raising is safe and lowering stays forbidden. Ship-day counts are kept as history in B6_RESULTS, B6_REVIEW_RUNBOOK and B7_RESULTS rather than overwritten, because the drift is the thing worth seeing.
- 2026-09-02T15:30:43Z [claude-builder] The runtime layer is core/runtime/, not core/orchestration/
  - Why: core/orchestration/ is taken: generation-one's ResearchOrchestrator (764 lines, 13 post-simulation analysis stages over TrialRecord) is imported at enhanced_template_generator_v3.py:122, simulator_tester.py:618 and sleep_mode.py:151. Reusing that name would put two different orchestrators one import apart. It is also NOT a new B-part: docs/backend/INDEX.md stops at B8 and names no orchestration part, so there is no spec to claim and inventing a B9 would be the new subsystem PHASE 14 forbids.
- 2026-09-02T15:30:43Z [claude-builder] The queue and field stores get generation_two_queue.db and generation_two_fields.db
  - Why: Five of the seven databases already have names their existing callers use (entities, b8, simulations, governance, backtests). JobStore and FieldStore had no non-test caller, so nothing had ever named their files. They follow the same generation_two_<thing>.db convention and are anchored at Path(__file__).resolve().parents[2] rather than the CWD, which is the bug gui/main_window.py:229 already fixed once for two DBs.
- 2026-09-03T07:58:25Z [claude-builder] The runtime layer lives in core/runtime/, not core/orchestration/
  - Why: core/orchestration/ is occupied by generation-one's ResearchOrchestrator (764 lines of post-simulation TrialRecord analysis, still called from enhanced_template_generator_v3.py, simulator_tester.py and sleep_mode.py). Adding a second, unrelated orchestrator under the same package name would make two different meanings of 'orchestration' resolve by import path. The generation-one module is untouched.
- 2026-09-03T07:58:25Z [claude-builder] The runtime layer is documented as a layer, not as a new B-part (no B9)
  - Why: docs/backend/INDEX.md has no B9 and no orchestration entry. The work was wiring: registering handlers that existed but had no caller, pumping a queue that only had run_once(), and adding the one genuinely missing adapter (B7 packet to gates.contracts.Evidence). Minting a subsystem to hold a wiring job would add a part the build never asked for, and would imply a spec and a review gate that do not exist. Recorded instead as docs/ARCHITECTURE.md section 8 plus a Runtime Layer checkpoint in docs/development_state.md.
