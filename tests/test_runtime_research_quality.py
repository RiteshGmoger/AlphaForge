"""Whether re-testing one hypothesis costs anything, measured rather than assumed.

Every part of this system counts attempts correctly *within* a run. B5 refuses a trial past a
family's allocation, B7's attempt ledger records losers, and `gov_budget_program` holds a ceiling
that spans families. None of that is in question here. The question this module asks is what
happens when the same declaration is admitted a second time, and the answer it found is the reason
the module exists: `core/entities/models.py:9` makes every entity id a `uuid4`, so a re-run writes a
new `HypothesisVersion`, a new family — and, unless the caller names one, a new `ResearchProgram`.

That last one is the whole finding. `BudgetGate._reserve_locked` is the only place in the repository
that bounds trials across families, and it bounds them per program. A run that gets its own program
gets its own full ceiling, so one hypothesis can be re-tested without limit and nothing adds the
attempts up. Section 3 measures both halves of that: under one program the second family's overrun
is refused with the program short, and under two programs — the default every caller gets today —
the identical pair of reservations is allowed.

`intake.prior_declarations` is the fix, and it is deliberately a *reading* rather than a refusal.
Whether a repeated declaration should be refused, should inherit the earlier family, or is simply
legitimate replication is a research-policy question a human owns; the row is open in
`docs/future/ALPHAFORGE_FINAL_SYSTEM_TARGET.md`. So what is pinned below is that the repeat is
*seen* — named by version id, in the run's warnings, in the dry-run payload — and that the field
which makes the bound bind reaches intake from both surfaces a human starts a run from.

The claim this module does *not* make is that a repeat is prevented. Nothing here prevents one. Two
identical runs both complete, and the second says what it was.

Four sections:

1. What a repeat costs today: two families, two programs, two full budgets, and a warning that says
   so in the terms a person can act on.
2. What counts as the same declaration: three hashes must agree, only `FROZEN` rows count, and a
   near miss is not reported as a repeat.
3. Making the bound bind: a shared program is reused, its ceiling is shared, and the refusal fires.
4. The seam to a human: `--program-id` forwards from the command line and from the cockpit alike, an
   absent field does not arrive as a blank, and the warning survives the whole composed run rather
   than only `admit`.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from core.entities.models import Preregistration, ResearchProgram
from core.queue import job_kinds
from core.runtime import __main__ as cli
from core.runtime.intake import admit, prior_declarations
from core.runtime.result import RunResult
from core.runtime.wiring import start

from .test_runtime_integration import drive, request, rig

# `test_runtime_surfaces` puts the workspace root on `sys.path` at import time, which is the
# condition under which `generation_two.gui.components.research_panel` resolves its own
# `from ...core.runtime import …`. Importing the module for that side effect is how the panel is
# reachable from here at all; the two names taken from it are the panel's own public surface.
from .test_runtime_surfaces import ResearchRun, RunFields  # noqa: E402

#: The two doubles `ResearchRun.booter` returns. Neither is a part under test: the panel reads
#: `b8`, `attempts`, `report` and `calibration` off the runtime and hands them straight to `run`,
#: and this test's subject is the request it builds on the way there.
PANEL_RUNTIME = types.SimpleNamespace(b8=None, attempts=None, report=None)
PANEL_STARTUP = types.SimpleNamespace(healthy=True, to_dict=lambda: {})

#: A second hypothesis text, used wherever a test needs a declaration that is *not* the repeat. Kept
#: as a constant so the near-miss cases below differ from the base declaration in exactly one field
#: each, which is what makes them a control rather than three unrelated inputs.
OTHER_TEXT = "Short-interest changes lead returns in small-cap industrials over five days."


def admitted(runtime: Any, **overrides: Any) -> Any:
    """One `admit` against a real runtime, with the integration rig's declaration as the base."""
    return admit(runtime, request(**overrides))


def panel_fields(**overrides: Any) -> RunFields:
    """A form that passes `RunFields.problems`, so `start` reaches the request builder."""
    typed = {
        "hypothesis": "post-earnings drift reverses in high-turnover names",
        "author": "Ritesh G. Moger",
        "region": "USA",
        "expression": "rank(close - open)",
    }
    typed.update(overrides)
    return RunFields(**typed)


