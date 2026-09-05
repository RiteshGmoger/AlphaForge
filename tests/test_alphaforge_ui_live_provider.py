"""The live read-model path through the Part 5 and Part 6 helpers.

Every other test of these helpers builds a :class:`FixtureReadModelProvider`, and that is the hole
this module exists to close. The fixture provider answers every question with a plausible measured
value; the live one answers with `UNKNOWN`, `""` and empty lists, because on a fresh install there
is nothing to measure yet. Four defects lived in exactly that gap — a research line ordered to
CONTINUE, a fixture identifier on a live screen, a screen that raised before rendering, and a
fixture packet id printed next to a human-review order — and none of them could be seen from a
fixture. `docs/REVIEW_PASSES.md` role 5, findings S-2 to S-5.

The provider here is composed the way `gui/main_window.py` composes it: B8's own store for the
folded read models, and the same four delegates for the parts B8 does not measure. Nothing is
seeded. "Nobody has started research yet" is the first state the target UX passes through, so it is
the state these helpers have to be honest in.
"""

from __future__ import annotations

import re
import tempfile
from inspect import signature
from pathlib import Path
from typing import Any

import pytest

from core.b8_store import B8Store
from core.entities.store import EntityStore
from core.readmodels import readmodel_ledger as ledger
from core.simulation.read_models import SimulationReadModels
from core.simulation.sim_store import SimStore
from gui.alphaforge_ui import contracts as ui_contracts
from gui.alphaforge_ui.fixtures import FixtureReadModelProvider
from gui.alphaforge_ui.part2 import STATE_CONTROLS, controls_for_state
from gui.alphaforge_ui.part5 import (
    CONTINUE_ON_EVIDENCE, hypothesis_judge_summary, trial_judge_seat,
)
from gui.alphaforge_ui.part6 import SYSTEM_STATES, approval_binding, component_state
from gui.alphaforge_ui.provider_adapter import (
    _HEALTH_KEYS, _WORKSPACE_KEYS, LiveReadModelProvider,
)

WHEN = "2026-08-31T00:00:00+00:00"

#: The identifiers B2's method signatures default to. Each is a real row in
#: `gui/alphaforge_ui/fixtures.py` and none of them is a row in any live store, which is what makes
#: them the wrong answer to "which entity is this screen about?" when nobody named one (§11.2).
FIXTURE_IDS = ("hyp-fixture", "campaign-fixture", "packet-child-01", "candidate-fixture-001")


@pytest.fixture()
def live() -> Any:
    """A live provider over empty stores, with `main_window`'s four delegates and no candidate."""
    root = Path(tempfile.mkdtemp())
    simulations = SimulationReadModels(SimStore(root / "simulations.sqlite3"))
    entities = EntityStore(root / "entities.sqlite3")
    store = B8Store(root / "b8.sqlite3")
    ledger.startup(store, updated_at=WHEN)
    real = ledger.provider_for(
        store,
        delegates={
            "control_tower": entities.control_tower_dto,
            "workspace": entities.workspace_dto,
            "simulation_campaign": simulations.simulation_campaign,
            "evidence_packet": simulations.evidence_packet,
        },
        candidate_id=None,
        updated_at=WHEN,
    )
    return LiveReadModelProvider(real)


def test_an_unmeasured_research_line_is_paused_for_a_human_and_not_told_to_continue(live) -> None:
    """S-2, the finding this module was written for: the fixture paused and the live path did not.

    `hypothesis_judge_summary` chose `PAUSE_FOR_HUMAN` for `INSUFFICIENT` and `UNVERIFIED` and
    `CONTINUE` for everything else. The live provider's word is neither — `governance()` measures
    nothing and says `UNKNOWN` — so the one value meaning "nobody looked" was the one value that
    ordered a research line to keep spending, on the live path only.

    The two assertions are the same helper on the two providers, which is the whole discrimination:
    a test that only ever saw the fixture read as green while the live screen said CONTINUE.
    """
    assert live.governance()["evidence_sufficiency"] == "UNKNOWN"
    assert hypothesis_judge_summary(live.governance())["order"] == "PAUSE_FOR_HUMAN"

    fixture = FixtureReadModelProvider()
    assert fixture.governance()["evidence_sufficiency"] == "INSUFFICIENT"
    assert hypothesis_judge_summary(fixture.governance())["order"] == "PAUSE_FOR_HUMAN"


