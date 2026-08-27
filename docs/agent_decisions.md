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