def panel_result() -> RunResult:
    """What the panel's `runner` returns once it has been handed the request under test."""
    return RunResult(state="INCONCLUSIVE", reason="recorded by the test, never run")


def join(run: ResearchRun, timeout: float = 10.0) -> None:
    """Wait on the panel's worker thread against a real deadline rather than a sleep."""
    thread = run._thread
    assert thread is not None, "start() reported a thread but none was recorded"
    thread.join(timeout)
    assert not thread.is_alive(), f"the run thread did not finish within {timeout}s"


# =============================================================================
# 1. What a repeat costs today.
# =============================================================================


def test_the_same_declaration_admitted_twice_writes_two_families_and_two_full_budgets(
    tmp_path: Path,
) -> None:
    """The defect, stated as arithmetic: 40 + 40 trials against a declaration budgeted for 40.

    Both calls pass the identical `ResearchInput`. Everything a reader might expect to be derived
    from the declaration's *content* is not: the version id, the family id and the program id are
    all fresh, because `new_id` is a `uuid4` and `family_id` hashes the version id. So the second
    admission arrives at a budget that has never been drawn on, and the two budgets have no
    relation to one another — not a shared ceiling, not a shared parent, nothing.

    The assertion to read is the last: two programs. That is the fact section 3 turns into a
    refusal, and it is the reason the count of attempts against one hypothesis is unbounded today.
    """
    current = rig(tmp_path)

    first = admitted(current.runtime)
    second = admitted(current.runtime)

    assert first.family_id != second.family_id
    assert first.hypothesis_version_id != second.hypothesis_version_id
    assert first.config_hash == second.config_hash
    assert first.rule_bundle_hash == second.rule_bundle_hash

    for intake in (first, second):
        state = current.runtime.budget.state(intake.family_id)
        assert (state.allocated, state.consumed, state.remaining) == (40, 0, 40)

    assert first.program_id != second.program_id
    programs = [row.entity_id for row in current.runtime.entities.list(ResearchProgram)]
    assert sorted(programs) == sorted([first.program_id, second.program_id])


def test_the_second_admission_names_the_first_and_says_what_bounds_nothing(
    tmp_path: Path,
) -> None:
    """The reading: the first run is silent, the second names its prior and the remedy.

    A warning that said only "this looks like a repeat" would leave a reader with nothing to do.
    This one carries the earlier version id, so the prior attempt can be found in the store, and it
    names `--program-id`, so the person reading it knows which seam makes the ceiling bind. The
    first admission must stay silent for the same reason: a warning on a first run would train
    whoever sees it to ignore the second.
    """
    current = rig(tmp_path)

    first = admitted(current.runtime)
    second = admitted(current.runtime)

    assert first.repeated == ()
    assert first.program_reused is False
    assert not [text for text in first.warnings if "frozen" in text and "before" in text]

    assert second.repeated == (first.hypothesis_version_id,)
    assert second.program_reused is False
    repeat = [text for text in second.warnings if "has been frozen" in text]
    assert len(repeat) == 1
    assert first.hypothesis_version_id in repeat[0]
    assert second.family_id in repeat[0]
    assert "--program-id" in repeat[0]
    assert "unbounded" in repeat[0]


def test_a_third_admission_reports_both_priors_oldest_first(tmp_path: Path) -> None:
    """Order is part of the claim: `repeated` is oldest first, so `[-1]` is the most recent.

    The warning quotes `repeated[-1]` as "most recently", which is only true if the tuple is
    ordered. `EntityStore.list` orders by `created_at, entity_id`, and this is the assertion that
    holds it to that — a store that returned rows in insertion-independent order would make the
    warning name an arbitrary prior while still reading as correct.
    """
    current = rig(tmp_path)

    first = admitted(current.runtime)
    second = admitted(current.runtime)
    third = admitted(current.runtime)

    assert third.repeated == (first.hypothesis_version_id, second.hypothesis_version_id)
    assert second.hypothesis_version_id in [text for text in third.warnings if "frozen" in text][0]
    assert "3 time(s)" not in " ".join(third.warnings)
    assert "2 time(s)" in " ".join(third.warnings)


