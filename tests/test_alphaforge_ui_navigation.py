"""B0.5 — command palette, global search, density tiers, attention queue, layout memory.

`docs/backend/B0_5.md` §5 names this file and §6 lists the eighteen rows it should hold. Where each
one stands, because the count is the part a reader most needs and least gets:

* Closed here with no display: **2, 4, 5, 8** — the palette index and ranking, search, the aggregated
  queue, and layout persistence — plus **7**'s tokens, three ordered tiers that
  `components.configure_style` turns into one ttk style each, asserted as the absence of a second copy
  of their row heights.
* Closed here behind a Tk display: **1, 12** and the shell halves of **3, 8** — the accelerators,
  the `g c` prefix, the rendered `BACKEND REQUIRED` row, and `navigate` writing layout memory — plus
  **9, 10, 11**'s three widgets: the pinned strip, per-group collapse and the recent-routes list, each
  round-tripped through the layout file rather than only through memory. Those tests skip when
  `tk.Tk()` cannot open, rather than letting a headless run report them as checked.
* Carrying a remainder, because the missing part is missing from the product rather than from this
  file: **1**'s second half, **3**'s navigation rule, **6**, **7** and **9, 10, 11** — see below.
* Not this file's to close: **13** (a colour audit over 30 rendered routes), **14** (empty vs unknown
  vs zero renderings, which the `test_alphaforge_ui_part*.py` modules carry), **15** (no copy
  affordance exists yet), **16** (keyboard traversal), **17** (the twenty-five §43 criteria, also in
  the `part*` modules) and **18** (a suite floor a full run reports, not an assertion).

The five remainders, stated as the absences they are:

* Row 6 — a queue item carries the route and the entity id, and `part2`'s `Open source` button reads
  the route only, so "jumps to the correct route with the entity selected" is one subscript short at
  the call site, not a gap in the data.
* Row 7 — four screens apply a tier and every one of them asks for `scan`. §5's per-surface promises
  (part4's Read cockpit, part5's Focus drawer, part6's Focus modal) and `part7` entirely are
  unapplied, asserted below as `DENSITY_APPLIED` and an empty `part7`, so the day one lands this file
  is where the claim gets corrected.
* Rows 9–11 — the breadcrumb is a route path (`EVIDENCE / Submission Board`), not §2.5's entity
  path, and its segments are a label rather than buttons; **no screen calls `pin_entity`**, so a real
  session's `pinned_entities` stays empty however long it runs; there is no count badge and no
  attention dot.
* Row 1's second half — closing the palette destroys it and restores focus nowhere.
* Row 3's navigation rule — §2.1 says an action result "navigates to it, still inert"; the shell
  navigates nowhere at all for a result whose `actionable` is `False`.

§9's judgement, reported because B8 must implement against it: **`EntityIndex`, a one-method
`Protocol` returning a `Sequence[PaletteEntry]`**, is the seam. `PaletteIndex.entities()` is its
fixture implementation, and `PaletteEntry` — category, key, label, route, detail, state, actionable
— is the whole contract. It is not `@runtime_checkable`, so conformance is a test rather than an
`isinstance`, which is what `test_the_entity_index_seam_is_one_method_over_palette_entries` is.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from generation_two.gui.alphaforge_ui import attention as attention_module
from generation_two.gui.alphaforge_ui.attention import (
    JUDGE_SEVERITY,
    SEVERITY_ORDER,
    AttentionItem,
    aggregate_attention,
)
from generation_two.gui.alphaforge_ui.density import DENSITIES, FOCUS, READ, SCAN, Density, density
from generation_two.gui.alphaforge_ui.fixtures import FixtureReadModelProvider
from generation_two.gui.alphaforge_ui.layout_state import DEFAULT_LAYOUT, LayoutState
from generation_two.gui.alphaforge_ui.palette import EntityIndex, PaletteEntry, PaletteIndex, match
from generation_two.gui.alphaforge_ui.provider_adapter import LiveReadModelProvider
from generation_two.gui.alphaforge_ui.search import GlobalSearch
from generation_two.gui.alphaforge_ui.shell import ROUTES

#: Every key `AlphaForgeShell.navigate` accepts. A palette or attention row pointing anywhere else
#: raises `KeyError` on Enter, so "the route exists" is asserted for every generated row below.
ROUTE_KEYS = {route.key for route in ROUTES}

@pytest.fixture()
def knowledge_root(tmp_path: Path) -> Path:
    """A knowledge tree with one nested topic and one file the index must ignore."""
    root = tmp_path / "worldquant_knowledge"
    (root / "platform").mkdir(parents=True)
    (root / "multisim_limits.md").write_text("Ten parents, eight children.", encoding="utf-8")
    (root / "platform" / "is_ladder.md").write_text("Nine rungs.", encoding="utf-8")
    (root / "notes.txt").write_text("not markdown, not indexed", encoding="utf-8")
    return root


@pytest.fixture()
def index(knowledge_root: Path) -> PaletteIndex:
    return PaletteIndex(FixtureReadModelProvider(), ROUTES, knowledge_root=knowledge_root)


def test_row2_the_palette_indexes_routes_entities_actions_and_knowledge(
    index: PaletteIndex, knowledge_root: Path
) -> None:
    """§6 row 2's precondition: all four categories are in one index, and each row can be opened.

    "Can be opened" is the assertion that matters and the one a category count would miss:
    `navigate` raises `KeyError` on an unknown key, so a palette row whose `route` is not a
    registered route is a crash on Enter rather than a missing result. Knowledge rows are checked
    for the nested topic too, because `rglob` is what makes a topic in a subdirectory reachable and
    the relative path is the only thing distinguishing two topics with the same file name.
    """
    assert len(index.route_entries()) == len(ROUTES) == 30
    assert {entry.category for entry in index.entries()} == {"ROUTES", "ENTITIES", "ACTIONS", "KNOWLEDGE"}
    assert {entry.route for entry in index.entries()} <= ROUTE_KEYS

    entities = {entry.key: entry for entry in index.entities()}
    assert set(entities) == {"program-fixture", "hyp-fixture", "hyp-paused"}
    assert entities["program-fixture"].route == "programs"
    assert entities["hyp-paused"].route == "hypothesis_workspaces"
    # §2.1: "an entity result shows its state badge inline, so the list itself is informative".
    assert {entry.state for entry in index.entities()} == {"DRAFT", "RUNNING", "PAUSED"}

    knowledge = {entry.detail for entry in index.knowledge()}
    assert knowledge == {"multisim_limits.md", str(Path("platform") / "is_ladder.md")}
    assert all(entry.route == "worldquant_rules" for entry in index.knowledge())
    assert not [entry for entry in index.knowledge() if entry.key.endswith(".txt")]
    assert PaletteIndex(FixtureReadModelProvider(), ROUTES).knowledge() == (), (
        "no root, no topics: a caller that supplies none gets an empty KNOWLEDGE category rather "
        "than a guessed directory"
    )


def test_row2_the_knowledge_root_the_shell_ships_is_a_directory_that_exists() -> None:
    """`AlphaForgeShell.KNOWLEDGE_ROOT`, checked against the disk, because a typo is silent.

    `PaletteIndex.knowledge` answers a missing directory with no rows — correct, since a palette must
    not crash over a checkout that trimmed `docs/` — which means a wrong path renders as a KNOWLEDGE
    category nobody wired rather than as an error. The constant is therefore asserted to name a real
    directory with real topics in it, and the previous value (`generation_two/worldquant_knowledge`,
    which does not exist) is named so this test explains what it caught.
    """
    from generation_two.gui.alphaforge_ui.shell import AlphaForgeShell

    root = AlphaForgeShell.KNOWLEDGE_ROOT
    assert root.is_dir(), f"{root} is not a directory; KNOWLEDGE would be silently empty"
    assert root.parents[0].name == "docs" and root.name == "worldquant_knowledge"
    entries = PaletteIndex(FixtureReadModelProvider(), ROUTES, root).knowledge()
    assert len(entries) >= 10 and all(entry.route == "worldquant_rules" for entry in entries)


def test_row2_typing_the_name_of_each_kind_of_thing_puts_that_thing_first(index: PaletteIndex) -> None:
    """§6 row 2: a route, an entity, an action and a knowledge topic, each found by typing its name.

    The first hit is asserted, not membership, because a palette that lists the right answer fourth
    is a palette you still navigate by hand. Enter takes the top row when the list has not been
    moved (`_activate_palette` falls back to index 0), so first place is the behaviour being used.
    """
    entries = index.entries()
    for query, category, key in (
        ("quartermaster", "ROUTES", "quartermaster"),
        ("submission board", "ROUTES", "submission_board"),
        ("hyp-paused", "ENTITIES", "hyp-paused"),
        ("usa signal discovery", "ENTITIES", "program-fixture"),
        ("authorize sweep", "ACTIONS", "AUTHORIZE_SWEEP"),
        ("multisim limits", "KNOWLEDGE", "multisim_limits.md"),
        ("is ladder", "KNOWLEDGE", "is_ladder.md"),
    ):
        first = match(entries, query)[0]
        assert first.category == category, f"{query!r} ranked {first.category} first"
        assert first.key.endswith(key), f"{query!r} ranked {first.key} first"


def test_row3_an_action_result_says_backend_required_and_is_never_actionable(index: PaletteIndex) -> None:
    """§6 row 3 and §7's "every inert control still shows BACKEND REQUIRED".

    Both halves are on the entry itself: the words the row renders, and the flag the shell reads
    before it navigates. `APPROVE_FINAL_SUBMISSION` is in the list on purpose — it is the one action
    a reader might expect to submit something, and B8 §36 item 20 requires it to produce a human
    checklist and nothing else, so a palette that ever marked it actionable would be the shortest
    path from a keystroke to a submission.
    """
    actions = index.actions()
    assert {entry.key for entry in actions} == {
        "START_RESEARCH", "PAUSE_HYPOTHESIS", "AUTHORIZE_SWEEP", "APPROVE_FINAL_SUBMISSION",
    }
    assert all(entry.detail == "BACKEND REQUIRED" for entry in actions)
    assert not any(entry.actionable for entry in actions)
    assert all(entry.actionable for entry in index.entries() if entry.category != "ACTIONS")
    assert next(entry for entry in actions if entry.key == "APPROVE_FINAL_SUBMISSION").route == (
        "submission_board"
    )


def test_the_match_is_deterministic_bounded_and_answers_a_miss_with_nothing(index: PaletteIndex) -> None:
    """One ranking, one order, and no filler when nothing matches.

    Determinism is asserted because the tie-break is what makes a palette usable: `match` sorts on
    (-score, label, key), so two entries scoring the same come back in the same order every keypress
    and the row under the cursor does not move as the list is rebuilt. The empty query is the list
    the palette opens with, and a query nothing matches returns nothing rather than the closest
    thing to it — a palette that always offers a row teaches you to press Enter without reading.
    """
    entries = index.entries()
    assert match(entries, "council") == match(entries, "council")
    assert match(entries, "  COUNCIL  ") == match(entries, "council"), "trimmed and case-folded"
    assert len(match(entries, "", limit=7)) == 7
    assert match(entries, "", limit=7) == entries[:7], "no query, index order"
    assert len(match(entries, "e", limit=4)) <= 4
    assert match(entries, "zzzqqqxxx") == ()


def test_the_palette_survives_a_provider_that_cannot_answer(knowledge_root: Path) -> None:
    """An empty or unavailable store costs the entity rows, not the palette.

    This is the live case, not a hypothetical: `LiveReadModelProvider` is built over a B8 store that
    may hold no programs at all, and `RealReadModelProvider.control_tower` raises when its delegate
    is unavailable. Routes, actions and knowledge come from the registry and the filesystem, so they
    are still there, and the palette stays the way to reach a screen that can explain the emptiness.
    """

    class Unavailable:
        def control_tower(self):
            raise RuntimeError("no delegate")

    index = PaletteIndex(Unavailable(), ROUTES, knowledge_root=knowledge_root)
    assert index.entities() == ()
    assert len(index.entries()) == len(ROUTES) + 4 + 2
    assert match(index.entries(), "quartermaster")[0].key == "quartermaster"


def test_the_entity_index_seam_is_one_method_over_palette_entries() -> None:
    """§9's judgement, asserted rather than described: the seam B8 implements is `entities()`.

    Two properties are what make it a seam. A class with that one method — no provider, no DTO, no
    fixture import — feeds `match` directly, so B8 can hand the palette thousands of real entities
    without the palette learning where they came from. And the return type is a `Sequence`, not the
    concrete tuple `PaletteIndex` happens to build, so a read model that returns a list conforms.

    The limitation is asserted too: `EntityIndex` is a plain `Protocol`, so `isinstance` refuses to
    check it. A B8 index is verified by a test like this one, never at runtime.
    """

    class B8Index:
        """What B8 substitutes: entity rows off a read model, in the palette's own shape."""

        def entities(self) -> list[PaletteEntry]:
            return [
                PaletteEntry("ENTITIES", "candidate-007", "value composite", "results",
                             detail="H1 -> round 2", state="EVIDENCE_READY"),
                PaletteEntry("ENTITIES", "hyp-b8-1", "momentum and illiquidity", "hypothesis_workspaces",
                             detail="alpha-q3", state="RUNNING"),
            ]

    rows = B8Index().entities()
    assert isinstance(rows, list) and all(isinstance(row, PaletteEntry) for row in rows)
    assert {row.route for row in rows} <= ROUTE_KEYS
    assert match(rows, "candidate-007")[0].key == "candidate-007"
    assert match(list(PaletteIndex(FixtureReadModelProvider(), ROUTES).entities()), "hyp-paused")
    with pytest.raises(TypeError, match="runtime_checkable"):
        isinstance(B8Index(), EntityIndex)


