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

Each gate's `min_passed` is a **floor, not an equality**. Raise it when the suite
grows; never lower it to make a run go green. A floor that sits below the real
suite reports green while most of the repository is silently not running, and the
Defender is the only role positioned to catch that — the number is in the gate's
own output, so check it against the run.

Two documents are the B6 evidence index, and both are parsed by tests, so a
citation in either resolves to a real test function or the focused pack fails:

- `docs/backend/B6_EXPANDED_COVERAGE_MAP.md` — the I/N/SEC matrix.
- `docs/backend/B6_SPEC_CASE_MAP.md` — §32's numbered cases 52–129, plus the
  five places the implementation reads differently from the case text. Four are
  design choices; divergence 5 (§5.4's `snapshot_hash` material vs case 53) is
  an open contract question, not a defect to fix in passing.

If you add a B6 test, add its row to the relevant map in the same change.

## B7 auto-gate (required for B7 scope)

Same rule, different gate. B7 scope is `core/simulation/`, `core/evidence/`, or any
`tests/test_b7_*.py`:

```bash
python scripts/b7_review_gate.py --quick
```

Before final B7 signoff/handoff, run the full gate:

```bash
python scripts/b7_review_gate.py
```

B7's evidence index is two documents, both parsed by tests:

- `docs/backend/B7_SPEC_CASE_MAP.md` — §14's cases 1–60 and §32's cases 61–168, plus ten
  numbered divergences between a case's text and the test that enforces it.
- `docs/backend/B7_EXPANDED_COVERAGE_MAP.md` — I-01…I-22, P-1…P-6, N-01…N-52, SEC-01…SEC-24,
  A-1…A-10 and §35.2. The claimed id set must equal §36.1's exactly; an invented id fails too.

Divergence 10 (the duplicate-alpha check's scope) and §30.2's fifth reconciliation rung are
**open contract questions for a human**. Do not close either in review.

## B8 auto-gate (required for B8 scope)

B8 scope is `core/council/`, `core/gates/`, `core/judges/`, `core/sweep/`, `core/strategy/`,
`core/submission/`, `core/tracking/`, `core/sentinel/`, `core/ai_interface/`, `core/readmodels/`,
`core/security/`, `core/b8_store.py`, `core/b8_hash.py`, `core/b8_errors.py`,
`gui/alphaforge_ui/provider_adapter.py`, or any `tests/test_b8_*.py` / `tests/fixtures/b8_*.py`:

```bash
python3 scripts/b8_review_gate.py --quick
```

Before final B8 signoff/handoff, run the full gate:

```bash
python3 scripts/b8_review_gate.py
```

Three of B8's steps are **not** pytest runs, and they run on `--quick` too. They are the three
checks a Defender cannot reproduce by running the suite, so no signoff on B8 is complete without
this gate's output:

- `inventory` — every `tests/test_b8_*.py` on disk is named by the focused step. A test module
  nobody runs is the "mandated tests do not exist" case in the checklist above.
- `frozen_paths` — a pinned sha256 over `core/defender/`, `core/queue/job_store.py` and
  `core/slot_manager.py`. B8 wraps B4's maths and must not have been made to pass by editing it
  (R-12). This is the one check in the repository that catches a scope made green by changing
  somebody else's arithmetic. When B4 legitimately changes it fails; **read the diff, then update
  `FROZEN_DIGEST` in the same commit that made the change**. Recompute with
  `python3 scripts/b8_review_gate.py --print-frozen-digest`.
- `test_tree` — `git diff tests/` shows added files only. Modifications to B8's own test modules
  are reported and permitted; a modification anywhere else under `tests/` fails. Commit before
  running this gate, or it reports your own uncommitted work.

B8's evidence index is two documents, both parsed by tests, and every
`tests/<file>.py::<function>` citation is resolved against the cited module's **AST**, so a
renamed test fails the gate rather than reading as green:

- `docs/backend/B8_SPEC_CASE_MAP.md` — §14's cases 1–87 and §32's cases 88–252, plus eight
  divergences between a case's text and the test that enforces it.
- `docs/backend/B8_EXPANDED_COVERAGE_MAP.md` — I-01…I-32, P-1…P-8, N-01…N-84, SEC-01…SEC-24,
  A-1…A-12 and §35.2, plus four divergences. The claimed id set must equal §36.1's exactly.

§36 items 13–17 are human-only and **open with no assigned owner**; a green suite is not a
signoff on them. `docs/backend/B8_RESULTS.md` is the results document — if you record a
deviation, add its row.

If you add a B7 or B8 test, add its row to the relevant map in the same change.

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
