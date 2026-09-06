# B6 Results — Field Funnel & Scouts

## Implemented

- Added `core.fields` contracts, typed errors, immutable SQLite storage, canonical snapshot hashing, paging budget/drift checks, deterministic funnel filters, coverage/tier helpers, vector validation with paired-vector surfacing, scoped crowding reads, and category-usage hysteresis.
- Added catalogue ingestion with wrapped untrusted descriptions and a conservative Quartermaster/B2 read façade for documented `/data-fields` GETs.
- Added semantic screener, Rule Lawyer draft/approval surface, deterministic provenance findings, B6 event/command/job-kind entries, and focused regression tests.
- Added the §35.1 adversarial pass as executed tests (`tests/test_b6_adversarial_pass.py`, ten attempts) and its write-up, `docs/backend/B6_ADVERSARIAL_PASS.md`.
- Made §36 acceptance item 1 checkable rather than asserted: audited all 78 of §32's numbered
  cases (52–129) against the suite, wrote the 15 that nothing enforced (53, 63, 67, 68, 96, 97,
  101, 118, 120, 123, 125, 126, 127, 128, 129) in `tests/test_b6_spec_cases.py`, and recorded the
  case → node-id mapping in `docs/backend/B6_SPEC_CASE_MAP.md`, which a test in that same file
  parses so a citation gone stale behind a rename is a red test rather than a comfortable
  sentence. Cancellation (E-27/E-28), `rowcount` compare-and-swap loss, and a
  `PRAGMA foreign_keys` that did not take had been implemented deliberately and tested nowhere.

## Defects found and fixed

1. Valid `vec_*` wrappers were rejected by positional detection; validation now checks the wrapper around the field.
2. The semantic screener deleted its prompt before the model call; the prompt remains available.
3. Slotted Rule Lawyer dataclasses had no `__dict__`; bundle hashing now uses explicit fields.
4. In-memory FieldStore connections lost schema between calls; shared-memory anchoring was added.
5. Slotted scope serialization used `__dict__`; snapshot persistence now serializes scope explicitly.
6. Catalogue ingestion used the wrong untrusted-text wrapper signature; it now uses the repository contract.

## Defects found by the §35.1 adversarial pass

Nine findings, all fixed. Full write-up with evidence and node ids in
[`B6_ADVERSARIAL_PASS.md`](B6_ADVERSARIAL_PASS.md); the pass itself is
`tests/test_b6_adversarial_pass.py` (`49 passed`).

7. **A-1** `fld_snapshot_field` was guarded against UPDATE and DELETE but not INSERT, so a row appended after the pin closed was read back by `all_fields` and reached a shortlist. Added `trg_snapshot_field_immutable_insert` plus a `field_count` cross-check raising the new `SnapshotTampered`.
8. **A-2** `trim(X) = ''` strips only spaces, so a tab passed as a rejection reason (and as a rule-bundle approver). Blankness is now `trim(X, char(32,9,10,11,12,13,160))`, and `_stale_triggers` reinstalls trigger bodies that no longer match the DDL — `CREATE TRIGGER IF NOT EXISTS` would never have delivered the tightened guard to an existing database.
9. **A-3** `Funnel.run` used a supplied `FunnelConfig` verbatim, so a caller could keep a `FROZEN` prereg and still run at any threshold, with the run row attributed to the untouched prereg. Thresholds are now always derived from the stored record and a supplied config is checked against it; new `ThresholdsNotPreregistered`.
10. **A-4** `UNIQUE(snapshot_hash)` reuse ignored completeness, so a budget-exhausted `PARTIAL` sweep inherited a matching `COMPLETE` pin's id and reported `COMPLETE`. Reuse now requires matching status; a colliding pin of different status is stored with a `NULL` `snapshot_hash` and the new `content_hash` column (mirrored on the contract) so replay can still detect row changes.
11. **A-5** A `CacheIntegrityFailure` raised mid-ingest was re-raised without closing the pin, leaving it `RUNNING` for ever — the one status under which A-1's trigger permits an insert. The pin is now closed with its own reason code before the refusal is re-raised.
12. **A-6 / A-7** A transport's or model client's own exception escaped `FieldCatalogue.snapshot` and `Funnel.run` verbatim, carrying a URL with a query string, a cookie and a session token (§19 rule 3, SEC-05/07/18) while the events and stored rows were clean. Both now raise a typed refusal carrying only the original's type — no foreign text, scrubbed or otherwise — built inside the handler and raised outside it, so `__context__` is empty rather than merely suppressed. New `FunnelRunFailed` (`reason_code="RUN_ERROR"`) and a new `FUNNEL_RUN_FAILED` event.
13. **A-8** `scrub` was defeated by `Authorization: Bearer <token>` (its `\S*` consumed `Bearer`) and by dotted JWTs (the length rule never matched across the dots). The keyword rule now takes the rest of the line, `_JWT_SHAPED` matches three dot-joined base64url runs, and `.` is inside the opaque-run class.
14. **A-9** Found by re-reading the A-6/A-7 fix for other instances of its shape. `SemanticScreener._parse` and `RuleLawyer._read` raised their refusal `from failure` on a non-JSON model reply; `str(json.JSONDecodeError)` is only a position, but the object carries `.doc` — the model's entire answer, which quotes the untrusted corpus — so a response body left B6 by attribute (§19 rule 3). Both now build the refusal in the handler and raise it outside with no `from` clause, keeping their reason code (`MALFORMED_RESPONSE`) and type. Pinned by two tests whose assertions walk the chain by attribute, not by rendered traceback.