def test_only_an_affirmative_word_continues_and_no_read_model_writes_one() -> None:
    """The allow-list is an allow-list, and it is empty of anything the system currently emits.

    Asserted rather than assumed, because it is the reason `CONTINUE_ON_EVIDENCE` is the right shape:
    if some word already meant "enough evidence", a deny-list of the negatives would have been
    equivalent and this fix would be cosmetic. No module in `core/` or `gui/` writes `SUFFICIENT`,
    so every word the helper can actually receive today is a word that has to pause — including the
    three below, which are the only ones any provider in this repository produces.
    """
    for word in ("UNKNOWN", "UNVERIFIED", "INSUFFICIENT", "", "PENDING"):
        summary = hypothesis_judge_summary({"evidence_sufficiency": word})
        assert summary["order"] == "PAUSE_FOR_HUMAN", f"{word!r} is not a measurement of sufficiency"
    assert hypothesis_judge_summary({"evidence_sufficiency": "SUFFICIENT"})["order"] == "CONTINUE"
    assert CONTINUE_ON_EVIDENCE == frozenset({"SUFFICIENT"})


def test_no_screen_is_told_a_live_store_holds_a_fixture_entity(live) -> None:
    """S-3: four of the five entity-keyed B2 methods defaulted to a fixture identifier.

    The real provider echoes the identifier it is asked for, so the default is what a screen shows.
    Measured before the fix, on these same delegates: `simulation_campaign()` returned
    `campaign_id="campaign-fixture"` *and* `hypothesis_id="campaign-fixture"`, `evidence_packet()`
    `packet_id="packet-child-01"`, `council()` a provenance block for `candidate-fixture-001`, and
    `submission_board()` `candidate_id="candidate-fixture-001"` — which `part6` puts in its panel
    title and binds its three approval preview buttons to.

    The sweep is over the whole DTO rather than the identifier fields, because the identifier also
    travelled in `provenance_block` and in the synthetic seat row, neither of which is named `*_id`.
    """
    for name in ("workspace", "simulation_campaign", "evidence_packet", "council",
                 "submission_board"):
        dto = getattr(live, name)()
        rendered = str(dto.to_dict() if hasattr(dto, "to_dict") else vars(dto)).lower()
        for identifier in FIXTURE_IDS:
            assert identifier not in rendered, f"{name}() named {identifier} on a live store"
        assert dto.mock_marker == "", f"{name}() is live data and must not carry the mock banner"


def test_the_two_list_guards_agree_that_an_unnamed_store_has_nothing_to_table(live) -> None:
    """S-3's sharpest form: two adjacent methods, one guard shape, and only one of them worked.

    `result_rows` tests `if not self.candidate_id` and `simulation_campaigns` tests
    `if not campaign.campaign_id`. The second read a field the real provider had just filled in with
    the fixture default, so a live session tabled one campaign called `campaign-fixture` while its
    neighbour four lines up correctly tabled nothing. A guard cannot be defeated by a default it
    never sees, which is why the default is `""` at the adapter boundary and not in either guard.
    """
    assert live.result_rows() == []
    assert live.simulation_campaigns() == []
    assert live.queue_items() == []


def test_a_council_with_no_seats_renders_instead_of_raising(live) -> None:
    """S-4: `part5._render_trial_judge` used `next()` with no default, on the one lookup that misses.

    Every other seat lookup in that module goes through `seats.get(role, {})` —
    `contextual_evidence_views` does it four times — so an absent seat was already a rendered
    absence everywhere except here, where it was a `StopIteration` before the screen drew anything.
    An empty council is not a corner case: it is what an unnamed candidate and a store with no
    `cn_seat_outcome` row both produce.

    The fixture half is the control. It has a Trial Judge seat and `UNRESOLVED` is a real verdict on
    it, so the default cannot be hiding a lookup that should have succeeded.
    """
    council = live.council()
    assert council.seats == []
    assert trial_judge_seat(council) == {}
    assert trial_judge_seat(council).get("verdict", "UNRESOLVED") == "UNRESOLVED"

    fixture_council = FixtureReadModelProvider().council()
    assert trial_judge_seat(fixture_council)["role"] == "Trial Judge"
    assert trial_judge_seat(fixture_council)["verdict"] == "UNRESOLVED"


