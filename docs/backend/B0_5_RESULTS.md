# B0.5 Results — UI Navigation & Density Pass

## Status

**Partially built, and the missing half is asserted rather than described.** `docs/backend/B0_5.md`
§5 names `tests/test_alphaforge_ui_navigation.py` and §6 lists the eighteen rows it should hold. Eight
rows are closed, five are half closed because the other half is missing from the *product* rather than
from the test file, and five are not this file's to close. **39 tests pass** in 2.75s.

The five half-closed rows are the point of this document. Each is asserted as the absence it is — the
density test asserts the empty set, the shell test asserts there is no pinned strip — so the day
somebody fills one in, this file is where the claim gets corrected instead of quietly becoming true.

## What is closed

| Rows | Where |
|---|---|
| **2, 3, 4, 5, 8** — the palette index and ranking, the inert action row, search, the aggregated attention queue, layout persistence | closed with no display required |
| **1, 12**, and the shell halves of **3, 8** — the accelerators, the `g c` prefix, the rendered `BACKEND REQUIRED` row, `navigate` writing layout memory | closed behind a Tk display; those tests **skip** when `tk.Tk()` cannot open rather than letting a headless run report them as checked |

Also closed, and worth naming because each is a failure mode rather than a feature: the palette
survives a provider that cannot answer; the queue never carries a credential fingerprint; one finding
read by two readers is listed once; an unreadable layout file falls back to defaults rather than
crashing, and the fallback is a *copy*, so one instance cannot edit every other; saving creates its
directory, writes atomically and leaves no debris; and every route a palette or queue row names is one
`navigate` accepts.

## The five half-closed rows, as the absences they are

| Row | The absence |
|---|---|
| **6** | A queue item carries the route **and** the entity id, and `part2`'s `Open source` button reads the route only. "Jumps to the correct route with the entity selected" is one subscript short at the call site, not a gap in the data. |
| **7** | The three density tiers exist as constants and **no screen applies them**. Six of §5's eight "Modified" rows promise one (`components`, `part3`–`part7`); none of those modules imports `density`. Asserted below as the empty set. |
| **9, 10, 11** | The breadcrumb is a route path (`EVIDENCE / Submission Board`), not §2.5's entity path, and its segments are a label rather than buttons. The shell has no pinned strip, no per-group collapse, no count badge and no attention dot — though `LayoutState` already persists the first two. |
| **1**, second half | Closing the palette destroys it and **restores focus nowhere**. |
| **3**, navigation rule | §2.1 says an action result "navigates to it, still inert"; the shell navigates **nowhere at all** for a result whose `actionable` is `False`. |

## Not this file's to close

Row **13** (a colour audit over 30 rendered routes), **14** (empty vs unknown vs zero renderings —
the `test_alphaforge_ui_part*.py` modules carry these), **15** (no copy affordance exists yet),
**16** (keyboard traversal), **17** (§43's twenty-five criteria, also in the `part*` modules) and
**18** (a suite floor a full run reports, not an assertion).

## Three smaller gaps found while testing

- **`STATE_COLORS` has no entry for any of the four severity words.** `gui/alphaforge_ui/attention.py:9`
  ranks the queue by `FATAL` / `SEVERE` / `ELEVATED` / `ROUTINE`, and
  `gui/alphaforge_ui/components.py:21` has none of them, so all four badges fall through
  `.get(..., PALETTE["muted"])` and a `FATAL` row is grey. The ranking is correct; only the colour is
  missing. A related bug is already fixed and commented in `attention.py:13` — `BLOCKED` and `FAILED`
  once read as `SEVERE` and everything else as `ELEVATED`, which sorted a severe row *below* an
  elevated one on the one screen whose whole job is ranking. `UNKNOWN` maps to `ELEVATED`, not
  `ROUTINE`: an unread state is not a quiet one.
- **The shell builds its palette with no knowledge root.** `PaletteIndex.__init__` takes
  `knowledge_root` and `gui/alphaforge_ui/shell.py:73` calls `PaletteIndex(self.provider, ROUTES)`, so
  knowledge entries are indexable in principle and absent from the live palette in practice.
- **`SmartSearchEngine` matches whole tokens only**, so a word inside another word is not found. That
  is a deliberate ranking choice, asserted in
  `test_row4_search_matches_whole_tokens_so_a_word_inside_one_is_not_found`, and it is recorded here
  because it reads as a bug from the outside.

## The seam B8 implements against

§9's judgement, and the reason it is in this document rather than only in a docstring:
**`EntityIndex`, a one-method `Protocol` returning a `Sequence[PaletteEntry]`**, is the seam.
`PaletteIndex.entities()` is its fixture implementation, and `PaletteEntry` — category, key, label,
route, detail, state, actionable — is the whole contract. It is deliberately **not**
`@runtime_checkable`, so conformance is a test rather than an `isinstance` check; that test is
`test_the_entity_index_seam_is_one_method_over_palette_entries`.

## Verification

`python3 -m pytest -q tests/test_alphaforge_ui_navigation.py` → **39 passed** in 2.75s, with a display
available, so nothing skipped on this run. Where `tk.Tk()` cannot open, the Tk-backed tests skip rather
than report themselves as checked. No live WorldQuant endpoint, credential file or `.env` is touched.
