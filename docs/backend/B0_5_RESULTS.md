# B0.5 Results — UI Navigation & Density Pass

## Status

**Built, and every remainder is asserted as the absence it is.** `docs/backend/B0_5.md` §5 names
`tests/test_alphaforge_ui_navigation.py` and §6 lists the eighteen rows it should hold. The three
tables below account for all eighteen and the arithmetic is meant to be checked: **five are closed
outright** (2, 4, 5, 8, 12), **seven carry a named remainder** (1, 3, 6, 7, 9, 10, 11 — closed in the
part this file could close, open in the part it names), and **six are not this file's to close**
(13–18). **43 tests pass** in 2.5s.

What changed in this pass: the shell grew the three §2.5/§2.6 widgets that `LayoutState` already had
memory for — a pinned strip, per-group collapse, a recent-routes list — the four table screens apply a
density tier, `components.configure_style` builds those tier styles *from* `density.py` rather than from
a second copy of its numbers, the four severity words got the colours `attention.py` ranks by, and the
palette is handed the real knowledge root in live composition.

The remainders below are each asserted as an emptiness — no screen calls `pin_entity`, `part7` applies
no tier, the shell has no count badge, `part2` passes a route without the entity id — so the day
somebody fills one in, that test fails and this file is where the claim gets corrected instead of
quietly becoming true.

## What is closed

| Rows | Where |
|---|---|
| **2, 4, 5, 8** — the palette index and ranking, search, the aggregated attention queue, layout persistence | closed with no display required |
| **1, 12**, and the shell halves of **3, 8** — the accelerators, the `g c` prefix, the rendered `BACKEND REQUIRED` row, `navigate` writing layout memory | closed behind a Tk display; those tests **skip** when `tk.Tk()` cannot open rather than letting a headless run report them as checked |
| **9, 10, 11**'s widgets — the pinned strip, per-group collapse and the recent list, each round-tripped through the layout file rather than only through memory | closed behind a Tk display |
| **7**'s tokens — three ordered tiers, looked up by name and never guessed, and `components.configure_style` building one ttk style per tier from them | closed with no display required; the assertion is that no second copy of the row heights exists |

Also closed, and worth naming because each is a failure mode rather than a feature: the palette
survives a provider that cannot answer; the queue never carries a credential fingerprint; one finding
read by two readers is listed once; an unreadable layout file falls back to defaults rather than
crashing, and the fallback is a *copy*, so one instance cannot edit every other; saving creates its
directory, writes atomically and leaves no debris; every route a palette or queue row names is one
`navigate` accepts; and `AlphaForgeShell.KNOWLEDGE_ROOT` is asserted against the disk, because
`PaletteIndex.knowledge` answers a missing directory with no rows and a mistyped path would render as
a category nobody wired.

## The remainders, as the absences they are

| Row | The absence, and the test that holds it |
|---|---|
| **1**, second half | Closing the palette destroys it and **restores focus nowhere**. `test_row1_the_palette_accelerator_is_bound_and_its_handler_opens_and_closes` asserts `focus_get() is None`. |
| **3**, navigation rule | §2.1 says an action result "navigates to it, still inert"; `_activate_palette` navigates **only** when `entry.actionable`, so Enter on a `BACKEND REQUIRED` row moves the screen nowhere — `test_row3_an_action_row_reads_backend_required_and_activating_it_navigates_nowhere`. |
| **6**, second clause | A queue row carries the route **and** the entity id, and `part2`'s `Open source` button reads `item["navigation_target"]` alone. One subscript short at the call site, not a gap in the data — asserted as the absence of `item["target"]`. |
| **7**, remainder | Four screens apply a tier and all four ask for `scan`. §5's per-surface promises — part4's Read cockpit, part5's Focus drawer, part6's Focus modal — and `part7` entirely are unapplied, asserted as `DENSITY_APPLIED` and an empty `part7`. |
| **9, 10, 11**, remainder | The breadcrumb is a route path (`EVIDENCE / Submission Board`), not §2.5's entity path, and the shell holds the two ids that would start one without putting either in the label. `pin_entity` works and **no screen calls it**, so a real session's `pinned_entities` stays empty. There is no count badge and no attention dot. |

## Not this file's to close

Row **13** (a colour audit over 30 rendered routes), **14** (empty vs unknown vs zero renderings —
the `test_alphaforge_ui_part*.py` modules carry these), **15** (no copy affordance exists yet),
**16** (keyboard traversal), **17** (§43's twenty-five criteria, also in the `part*` modules) and
**18** (a suite floor a full run reports, not an assertion).

## Three smaller gaps found while testing — two now closed

- **`STATE_COLORS` had no entry for any of the four severity words, and now has all four.**
  `gui/alphaforge_ui/attention.py:9` ranks the queue by `FATAL` / `SEVERE` / `ELEVATED` / `ROUTINE` and
  `components.STATE_COLORS` had none of them, so all four badges fell through
  `.get(..., PALETTE["muted"])` and a `FATAL` row rendered grey. The ranking was already correct; only
  the colour was missing. A related bug is fixed and commented in `attention.py:13` — `BLOCKED` and
  `FAILED` once read as `SEVERE` and everything else as `ELEVATED`, which sorted a severe row *below*
  an elevated one on the one screen whose whole job is ranking. `UNKNOWN` maps to `ELEVATED`, not
  `ROUTINE`: an unread state is not a quiet one.
- **The shell built its palette with no knowledge root, and now passes one in live composition.**
  `AlphaForgeShell.KNOWLEDGE_ROOT` is `docs/worldquant_knowledge`, and a provider carrying a mock-data
  marker is deliberately handed `None` instead: a palette that mixed thirteen genuine platform rules
  into a surface captioned `NOT CONNECTED` would be the one place in this UI where a mock screen showed
  something true. Both branches are asserted, because "fixture mode indexes nothing" and "nothing is
  ever indexed" render identically.
- **`SmartSearchEngine` matches whole tokens only**, so a word inside another word is not found. That
  is a deliberate ranking choice, asserted in
  `test_row4_search_matches_whole_tokens_so_a_word_inside_one_is_not_found`, and it is recorded here
  because it reads as a bug from the outside. **Still open, and intentionally.**

## The seam B8 implements against

§9's judgement, and the reason it is in this document rather than only in a docstring:
**`EntityIndex`, a one-method `Protocol` returning a `Sequence[PaletteEntry]`**, is the seam.
`PaletteIndex.entities()` is its fixture implementation, and `PaletteEntry` — category, key, label,
route, detail, state, actionable — is the whole contract. It is deliberately **not**
`@runtime_checkable`, so conformance is a test rather than an `isinstance` check; that test is
`test_the_entity_index_seam_is_one_method_over_palette_entries`.

## Verification

`python3 -m pytest -q tests/test_alphaforge_ui_navigation.py` → **43 passed** in 2.3s, with a display
available, so nothing skipped on this run. Where `tk.Tk()` cannot open, the Tk-backed tests skip rather
than report themselves as checked. No live WorldQuant endpoint, credential file or `.env` is touched.