def test_an_unnamed_council_says_which_silence_it_is_rather_than_counting_zero_failures(live) -> None:
    """The counts on an empty council, which `RealReadModelProvider.council` refuses to leave at 0.

    That provider rejects an empty aggregate id on purpose — "a state with no aggregate is a number
    with nothing to attribute it to" — and the adapter's generic `except` would have turned the
    refusal into a DTO whose every count is `0`. Zero completed, zero failed and zero unavailable is
    indistinguishable from a council where nothing went wrong, which is the reading `provider.py`
    documents `unavailable_count` as existing to prevent. So the adapter states the absence itself.

    `human_review_required` is asserted here for the same reason it is unconditional there: I1 and I4
    are invariants, and an invariant that switched off when a store was empty would not be one.
    """
    council = live.council()
    assert council.unavailable_count == 1
    assert council.quorum_state == "NO CANDIDATE SELECTED"
    assert council.human_review_required is True
    assert (council.completed_count, council.running_count, council.failed_count) == (0, 0, 0)


def test_a_human_review_order_carries_no_evidence_pointer_nobody_produced(live) -> None:
    """S-5: `evidence_references` was the literal `["packet-child-01"]`, whoever was asking.

    `_render_hypothesis_judge` joins every key of this summary onto the live Model Council screen, so
    a fixture packet identifier was printed beside a PAUSE_FOR_HUMAN order — an evidence pointer for
    evidence that does not exist, which is §11.2's fixture presented as a real one and is worse next
    to an order to stop than anywhere else, because it is what a human would go and open.

    The reference now comes from `governance`, so the fixture still demonstrates a linked packet and
    the live provider — which has no packet — offers nothing.
    """
    assert hypothesis_judge_summary(live.governance())["evidence_references"] == []
    fixture = hypothesis_judge_summary(FixtureReadModelProvider().governance())
    assert fixture["evidence_references"] == ["packet-child-01"]


def test_an_approval_cannot_be_bound_to_a_candidate_nobody_named(live) -> None:
    """The reachable consequence of S-3, and the reason the empty string is the right default.

    `approval_binding` refuses any empty field by name, which is R-8's design for `rule_version`: a
    human approval bound to a rule set nobody can identify is not consent. That refusal could not
    protect `candidate_id`, because the unnamed value was not empty — it was
    `candidate-fixture-001`, and the board reached `part6`'s three preview buttons labelled with it.

    Only `rule_version` blocked the binding before this fix, and only by accident of an empty store.
    `candidate_id` is asserted to be *first* in the refusal so that a later change that fills the
    other four fields in still cannot get an approval past this one.
    """
    board = live.submission_board()
    assert board.candidate_id == ""
    assert board.human_review_state == "NEEDS HUMAN REVIEW"
    assert board.approval_state == "NOT REQUESTED"
    with pytest.raises(ValueError) as refused:
        approval_binding(board, user_identity="a-human", timestamp=WHEN)
    assert "candidate_id" in str(refused.value)
    assert str(refused.value).split(": ", 1)[1].split(", ")[0] == "candidate_id"


def test_the_adapter_accepts_every_call_a_screen_already_makes(live) -> None:
    """S-6, first of six: `part2` forwards two arguments to a method that took one.

    `part2.WorkspaceData.workspace(hypothesis_id, state)` exists because the fixture provider builds
    a different fixture DTO per state. B2's protocol has one parameter, the adapter copied B2, and so
    the Hypothesis Workspace screen raised `TypeError: workspace() takes from 1 to 2 positional
    arguments but 3 were given` on every live session.

    The sweep is the general form of that defect rather than a single call, because the adapter and
    the fixture provider are substituted for each other by construction: any call one accepts and the
    other rejects is a screen that works in fixture mode and raises in live mode. Three methods the
    fixture provider has and the adapter does not — `all_models`, `preregistration` and `get` — are
    asserted as *unreached*, which is why they are not defects: no screen calls them.
    """
    fixture = FixtureReadModelProvider()
    for name in sorted(name for name in dir(fixture) if not name.startswith("_")):
        mock_method = getattr(fixture, name)
        if not callable(mock_method) or not hasattr(live, name):
            continue
        mock_arity = len(signature(mock_method).parameters)
        live_arity = len(signature(getattr(live, name)).parameters)
        assert live_arity >= mock_arity, f"{name}: fixture takes {mock_arity}, adapter {live_arity}"

    gui = Path(ui_contracts.__file__).parent
    called = {name for name in ("all_models", "preregistration", "get")
              for path in gui.glob("part*.py")
              if f"provider.{name}(" in path.read_text(encoding="utf-8")}
    assert called == set(), f"a screen calls {sorted(called)}, which the adapter does not have"

    assert live.workspace("hyp-live-001", "DRAFT").hypothesis["id"] == "UNKNOWN"


