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
