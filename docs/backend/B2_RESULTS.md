# B2 Results — Contracts, Read Models & AI Tool Surface

Date: 2026-08-23

Scope: B2 only, following `docs/backend/INDEX.md` and `docs/backend/B2.md`.
B0 and B1 changes were preserved. No credentials, `.env`, or live WorldQuant API
call was used. B3–B8 were not implemented.

## Acceptance Evidence

| Area | Result | Evidence |
|---|---|---|
| Backend DTO parity | FIXED | 18 backend read-model DTOs mirror every current UI field; focused parity and round-trip tests pass. |
| Provenance and availability | FIXED | Every DTO carries `Provenance`; `Availability.UNKNOWN` and `ABSENT` are distinct. |
| Simulation path and quota semantics | FIXED | `REMOTE_API`, `BRAINLABS_LOCAL`, `UNKNOWN`; BrainLabs rejects `NONE` and forces `promotion_eligible=False`. |
| Evidence contracts | FIXED | Daily-PnL correlation basis is mandatory; 19 named record sets have availability/source metadata. |
| Submission weight bands | FIXED | 10% IS limit, 8% mandatory OS limit, and 9% `WARN_OS` verdict are typed and tested. |
| Scoped crowding | FIXED | Region, integer delay, and universe are required fields. |
| Command matrix | FIXED | 24 normative commands with target, preconditions, state, reversibility, human/compliance metadata. |
| Command safety flags | FIXED | Final submission is human-only/non-proposable; preregistration freeze is irreversible; unknown external state never auto-retries. |
| Event envelope and replay | FIXED | 34 baseline + 7 additions = 41 events; pure replay is idempotent by ID and ordered per aggregate. |
| State machines | FIXED | Eight transition tables enforce killed/frozen/unknown-external/not-evaluated invariants. |
| Read-model seam | FIXED | Fixture provider satisfies runtime-checkable `ReadModelProvider`; protocols contain no implementation/I/O. |
| AI tool permissions | FIXED | READ/PROPOSE/DENY only; DENY immutable; proposals are inert previews; all calls audit. |
| Query/repository safety | FIXED | `QuerySpec` rejects SQL/code/expression fields; `describe_repository` accepts only `RepositoryDescription` and excludes credential paths/content. |

## Files Created

- `core/contracts/__init__.py`
- `core/contracts/identifiers.py`
- `core/contracts/dtos.py`
- `core/contracts/commands.py`
- `core/contracts/events.py`
- `core/contracts/states.py`
- `core/contracts/read_models.py`
- `core/ai_interface/__init__.py`
- `core/ai_interface/tool_result.py`
- `core/ai_interface/permissions.py`
- `core/ai_interface/tools.py`
- `tests/test_contracts_dtos.py`
- `tests/test_contracts_commands.py`
- `tests/test_contracts_events.py`
- `tests/test_contracts_states.py`
- `tests/test_ai_tool_surface.py`
- `tests/test_contracts_seam.py` (audit)
- `tests/test_ai_tool_surface_hardening.py` (audit)

## Files Modified

- `gui/alphaforge_ui/contracts.py` — additive B2 fields and enums preserved at the UI seam.
- `docs/development_state.md` — current restart checkpoint.

## Deliberate Reconciliations

- B2 says “28 commands” but lists 24; implemented the authoritative 24 used by UI §32.
- B2 says 35 baseline events but the UI contract has 34; implemented 34 + the seven
  explicitly named B2 additions, yielding 41 and matching B2's final acceptance total.
- The fixture provider's real methods are `research_frontier`, `pyramid_strategy`,
  and `audit_log`; protocol names follow the repository, not shorthand prose.
- **Correction (audit, 2026-08-23):** `simulation_path` did *not* already exist from
  UI Part 7. `git show HEAD:gui/alphaforge_ui/contracts.py` contains no occurrence of
  it, and the unstaged diff adds `class SimulationPath` plus two
  `simulation_path: str = "UNKNOWN"` fields. B2 introduced it on both sides of the
  seam. The change is still additive-only (99 insertions, 0 deletions), so the
  §2 authority direction is not violated — only the attribution was wrong.

## Verification

- B2 focused: **36 passed**.
- B0/B1/UI compatibility: **59 passed**.
- Compilation: **passed** (`python -m compileall -q generation_two`).
- Full regression: **671 passed, 5 pre-existing warnings** (`cd generation_two && python -m pytest -q`).
- Repository-wide `git diff --check`: to be run after this report is written.
- No WorldQuant API call, credential access, or `.env` modification.

## Post-Implementation Audit (2026-08-23)

