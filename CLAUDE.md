# CLAUDE.md

Scope: `generation_two/`. Collaboration rules for Claude sessions in this repo.

Role default: **Builder** — implement scoped tasks, list the exact files touched,
run the tests for the changed scope, hand off to Codex (Defender) for review.

## Startup (three commands, every session)

```bash
export AGENT_ID=claude-builder AGENT_KIND=claude
python agent_coord.py boot --terminal "claude-code cli" --role builder
python agent_coord.py status
```

`boot` prints the mode. That is the only thing that decides how careful you are:

- **`SOLO`** (you are the only live agent) — work normally. Nothing blocks you.
- **`COLLAB`** (two or more live agents) — lease every file before you edit it.

Do not hand-edit `docs/agent_sync.md` above the `HUMAN:BEGIN` marker. Everything
there is generated from `docs/agent_state.json` and the journal; your edits will
be overwritten on the next render. Prose goes *below* the marker.

## Before every edit, in COLLAB

```bash
python agent_coord.py lock add --path core/x.py --purpose "why you need it"
```

A lease is all-or-nothing across the paths you pass, covers whole directories,
and lasts an hour regardless of how quiet you go. Renew a long job with
`python agent_coord.py lock renew`. If you are blocked, the error names the owner
— pick different work, or take it over on the record with
`lock steal --path ... --reason "..."`.

The `PreToolUse` hook in `.claude/settings.json` enforces this for you. It is
silent in SOLO mode and fails open, so it cannot stop legitimate work.

## After every milestone

```bash
python agent_coord.py log --task "<what>" --files core/x.py \
  --changes "<what changed>" --tests "<command + result>" \
  --risks "<what might break>" --next-ask "<what you need>"
```

That single call is the required handoff format; it lands in the journal and
refreshes the board. For a real handoff to the Defender use
`agent_coord.py handoff --to codex-defender ...` — it also records which leases
you still hold.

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

## B7 auto-gate (required for B7 scope)

Same rule, same reason, different gate. When the task touches B7 scope (`core/simulation/`,
`core/evidence/`, or any `tests/test_b7_*.py`):

```bash
python scripts/b7_review_gate.py --quick
```

Before final B7 signoff/handoff, run the full gate:

```bash
python scripts/b7_review_gate.py
```

Do not claim B7 complete if either gate fails. `min_passed` in that script is a floor, not an
equality — raise it when the suite grows, never lower it to make a run go green.

B7's evidence index is two documents, both parsed by tests, so a citation in either resolves to
a real test function or the gate fails:

- `docs/backend/B7_SPEC_CASE_MAP.md` — §14's cases 1–60 and §32's cases 61–168, plus ten
  numbered divergences between a case's text and the test that enforces it.
- `docs/backend/B7_EXPANDED_COVERAGE_MAP.md` — I-01…I-22, P-1…P-6, N-01…N-52, SEC-01…SEC-24,
  A-1…A-10 and §35.2. The claimed id set must equal §36.1's exactly; an invented id fails too.

Divergence 10 (the duplicate-alpha check's scope) and §30.2's fifth reconciliation rung are
**open contract questions for a human**, not defects to fix in passing.

If you add a B7 test, add its row to the relevant map in the same change.

## B8 auto-gate (required for B8 scope)

Same rule again. B8 scope is `core/council/`, `core/gates/`, `core/judges/`, `core/sweep/`,
`core/strategy/`, `core/submission/`, `core/tracking/`, `core/sentinel/`, `core/ai_interface/`,
`core/readmodels/`, `core/security/`, `core/b8_store.py`, `core/b8_hash.py`, `core/b8_errors.py`,
`gui/alphaforge_ui/provider_adapter.py`, or any `tests/test_b8_*.py` / `tests/fixtures/b8_*.py`:

```bash
python3 scripts/b8_review_gate.py --quick
```

Before final B8 signoff/handoff, run the full gate:

```bash
python3 scripts/b8_review_gate.py
```

B8's gate has three steps that are **not** pytest runs, and they run on `--quick` too:

- `inventory` — every `tests/test_b8_*.py` on disk is named by the focused step.
- `frozen_paths` — a pinned sha256 over `core/defender/`, `core/queue/job_store.py` and
  `core/slot_manager.py`. B8 wraps B4's maths and must not have been made to pass by editing
  it (R-12). When B4 legitimately changes this fails; **read the diff, then update
  `FROZEN_DIGEST` in the same commit that made the change**. Recompute with
  `python3 scripts/b8_review_gate.py --print-frozen-digest`.
- `test_tree` — `git diff tests/` shows added files only. Modifications to B8's own test
  modules are reported and permitted; a modification anywhere else under `tests/` fails.

`min_passed` is a floor, not an equality — raise it when the suite grows, never lower it to make
a run go green. Evidence lands in `docs/backend/b8_review_last_run.json`.

B8's evidence index is two documents, both parsed by tests, and every
`tests/<file>.py::<function>` citation is resolved against the cited module's **AST**, so a
renamed test fails the gate rather than reading as green:

- `docs/backend/B8_SPEC_CASE_MAP.md` — §14's cases 1–87 and §32's cases 88–252, plus eight
  divergences between a case's text and the test that enforces it.
- `docs/backend/B8_EXPANDED_COVERAGE_MAP.md` — I-01…I-32, P-1…P-8, N-01…N-84, SEC-01…SEC-24,
  A-1…A-12 and §35.2, plus four divergences. The claimed id set must equal §36.1's exactly; an
  invented id fails too.

§36 items 13–17 are human-only and **open with no assigned owner**; do not represent them as
closed because the suite passes. `docs/backend/B8_RESULTS.md` is the results document, and
seventeen places in `core/` and `tests/` point at it — if you add a deviation, add its row.

If you add a B8 test, add its row to the relevant map in the same change.

## When you finish

```bash
python agent_coord.py release-all
```

Leaving leases behind blocks the other agent for up to an hour.

## Persistence

- Durable decisions → `agent_coord.py decide --text "..." --rationale "..."`
  (lands in `docs/agent_decisions.md`).
- Old journal entries → `agent_coord.py compact --keep-recent 200`
  (bodies move to `docs/agent_events.archive.ndjson`, never deleted).
- `agent_coord.py doctor` when anything looks wrong.

## Rules that exist because they were broken before

1. Never hand-maintain a table two agents both write. Last writer wins and
   entries vanish silently. Machine state has exactly one writer: the tool.
2. Never treat a quiet agent as a dead agent. A lapsed heartbeat means "not
   counted for mode", not "its files are free".
3. Never write coordination state without the mutex. `agent_coord.py` handles
   this; do not edit `docs/agent_state.json` by hand.
