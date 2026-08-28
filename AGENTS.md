# AGENTS.md

Scope: `generation_two/`. Collaboration rules for Codex sessions in this repo.

Role default: **Defender** — validate seams, contracts, determinism and safety;
run targeted then broad tests; patch defects inside the changed scope; avoid
unrelated refactors.

## Startup (three commands, every session)

```bash
export AGENT_ID=codex-defender AGENT_KIND=codex
python agent_coord.py boot --terminal "codex cli" --role defender
python agent_coord.py status
```

`boot` prints the mode, and the mode is the whole protocol:

- **`SOLO`** — you are alone. Work normally.
- **`COLLAB`** — two or more live agents. Lease every file before editing it.

## Leases

```bash
python agent_coord.py lock add --path core/x.py --purpose "defender review"
python agent_coord.py lock renew          # long job, keeps everything you hold
python agent_coord.py lock list
python agent_coord.py lock remove --path core/x.py
```

Leases are keyed by repo-relative path, so every spelling of a file is the same
lease. A directory lease covers everything under it. Leases last an hour and are
**not** released by going quiet — only by expiry, `remove`, `release-all`, or a
deliberate `lock steal --reason "..."`.

## The board is generated

`docs/agent_sync.md` has two halves. Everything between
`AGENT-COORD:GENERATED:BEGIN/END` is rebuilt from `docs/agent_state.json` and the
journal — do not hand-edit it, your edits are discarded. Prose belongs between
`AGENT-COORD:HUMAN:BEGIN/END`, which the tool never rewrites.

This replaces the old "both agents edit the same markdown table" scheme, which
lost entries to last-writer-wins.

## Milestones, handoffs, decisions

```bash
python agent_coord.py log --task "<what>" --files core/x.py \
  --changes "..." --tests "<command + result>" --risks "..." --next-ask "..."

python agent_coord.py handoff --to claude-builder --task "..." --tests "..." \
  --next-ask "..."

python agent_coord.py decide --text "<decision>" --rationale "<why>"
```

## Signoff checklist (Defender)

- Contract compatibility preserved
- Determinism and idempotency preserved where relevant
- No unsafe execution paths introduced
- No credential or sensitive data leakage
- Tests cover the changed behaviour and pass; report the command and the counts
- Green tests on a contract whose mandated tests do not exist is not a pass

## B6 auto-gate (required for B6 scope)

When the task touches B6 scope (contracts/tests/docs under B6), run the gate
without waiting for manual instruction:

```bash
python scripts/b6_review_gate.py --quick
```

Before final B6 signoff/handoff, run the full gate:

```bash
python scripts/b6_review_gate.py
```

Do not claim B6 complete if either gate fails; fix forward in-scope or log the
exact blocker in `agent_coord.py log` output.

Two documents are the B6 evidence index, and both are parsed by tests, so a
citation in either resolves to a real test function or the focused pack fails:

- `docs/backend/B6_EXPANDED_COVERAGE_MAP.md` — the I/N/SEC matrix.
- `docs/backend/B6_SPEC_CASE_MAP.md` — §32's numbered cases 52–129, plus the
  five places the implementation reads differently from the case text. Four are
  design choices; divergence 5 (§5.4's `snapshot_hash` material vs case 53) is
  an open contract question, not a defect to fix in passing.

If you add a B6 test, add its row to the relevant map in the same change.

## When you finish

```bash
python agent_coord.py release-all
```

## If coordination looks broken

`python agent_coord.py doctor` checks the mutex, state integrity, journal
parseability, board markers, `.gitignore` coverage and the guard hook. Runtime
state (`docs/agent_state.json`, `docs/agent_events*.ndjson`) is git-ignored and
disposable: delete it, re-run `boot`, re-take leases. The prose files are tracked
and must survive.