# =============================================================================
# 2. What counts as the same declaration.
# =============================================================================


def test_a_draft_declaration_is_not_held_against_the_next_run(tmp_path: Path) -> None:
    """`--dry-run` must not poison the real run that follows it, and this is why it does not.

    A dry run admits the whole declaration and leaves the preregistration `DRAFT` on purpose. If
    `prior_declarations` counted drafts, the ordinary sequence — look at what you are about to
    freeze, then freeze it — would report the run as a repeat of itself. Only `FROZEN` counts, so
    the draft is invisible to the next run and the run after the freeze is not.
    """
    current = rig(tmp_path)

    drafted = admit(current.runtime, request(), freeze=False)
    after_draft = admitted(current.runtime)
    after_freeze = admitted(current.runtime)

    assert drafted.frozen is False
    assert after_draft.repeated == ()
    assert after_freeze.repeated == (after_draft.hypothesis_version_id,)

    states = {row.state for row in current.runtime.entities.list(Preregistration)}
    assert states == {"DRAFT", "FROZEN"}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("hypothesis_text", OTHER_TEXT),
        ("sweep_grid", {"decay": [0, 4, 20]}),
        ("region", "EUR"),
        ("universe", "TOP1200"),
        ("neutralization", "MARKET"),
    ],
)
def test_one_changed_field_is_a_different_declaration_not_a_repeat(
    tmp_path: Path, field: str, value: Any
) -> None:
    """Five near misses, each differing from the base in exactly one declared field.

    This is the control that keeps section 1 from being a test of "two admissions warn". The text
    is compared directly; the grid, the region, the universe and the neutralization reach the
    comparison through `config_hash` and `rule_bundle_hash` instead, which is the part worth
    pinning — a repeat detector that only read the prose would call a re-run over a wider sweep the
    same search, and a wider sweep is a different multiple-testing problem entirely.
    """
    current = rig(tmp_path)

    baseline = admitted(current.runtime)
    changed = admitted(current.runtime, **{field: value})

    assert baseline.repeated == ()
    assert changed.repeated == ()
    assert not [text for text in changed.warnings if "has been frozen" in text]


# =============================================================================
# 3. Making the bound bind.
# =============================================================================


def test_a_named_program_is_reused_rather_than_written_again(tmp_path: Path) -> None:
    """The seam that already existed: `ResearchInput.program_id` names an existing pool.

    `admit` writes a `ResearchProgram` only when the caller does not name one, and this is that
    branch asserted from the store rather than from the returned id — one program row for two
    admissions. The warning changes with it: it stops offering `--program-id` as a remedy, because
    the remedy has been taken, and says the ceiling is shared instead.
    """
    current = rig(tmp_path)

    first = admitted(current.runtime)
    second = admitted(current.runtime, program_id=first.program_id)

    assert second.program_id == first.program_id
    assert second.program_reused is True
    assert second.repeated == (first.hypothesis_version_id,)
    assert [row.entity_id for row in current.runtime.entities.list(ResearchProgram)] == [
        first.program_id
    ]

    repeat = [text for text in second.warnings if "has been frozen" in text][0]
    assert "gov_budget_program" in repeat
    assert "shared with those earlier attempts" in repeat
    assert "--program-id" not in repeat


def test_a_program_id_nobody_wrote_is_not_treated_as_a_reuse(tmp_path: Path) -> None:
    """A named program that does not exist yet is written, and reported as new, not reused.

    `program_reused` is read off `entities.get(...) is not None` before the write, so the flag
    answers "was this pool already drawn on" rather than "did the caller type an id". A caller who
    invents a program name for a first run gets `False`, which is the truthful answer — there are no
    earlier attempts charged to it — and the run still lands under the name they chose.
    """
    current = rig(tmp_path)

    named = admitted(current.runtime, program_id="researchprogram-a-name-a-human-chose")

    assert named.program_id == "researchprogram-a-name-a-human-chose"
    assert named.program_reused is False
    assert current.runtime.entities.get(named.program_id) is not None