#: The corpus for the search rows. Two hypotheses, a candidate and a route, with the parent context
#: §2.2 asks results to show ("H1 -> round 2 -> candidate 7") in the field the index carries it in.
SEARCH_ENTRIES = (
    PaletteEntry("ENTITIES", "hyp-001", "momentum and illiquidity interaction", "hypothesis_workspaces",
                 detail="alpha-q3 -> H1 -> round 2", state="RUNNING"),
    PaletteEntry("ENTITIES", "hyp-002", "momentum×illiquidity as one token", "hypothesis_workspaces",
                 detail="alpha-q3 -> H2", state="PAUSED"),
    PaletteEntry("ENTITIES", "candidate-007", "value composite", "results",
                 detail="H1 -> round 2 -> candidate 7", state="EVIDENCE_READY"),
    PaletteEntry("ROUTES", "queue", "Queue", "queue", detail="SIMULATIONS"),
)


def test_row4_search_finds_a_hypothesis_by_text_and_a_candidate_by_id_with_parent_context() -> None:
    """§6 row 4, all three clauses: found by text, found by id, and the context comes back with it.

    Parent context is `entry.detail`, which is the only place the index carries a path — so search
    reports the context the index was built with and never assembles one of its own. That matters
    for B8: an index whose `detail` is a reason string will show a reason where §2.2 asks for
    `H1 -> round 2 -> candidate 7`, and the fix belongs in the index, not here.
    """
    search = GlobalSearch(SEARCH_ENTRIES)

    by_text = search.search("momentum")
    assert [hit.entry.key for hit in by_text] == ["hyp-001"]
    assert by_text[0].parent_context == "alpha-q3 -> H1 -> round 2"
    assert by_text[0].score > 0.0, "the adapter drops every zero-scoring row, so a hit is a match"

    by_id = search.search("candidate-007")
    assert [hit.entry.key for hit in by_id] == ["candidate-007"]
    assert by_id[0].parent_context == "H1 -> round 2 -> candidate 7"
    assert by_id[0].entry.state == "EVIDENCE_READY", "the type/state badge travels with the result"

    ranked = search.search("round")
    assert [hit.entry.key for hit in ranked] == ["candidate-007", "hyp-001"], "best score first"
    assert search.search("zzzqqqxxx") == ()
    assert len(search.search("queue", limit=1)) == 1


