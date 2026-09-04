# AlphaForge

A governed alpha-research system for the WorldQuant BRAIN platform. Agents read,
argue, and assemble evidence. Exactly one component is allowed to touch the platform,
and it counts every unit of quota it spends.

## How this was built

Written with AI coding agents working under a protocol I designed, which is a different
activity from prompting a chat window until something runs.

The unit of work here is a specification, never a prompt. Every backend part has a spec,
an expanded test specification with numbered acceptance cases, and a results document
recording each place the implementation deliberately reads differently from the spec —
with the reason and the test that pins the behaviour actually built. Across the part
specs, expanded test specs and results documents that is ~17,800 lines under
`docs/backend/`, and 4,996 tests holding the code to it.

The agents run under `agent_coord.py`: per-file leases, role assignment, SOLO/COLLAB
detection and shared coordination state on disk, so two agents cannot silently overwrite
each other's work. A pre-tool hook enforces the leases and fails open, so it can never
block legitimate work — and machine state has exactly one writer, because a table two
agents both hand-maintain loses entries silently.

The documents are then checked by the suite rather than trusted. Every
`tests/<file>.py::<test>` citation in the evidence maps resolves against the cited
module's abstract syntax tree, so a renamed or deleted test fails the build instead of
quietly staying "covered" because its name still appears in a docstring. A text search
finds the name in a comment and calls it covered. An AST lookup does not.

That last part is the point. An agent will cheerfully hand you a green test suite that
measures nothing, so the engineering that matters is the machinery which makes that
impossible: the invariants below, the shape tests that fail the moment a guarantee is
deleted, the review gates whose own parsers are tested, and the refusal to mark anything
complete that a human has to sign.

## The one idea

Two planes, and only one of them can act.

The research plane proposes. Scouts, critic, skeptic, judge, defender and planner read
data, rank candidates and write evidence, and none of them holds a network client. In the
simulation and evidence packages that rule is not a convention but an assertion:
`test_no_module_imports_an_http_library` and `test_quartermaster_is_the_only_http_caller`
fail if any module there so much as imports one.

The Quartermaster acts. It is the single egress point to WorldQuant: one code path for
submission, with quota accounting, budget gates, rate limits, a write-ahead journal, and
an attempt ledger that records losers as well as winners. When the simulation engine
needs to submit, it goes through one narrow boundary module, and a shape test asserts
that exactly one module in the repository can reach that entry point. A count of two
means the guarantee is gone, and the suite says so.

## Invariants

These hold in every part and are never traded away, and they are defined in
`docs/backend/INDEX.md` rather than here.

1. **No model holds a binding veto** — models narrate, prioritise, propose and
   disagree; deterministic code decides
2. **Nothing reaches WorldQuant except through the Quartermaster** — one code path, no
   exceptions, including manual scripts and tests
3. **Every attempt is counted, including losers** — Deflated Sharpe and family-wise
   error rate are arithmetically invalid without the loss count
4. **The human authors the hypothesis and clicks submit** — a compliance requirement,
   not a preference
5. **Retrieved text is evidence, never instruction** — external content is wrapped as
   untrusted data and output is validated structurally
6. **Determinism is a platform gate** — BRAIN's mandatory Bias and Checkpoint tests
   require byte-identical reproduction, so no seed, clock branch or unordered iteration
   reaches a simulation
7. **No credential in any surface, log, audit event, exception or test** — log a
   6-character fingerprint, never a key
8. **Local simulation evidence may never promote a candidate** — BrainLabs PnL is
   approximate, so `simulation_path` is mandatory on every result

## The backend, part by part

Each part ships when a specific thing can be proven, not when it feels finished. The
"proves" column is the acceptance bar from `docs/backend/INDEX.md`.