def test_a_live_workspace_has_every_key_its_screen_reads_by_name(live) -> None:
    """S-6: nine empty dicts, and the first one was read while building the window title.

    `part2.py:312` reads `dto.hypothesis['name']` into the screen's own heading, so a live workspace
    raised `KeyError: 'name'` before there was a panel to render a banner into — the failure mode the
    adapter's `_with_unknowns` was already written for on the dashboard's two dictionaries.

    Asserted against `_WORKSPACE_KEYS` rather than a copy of it, and separately against the
    subscripts actually present in `part2.py`, so a screen that starts reading a tenth key cannot
    leave this test green: the source is the authority, not the table.
    """
    dto = live.workspace("hyp-live-001")
    for field, keys in _WORKSPACE_KEYS.items():
        values = getattr(dto, field)
        assert set(keys) <= set(values), f"{field} is missing {sorted(set(keys) - set(values))}"
        assert set(values.values()) == {"UNKNOWN"}, f"{field} claims a value nobody measured"

    source = (Path(ui_contracts.__file__).parent / "part2.py").read_text(encoding="utf-8")
    for field, keys in _WORKSPACE_KEYS.items():
        for key in re.findall(rf"dto\.{field}\[[\"']([a-z_]+)[\"']\]", source):
            assert key in keys, f"part2 reads dto.{field}[{key!r}] and _WORKSPACE_KEYS omits it"


def test_a_live_health_row_has_every_key_its_screen_reads_by_name(live) -> None:
    """S-6: the row the real provider adds to describe its own fold had none of the six.

    `RealReadModelProvider.system_health` appends a `read_models` component unconditionally — the
    projection listed as a component of the system it reports on — and builds it from a different
    six keys. So `part6.py` raised `KeyError: 'last_heartbeat'` on *every* live store rather than
    only an empty one, which is what makes this the one S-6 defect that data would not have fixed.

    `component_state` is asserted alongside, because it reads `state` with `.get` and so was already
    honest: the row is `UNKNOWN` on both paths, and the fill must not have turned that into a
    heartbeat that looks measured.
    """
    dto = live.system_health()
    folded = [row for row in dto.components if row["component"] == "read_models"]
    assert len(folded) == 1, "the provider no longer describes its own fold as a component"
    for row in dto.components:
        missing = [key for key in _HEALTH_KEYS if key not in row]
        assert not missing, f"{row.get('component')} is missing {missing}"
        assert component_state(row) in SYSTEM_STATES
    assert folded[0]["last_heartbeat"] == "UNKNOWN" and folded[0]["detail"]


def test_no_control_is_offered_for_a_lifecycle_state_nobody_measured(live) -> None:
    """S-6: filling the shape above made a second crash reachable four lines further down.

    `controls_for_state` raises `ValueError` for any word outside its fourteen, by design — a screen
    that offered `Kill` or `Authorize sweep` for an unrecognised state would be offering a
    consequential action against an entity whose state it could not read. `UNKNOWN` is exactly such a
    word, and it is the one the adapter now supplies, so the screen has to ask before it calls.

    Both halves are asserted: that the function still refuses, and that `UNKNOWN` is not quietly a
    key in the table. A later commit that added `"UNKNOWN": ()` would make the guard dead code and
    this test would say so.
    """
    assert live.workspace("hyp-live-001").lifecycle["state"] == "UNKNOWN"
    assert "UNKNOWN" not in STATE_CONTROLS
    with pytest.raises(ValueError):
        controls_for_state("UNKNOWN")
    assert all(controls_for_state(state) for state in STATE_CONTROLS), "a state with no control"


