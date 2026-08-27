# B6 Results — Field Funnel & Scouts

## Implemented

- Added `core.fields` contracts, typed errors, immutable SQLite storage, canonical snapshot hashing, paging budget/drift checks, deterministic funnel filters, coverage/tier helpers, vector validation with paired-vector surfacing, scoped crowding reads, and category-usage hysteresis.
- Added catalogue ingestion with wrapped untrusted descriptions and a conservative Quartermaster/B2 read façade for documented `/data-fields` GETs.
- Added semantic screener, Rule Lawyer draft/approval surface, deterministic provenance findings, B6 event/command/job-kind entries, and focused regression tests.

## Defects found and fixed

1. Valid `vec_*` wrappers were rejected by positional detection; validation now checks the wrapper around the field.
2. The semantic screener deleted its prompt before the model call; the prompt remains available.
3. Slotted Rule Lawyer dataclasses had no `__dict__`; bundle hashing now uses explicit fields.
4. In-memory FieldStore connections lost schema between calls; shared-memory anchoring was added.
5. Slotted scope serialization used `__dict__`; snapshot persistence now serializes scope explicitly.
6. Catalogue ingestion used the wrong untrusted-text wrapper signature; it now uses the repository contract.

## Verification

- Focused B6 tests: 8 passed.
- B3/B4/B5 seam tests: 52 passed.
- Full regression: 908 passed, 5 pre-existing warnings.
- `compileall`: passed.
- `git diff --check`: passed.
- No live WorldQuant endpoint was contacted and no credentials or `.env` files were read.

## Remaining risks / unresolved facts

- B6_EXPANDED §1.4 row 1 remains unresolved by platform documentation: whether read-only `/data-fields` GETs must pass through the Quartermaster. The implementation uses the conservative route and records this as open.
- The complete expanded 129-test contract is not present in this checkout; the delivered funnel orchestration is a minimal deterministic baseline and does not claim the full expanded acceptance suite.
- Catalogue counts, rate limits, crowding-count basis, usage denominators, non-Fundamental caps, and generalized paired-vector correspondence remain unmeasured as specified.

## Scope statement

B7 and B8 implementation was not added. No simulations, expressions, performance metrics, promotion, submission, or council logic were introduced.