def test_row4_search_matches_whole_tokens_so_a_word_inside_one_is_not_found() -> None:
    """The property of the engine §2.2 requires, stated so nobody debugs it twice.

    `SmartSearchEngine` indexes `set(searchable.split())` and scores whole tokens, so `illiquidity`
    finds the hypothesis that has it as a word and not the one whose expression reads
    `momentum×illiquidity`. §2.2 is explicit that this engine is to be reused rather than a second
    search subsystem added, so this is a bound on what search can answer, not a defect to fix here:
    an expression is one token, and expressions are searched by the words around them.
    """
    search = GlobalSearch(SEARCH_ENTRIES)
    assert [hit.entry.key for hit in search.search("illiquidity")] == ["hyp-001"]
    assert "hyp-002" not in {hit.entry.key for hit in search.search("illiquidity")}
    assert [hit.entry.key for hit in search.search("momentum×illiquidity")] == ["hyp-002"]


def test_row4_search_over_the_live_palette_index_finds_what_the_index_holds() -> None:
    """Search and palette read one corpus, so B8's entity index feeds both.

    `GlobalSearch` takes `PaletteEntry` rows, which is why §9's seam covers this row too: whatever
    `entities()` returns is searchable without a second adapter. The queries below are a program by
    a word in its name and a hypothesis by its id, over the fixture index the shell builds.
    """
    search = GlobalSearch(PaletteIndex(FixtureReadModelProvider(), ROUTES).entries())
    assert search.search("signal")[0].entry.key == "program-fixture"
    assert search.search("hyp-paused")[0].entry.key == "hyp-paused"
    assert search.search("quartermaster")[0].entry.category == "ROUTES"
    assert all(hit.entry.route in ROUTE_KEYS for hit in search.search("fixture", limit=20))


#: The six findings `FixtureReadModelProvider.attention()` reports, by the sentence each one shows.
#: Listed because the queue is the one screen whose job is to be complete: a row that arrives and
#: does not appear is work a human was never told about, which is worse than an empty list.
FIXTURE_FINDINGS = {
    "Candidate fixture is ready for review",
    "Fixture council has unresolved disagreement",
    "Review paused hypothesis",
    "Budget reconciliation required",
    "Provider action is blocked",
    "External simulation state requires reconciliation",
}


def test_rows5and6_the_queue_aggregates_every_source_and_ranks_in_severity_order() -> None:
    """§6 row 5: four or more sources, severity-ordered — and every finding still in the list.

    The count is asserted as an arithmetic sum rather than a number, because the sum is the claim:
    six `attention_items` rows, the council's review flag, the unbound submission approval, the two
    gateways that are not healthy, and three failure rows. Thirteen. The same six rows reach this
    function twice — `control_tower().attention_items` and the compatibility `attention()` method are
    one list in this provider — and are listed once, which is what `deduplication_key` is for.

    Ordering is asserted as "every word is one of the four that rank", not just "sorted": a word
    outside the vocabulary sorts by `SEVERITY_ORDER.get(word, 3)`, so an untranslated `CRITICAL`
    lands at the bottom of the queue and the sort still looks monotonic. `Budget reconciliation
    required` is the `CRITICAL` fixture row, and it is asserted to be in the top tier by name.
    """
    items = aggregate_attention(FixtureReadModelProvider())
    assert len(items) == 6 + 1 + 1 + 2 + 3
    assert len({item.source for item in items}) >= 4
    assert {item.source for item in items} == {
        "hypothesis", "council", "submission", "provider", "failure",
    }
    assert FIXTURE_FINDINGS <= {item.title for item in items}
    assert all(item.severity in SEVERITY_ORDER for item in items), "no untranslated badge word"
    ranks = [SEVERITY_ORDER[item.severity] for item in items]
    assert ranks == sorted(ranks)
    assert "Budget reconciliation required" in {
        item.title for item in items if item.severity == "SEVERE"
    }


def test_row6_every_queue_row_names_a_real_route_and_the_thing_to_select() -> None:
    """§6 row 6, whose two clauses are in two different states.

    "Jumps to the correct route" is closed: each row carries a key `navigate` accepts, and `part2`'s
    attention panel wires an `Open source` button to it. "With the entity selected" is not — the row
    carries the entity id and the button passes the route alone, asserted here as the absence of the
    one subscript that would use it, so this test is what fails the day somebody adds selection.

    The two rows without an entity id are named rather than counted, because they are the findings
    genuinely about no single entity: the council's review flag and the unbound submission approval
    are properties of a screen. Every row lifted from a *list* has one, which is what makes it
    selectable at all once the call site reads it.
    """
    items = aggregate_attention(FixtureReadModelProvider())
    assert {item.route for item in items} <= ROUTE_KEYS, "a queue row that crashes navigate()"
    without_entity = {item.title for item in items if not item.entity_id}
    assert without_entity == {
        "Council review required", "Submission candidate awaits human approval",
    }
    assert len(items) - len(without_entity) == 11
    assert all(item.state for item in items), "§2.4 wants a state badge on every row"

    panel = (Path(attention_module.__file__).parent / "part2.py").read_text(encoding="utf-8")
    assert 'item["navigation_target"]' in panel, "the queue's Open source button navigates"
    assert 'item["target"]' not in panel, "nothing selects the entity — row 6's second clause"


def test_rows5and6_one_finding_read_by_two_readers_is_listed_once() -> None:
    """The queue counts findings, not reads of findings.

    `FixtureReadModelProvider` hands the *same list* to `control_tower().attention_items` and to the
    compatibility `attention()` method, and `aggregate_attention` reads both. The two reads label the
    source differently — `hypothesis` for the first, the row's own `category` for the second — so an
    identity built from the source cannot see the duplicate; `deduplication_key` is what does.
    Asserted per title rather than in aggregate so a failure names the finding that doubled.
    """
    items = aggregate_attention(FixtureReadModelProvider())
    titles = [item.title for item in items]
    assert sorted(titles) == sorted(set(titles)), "a finding listed twice"
    for finding in FIXTURE_FINDINGS:
        assert titles.count(finding) == 1, f"{finding!r} appears {titles.count(finding)} times"