def test_one_program_refuses_the_second_familys_overrun_and_two_programs_allow_it(
    tmp_path: Path,
) -> None:
    """The finding's whole weight, in one comparison: the same two reservations, twice.

    Two families each allocated 80 trials, under a program ceiling of 100 — the gate default a
    provisional program carries when `register_family` creates one as a side effect. Shared, the
    second reservation is refused with `program_remaining` short while the family itself still has
    every trial it was given; that is `_reserve_locked` doing the only cross-family arithmetic in
    the repository. Separate — which is what every caller gets today, because neither the CLI nor
    the GUI supplied a `program_id` before this change — the identical pair is allowed, and 160
    trials are spent against a declaration budgeted for 80.

    The control is the point. Without it this reads as a test of B5's refusal, which B5 already
    tests. With it, it is a measurement of what the default costs.
    """
    current = rig(tmp_path)
    budget = current.runtime.budget

    shared_a = admitted(current.runtime, trial_budget=80)
    shared_b = admitted(current.runtime, trial_budget=80, program_id=shared_a.program_id)

    allowed = budget.reserve(shared_a.family_id, 80, path="LOCAL")
    refused = budget.reserve(shared_b.family_id, 80, path="LOCAL")

    assert allowed.allowed is True
    assert refused.allowed is False
    assert refused.reason == "statistical budget exhausted"
    # The code names *which* ceiling bound, and here it is the program's while the family still
    # holds all 80 trials it was allocated. That distinction is the finding: a refusal reported as
    # plain `BUDGET_EXHAUSTED` sends the operator to re-authorise a family that is not the
    # constraint. The remedy stays `REQUEST_REAUTHORISATION` because a named human raising the
    # program ceiling is still the only thing that clears it.
    assert refused.reason_code == "PROGRAM_BUDGET_EXHAUSTED"
    assert refused.remedy == "REQUEST_REAUTHORISATION"
    assert (refused.family_remaining, refused.program_remaining) == (80, 20)

    own_a = admitted(current.runtime, trial_budget=80)
    own_b = admitted(current.runtime, trial_budget=80)

    assert own_a.program_id != own_b.program_id
    assert budget.reserve(own_a.family_id, 80, path="LOCAL").allowed is True
    assert budget.reserve(own_b.family_id, 80, path="LOCAL").allowed is True


# =============================================================================
# 4. The seam to a human.
# =============================================================================


def test_the_command_line_forwards_a_named_program_and_omits_an_absent_flag() -> None:
    """`--program-id` is the whole remedy the warning offers, so it has to arrive as typed.

    The absent case is the one with a trap in it. `admit` reads a blank `program_id` as "write a new
    program" and a named one as "charge to that program", so a flag left off must not reach
    `ResearchInput` as the empty string by way of `str(None or "")` — it must not be set at all.
    Whitespace is treated as absent for the same reason: a shell that expands to nothing should not
    create a program named `" "`.
    """
    parser = cli.build_parser()
    base = ["--research", "an idea", "--author", "Ritesh G. Moger"]

    bare = cli.request_from_args(parser.parse_args(base))
    named = cli.request_from_args(parser.parse_args([*base, "--program-id", "researchprogram-q3"]))
    blank = cli.request_from_args(parser.parse_args([*base, "--program-id", "   "]))

    assert bare.program_id == ""
    assert named.program_id == "researchprogram-q3"
    assert blank.program_id == ""

    help_text = parser.format_help()
    assert "--program-id" in help_text
    assert "only bound in the repository that spans families" in " ".join(help_text.split())


def test_the_dry_run_reports_a_repeat_in_both_of_its_renderings(tmp_path: Path) -> None:
    """A preview whose entire purpose is "show me what a real run would freeze" has to show this.

    The two renderings are asserted together because they fail apart: the JSON payload is what the
    GUI and any script read, and the text page is what a person reads, and a key added to one and
    not the other is the ordinary way a surface goes quietly stale. The text page carries it by way
    of `intake_warnings`, which is why no new line had to be added there.
    """
    current = rig(tmp_path)
    startup = start(current.runtime)
    declaration = request()

    frozen = admit(current.runtime, declaration, freeze=True)
    preview = admit(current.runtime, declaration, freeze=False)

    payload = json.loads(
        cli.render_dry_run(
            preview,
            wiring=current.runtime.report,
            startup=startup,
            request=declaration,
            as_json=True,
        )
    )

    assert payload["repeated_declarations"] == [frozen.hypothesis_version_id]
    assert payload["program_reused"] is False
    assert payload["frozen"] is False

    page = cli.render_dry_run(
        preview,
        wiring=current.runtime.report,
        startup=startup,
        request=declaration,
        as_json=False,
    )
    assert frozen.hypothesis_version_id in page
    assert "has been frozen 1 time(s) before" in page