The claims above were re-verified independently, and the numbers hold. The audit
also found that the original suite was *self-confirming*: every DTO round-trip ran
backend→backend (`cls.from_dict(cls(...).to_dict())`), so **no test ever crossed the
real UI↔backend seam** — the single thing B2 exists to guarantee. Crossing it broke
two of the authoritative DTOs immediately and exposed a semantic name collision in a
third. Defects found and fixed:

| # | Defect | Failure mode | Fix |
|---|---|---|---|
| 1 | `correlation_basis` required exact equality | UI ships `"daily-pnl (not cumulative PnL)"` → `ValueError` on every crossing | Validate `startswith(CORRELATION_BASIS_PREFIX)`; `"cumulative"`, `"pnl"`, `""` still refused |
| 2 | `CrowdingRef` built from an empty block | UI default `crowding={}` → `TypeError: missing 3 required positional arguments` | `_coerce` maps an empty Mapping on an Optional field to `None`; a *partial* scope still raises |
| 3 | Two different 19-item concepts named `record_sets` | Fixture rows (`hypothesis` … `reconciliation`) collided with the platform's API record sets (`pnl` … `average-value-by-sector`) | Partition by name into `record_sets` + new `evidence_sections`; `EVIDENCE_SECTION_NAMES` documents the divergence (resolve in B8) |
| 4 | 7 command/state contradictions | `KILL_HYPOTHESIS` from `DRAFT`/`SCOUTING`, `REVIVE_HYPOTHESIS` → `DRAFT`, `RETRY_FAILED_JOB` from 4 terminal states were all illegal transitions | Added `KILLED` targets, retargeted revive to `REVIVED_AS_NEW_VERSION`, added `creates_new_entity`, plus `test_command_after_states_are_legal_transitions` so drift cannot recur silently |
| 5 | `replay()` rejected legal histories | Two events at default `entity_version=1` on one aggregate → `event ordering violation`; `entity_version` is a revision, not a sequence number | `<=` → `<` |
| 6 | Human final submission was unreachable | `validate("APPROVE_FINAL_SUBMISSION")` refused *every* actor, so `2.md:3499` had no human path at all | Actor-aware gate defaulting to `"AI"`; only `actor_type="HUMAN"` passes, and the AI surface still returns `TOOL_DENIED` regardless of payload |
| 7 | Credential denylist was literal-name based (I7) | `.env.staging`, `credential.txt.backup`, `keys/id_rsa`, `.aws/credentials`, `server.pem.bak` all accepted — and files of those shapes exist in this repo | Shape-based `is_secret_path()`: secret directory segments, `.env*` prefix, credential substrings, key/cert extensions, backup-suffix stripping |
| 8 | `QuerySpec` accepted any model name | Free-text `model` turns a typed query into an arbitrary one | Whitelisted `QUERYABLE_MODELS`; values scanned for statement markers (`select `, `drop `, `;--`, `/*`) |
| 9 | `propose()` dropped its audit trail | Built a throwaway `ToolSurface`, so §9.6 audit records vanished | Module-level `DEFAULT_SURFACE`; `permission` now recorded on every event, denials included |
| 10 | `stable_hash` used `default=str` | Unhashable types silently stringified, so distinct payloads could collide | Explicit `canonical()` that raises `TypeError` on unsupported types |
| 11 | Package exports incomplete | `from core.contracts import *` yielded neither DTOs nor states | Explicit `__all__` composed from the submodules |

Two new test files cover the above:

- `tests/test_contracts_seam.py` — crosses UI defaults and all 18 fixture read models
  into their backend counterparts, checks scope preservation, record-set/evidence-section
  partitioning, JSON projectability, protocol *arity* (not just names), command↔state
  agreement, and killed/frozen lineage reachability.
- `tests/test_ai_tool_surface_hardening.py` — permission-class partitioning, shape-based
  credential refusal, audited `propose`, narrow-only READ config, `QuerySpec` bounds.

Re-verification after the fixes:

- B2 focused (7 files, incl. 2 new): **97 passed**.
- UI regression (`test_alphaforge_ui_part1..6`): **50 passed**.
- Compilation: **passed** (`python -m compileall -q core gui tests`).
- Full regression: **732 passed, 5 pre-existing warnings** — no drop from the 671 baseline.
- `git diff --check`: **clean**.
- No WorldQuant API call, credential read, or `.env` access at any point.

## Non-scope and Dependencies

B2 adds no command handlers, persistence, queue, Quartermaster, field discovery,
simulation/multisim execution, council/gates, model calls, or real read-model
adapters. Its direct dependency is completed B1. Exact next task is **B3 only**:
Quartermaster reservations, reconciliation, and the single controlled WorldQuant
submission path.