def test_row5_every_badge_word_either_ranks_or_is_translated_into_one_that_ranks() -> None:
    """§2.4 ranks four words; the providers emit at least nine. The table is the join.

    Two directions are asserted. Every *value* in the table is one of the four `SEVERITY_ORDER`
    knows, so no translation can produce a word that then fails to sort. And a word in no table at
    all becomes `ELEVATED`, not `ROUTINE` — asserted through the public function with a one-row
    provider, because the default is the whole reason an unread severity cannot hide at the bottom of
    the queue. `UNKNOWN -> ELEVATED` is called out for the same reason: an unread state is not calm.
    """
    assert set(JUDGE_SEVERITY.values()) <= set(SEVERITY_ORDER)
    assert {"CRITICAL", "BLOCKED", "WARNING", "INFO", "NOTICE", "UNKNOWN"} <= set(JUDGE_SEVERITY)
    assert JUDGE_SEVERITY["CRITICAL"] == JUDGE_SEVERITY["BLOCKED"] == "SEVERE"
    assert JUDGE_SEVERITY["UNKNOWN"] == "ELEVATED"

    class OneRow:
        def attention(self):
            return [{"severity": "SPICY", "label": "Word in no vocabulary", "state": "ODD"}]

    unranked = aggregate_attention(OneRow())
    assert [item.severity for item in unranked] == ["ELEVATED"]
    assert unranked[0].route == "control_tower", "a row with no target still opens a screen"


def test_row5_the_queue_never_carries_a_credential_fingerprint() -> None:
    """I7 on the one screen that aggregates provider rows.

    `provider_health().providers` rows carry a `credential_fingerprint`, and the gateway rows are
    exactly the ones the queue lifts — so this is the surface where a fingerprint would leak by
    accident rather than by decision. The needles are read off the DTO instead of being hard-coded,
    so a new fixture gateway is covered the day it is added. Every field of the item is searched,
    not just the title: `state` and `entity_id` are rendered too. Each fingerprint is checked whole
    and then by its hex word, because a leak split across a label and a value is still a leak — and
    by the hex word *only*, since `SESSION 7B2D10` prefixes its digest with a word that also appears
    in the honest gateway sentence `NO LIVE SESSION`.
    """
    provider = FixtureReadModelProvider()
    fingerprints = {
        str(row.get("credential_fingerprint", "")) for row in provider.provider_health().providers
    }
    fingerprints = {value for value in fingerprints if value}
    assert fingerprints, "the fixture must carry fingerprints for this test to mean anything"
    digests = {word for value in fingerprints for word in re.findall(r"\b[0-9A-Fa-f]{6,}\b", value)}
    assert digests, "no digest found to search for"

    rendered = " | ".join(
        f"{item.severity} {item.source} {item.title} {item.route} {item.entity_id} {item.state}"
        for item in aggregate_attention(provider)
    )
    for needle in fingerprints | digests:
        assert needle not in rendered, f"{needle!r} reached the queue"


def test_row5_a_provider_that_answers_nothing_yields_an_empty_queue_and_no_exception() -> None:
    """An empty queue is a claim about the store, and a crash is not one.

    Three shapes, because all three reach this function in the running app: an object with none of
    the methods (the first frame of a UI built before a provider is attached), a provider whose every
    method raises (an unavailable B8 store), and a provider that answers with empty lists (a real,
    healthy, idle store). The last is the one that matters — it is the only one of the three whose
    empty queue means "nothing needs you", and none of them may substitute a finding for silence.
    """
    assert aggregate_attention(object()) == ()

    class Broken:
        def control_tower(self): raise RuntimeError("unavailable")
        def attention(self): raise RuntimeError("unavailable")
        def council(self, trial_id: str = ""): raise RuntimeError("unavailable")
        def submission_board(self, candidate_id: str = ""): raise RuntimeError("unavailable")
        def provider_health(self): raise RuntimeError("unavailable")
        def failure_intelligence(self): raise RuntimeError("unavailable")

    assert aggregate_attention(Broken()) == ()

    class Idle:
        def attention(self): return []
        def provider_health(self): return type("DTO", (), {"providers": []})()

    assert aggregate_attention(Idle()) == ()


def test_row5_aggregating_over_the_live_adapter_neither_loses_nor_repeats_a_finding() -> None:
    """The queue is idempotent under a second pass, which the shell performs on every provider.

    `AlphaForgeShell` calls `aggregate_attention(self.provider)`, and with a live session that
    provider is `LiveReadModelProvider`, whose own `attention()` has already aggregated. So the
    function runs over its own output one hop later and must return the same queue rather than a
    longer one. Equality of the whole tuple is asserted, not just the length: severity, source,
    title, route, entity and state all have to survive the round trip, because the second pass is
    what the human actually reads. This exact assertion caught the adapter emitting a source word
    where an entity id belongs, which gave two rows a phantom identity and listed them twice.
    """
    fixture = FixtureReadModelProvider()
    once = aggregate_attention(fixture)
    twice = aggregate_attention(LiveReadModelProvider(fixture))
    assert twice == once


#: §5's "Modified" rows that promise a density tier, and the tier each one names. Kept as the record
#: of what was promised, so the assertions below can say which half of each promise is kept: every
#: module here now applies a tier to its *tables*, and the per-surface tiers — a Read cockpit, a Focus
#: drawer, a Focus modal — are still owed.
DENSITY_DEBT = {
    "components.py": "density tiers applied",
    "part3.py": "dataset funnel -> Scan",
    "part4.py": "queue -> Scan; cockpit -> Read",
    "part5.py": "evidence drawer -> Focus",
    "part6.py": "approval modal -> Focus; submission ladder -> Read",
    "part7.py": "density applied to Part 7 surfaces",
}

#: The modules that apply a tier today, and the only tier any of them asks for. Written as a mapping
#: rather than a set because the *value* is the remaining debt: §5 promised three tiers across these
#: screens and one of the three is in use.
DENSITY_APPLIED = {"part3.py": {"scan"}, "part4.py": {"scan"}, "part5.py": {"scan"}, "part6.py": {"scan"}}


def test_row7_the_three_tiers_are_distinct_and_ordered_from_scan_to_focus() -> None:
    """§2.3: three tiers, and the ordering is the whole point of having three.

    Row height, both paddings and font size all increase from Scan to Focus, asserted as a chain
    rather than three separate constants: a tier that is denser in height and looser in padding is
    not a tier, it is a mistake nobody notices until a table looks wrong. Scan's font is asserted to
    be the fixed-width one because Scan is the tier for columns of numbers, where proportional digits
    stop the eye from comparing rows.
    """
    assert [tier.name for tier in (SCAN, READ, FOCUS)] == ["scan", "read", "focus"]
    assert DENSITIES == {"scan": SCAN, "read": READ, "focus": FOCUS}
    assert len({tier.row_height for tier in DENSITIES.values()}) == 3
    for smaller, larger in ((SCAN, READ), (READ, FOCUS)):
        assert smaller.row_height < larger.row_height
        assert smaller.padx < larger.padx
        assert smaller.pady < larger.pady
        assert smaller.font[1] <= larger.font[1]
    assert SCAN.font[0] == "TkFixedFont", "Scan is the numeric tier"
    assert isinstance(SCAN, Density) and SCAN == Density("scan", 22, 5, 2, ("TkFixedFont", 8))


def test_row7_a_tier_is_looked_up_by_name_in_any_case_and_never_guessed() -> None:
    """`density()` refusing a silent fallback is the assertion; the case-folding is convenience.

    A registry that answered an unknown name with `READ` would apply the wrong tier to a surface and
    look deliberate, so the `KeyError` is the contract. The message repeats the name it was given —
    including its original case — because the caller of a failed lookup is a screen, and the name is
    usually a typo in that screen's source.
    """
    assert density("scan") is SCAN and density("SCAN") is SCAN and density("Scan") is SCAN
    assert density("focus") is FOCUS
    with pytest.raises(KeyError, match="unknown density 'COMPACT'"):
        density("COMPACT")
    with pytest.raises(KeyError):
        density("")