def test_a_repeat_warning_survives_a_whole_run_to_the_result(tmp_path: Path) -> None:
    """`admit` noticing is worth nothing if the notice does not reach whoever reads the result.

    Two complete runs over one directory — the same declaration, the same store, a second process's
    worth of objects. The claim is the warning: it is absent from the first result, present on the
    second, names the earlier version, and survives `to_dict` because that is how it reaches the CLI
    and the GUI at all.

    The two runs end in *different* states and the reason is the fixture, said plainly rather than
    tidied away. `ReadGateway` hands back the same alpha ids both times, so the second run's children
    are alphas already recorded and no record-set fetch is enqueued for them — the run submits,
    polls, fetches and stops at `NO_PACKETS`. A real re-submission would return new alpha ids, so
    this is not a platform property and no claim is made from it. What the two trials do show is
    ordering that is real: the budget is spent before the duplicate is discovered.
    """
    first = drive(rig(tmp_path, summary_row=True))
    job_kinds.clear_handlers()
    second = drive(rig(tmp_path, summary_row=True))

    assert first.state == "HUMAN_DECISION_REQUIRED"
    assert (second.state, second.stop_reasons) == ("INCONCLUSIVE", ("NO_PACKETS", "MAX_ROUNDS"))
    assert first.family_id != second.family_id
    assert (first.trials.remote, second.trials.remote) == (2, 2)

    assert not [text for text in first.warnings if "has been frozen" in text]
    repeat = [text for text in second.warnings if "has been frozen" in text]
    assert len(repeat) == 1
    assert first.hypothesis_version_id in repeat[0]
    assert repeat[0] in json.loads(json.dumps(second.to_dict()))["warnings"]


def test_a_store_that_cannot_be_queried_yields_no_priors_rather_than_an_exception() -> None:
    """The reading is an addition to a path that already worked, so it may not break that path.

    `prior_declarations` is called inside `admit`, before anything is written, on whatever object
    the runtime carries as `entities`. A runtime assembled without one — or with a store that does
    not answer `list` — has to admit a declaration exactly as it did before this function existed.
    Silence is the right answer here and not a swallowed error: "no earlier declaration is known" is
    true of a store that cannot be read, and the alternative is a preview that raises.
    """
    hashes = {"hypothesis_text": "an idea", "config_hash": "c", "rule_bundle_hash": "r"}

    assert prior_declarations(None, **hashes) == ()
    assert prior_declarations(object(), **hashes) == ()


def test_the_cockpit_forwards_a_named_program_exactly_as_the_command_line_does() -> None:
    """Surface parity, because a bound only one surface can reach is a bound half the users lack.

    The panel and the CLI build the *same* `ResearchInput` for the same controller, so a field the
    CLI can set and the form cannot is a research control available only to whoever reads
    `--help`. Both halves of the CLI's contract are asserted here against the form instead: a typed
    name arrives as typed, and an untouched field arrives *absent* rather than as `""`, which is the
    difference between "charge this to that pool" and "write a new pool".

    `ResearchRun`'s `runner` is a recorder rather than a run. What is under test is the translation
    from typed strings to a request, and a real run would measure everything except that.
    """
    seen: list[Any] = []
    run = ResearchRun(
        schedule=lambda action: action(),
        booter=lambda **options: (PANEL_RUNTIME, PANEL_STARTUP),
        runner=lambda request, **options: seen.append(request) or panel_result(),
    )

    assert run.start(panel_fields()) is True
    join(run)
    assert seen[-1].program_id == ""

    assert run.start(panel_fields(program_id="  researchprogram-q3  ")) is True
    join(run)
    assert seen[-1].program_id == "researchprogram-q3"

    assert run.start(panel_fields(program_id="   ")) is True
    join(run)
    assert seen[-1].program_id == ""