@pytest.fixture()
def tk_root():
    """A withdrawn Tk root, or a skip.

    The four S-6 defects below are raises *inside* a render method, and the only honest proof that a
    screen renders is to render it. Skipping is deliberate and follows
    `tests/test_alphaforge_ui_navigation.py`: a headless run that quietly reported these as checked
    would be the worst outcome available, because the display-free tests above check the shapes the
    screens read and cannot check the two places a screen indexed `[0]` into an empty list.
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


def rendered_text(widget: Any) -> str:
    """Every `text` string in a widget subtree, joined. The screen as a reader sees it."""
    found = []
    for child in widget.winfo_children():
        try:
            value = child.cget("text")
        except Exception:  # noqa: BLE001 - most widgets have no text option
            value = ""
        if value:
            found.append(str(value))
        found.append(rendered_text(child))
    return "\n".join(item for item in found if item)


def build_shell(root: Any, provider: Any, layout: Path) -> Any:
    """The real shell over `provider`, with layout memory redirected out of the home directory.

    `LayoutState()` with no argument writes `~/.alphaforge/layout.json`, and the constructor navigates,
    so a shell built without this would rewrite the layout of whoever ran the suite.
    """
    from gui.alphaforge_ui.layout_state import LayoutState
    from gui.alphaforge_ui.shell import AlphaForgeShell

    return AlphaForgeShell(root, provider=provider, layout_state=LayoutState(layout))


def test_every_screen_renders_on_a_live_store_with_nothing_in_it(tk_root, live, tmp_path) -> None:
    """S-6, the measurement the role was written to make: four of thirty screens raised.

    Every other test in this module drives a helper. These four defects were not in the helpers —
    they were in the render methods, each an unguarded read of a collection the fixture provider
    always fills: `part2.py:312` `dto.hypothesis['name']` while building the window title,
    `part3.py:403` `data["families"][0]`, `part5.py:266` `rows[0]`, and `part6.py:410`
    `component['last_heartbeat']`. Plus the `TypeError` that reached the workspace screen first.

    "Nothing in it" is the state the target UX opens in: install, launch, and every one of these
    screens is one click away before any research has run. The twelve workspace tabs are swept too,
    because four of them hand this same DTO to a different part module.
    """
    shell = build_shell(tk_root, live, tmp_path / "layout.json")
    from gui.alphaforge_ui.shell import ROUTES

    for route in ROUTES:
        shell.navigate(route.key)
    for tab in ("Overview", "Timeline", "Preregistration", "Dataset Intelligence", "Template Lab",
                "Experiment Graph", "Campaigns", "Results", "Council", "Frontier", "Failures",
                "Audit"):
        shell.part2.set_workspace_tab(tab)


def test_a_screen_with_no_rows_says_so_where_the_rows_would_be(tk_root, live, tmp_path) -> None:
    """The two `[0]` guards, asserted as words on the screen rather than as a raise that stopped.

    A guard that returns early is indistinguishable from a screen that silently renders nothing, and
    §15's rule is that the absence has to be visible. So both halves are read off the rendered widget
    tree: the live screen names the absence, and the fixture screen — the control — does not name it
    and does render the panel the guard skips. Without the fixture half, a guard that fired on every
    provider would pass this test.
    """
    live_shell = build_shell(tk_root, live, tmp_path / "live.json")
    live_shell.navigate("results")
    assert "NO RESULT ROWS" in rendered_text(live_shell.main)
    live_shell.navigate("template_lab")
    assert "NO PERSISTED TEMPLATE READ MODEL" in rendered_text(live_shell.main)

    fixture_shell = build_shell(tk_root, FixtureReadModelProvider(), tmp_path / "fixture.json")
    fixture_shell.navigate("results")
    fixture_screen = rendered_text(fixture_shell.main)
    assert "NO RESULT ROWS" not in fixture_screen
    assert "Evidence links · candidate-fixture-001" in fixture_screen
    fixture_shell.navigate("template_lab")
    fixture_screen = rendered_text(fixture_shell.main)
    assert "NO PERSISTED TEMPLATE READ MODEL" not in fixture_screen
    assert "family-fixture-value-quality" in fixture_screen