def test_row7_the_tokens_are_the_only_source_of_the_rendered_row_heights() -> None:
    """The other half of row 7: the constants now reach the screen, and by one route only.

    §6 row 7 is "the three tiers change row height and padding", which is a claim about rendered
    screens rather than about a dataclass. `components.configure_style` builds one ttk style per
    member of `DENSITIES`, reading `row_height` and `font` off the token — so the assertion here is a
    *negative* about duplication: no second copy of those numbers exists in `components.py`. A copy
    would let `density.py` be widened while every table on screen stayed narrow, which is the exact
    failure the tokens module was written to prevent and the one a passing style test would miss.

    Scanned as source text because the duplicate this guards against is a literal, and a literal is
    visible in the source whether or not the branch that renders it is ever taken headlessly.
    """
    package = Path(attention_module.__file__).parent
    source = (package / "components.py").read_text(encoding="utf-8")
    assert re.search(r"^\s*from \.density import\b", source, re.MULTILINE), "the tokens are imported"
    for tier in DENSITIES.values():
        assert f"rowheight={tier.row_height}" not in source, (
            f"{tier.name}'s row height is written twice; delete the copy in components.py"
        )
        assert repr(tier.font) not in source, f"{tier.name}'s font is written twice"


def test_row7_a_screen_cannot_ask_for_a_tier_that_does_not_exist() -> None:
    """`apply_density` refusing an unknown name, which is why it goes through `density()`.

    ttk answers an unknown style name with the widget's default rather than an error, so formatting a
    tier straight into a style string would render a typo as "the normal density" and look
    deliberate. The `KeyError` moves that to the call site. Asserted without a display because the
    lookup happens before any widget is touched — which is also the reason it is written that way.
    """
    from generation_two.gui.alphaforge_ui.components import apply_density, density_style

    assert density_style("scan") == "AlphaForge.Treeview.Scan"
    assert density_style("FOCUS") == "AlphaForge.Treeview.Focus"
    with pytest.raises(KeyError, match="unknown density 'compact'"):
        density_style("compact")
    with pytest.raises(KeyError):
        apply_density(None, "compact")


def test_row7_the_screens_that_apply_a_tier_are_named_and_the_rest_is_still_owed() -> None:
    """Which screens apply a tier, and which half of §5's promise is still open.

    Four of the six modules §5 names now apply a tier, and every one of them asks for `scan` — the
    tables. The per-surface tiers in the same promise (part4's Read cockpit, part5's Focus drawer,
    part6's Focus modal) and part7 entirely are **not** applied, so they are asserted as absences
    here for the same reason the whole row was before: a row that is two thirds closed must not read
    as closed. An implementation that applies one fails this test and gets these constants corrected.
    """
    package = Path(attention_module.__file__).parent
    applied = {
        path.name: set(re.findall(r"apply_density\([^,]+,\s*[\"'](\w+)[\"']\)", path.read_text(encoding="utf-8")))
        for path in sorted(package.glob("*.py"))
        if path.name not in {"density.py", "components.py"}
    }
    assert {name: tiers for name, tiers in applied.items() if tiers} == DENSITY_APPLIED
    assert not applied.get("part7.py"), "part7 still owes §5's tier"
    assert set(DENSITY_DEBT) <= {path.name for path in package.glob("*.py")}, (
        "the modules §5 promised a tier for still exist, so the rest of the debt is still owed"
    )


@pytest.fixture()
def layout_path(tmp_path: Path) -> Path:
    """Where layout memory is written *in tests*.

    Never the default: `LayoutState()` with no argument writes `~/.alphaforge/layout.json`, so a test
    that omits this would edit the layout of whoever ran the suite — and, worse, read theirs, which
    makes the recent-route and pin assertions depend on the developer's last session.
    """
    return tmp_path / "state" / "layout.json"


def test_row8_layout_memory_survives_a_restart(layout_path: Path) -> None:
    """§6 row 8: choices persist across a restart. The second instance is the restart.

    All three kinds of memory are written and read back in one go — the visited route, the pinned
    entity and a per-route table preference — because they are three different shapes in one file and
    a schema that drops one of them still round-trips the other two. The file is asserted to exist
    after the first write: `save()` is called by each mutator, so nothing depends on a clean exit.
    """
    first = LayoutState(layout_path)
    first.remember_route("submission_board")
    first.pin("candidate-007", "results", "value composite")
    first.set_route("queue", sort="severity", columns=["id", "state"])
    assert layout_path.is_file(), "each mutator saves; a crash must not lose the last choice"

    restarted = LayoutState(layout_path)
    assert restarted.data["recent_routes"] == ["submission_board"]
    assert restarted.data["pinned_entities"] == [
        {"entity_id": "candidate-007", "route": "results", "label": "value composite"}
    ]
    assert restarted.data["routes"]["queue"] == {"sort": "severity", "columns": ["id", "state"]}
    assert restarted.data == first.data


def test_row8_the_recent_route_list_is_five_long_and_most_recent_first(layout_path: Path) -> None:
    """§2.6's "recent (5)": the cap and the order, and revisiting is not a new entry.

    Most-recent-first is what makes the section usable without reading it — the route you just left
    is always the first row — and the de-duplication is what stops five visits to one screen from
    filling the list. Both are asserted through the persisted file, not just the in-memory dict,
    because the cap is applied on write *and* on read and only one of those is enough to be wrong.
    """
    state = LayoutState(layout_path)
    for route in ("control_tower", "queue", "results", "council", "submission_board", "audit_log"):
        state.remember_route(route)
    assert state.data["recent_routes"] == [
        "audit_log", "submission_board", "council", "results", "queue"
    ]

    state.remember_route("results")
    assert state.data["recent_routes"][0] == "results"
    assert state.data["recent_routes"].count("results") == 1
    assert len(LayoutState(layout_path).data["recent_routes"]) == 5


def test_row8_at_most_three_entities_pin_and_repinning_moves_one_to_the_front(layout_path: Path) -> None:
    """§2.5's "up to three pinned entities", and what the fourth pin costs.

    The oldest pin is dropped, not the newest refused: a strip that silently ignores a pin looks
    broken, while one that rotates is a working three-slot strip. Re-pinning an entity that is already
    there moves it to the front and does not add a second row — asserted because the pin key is the
    entity id, and a pin whose label has since changed must update rather than duplicate.
    """
    state = LayoutState(layout_path)
    for index in range(4):
        state.pin(f"hyp-{index}", "hypothesis_workspaces", f"hypothesis {index}")
    assert [row["entity_id"] for row in state.data["pinned_entities"]] == ["hyp-3", "hyp-2", "hyp-1"]

    state.pin("hyp-1", "hypothesis_workspaces", "renamed")
    assert [row["entity_id"] for row in state.data["pinned_entities"]] == ["hyp-1", "hyp-3", "hyp-2"]
    assert state.data["pinned_entities"][0]["label"] == "renamed"
    assert len(LayoutState(layout_path).data["pinned_entities"]) == 3