## Verification

- Expanded B6 contract suite: `tests/test_b6_expanded_contracts.py` `62 passed`.
- §35.1 adversarial pass: `tests/test_b6_adversarial_pass.py` `49 passed`.
- §32 spec-case pack: `tests/test_b6_spec_cases.py` `20 passed` — the residue of the 78 numbered
  cases (52–129) plus the test that parses `docs/backend/B6_SPEC_CASE_MAP.md` and fails on a
  citation that resolves to no real test.
- Focused B6 regression pack (core + expanded + gate + adversarial + spec cases): `344 passed`.
- Full regression: `1326 passed, 5 pre-existing warnings` — the whole-repository count on the day
  B6 shipped. It is `5122 passed, 1 skipped, 5 warnings` measured 2026-09-06, and the gate's floor
  was raised with it.
- `python scripts/b6_review_gate.py` (baselines `62 / 344 / 5122`, `max_warnings=5`): all steps PASS.
  The first two are B6's own packs and have not moved; the third is the full-suite floor described
  above, and it is the same constant in all three review gates —
  `tests/test_doc_code_reconciliation.py` fails if they diverge or if this sentence stops naming the
  number the gates hold.
- `compileall`: passed.
- `git diff --check`: passed.
- No live WorldQuant endpoint was contacted and no credentials or `.env` files were read.

## Remaining risks / unresolved facts

- B6_EXPANDED §1.4 row 1 remains unresolved by platform documentation: whether read-only `/data-fields` GETs must pass through the Quartermaster. The implementation uses the conservative route and records this as open.
- **§5.4 and §32 case 53 contradict each other, and only a human can settle it.** §5.4 fixes the
  `snapshot_hash` material and `description` is not in it; case 53 asks that a changed
  description change the hash. The implementation follows §5.4, so a reworded description
  produces an identical pin hash — it does move the stored `prompt_hash`, so no memoised model
  answer can be reused across a rewording. Adding `description` to the material would move every
  stored `snapshot_hash`/`content_hash`, every determinism baseline, and the
  `UNIQUE(snapshot_hash)` reuse branch that finding A-4 was about, so it was recorded rather
  than done. Full statement: divergence 5 in `docs/backend/B6_SPEC_CASE_MAP.md`.
- `register_b6_handlers` was not wired into a runtime registrar when B6 shipped; this was integration plumbing, not a B6 contract gap, and it is wired now at `core/runtime/wiring.py:595`.
- Catalogue counts, rate limits, crowding-count basis, usage denominators, non-Fundamental caps, and generalized paired-vector correspondence remain unmeasured as specified.
- Residuals from the adversarial pass, stated in full in `B6_ADVERSARIAL_PASS.md`: a row edited straight in the database file is *detected* at startup and not prevented; a tampered pin is caught by a row count, not by rehashing content; an injected fetcher that writes will write (B2's boundary, §3.1); `Path.expanduser()` in `cache_integrity.py` is B6's one environment read; and redaction cannot remove text it has no name for, which is why foreign exception text is dropped rather than cleaned.
- §35.1's "a reviewer who did not write the code" is only partly satisfied — attempts 1, 3, 4 and 5 probe code the reviewer had previously edited, as does A-9's screener surface, and A-6/A-7/A-8/A-9 were fixed by their finder. An independent pass over `core/fields/errors.py` is the recommended follow-up.

## Scope statement

B7 and B8 implementation was not added. No simulations, expressions, performance metrics, promotion, submission, or council logic were introduced.