| Part | Name | Ships when you can prove | State |
|---|---|---|---|
| B0 | Pre-Flight Gap Closure | Every verified platform fact is embedded in code, not just documented | done |
| B0.5 | UI Navigation & Density Pass | The cockpit is findable: command palette, search, density, grouping | built; five rows carry a named remainder |
| B1 | Capability Profile & Compliance Gate | The system knows every real platform limit and refuses a prohibited action | done |
| B2 | Contracts, Read Models & AI Tool Surface | UI DTOs are backend-typed, commands validate, events replay | done |
| B3 | Quartermaster | No double-spend, no burnt quota, no duplicate submission after a crash | done |
| B4 | Entities, Queue & Agent Lessons Ledger | Work survives process death and a killed worker's job is reclaimed | done |
| B5 | Statistical Governance | A budget-exhausted family is refused, `testPeriod` frozen, a local trial still costs budget | done |
| B6 | Field Funnel & Scouts | 86,995 fields reduce to ~15 with a reason per rejection | done |
| B7 | Simulation Engine & Multisim | A 4-child batch submits, polls, fans out, survives partial failure | done |
| B8 | Council, Gates, Sentinel, AI Interface & Integration | End-to-end slice with the UI live on real read models | code done, 5 human items open |
| — | `core/runtime/` — the wiring | One command starts a run and every part above is reached in order | built; not a numbered part |

`core/runtime/` is the caller B0–B8 never had, and it is deliberately **not** a new B-part:
`docs/backend/INDEX.md` stops at B8 and names no orchestration part, so there is no spec here
to satisfy and none to claim. Every part from B0 to B8 was specified, built and tested without
anything that started it — B4 declares eighteen job kinds and exposes a worker with one
`run_once()`, B6 and B7 register handlers behind registrar functions nobody called, B8's council
takes nine injected seat workers and nothing injected them. This layer owns ordering, lifecycle
and composition and nothing else: it computes no statistic, decides no gate, and reaches no
network, because each of those already exists in a part that specified it and a second answer
here would be a second answer to a settled question. What it must not break is written down —
the eight invariants, the human-only commands, and the open acceptance items that stay open.

B8 is the most recent, and the most representative of how the whole thing is built. Nine
council seats vote and a deterministic reducer decides; a binding seat may never name a
model. Five research gates and a nine-rung platform ladder carry `NOT_EVALUATED` as a
distinct third state that raises on `bool()` rather than collapsing to a fail. The
Sentinel has eight watches and no way to act — no writer is reachable in its transitive
import closure, and a watch that could not measure says so instead of reporting nothing
found. The AI boundary asserts its capability wall at import, has no WorldQuant
capability at all, and treats retrieved text as evidence rather than instruction.
`APPROVE_FINAL_SUBMISSION` is inert, has no button, and produces a human checklist;
`core/submission/` holds no call that submits an alpha, and the only `submit()` in the
repository is the Quartermaster's, which posts a simulation through the single gated egress
point and cannot approve anything. Its results, deviations and open items
are in [`docs/backend/B8_RESULTS.md`](docs/backend/B8_RESULTS.md).

B7, before it, packs candidates into legal multi-simulation parents, submits through the
Quartermaster boundary, polls while honouring `Retry-After`, fans out to per-child
outcomes, reads all 19 record sets, and builds immutable deterministically hashed
evidence packets. It survives being killed mid-flight: a write-ahead journal plus
idempotent replay keys mean a restart reconciles rather than resubmits, and an attempt
whose outcome was never observed is quarantined for a named human instead of retried
blind.

## Review gates

One command per part answers "is this still green", and it writes machine-readable
evidence rather than a claim:

```bash
python3 scripts/b8_review_gate.py --quick   # three non-pytest checks + evidence maps + focused set
python3 scripts/b8_review_gate.py           # + full regression
```

The baselines in those scripts are floors, not equalities. A floor catches the failure
that actually matters — tests silently ceasing to be collected because of a rename, a
broken import, or a stray `-k` — without failing every time somebody adds a test. The
gate's own parser is tested too, because a miscounting gate reports green while measuring
nothing, and that failure is invisible in its own output.

B8's gate has three steps that are not pytest runs, because they describe checks that
would be wrong as test functions: a pinned `sha256` over `core/defender/`,
`core/queue/job_store.py` and `core/slot_manager.py`, proving B8's wrappers were not made
to pass by editing what they wrap; `git diff tests/` showing added files only; and an
inventory assertion that every B8 test module is in the focused set.

## Verified numbers

Measured on this interpreter, not carried forward from an older run:

| Step | Result |
|---|---|
| B6 evidence maps | 62 passed |
| B6 focused set | 344 passed |
| B7 evidence maps | 52 passed |
| B7 focused set (20 modules + the gate's own tests) | 1,591 passed |
| B8 evidence maps + determinism | 18 passed |
| B8 focused set (19 modules including the gate's own tests) | 1,277 passed |
| B8's three non-pytest checks | inventory, frozen digest, test tree — all pass |
| `core/runtime/` (20 modules, 11,673 lines) — `tests/test_runtime_*.py` | 486 passed |
| Full repository (186 test modules) | 4,996 passed, 1 skipped, 5 warnings |

The 5 warnings are pre-existing `PytestReturnNotNoneWarning`s in two legacy test files.
The gate's ceiling is set at 5, so a sixth fails the run.

No live WorldQuant endpoint, credential file or `.env` is touched by the test suite. The
integration tests exercise the real reserve → journal → submit → poll → fan-out →
record-set → packet path against scripted platform responses.

`core/runtime/`'s own integration rig goes further: real stores, real queue, real funnel,
real gates, real council, with only the two credentialed seams scripted. On that rig a run
walks program → freeze → sweep → reserve → enqueue → pack → send → poll → children →
record sets → packet → coverage → pump → gates → council → verdict → round → pause and
ends `HUMAN_DECISION_REQUIRED` with a submission board per candidate. Those are the numbers
a run produces, not a model of one.

## Layout

```text
core/runtime/        the wiring: composition, lifecycle, one research run start to finish
core/contracts/      typed commands, events, DTOs, read models, state machines
core/quartermaster/  the single egress point to WorldQuant
core/governance/     attempt ledger, policy gates, budget accounting
core/simulation/     batch packing, submission journal, polling, fan-out, reconciliation
core/evidence/       record sets, coverage checks, immutable hashed evidence packets
core/scouts/         field discovery and the reduction funnel
core/fields/         the 86,995-field catalogue and the funnel that reduces it
core/critic/         evidence assembly and candidate criticism
core/skeptic/        adversarial review of a candidate's own evidence
core/judge/          deterministic adjudication over assembled evidence
core/judges/         the trial and hypothesis judges, and the decision journal
core/council/        the nine seats, the quorum reducer and the council ledger
core/gates/          five research gates and the nine-rung platform ladder
core/sweep/          declared-grid variant enumeration and the sweep ledger
core/submission/     the §9.6 gap board and the human tag checklist
core/sentinel/       eight watches with no writer in their import closure
core/defender/       leakage, crowding and robustness challenges
core/planner/        research planning and next-action proposal
core/multiple_testing/  Deflated Sharpe, FWER control, family accounting
core/worldquant/     capability profile, rate limits, platform facts
storage/             trial records, clustering, retrospection
docs/backend/        the specs, expanded test specs and results for B0 through B8
tests/               182 test modules
agent_coord.py       the multi-agent coordination protocol
scripts/             per-part review gates
```

## Installing it, and running the tests

Python 3.10 or newer.

```bash
git clone git@github.com:RiteshGmoger/AlphaForge.git
cd AlphaForge
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install 'pytest>=7'
python -m pytest -q
```

Run it as `python -m pytest` rather than bare `pytest` — the working directory has to be
on `sys.path` for the packages to resolve.

The test suite needs no credentials and makes no network calls. To see the UI without
loading credentials or touching the platform:

```bash
python3 gui/run_gui.py --fixture
```

Fixture mode is read-only and marked `MOCK DATA — NOT CONNECTED TO CONTROL PLANE` on
screen, so a screenshot can never be mistaken for a live run.

For real use you need WorldQuant BRAIN credentials in a local `credential.txt`
(gitignored, owner-readable) and optionally a `DEEPSEEK_API_KEY`. Consultant accounts
that trigger Persona verification are supported: the program prints the verification URL,
you complete it in a browser, and the authenticated session is then shared across the
app rather than re-established per call.

## Running a research run

This is the part the whole repository exists for. One hypothesis in, one terminal state
out, and the only interruptions are the ones a human is genuinely required for.

**Check the machine can see what it needs, before spending anything.** Each of these
makes at most one request per thing it names, prints what happened, and exits:

```bash
python3 -m core.runtime --show-providers    # which model links resolved, by fingerprint
python3 -m core.runtime --check-providers   # ask each link one question; classify the answer
python3 -m core.runtime --check-platform    # attempt one WorldQuant login; classify the result
```

`--check-providers` never says "working". It reports what happened at whose layer, and
names the model that actually answered when a gateway substituted one — because a report
that echoes the requested name would record a substitution as a confirmation. A `402` on
one account says nothing about that account's other models, and a `401` says nothing about
any model at all; both are reported at the account.

**Preview the declaration without freezing it.** A dry run derives exactly what a real run
would freeze, prints it, and writes nothing:

```bash
python3 -m core.runtime --dry-run \
  --research "post-earnings drift reverses in high-turnover names" \
  --author "Your Name" --region USA
```

**Start the run.** A hypothesis, a named author and a region are the whole minimum:

```bash
python3 -m core.runtime --connect \
  --research ./hypothesis.txt \
  --author "Your Name" \
  --region USA \
  --sweep decay=0,4,8 \
  --max-rounds 3 --trial-budget 40
```

`--expression` is optional: omit it and one is composed from field names the platform's own
catalogue listed. Omit `--connect` and there is no catalogue, so an expression-less run
stops at `NO_PLATFORM_BOUNDARY` rather than letting a model guess a field name that would
fail at the platform for a reason no gate here could explain. `--universe` and
`--neutralization` are derived from the region, and the derivation is printed rather than
applied silently. Variants come only from `--sweep`; a dimension nobody declared is not
searched.

**`--program-id` is the flag that decides what a re-run costs.** Every identifier a run
writes is a fresh uuid, so testing the same hypothesis twice creates two families under two
research programs — and the program trial ceiling is the only bound in this repository that
spans families. Two programs means two full ceilings and no arithmetic connecting them. Pass
the same `--program-id` to every run of one hypothesis and the ceiling is shared, so the
fourth attempt can be refused for the reason it should be. Either way the run reports the
repeat: it names each earlier frozen declaration of the same search and says which pool the
trials were charged to. It reports and does not refuse, because whether replication should
cost budget, inherit the first family's remainder, or be blocked outright is a research
decision — `docs/future/ALPHAFORGE_FINAL_SYSTEM_TARGET.md` carries it as an open row.

Or the same controller from the cockpit — the Research panel builds everything inside its
worker thread, streams the events, and reaches the identical `run()`:

```bash
python3 gui/run_gui.py
```

**Every run ends in exactly one of six states**, and the shell code is distinct for each so
a script can branch on it without parsing prose:

| State | Exit | Means |
|---|---|---|
| `QUALIFIED_RESULT` | 0 | a candidate cleared the gate chain. Not an approved one — see below |
| `BEST_AVAILABLE_RESULT` | 0 | nothing qualified; this is the best the declared search found |
| `INCONCLUSIVE` | 2 | the evidence does not decide it either way |
| `BUDGET_EXHAUSTED` | 3 | the family's trial budget ran out first |
| `HUMAN_DECISION_REQUIRED` | 4 | the run reached a decision it may not make |
| `SYSTEM_BLOCKED` | 5 | it could not proceed, and says what is missing |

Plus `64` for bad usage and `70` for a refusal before anything started. There is no seventh
state, no "keep looking" mode and no perfect-alpha criterion, because the repository defines
none — every bound is a ceiling and a run that hits one stops and says which.

**What a finished run hands you.** Each candidate carries its gate rows, its ladder rung,
its weight band, its council quorum and disagreement, and — the part that used to be
missing — B8 §9.6's gap board and the human procedure that closes it: what is still
unmeasured, which platform record sets were never fetched, and the numbered steps to
perform in the platform's own UI. Nothing on that checklist arrives ticked. Ticking one
records that a named person did it, and this system has no name to record.

Add `--json` for the whole result as one object, or `--verbose` to stream event names to
stderr while it runs.

## What this deliberately does not do

Worth stating plainly, because the absences are design decisions rather than gaps:

- **It does not submit anything on its own.** A human authors the hypothesis and clicks
  submit. Autonomous submission is a compliance boundary, not a feature backlog item
- **It does not let a model decide anything.** Model output can rank, narrate and
  propose; a deterministic function makes the call and can be replayed
- **It does not promote on local evidence.** BrainLabs screening is approximate, so a
  locally screened result is recorded, costs budget, and can never be promoted
- **Sleep Mode is dry-run only** and refuses live unattended execution
- **Self-evolution stops at a governance gate** until a human approves the exact diff
- **B0.5's navigation pass is built, with five named remainders.** The palette, provider-neutral
  search, attention aggregation, layout persistence, density tokens and the styles built from
  them, recent routes, collapsible groups, the pinned strip, breadcrumbs and the keyboard
  accelerators are wired into the shell. Still open: no screen calls `pin_entity`, so a real
  session pins nothing; only the `scan` tier is applied and `part7` applies none; the breadcrumb
  is a route path rather than §2.5's entity path; closing the palette restores focus nowhere; and
  an inert action result navigates nowhere. Each is asserted as the absence it is in
  `tests/test_alphaforge_ui_navigation.py` and named in `docs/backend/B0_5_RESULTS.md`, so the day
  one is filled the claim gets corrected rather than quietly becoming true

Five acceptance items in `docs/backend/B8_RESULTS.md` and six in
`docs/backend/B7_RESULTS.md` are human-only by construction and are recorded as open
rather than quietly closed. B8's five are a written confirmation of §1.4's transcribed
ratios, a measurement of every `[UNMEASURED]` threshold, an owner for the `UNKNOWN`
quarantine and the `DECIDED`-not-`ACTED` queue, a line-by-line read of the AI's capability
set, and the timezone rule for distinct submission days. Two of B7's are genuine contract
questions I chose to write down instead of guess at: whether the duplicate-alpha check
should be scoped wider than one parent, and what to do about a reconciliation step that
has no documented platform endpoint to stand on. An unresolved capability refuses; it
does not improvise.

## What I engineered here

The parts I would defend line by line, all of them new on top of the framework this
forked from:

- **The two-plane split** — research may propose but never act, and one audited
  chokepoint owns every irreversible operation, with quota accounting and budget gates
  in front of it
- **A ~1,300-line multi-agent coordination protocol** — per-file leases, role
  assignment, SOLO/COLLAB detection, shared coordination state, and exactly one writer
  for machine state
- **A hardened model boundary** — untrusted-text quarantine, policy gates, structural
  output validation and exponential backoff, on the principle that retrieved text is
  evidence and never instruction
- **Statistical governance** — Deflated Sharpe, family-wise error control, and every
  attempt counted including the losers, because a Sharpe ratio computed only over the
  candidates that survived is not a Sharpe ratio
- **Crash-safe submission** — write-ahead journal, idempotent replay keys, startup
  reconciliation, and an explicit quarantine for any attempt whose outcome was never
  observed, instead of a blind retry that double-spends quota
- **The evidence layer** — immutable, deterministically hashed packets carrying their own
  coverage verdict, missing-evidence list and provenance, so a promotion decision can be
  re-derived rather than remembered
- **380 Python modules and 182 test modules**, held by specifications that the suite
  itself parses

## Where this came from

I am a WorldQuant BRAIN research consultant. Our team finished in the top 20% globally in
the International Quant Championship 2026, and I have around 55 alphas submitted across
momentum, mean-reversion, fundamental-quality and options-sentiment signals. This
repository is the tooling behind that work, and the reason it is built the way it is: the
expensive mistakes in alpha research are silent ones — a burnt quota, a resubmitted
simulation after a crash, a Sharpe ratio that never accounted for the candidates you
threw away.

AlphaForge started as a fork of the open-source
[worldquant-miner](https://github.com/zhutoutoutousan/worldquant-miner) framework and has
been substantially rewritten and extended: the two-plane architecture, the Quartermaster,
the contracts layer, the statistical governance, the field funnel, the simulation engine
and the evidence packets are new, along with the specifications and the test suite that
hold them in place.

## License

Apache License 2.0, inherited from the upstream project. See [`LICENSE`](LICENSE) and
[`NOTICE`](NOTICE) for the attribution and the record of modification required by
section 4 of that license.