def test_row8_the_file_holds_presentation_only_and_drops_everything_else(layout_path: Path) -> None:
    """§2.7: "non-sensitive local layout memory". The schema is the enforcement.

    `_read` keeps exactly four keys, so anything else in the file — whether a stray key from an older
    version or a secret somebody parked there — is gone the moment the file is read and re-saved. The
    needles below are the three shapes that would actually be a leak if layout memory ever grew a
    general-purpose bucket: a credential, an alpha expression, and a whole DTO. This is a schema
    assertion, not a scrubber: nothing here rewrites the file in place, so a human who edits it by
    hand keeps their extra keys until the app next saves.
    """
    layout_path.parent.mkdir(parents=True)
    layout_path.write_text(json.dumps({
        "recent_routes": ["queue"],
        "pinned_entities": [],
        "collapsed_groups": ["EVIDENCE"],
        "routes": {"queue": {"sort": "severity"}},
        "api_key": "secret-value-not-a-layout-choice",
        "expression": "rank(close/delay(close,5))",
        "control_tower_dto": {"programs": [{"id": "program-1"}]},
    }), encoding="utf-8")

    state = LayoutState(layout_path)
    assert set(state.data) == set(DEFAULT_LAYOUT) == {
        "recent_routes", "pinned_entities", "collapsed_groups", "routes"
    }
    state.save()
    written = json.loads(layout_path.read_text(encoding="utf-8"))
    assert set(written) == set(DEFAULT_LAYOUT)
    text = layout_path.read_text(encoding="utf-8")
    for needle in ("secret-value-not-a-layout-choice", "rank(close", "program-1"):
        assert needle not in text
    assert written["collapsed_groups"] == ["EVIDENCE"], "a real preference survives the filter"


@pytest.mark.parametrize(
    "content",
    [None, "{not json at all", "[]", '"a string"', "null"],
    ids=["missing", "corrupt", "a list", "a string", "null"],
)
def test_row8_an_unreadable_file_falls_back_to_defaults_rather_than_crashing(
    layout_path: Path, content: str | None
) -> None:
    """Layout memory is a convenience, so every failure to read one is a default, never an error.

    `AlphaForgeShell` builds `LayoutState` in its constructor, before any screen exists — so an
    exception here is an app that will not open because of a preferences file. The five inputs are the
    ones that actually occur: no file yet (first run), a truncated write, and three well-formed JSON
    documents that are not objects, which `json.loads` accepts and `.get` would then crash on.
    """
    if content is not None:
        layout_path.parent.mkdir(parents=True, exist_ok=True)
        layout_path.write_text(content, encoding="utf-8")

    state = LayoutState(layout_path)
    assert state.data == DEFAULT_LAYOUT
    state.remember_route("queue")
    assert LayoutState(layout_path).data["recent_routes"] == ["queue"], "and it recovers"


def test_row8_the_fallback_is_a_copy_so_one_instance_cannot_edit_every_other(tmp_path: Path) -> None:
    """The defaults are a module constant, and a fallback that shares its containers is a leak.

    `collapsed_groups` is the list §2.6's per-group collapse appends to, and `routes` the dict
    `set_route` was written against — both mutated in place. If the fallback handed out the constant's
    own containers, the first collapse in a session would edit `DEFAULT_LAYOUT` and every `LayoutState`
    built afterwards, including in another test in the same process, would start out already
    collapsed. Two instances over two missing files are used, because that is the shape in the app.
    """
    first = LayoutState(tmp_path / "one.json")
    second = LayoutState(tmp_path / "two.json")
    first.data["collapsed_groups"].append("EVIDENCE")
    first.data["routes"]["queue"] = {"sort": "severity"}

    assert DEFAULT_LAYOUT["collapsed_groups"] == [] and DEFAULT_LAYOUT["routes"] == {}
    assert second.data["collapsed_groups"] == [] and second.data["routes"] == {}
    assert first.data["collapsed_groups"] is not DEFAULT_LAYOUT["collapsed_groups"]
    assert first.data["recent_routes"] is not second.data["recent_routes"]


def test_row8_saving_creates_its_directory_writes_atomically_and_leaves_no_debris(
    layout_path: Path,
) -> None:
    """One file, written through a temporary and renamed, in a directory that may not exist yet.

    First run has no `~/.alphaforge`, so `save()` creating its parent is what makes the very first
    preference stick. The rename is why a save interrupted halfway leaves the *previous* layout intact
    rather than a truncated file — which matters more here than it looks, since the read path treats a
    truncated file as "no preferences at all" and would silently forget every pin. The leftover `.tmp`
    is asserted absent because a stray one beside a real file is the debris that makes people delete
    both.
    """
    assert not layout_path.parent.exists()
    state = LayoutState(layout_path)
    state.set_route("results", density="scan")
    assert layout_path.parent.is_dir()
    assert sorted(path.name for path in layout_path.parent.iterdir()) == ["layout.json"]

    state.set_route("results", sort="score")
    assert json.loads(layout_path.read_text(encoding="utf-8"))["routes"]["results"] == {
        "density": "scan", "sort": "score",
    }, "a second preference for one route merges instead of replacing the first"
    assert not list(layout_path.parent.glob("*.tmp"))


def test_row8_the_default_path_is_a_single_dotfile_in_the_users_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§2.7's "one local JSON file", and the reason every test above passes a path explicitly.

    `Path.home()` is redirected for the duration, so this asserts the default *without* creating
    anything in the real home directory. Construction is asserted not to write at all: the shell
    builds a `LayoutState` unconditionally at startup, and a UI that creates a dotfile just by opening
    is a UI that cannot be run read-only.
    """
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    state = LayoutState()
    assert state.path == tmp_path / ".alphaforge" / "layout.json"
    assert state.data == DEFAULT_LAYOUT
    assert not (tmp_path / ".alphaforge").exists(), "opening the app writes nothing"

    state.remember_route("control_tower")
    assert state.path.is_file() and json.loads(state.path.read_text(encoding="utf-8"))[
        "recent_routes"
    ] == ["control_tower"]


@pytest.fixture()
def tk_root():
    """A withdrawn Tk root, or a skip.

    The five §6 rows below are key bindings and widget contents, and there is no way to assert either
    without a real toplevel. Skipping is deliberate: a headless run that quietly reported these rows
    as checked would be the worst outcome available, since rows 1, 3 and 12 are the ones a human is
    least likely to notice are broken. `withdraw()` keeps the window off the screen of whoever runs
    the suite while leaving the event loop able to dispatch.
    """
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"tkinter has no display: {exc}")
    root.withdraw()
    try:
        yield root
    finally:
        root.destroy()


@pytest.fixture()
def shell(tk_root, layout_path: Path):
    """The real shell over fixture data, with its layout memory redirected into `tmp_path`.

    `layout_state` is passed for the reason the `layout_path` fixture exists: the default constructor
    writes the home directory of whoever runs the suite, and `navigate` — which the constructor calls
    — writes on every route change, so a shell built without this would rewrite a developer's real
    recent-route list eleven times per test session.
    """
    from generation_two.gui.alphaforge_ui.shell import AlphaForgeShell

    built = AlphaForgeShell(tk_root, layout_state=LayoutState(layout_path))
    tk_root.update()
    return built


#: Every accelerator §2.1 and §2.6 name, checked as a binding rather than a synthesized keypress.
#: A withdrawn Tk root delivers no key events at all, and the alternative — `deiconify()` so that
#: `event_generate` dispatches — puts a real window on the screen of whoever runs the suite and takes
#: their keyboard focus mid-run. So the binding is read back from the "all" bind tag, and the handler
#: it names is exercised directly on the next line down. Both halves in one test, in that order.
SHELL_ACCELERATORS = ("<Control-k>", "<Command-k>", "<KeyPress-g>", "<KeyPress-c>")


def test_row1_the_palette_accelerator_is_bound_and_its_handler_opens_and_closes(shell, tk_root) -> None:
    """§6 row 1: Ctrl+K opens a palette; Escape closes it. Both accelerators, one handler.

    `bind_all` is asserted for the macOS accelerator too, since a Mac user has no Control key habit
    and an unbound Command-K is an app with no palette. The toggle is asserted because
    `_open_palette` closes an open window instead of stacking a second one, which is the behaviour a
    single key implies. Escape is asserted as a binding on the toplevel *and* through the close path.

    What is **not** asserted, because it does not happen: focus returning to the widget that had it.
    `_close_palette` destroys the toplevel and nulls three attributes; nothing recorded the previous
    focus, so row 1's second half is open work and this test is where it gets closed.
    """
    for sequence in SHELL_ACCELERATORS:
        assert tk_root.bind_all(sequence), f"{sequence} is not bound"
    assert not tk_root.bind_all("<Control-p>"), "only the documented accelerators are bound"

    assert shell._palette_window is None
    assert shell._open_palette(None) == "break", "the keypress is consumed, not passed on"
    tk_root.update()
    window = shell._palette_window
    assert window is not None and window.winfo_exists()
    assert shell._palette_list is not None and shell._palette_query is not None
    assert window.bind("<Escape>") and shell._palette_list.bind("<Escape>")
    assert window.bind("<Return>") and shell._palette_list.bind("<Return>")

    assert shell._open_palette(None) == "break", "a second Ctrl+K toggles"
    tk_root.update()
    assert shell._palette_window is None
    assert shell._palette_list is None and shell._palette_query is None
    assert not window.winfo_exists(), "closing destroys the window rather than hiding it"
    assert tk_root.focus_get() is None, "no focus is restored — row 1's open half"


def test_row3_an_action_row_reads_backend_required_and_activating_it_navigates_nowhere(
    shell, tk_root
) -> None:
    """§6 row 3 with its teeth in: the rendered row, and what Enter on it actually does.

    The listbox text is asserted verbatim because that string is the whole of §7's "every inert
    control still shows BACKEND REQUIRED" on this surface — the palette renders
    `category: label [detail]`, so the words are not in a tooltip or a status bar a reader can miss.

    Then the divergence, asserted rather than described. §2.1 says an action result "navigates to it,
    still inert"; `_activate_palette` navigates *only* when `entry.actionable`, so Enter on an action
    closes the palette and leaves the screen exactly where it was. `statistical_governance` is a real
    route, so the fix is one line — and until it is made, the observable behaviour is this.
    """
    shell._open_palette(None)
    shell._palette_query.set("authorize sweep")
    tk_root.update()
    assert shell._palette_list.get(0) == "ACTIONS: Authorize sweep [BACKEND REQUIRED]"
    assert shell._palette_matches[0].actionable is False
    assert shell._palette_matches[0].route == "statistical_governance"

    before = shell.current_route
    assert shell._activate_palette(None) == "break"
    tk_root.update()
    assert shell._palette_window is None, "Enter closes the palette either way"
    assert shell.current_route == before == "control_tower", (
        "§2.1 asks for navigation to an inert screen; the shell navigates nowhere at all"
    )
    assert shell.breadcrumb.cget("text") == "CONTROL TOWER", "one segment: this route has no group"


def test_row2_enter_on_a_route_result_navigates_and_the_visit_is_remembered(shell, tk_root) -> None:
    """The other side of the same handler: an actionable row does move the screen, and persists.

    Two things are asserted past the navigation itself. The palette closes *before* `navigate` runs,
    so a route whose render raises cannot leave a modal window over a broken screen. And the visit
    reaches `LayoutState` on disk — which is the shell half of row 8, since `navigate` is the only
    caller of `remember_route` in the app.
    """
    shell._open_palette(None)
    shell._palette_query.set("quartermaster")
    tk_root.update()
    assert shell._palette_list.get(0) == "ROUTES: Quartermaster [SIMULATIONS]"

    shell._activate_palette(None)
    tk_root.update()
    assert shell.current_route == "quartermaster"
    assert shell._palette_window is None
    assert shell.breadcrumb.cget("text") == "SIMULATIONS / Quartermaster"
    on_disk = json.loads(shell.layout_state.path.read_text(encoding="utf-8"))
    assert on_disk["recent_routes"][:2] == ["quartermaster", "control_tower"]


def test_row12_the_g_prefix_jumps_to_the_control_tower_and_c_alone_does_not(shell, tk_root) -> None:
    """§6 row 12 / §2.6's `g`-prefix keys: the one pair that exists, and its two guards.

    `c` on its own doing nothing is the assertion that matters. Every screen in this app is one
    keystroke from a text field, and a bare letter that navigates would throw away what somebody was
    typing — so the prefix is not a convenience, it is what makes single-letter keys safe at all.

    The prefix also expires: `_remember_g` clears itself after 800 ms, so a `g` pressed and abandoned
    cannot turn an unrelated `c` five minutes later into a jump. That is asserted by actually running
    the event loop past the timeout, which is the only way a `after()` callback fires.

    Only `g c` exists. §2.6 asks for a `g`-prefixed key per section; the other letters are unbound,
    asserted below so the row is not read as finished.
    """
    shell.navigate("queue")
    shell._remember_g(None)
    assert shell._g_pending is True
    shell._navigate_control_tower(None)
    assert shell.current_route == "control_tower"
    assert shell._g_pending is False, "the prefix is consumed, so g c c does not jump twice"

    shell.navigate("queue")
    shell._navigate_control_tower(None)
    assert shell.current_route == "queue", "a bare c must not move the screen"

    shell._remember_g(None)
    tk_root.after(900, tk_root.quit)
    tk_root.mainloop()
    assert shell._g_pending is False, "an abandoned prefix expires"
    shell._navigate_control_tower(None)
    assert shell.current_route == "queue"

    for letter in ("p", "q", "r", "s"):
        assert not tk_root.bind_all(f"<KeyPress-{letter}>"), f"g {letter} is not implemented"


def test_row8_the_shell_reloads_the_layout_it_wrote_last_session(shell, tk_root, layout_path) -> None:
    """Row 8 end to end: the shell writes through `navigate`, and a new shell reads it back.

    The second shell is the restart. What it demonstrates is narrower than §2.6 asks for, and the
    narrowing is the point: the file comes back with four visited routes in it, and the shell does
    nothing with them — there is no recent-routes section in the nav to render them into. So the
    persistence half of rows 9–11 works and the presentation half does not exist.
    """
    from generation_two.gui.alphaforge_ui.shell import AlphaForgeShell

    for route in ("queue", "results", "model_council"):
        shell.navigate(route)
    assert shell.layout_state.data["recent_routes"][0] == "model_council"

    restarted = AlphaForgeShell(tk_root, layout_state=LayoutState(layout_path))
    tk_root.update()
    assert restarted.layout_state.data["recent_routes"][:4] == [
        "control_tower", "model_council", "results", "queue"
    ], "the constructor's own navigate() puts control_tower back on top of the remembered four"
    assert restarted.current_route == "control_tower"


def test_rows9to11_the_pinned_strip_the_group_collapse_and_the_recent_list_are_rendered(shell) -> None:
    """§6 rows 9–11, the halves that landed: three widgets over the memory `LayoutState` already had.

    `LayoutState.pin`, `collapsed_groups` and `recent_routes` were closed before any of them had a
    caller, which is why this test is about *widgets*. Each of the three is asserted through the
    layout file rather than only in memory, because all three are session memory — a pinned entity
    that vanishes on restart is not pinned — and `pack`/`pack_forget` is asserted through
    `winfo_manager` rather than `winfo_ismapped`, since the test root is withdrawn and nothing under
    a withdrawn toplevel is ever mapped.
    """
    shell.pin_entity("hyp-1", "results", "Momentum reversal")
    assert [child.cget("text") for child in shell.pinned_bar.winfo_children()][1:] == ["Momentum reversal"]
    assert LayoutState(Path(shell.layout_state.path)).data["pinned_entities"][0]["entity_id"] == "hyp-1"
    shell.unpin_entity("hyp-1")
    assert LayoutState(Path(shell.layout_state.path)).data["pinned_entities"] == []
    assert "none" in shell.pinned_bar.winfo_children()[0].cget("text")

    members = shell._group_buttons["EVIDENCE"]
    assert members and all(button.winfo_manager() == "pack" for button in members)
    shell._toggle_group("EVIDENCE")
    assert all(button.winfo_manager() == "" for button in members), "collapsing unpacks the members"
    assert shell._group_headers["EVIDENCE"].cget("text").startswith(">")
    assert LayoutState(Path(shell.layout_state.path)).data["collapsed_groups"] == ["EVIDENCE"]
    shell._toggle_group("EVIDENCE")
    assert all(button.winfo_manager() == "pack" for button in members)
    assert LayoutState(Path(shell.layout_state.path)).data["collapsed_groups"] == []

    shell.navigate("results")
    assert [child.cget("text") for child in shell._recent_frame.winfo_children()][0] == "Results"


def test_rows9to11_the_entity_breadcrumb_the_counts_and_a_widget_that_pins_are_still_absent(shell) -> None:
    """The rest of rows 9–11, reported as absences so the rows are not read as closed.

    Three claims, each about a §2.5/§2.6 seam that is still open:

    * the breadcrumb is a *route* path (`EVIDENCE / Submission Board`), not §2.5's entity path
      (`program -> hypothesis -> round -> candidate`), and the shell holds the two ids that would
      start one in `selected_program` and `selected_workspace` without putting either in the label;
    * `pin_entity` is called by no screen. The strip renders and the method works — the test above is
      the proof — and nothing in the app reaches either, so a real session's `pinned_entities` stays
      empty however long it runs. A shell method with no caller is a seam, not a feature;
    * the nav has no count badge and no attention dot — asserted over the attribute set rather than by
      name so an implementation that adds either fails here and gets this docstring corrected.
    """
    shell.navigate("submission_board")
    assert shell.breadcrumb.cget("text") == "EVIDENCE / Submission Board"
    assert shell.selected_program is None and shell.selected_workspace is None

    package = Path(attention_module.__file__).parent
    callers = {
        path.name
        for path in sorted(package.glob("*.py"))
        if path.name != "shell.py" and "pin_entity(" in path.read_text(encoding="utf-8")
    }
    assert callers == set(), f"a screen now pins: {sorted(callers)} — update rows 9-11"

    absent = {"count_badges", "attention_dots", "entity_breadcrumb"}
    assert absent.isdisjoint(vars(shell)), f"a rows 9–11 seam landed: {absent & set(vars(shell))}"
    assert set(shell.nav_buttons) == ROUTE_KEYS, "one button per route, and the groups are headers"


def test_the_legacy_workflow_route_delegates_out_and_changes_no_shell_state(tk_root, tmp_path) -> None:
    """The one route that is not a screen, kept reachable from the palette and the nav.

    `navigate("legacy_workflow")` calls the host application's callback and returns *before* touching
    `current_route`, the breadcrumb or layout memory — so handing control to the old window leaves this
    shell exactly as the user left it, and coming back does not need a re-render. That early return is
    also why the visit is not remembered: asserted here, because a "recent" list containing a route
    that never rendered would be a section pointing at a window that no longer exists.

    With no callback wired the route is inert rather than broken: it renders the NOT YET IMPLEMENTED
    body like any other backend-free route, which is what a palette row must not be able to crash.
    """
    from generation_two.gui.alphaforge_ui.shell import AlphaForgeShell

    calls: list[str] = []
    delegating = AlphaForgeShell(
        tk_root, layout_state=LayoutState(tmp_path / "delegating.json"),
        legacy_callback=lambda: calls.append("opened"),
    )
    tk_root.update()
    delegating.navigate("legacy_workflow")
    assert calls == ["opened"]
    assert delegating.current_route == "control_tower"
    assert delegating.breadcrumb.cget("text") == "CONTROL TOWER"
    assert delegating.layout_state.data["recent_routes"] == ["control_tower"]
    assert "legacy_workflow" in delegating.nav_buttons, "still reachable from the nav and the palette"

    inert = AlphaForgeShell(tk_root, layout_state=LayoutState(tmp_path / "inert.json"))
    tk_root.update()
    inert.navigate("legacy_workflow")
    assert inert.current_route == "legacy_workflow"


class _MarkerlessProvider:
    """The fixture provider with its mock-data marker removed, and nothing else changed.

    Stands in for live composition in one assertion only: whether the shell hands `PaletteIndex` the
    real knowledge root. `provider_adapter.LiveReadModelProvider` sets ``marker = ""`` and that empty
    string is the whole signal the shell reads, so wrapping the fixture is enough here and avoids a
    test in this file depending on B8's adapter. Every DTO call is delegated untouched.
    """

    marker = ""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def test_every_route_a_palette_or_queue_row_names_is_one_navigate_accepts(shell, tk_root) -> None:
    """The crash this file's route assertions exist to prevent, demonstrated once.

    `navigate` raises `KeyError` on a key that is not a nav button, and both generated surfaces —
    the palette index and the attention queue — hand it keys off DTO fields. So "the route exists" is
    a property of the *data*, not of the screen, and it is checked here against the live shell rather
    than against `ROUTES` alone. Every route is walked, which also proves each one renders headlessly.

    The header count and the empty KNOWLEDGE category are asserted in passing, since both are read off
    this shell: the count is `aggregate_attention` over the same provider, and knowledge is empty
    because this shell's provider is the fixture one — a marker means mock data, and mock data is not
    mixed with the thirteen real platform topics. The live branch of that same decision is asserted
    here too, over a marker-free provider, because "fixture mode indexes nothing" and "nothing is ever
    indexed" render identically and only one of them is intended.
    """
    from generation_two.gui.alphaforge_ui.shell import AlphaForgeShell

    with pytest.raises(KeyError, match="Unknown route: not_a_route"):
        shell.navigate("not_a_route")

    for entry in shell.palette_index.entries():
        assert entry.route in shell.nav_buttons, f"{entry.key} points at a missing route"
    for item in aggregate_attention(shell.provider):
        assert item.route in shell.nav_buttons, f"{item.title} points at a missing route"

    assert shell.marker and shell.palette_index.knowledge() == ()
    assert shell.palette_index.knowledge_root is None
    live = AlphaForgeShell(tk_root, provider=_MarkerlessProvider(shell.provider),
                           layout_state=LayoutState(Path(shell.layout_state.path).with_name("live.json")))
    assert live.marker == "" and live.palette_index.knowledge_root == AlphaForgeShell.KNOWLEDGE_ROOT
    assert live.palette_index.knowledge(), "a live provider indexes the real topics"
    assert shell.attention_button.cget("text") == (
        f"Attention: {len(aggregate_attention(shell.provider))}"
    )
    for route in ROUTES:
        shell.navigate(route.key)
        tk_root.update()
    assert shell.current_route == ROUTES[-1].key
