"""B8 S11: the read models — the fold, the three words, the replay guard, the feed, the real provider.

§32's cases 198–207 live here, together with the rows they are the evidence for: I-23, I-24, I-25,
P-7, N-54, E-43, E-44, E-45, E-46, F-31, F-32, F-33 and R-8.

Everything in this file is arranged around one asymmetry. §5.10 asks for two different kinds of
property, and they need two different kinds of test:

1. **"`apply` is pure."** A claim about *absence*, which no amount of calling can establish — an
   `apply` that read a clock only on the first of the month passes every behavioural test in
   November. So case 198 is an AST scan of this package's own import statements plus a subprocess that
   asserts `sqlite3` never reaches `sys.modules`, and only then a two-fold determinism check.
2. **"`STALE` and `UNKNOWN` reach the UI as themselves."** A claim about what a *screen* receives, so
   it is asserted against the built DTOs — every one of the eighteen — rather than against
   `ReadModels`. A projection can be perfectly correct and still have an adapter that renders a gap as
   a zero, and R-8's cost ("indistinguishable from a real zero, forever") is paid at that boundary.

The ones worth reading twice:

- **200 asserts the *other* aggregate stays `FRESH`.** F-32's claim is "that aggregate is `STALE`;
  others are unaffected", and the fixture uses two different aggregate *kinds* precisely so a bug that
  quarantined a whole kind cannot pass.
- **203 folds the same window twice and compares hashes, and 205 compares two different arrival
  orders.** Those are different properties: the first is that `apply` is a function of its arguments,
  the second is that the *values* — not just the sequence bookkeeping — are a function of the log
  rather than of the network. The second is what `projections.rebuild_values` exists for.
- **204 makes `apply` impure on purpose.** `values_after` is monkeypatched to return a counter that
  moves on every call, and the assertion is that `replay` catches it, names the aggregates, and
  refuses to enable commands. A test that only constructed a mismatching verdict by hand would be
  asserting about a dataclass.
- **207 walks the DTOs recursively.** `refuse_fabricated` is run over all eighteen by
  `assert_contract`, and the test also checks the guard's own teeth — a hand-built row with a
  `finding_count` behind a `STALE` word must raise, or the guard passing on the real DTOs means
  nothing.
- **The structural family at the bottom is the same one every B8 stage carries.** One module touches
  the store, the ledger is not re-exported, no HTTP client, no `os.environ`, no clock, every error has
  a code and a docstring, `__all__` in house order.
"""

from __future__ import annotations

import ast
import inspect
import pathlib
import subprocess
import sys

import pytest

from core.b8_store import PROJECTION_STATES, B8Store
from core.judges.severity import SEVERITY_RULES, Severity
from core.readmodels import (
    DEFAULT_PAGE_SIZE,
    FRESHNESS_STATES,
    MAX_PAGE_SIZE,
    MAX_PAGES,
    MAX_REPLAY_WINDOW,
    MISMATCH_SEVERITY,
    NO_EVENTS_DETAIL,
    PROTOCOL_METHODS,
    PROTOCOL_RETURNS,
    UI_UNKNOWN,
    AggregateStale,
    AggregateState,
    Contribution,
    CursorInvalid,
    EventOutOfOrder,
    FabricatedNumber,
    Freshness,
    ProviderContractBroken,
    ProviderSnapshot,
    ReadModels,
    RealReadModelProvider,
    RefreshCursor,
    ReplayMismatch,
    advance,
    apply,
    assert_contract,
    bounded_window,
    count_of,
    cursor_for,
    differing,
    follow,
    page,
    quarantine,
    rebuild,
    refuse_fabricated,
    replay,
    require_enabled,
    require_fresh,
    row_for,
    staleness,
    ui_row,
    verify,
)
from core.readmodels import projections as projections_module
from core.readmodels import readmodel_ledger as ledger
from tests.fixtures.b8_events import (
    ALPHA_ID,
    DAY_ID,
    GAP_SEQUENCE,
    clean_stream,
    event,
    gapped_stream,
    shuffled_stream,
)
from tests.fixtures.b8_providers import delegates

PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "core" / "readmodels"
ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Every module in the package. `readmodel_ledger` is listed separately below because it is the one
#: allowed a store, and a heuristic that inferred which one that is would be the test agreeing with
#: whatever the code happens to do.
PURE_MODULES: tuple[str, ...] = (
    "contracts", "errors", "event_stream", "projections", "provider", "replay_guard", "staleness",
)
STORE_MODULE = "readmodel_ledger"

#: The one timestamp these tests pass anywhere. Fixed, because every function in this package takes
#: its time from a caller and a test that used the real clock would assert against a value it could
#: not predict.
WHEN = "2026-08-31T00:00:00+00:00"


def _module_paths() -> tuple[pathlib.Path, ...]:
    return tuple(sorted(path for path in PACKAGE.glob("*.py") if path.stem != "__init__"))


def _tree(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _house_key(name: str) -> tuple[int, str]:
    """The house order: constants, then classes, then functions, alphabetical within each."""
    if name.isupper():
        return (0, name)
    return (1 if name[:1].isupper() else 2, name)


@pytest.fixture()
def store() -> B8Store:
    """A fresh in-memory store per test. The startup tests below count rows in it."""
    return B8Store()


@pytest.fixture()
def clean() -> ReadModels:
    return rebuild(clean_stream())


@pytest.fixture()
def gapped() -> ReadModels:
    return rebuild(gapped_stream())


@pytest.fixture()
def provider(gapped: ReadModels) -> RealReadModelProvider:
    """A real provider over a fold that contains a gap, with all five delegates wired.

    Deliberately the *gapped* fold. A provider test over clean data proves that the happy path
    renders; the interesting question is what the eighteen DTOs say when one aggregate is `STALE`, and
    that is the state R-8 is about.
    """
    return RealReadModelProvider(
        ProviderSnapshot(state=gapped, delegates=delegates(), last_updated=WHEN)
    )


# -- §32 cases 198-207 ----------------------------------------------------------------------


def test_apply_is_pure() -> None:
    """Case 198: no clock, no DB, no network anywhere in the fold's import graph.

    Three checks, because "pure" fails three different ways and only one of them is visible from
    calling the function.

    The AST scan is the primary one: this package's own modules import no `sqlite3`, no `datetime`, no
    `time`, no `random` and no HTTP client, and none of them reads `os.environ`. The subprocess is the
    second — `sqlite3` must not be in `sys.modules` after importing the package, which catches a
    *transitive* database import that the scan of direct imports cannot see. A "no `random` in
    `sys.modules`" assertion is deliberately absent: `random` arrives transitively through `uuid` and
    `email` in the standard library, so it would fail for reasons that have nothing to do with this
    package.

    The behavioural check comes last and is the weakest of the three, which is why it is not the only
    one.
    """
    forbidden_roots = {
        "sqlite3", "datetime", "time", "random", "secrets", "requests", "httpx", "urllib", "http",
        "socket", "os",
    }
    offenders: list[str] = []
    for path in _module_paths():
        if path.stem == STORE_MODULE:
            continue
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Import):
                offenders.extend(
                    f"{path.name}:{node.lineno}:{alias.name}"
                    for alias in node.names if alias.name.split(".")[0] in forbidden_roots
                )
            if isinstance(node, ast.ImportFrom):
                if str(node.module or "").split(".")[0] in forbidden_roots:
                    offenders.append(f"{path.name}:{node.lineno}:{node.module}")
            if isinstance(node, ast.Attribute) and node.attr in {"environ", "getenv"}:
                offenders.append(f"{path.name}:{node.lineno}:{node.attr}")
    assert offenders == []

    probe = (
        "import sys; import core.readmodels; "
        "print('sqlite3' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, cwd=str(ROOT), check=True
    )
    assert result.stdout.strip().endswith("False"), result.stdout

    first = rebuild(clean_stream())
    second = rebuild(clean_stream())
    assert first.fingerprint == second.fingerprint
    assert first.canonical() == second.canonical()


def test_apply_idempotent_by_event_id(clean: ReadModels) -> None:
    """Case 199, E-44: the same event twice changes nothing, and says so by identity.

    `apply` returns *the same object* for an already-applied event, not an equal copy. That is worth
    asserting rather than just "the counts did not change": a refresh loop uses the identity to tell
    "nothing arrived" from "something arrived that folded to the same values", and an implementation
    that rebuilt an equal state would make a UI redraw on every poll while looking correct.

    The second half is the one a re-delivery would break: the collected list must not grow. A counter
    would double here, which is exactly why §24 step 8 forbids one.
    """
    repeated = clean_stream()[0]
    again = apply(clean, repeated)
    assert again is clean

    doubled = rebuild(clean_stream() + clean_stream())
    assert doubled.fingerprint == clean.fingerprint
    assert doubled.event_count == clean.event_count == 6
    alpha = doubled.state_for("alpha", ALPHA_ID)
    assert list(alpha.value("transitions")) == ["SUBMITTED", "OS_TESTING", "PRODUCTION"]


def test_gap_marks_only_that_aggregate_stale(gapped: ReadModels) -> None:
    """Case 200, E-43, F-32, I-24: the gapped aggregate is `STALE`; the other stays `FRESH`.

    Two aggregate *kinds* in the fixture, so a bug that marked every aggregate of a kind — or the whole
    container — cannot pass. The gap detail must name the missing sequence: F-32's remedy is "wait for
    it to fill", and a report that cannot say *what* is missing leaves nobody able to check whether it
    did.
    """
    alpha = gapped.state_for("alpha", ALPHA_ID)
    day = gapped.state_for("submission_day", DAY_ID)
    assert alpha.freshness is Freshness.STALE
    assert day.freshness is Freshness.FRESH
    assert alpha.gaps == (GAP_SEQUENCE,)
    assert f"sequence {GAP_SEQUENCE} missing" in alpha.gap_detail
    assert alpha.last_applied_event_id in alpha.gap_detail
    assert gapped.snapshot_state == Freshness.STALE.value
    assert [found.key for found in gapped.not_fresh()] == [alpha.key]


def test_no_events_is_unknown_not_stale(clean: ReadModels) -> None:
    """Case 201, F-33, P-7: an aggregate nothing has touched is `UNKNOWN`, and never `None`.

    Three distinctions in one test, because collapsing any of them produces the same wrong screen.
    `UNKNOWN` is not `STALE` (nothing is missing — nothing has arrived). `UNKNOWN` is not `None`
    (`state_for` synthesises the state, so a caller cannot render a blank panel by forgetting a
    `None` check). And the detail sentence is the store's own wording, so a row synthesised in memory
    and one read from `rm_projection_state` cannot be told apart by a reader trying to work out which
    is which.
    """
    absent = clean.state_for("candidate", "candidate-never-seen")
    assert absent is not None
    assert absent.freshness is Freshness.UNKNOWN
    assert absent.gaps == ()
    assert absent.gap_detail == NO_EVENTS_DETAIL
    assert absent.last_applied_event_id is None
    assert staleness(ReadModels(), "anything") == "UNKNOWN"
    assert ReadModels().snapshot_state == UI_UNKNOWN
    assert Freshness.UNKNOWN is not Freshness.STALE


def test_stale_and_unknown_both_reach_the_ui_as_themselves(
    gapped: ReadModels, provider: RealReadModelProvider
) -> None:
    """Case 202, §5.10, §15 rules 4 and 14, R-8: the word, never a zero and never a blank.

    Asserted at three levels, because the word can be lost at any of them: the row (`ui_row`), the
    adapter (`row_for`, which *omits* the values block rather than blanking it), and the DTO (the
    freshness word travelling on `provenance_block.status` for the thirteen DTOs that have no
    `snapshot_state` field).

    The `values` key being absent is the specific assertion R-8 asks for. A key present with `0` or
    `""` is the shape a table renders as a measurement; an absent key with `values_available: False`
    beside it is a screen that has to decide what to say.
    """
    stale_row = ui_row(gapped, "alpha", ALPHA_ID)
    unknown_row = ui_row(gapped, "candidate", "candidate-never-seen")
    assert stale_row["state"] == stale_row["renders_as"] == "STALE"
    assert unknown_row["state"] == unknown_row["renders_as"] == "UNKNOWN"
    assert stale_row["last_applied_event_id"] != UI_UNKNOWN
    assert unknown_row["last_applied_event_id"] == UI_UNKNOWN
    for row in (stale_row, unknown_row):
        assert row["detail"]
        assert "" not in {str(value) for value in row.values()}

    adapter_row = row_for(gapped.state_for("alpha", ALPHA_ID))
    assert "values" not in adapter_row
    assert adapter_row["values_available"] is False
    assert "values" in row_for(gapped.state_for("submission_day", DAY_ID))

    quarantined = quarantine(gapped)
    assert quarantined["stale"] == [f"alpha/{ALPHA_ID}"]
    assert quarantined["stale_count"] == 1
    assert quarantined["snapshot_state"] == "STALE"
    assert provider.audit_log().provenance_block.status == UI_UNKNOWN
    assert provider.alpha_portfolio().provenance_block.status == "STALE"
    assert provider.system_health().components[-1]["state"] == "STALE"


def test_replay_reproduces_byte_for_byte(clean: ReadModels) -> None:
    """Case 203, I-23, F-31: two folds of one window are byte-identical, and the guard says so.

    `replay` folds the *same* window twice rather than comparing a bounded tail to the live read
    models. That is not a shortcut — a tail folded from zero shows a gap in every aggregate whose
    earlier events fall outside the window, so the obvious version of this check would report `STALE`
    for a healthy projection and would have to be ignored, which is how a startup guard becomes
    decoration.
    """
    verdict = replay(clean_stream())
    assert verdict.matched
    assert verdict.commands_enabled is True
    assert verdict.severity is None
    assert verdict.expected == verdict.observed == clean.fingerprint
    assert verdict.differing == ()
    assert verdict.details()["severity"] is None

    checkpoint = verify(clean_stream(), clean.fingerprint)
    assert checkpoint.matched
    assert bounded_window(clean_stream(), limit=2) == clean_stream()[-2:]
    assert len(bounded_window(clean_stream(), limit=0)) == 1


def test_replay_mismatch_is_fatal_and_blocks_enabling(
    monkeypatch: pytest.MonkeyPatch, clean: ReadModels
) -> None:
    """Case 204, I-25, E-46, §24 step 7: an impure fold is caught, named, and stops the boot.

    `values_after` is replaced with one that moves on every call, which is the real defect F-31
    describes — a projection that reads something outside its arguments. The guard must notice from the
    *outside*, by folding twice and comparing, because that is all a startup sequence can do.

    Then the three consequences, in order: `commands_enabled` is `False`, the severity is `FATAL` from
    B8's one severity table rather than a local string, and `require_enabled` **raises**. A function
    returning a flag would leave the block to a caller's `if`, and the caller is the one place where
    carrying on is most tempting.
    """
    counter = {"n": 0}
    original = projections_module.values_after

    def impure(current, event):  # type: ignore[no-untyped-def]
        counter["n"] += 1
        values = original(current, event)
        values["impurity"] = counter["n"]
        return values

    monkeypatch.setattr(projections_module, "values_after", impure)
    verdict = replay(clean_stream())
    assert not verdict.matched
    assert verdict.commands_enabled is False
    assert verdict.severity is MISMATCH_SEVERITY is Severity.FATAL
    assert SEVERITY_RULES["REPLAY_MISMATCH"] is Severity.FATAL
    assert verdict.differing
    with pytest.raises(ReplayMismatch) as raised:
        require_enabled(verdict)
    assert raised.value.code == "REPLAY_MISMATCH"
    assert raised.value.reason_code == "REPLAY_MISMATCH"
    assert raised.value.details["severity"] == "FATAL"
    monkeypatch.setattr(projections_module, "values_after", original)

    one_short = tuple(
        found for found in clean_stream()
        if not (found.aggregate_type == "alpha" and found.entity_version == 3)
    )
    narrowed = differing(clean, rebuild(one_short))
    assert narrowed == (f"alpha/{ALPHA_ID}",)
    with pytest.raises(ReplayMismatch):
        require_enabled(verify(one_short, clean.fingerprint))


def test_out_of_order_events_applied_per_aggregate_sequence(clean: ReadModels) -> None:
    """Case 205, E-43: arrival order changes nothing — not the bookkeeping, not the values.

    The shuffled stream delivers sequence 3 before 1 and 2, and folds to the *same fingerprint*. That
    covers both halves of the claim: `last_applied_event_id` is the event at the highest sequence
    rather than the last one received, and the collected `transitions` list is in log order rather than
    in delivery order — which is what `rebuild_values` is for. A fold that merged payloads on arrival
    would produce a lifecycle timeline in the order the network happened to deliver it.

    The last section is the case a late arrival makes: filling the gap must produce a state identical
    to never having had one, with no repair step and no special case.
    """
    shuffled = rebuild(shuffled_stream())
    assert shuffled.fingerprint == clean.fingerprint
    alpha = shuffled.state_for("alpha", ALPHA_ID)
    assert alpha.sequences == (1, 2, 3)
    assert alpha.last_applied_sequence == 3
    assert alpha.last_applied_event_id == f"alpha/{ALPHA_ID}#3"
    assert list(alpha.value("transitions")) == ["SUBMITTED", "OS_TESTING", "PRODUCTION"]
    assert alpha.value("to_state") == "PRODUCTION"

    filler = next(
        found for found in clean_stream()
        if found.aggregate_type == "alpha" and found.entity_version == GAP_SEQUENCE
    )
    healed = apply(rebuild(gapped_stream()), filler)
    assert healed.fingerprint == clean.fingerprint
    assert healed.state_for("alpha", ALPHA_ID).freshness is Freshness.FRESH

    with pytest.raises(EventOutOfOrder):
        AggregateState(
            aggregate_type="alpha",
            aggregate_id=ALPHA_ID,
            applied=(
                Contribution(sequence=1, event_id="one", event_type="ALPHA_SUBMITTED"),
                Contribution(sequence=1, event_id="two", event_type="ALPHA_SUBMITTED"),
            ),
        )


def test_real_provider_satisfies_b2_protocol(provider: RealReadModelProvider) -> None:
    """Case 206: structural conformance to B2's eighteen, checked by calling all eighteen.

    `RealReadModelProvider` is not a subclass. `ReadModelProvider` is a `runtime_checkable` `Protocol`,
    and inheriting from it would make `isinstance` pass by declaration — "duck typing by luck" in the
    other direction. So the check is `isinstance` *and* `assert_contract`, which calls every method and
    type-checks what comes back, because a `runtime_checkable` protocol verifies attribute presence
    only.

    `PROTOCOL_METHODS` is derived from the protocol object rather than transcribed, which is what makes
    a method added to B2 a failure here instead of a silent hole. The five delegated DTOs must come
    back with `mock_marker` erased — the fixture delegates hand over the mock marker on purpose, so
    that assertion is not vacuous.
    """
    from core.contracts.read_models import ReadModelProvider

    assert len(PROTOCOL_METHODS) == 18
    assert set(PROTOCOL_RETURNS) == set(PROTOCOL_METHODS)
    assert ReadModelProvider not in RealReadModelProvider.__mro__
    assert isinstance(provider, ReadModelProvider)
    assert assert_contract(provider) is provider
    for name in PROTOCOL_METHODS:
        produced = getattr(provider, name)()
        assert isinstance(produced, PROTOCOL_RETURNS[name]), name
        assert produced.mock_marker == "", name

    assert delegates()["control_tower"]().mock_marker != ""
    assert provider.control_tower().snapshot_state == "STALE"

    class Missing:
        def council(self) -> None:
            return None

    with pytest.raises(ProviderContractBroken) as raised:
        assert_contract(Missing())
    assert raised.value.reason_code == "PROTOCOL_METHOD_MISSING"


def test_no_fabricated_number_anywhere(provider: RealReadModelProvider) -> None:
    """Case 207, N-54, R-8: no DTO field carries a number the events do not support.

    `assert_contract` runs `refuse_fabricated` over all eighteen DTOs, so the first assertion below is
    the case in one line. The rest is the part that makes it mean something: the guard is shown to
    *fire* on a hand-built row whose `STALE` word sits beside a count, and the three fold facts
    (`events_applied`, `last_applied_sequence`, `missing_sequences`) are shown to be allowed — they
    describe the fold, not the thing folded.

    Then the two adapter-level refusals R-8 is really about. `count_of` and `require_fresh` raise on a
    non-`FRESH` aggregate rather than returning `0`, and `submission_board` reports the *absence* of
    gate rows as a sentence in `missing_evidence` instead of an empty list of checks that would read as
    "nothing failed".
    """
    assert assert_contract(provider) is provider

    refuse_fabricated({"state": "STALE", "events_applied": 2, "last_applied_sequence": 3}, where="t")
    refuse_fabricated({"state": "FRESH", "finding_count": 0}, where="t")
    with pytest.raises(FabricatedNumber) as raised:
        refuse_fabricated({"rows": [{"state": "STALE", "finding_count": 0}]}, where="t")
    assert raised.value.reason_code == "FABRICATED_NUMBER"
    with pytest.raises(FabricatedNumber):
        refuse_fabricated({"state": "UNKNOWN", "values": {"pnl": 0}}, where="t")

    stale = provider.snapshot.state.state_for("alpha", ALPHA_ID)
    with pytest.raises(AggregateStale):
        count_of(stale, "transitions")
    with pytest.raises(AggregateStale):
        require_fresh(provider.snapshot.state, "alpha", ALPHA_ID)
    with pytest.raises(AggregateStale):
        stale.value("transitions")

    board = provider.submission_board("candidate-never-seen")
    assert board.checks_in_order == []
    assert board.missing_evidence
    assert board.weight_observed is None
    assert board.weight_verdict == UI_UNKNOWN
    assert board.human_review_state == "NEEDS HUMAN REVIEW"
    assert provider.council("candidate-never-seen").unavailable_count == 1
    assert provider.dataset_funnel().catalogue_available is False
    assert provider.research_frontier().untested_dimensions == []
    assert provider.alpha_portfolio().empirical_os_prior == {}
    assert provider.provider_health().spend_summary == {}


# -- the rows the cases above do not cover on their own --------------------------------------


def test_deleted_aggregate_reads_unknown_and_is_fatal(clean: ReadModels) -> None:
    """E-45: every event for an aggregate gone means `UNKNOWN` *and* a replay mismatch.

    B8 deletes nothing, so this state can only be produced by something else — which is why the row
    calls it `FATAL` rather than merely `UNKNOWN`. Both halves are asserted: the aggregate reads
    `UNKNOWN` (not empty, not a zero), and a checkpoint fingerprint from before the deletion no longer
    verifies, so `require_enabled` refuses to enable commands.
    """
    survivors = tuple(
        found for found in clean_stream() if found.aggregate_type != "alpha"
    )
    after = rebuild(survivors)
    assert staleness(after, ALPHA_ID) == "UNKNOWN"
    assert after.state_for("alpha", ALPHA_ID).gap_detail == NO_EVENTS_DETAIL
    assert differing(clean, after) == (f"alpha/{ALPHA_ID}",)
    with pytest.raises(ReplayMismatch):
        require_enabled(verify(survivors, clean.fingerprint))


def test_the_refresh_feed_is_bounded_and_forward_only(clean: ReadModels) -> None:
    """§28 and §3.1: the UI cannot ask for everything, and a cursor cannot rewind.

    Every one of these is a *refusal* rather than a cap, and that is the point of the test. A feed that
    silently trimmed an over-large page, or that quietly served the newest fifty for "everything",
    would make a UI thousands of events behind indistinguishable from one that is caught up — §15 rule
    4 defeated by the transport.

    `more` is asserted as a carried fact: the first page of three events with `page_size=2` reports
    `more=True`, and the page that lands exactly on the last event reports `more=False` rather than
    inferring it from a short page.
    """
    assert cursor_for("alpha", ALPHA_ID).page_size == DEFAULT_PAGE_SIZE
    with pytest.raises(CursorInvalid):
        RefreshCursor(aggregate_type="", aggregate_id=ALPHA_ID)
    with pytest.raises(CursorInvalid):
        RefreshCursor(aggregate_type="alpha", aggregate_id=ALPHA_ID, after_sequence=-1)
    with pytest.raises(CursorInvalid):
        RefreshCursor(
            aggregate_type="alpha", aggregate_id=ALPHA_ID, page_size=MAX_PAGE_SIZE + 1
        )
    with pytest.raises(CursorInvalid):
        RefreshCursor(aggregate_type="alpha", aggregate_id=ALPHA_ID).advanced_to(-1)

    cursor = cursor_for("alpha", ALPHA_ID, page_size=2)
    first = page(clean_stream(), cursor)
    assert len(first.events) == 2
    assert first.more is True
    assert first.next_cursor.after_sequence == 2
    second = page(clean_stream(), first.next_cursor)
    assert len(second.events) == 1
    assert second.more is False

    step = advance(ReadModels(), clean_stream(), cursor)
    assert step.applied == 2
    assert step.more is True
    assert step.caught_up is False
    assert set(step.state.aggregates) == {f"alpha/{ALPHA_ID}"}

    walked = follow(ReadModels(), clean_stream(), cursor)
    assert walked.applied == 3
    assert walked.caught_up is True
    assert walked.state.state_for("alpha", ALPHA_ID).freshness is Freshness.FRESH
    with pytest.raises(CursorInvalid) as raised:
        follow(ReadModels(), clean_stream(), cursor, max_pages=MAX_PAGES + 1)
    assert raised.value.reason_code == "PAGE_WALK_TOO_LONG"

    bounded = follow(ReadModels(), clean_stream(), cursor, max_pages=1)
    assert bounded.more is True
    assert bounded.caught_up is False


def test_a_page_only_carries_its_own_aggregate(clean: ReadModels) -> None:
    """The feed filters by aggregate as well as by sequence.

    `b8_store.events` returns a wider list than one panel needs, and an event for another aggregate
    reaching a projection is `AGGREGATE_MISMATCH`. Dropping it here rather than trusting the caller is
    what lets `readmodel_ledger.refresh` hand the whole result of one query to a per-aggregate cursor.
    """
    fetched = page(clean_stream(), cursor_for("submission_day", DAY_ID))
    assert {found.aggregate_type for found in fetched.events} == {"submission_day"}
    assert len(fetched.events) == 3
    assert fetched.more is False


def test_startup_records_projections_then_verifies(store: B8Store) -> None:
    """§24 steps 6, 7 and 8 through the real store, in the spec's order.

    The order is the assertion. `rm_projection_state` must describe a fold that was *then* verified —
    recording after a `FATAL` mismatch would persist rows derived from an `apply` nobody trusts, and
    verifying before recording would leave the table describing a fold nobody checked.

    Step 8 is asserted as a property of what comes back rather than as a call: the day count is `len()`
    of the `submission_day` aggregates, whose ids are the dates, so "how many days" and "which days"
    cannot disagree. A stored counter is precisely what §24 step 8 says a crash corrupts.
    """
    for day, used in (("2026-08-01", 1), ("2026-08-02", 2)):
        store.record_submission_day(
            submission_date=day, day_rule="ONE_PER_DAY", rule_source="5.md",
            submissions_used=used, recorded_at=f"{day}T10:00:00+00:00",
        )
    store.record_transition(
        alpha_id="alpha-1", from_state="SUBMITTED", to_state="OS_TESTING",
        observed_at="2026-08-04T10:00:00+00:00", evidence_kind="API",
    )

    report = ledger.startup(store, updated_at=WHEN)
    assert report["aggregates"] == 3
    assert report["events_applied"] == 3
    assert report["commands_enabled"] is True
    assert report["snapshot_state"] == "LIVE"
    assert report["quarantine"]["stale_count"] == 0
    assert report["quarantine"]["unknown_count"] == 0

    stored = store.projection(aggregate_kind="submission_day", aggregate_id="2026-08-01")
    assert stored["state"] == "FRESH"
    assert stored["gap_detail"] is None
    assert stored["updated_at"] == WHEN
    assert stored["last_applied_sequence"] == 1

    folded = ledger.rebuild_from_store(store)
    assert folded.fingerprint == report["fingerprint"]
    built = ledger.provider_for(store, delegates=delegates(), updated_at=WHEN, check=True)
    days = built.alpha_portfolio().distinct_submission_days
    assert days["count"] == len(days["days"]) == 2
    assert days["days"] == ["2026-08-01", "2026-08-02"]
    assert days["state"] == "FRESH"


def test_the_ledger_reads_the_store_and_folds_nothing_else(store: B8Store) -> None:
    """The store seam: rows in, envelopes out, the store's order preserved.

    `events_from` does not sort. The store already returns `ORDER BY aggregate_type, aggregate_id,
    sequence`, and a defensive sort here would hide an out-of-order stream from `rebuild` — which is
    E-43's whole visibility through the real path.

    `refresh` passes `after_sequence` to the *store* rather than filtering in memory, so §28's bound
    holds for the database too. Asserted by reading a cursor past the newest event and getting an empty
    page back.
    """
    store.record_submission_day(
        submission_date="2026-08-01", day_rule="ONE_PER_DAY", rule_source="5.md",
        submissions_used=1, recorded_at="2026-08-01T10:00:00+00:00",
    )
    rows = store.events()
    envelopes = ledger.events_from(rows)
    assert [found.event_id for found in envelopes] == [str(row["event_id"]) for row in rows]
    assert envelopes[0].entity_version == int(rows[0]["sequence"])
    assert envelopes[0].payload_hash == str(rows[0]["payload_hash"])

    cursor = cursor_for("submission_day", "2026-08-01")
    step = ledger.refresh(store, ReadModels(), cursor)
    assert step.applied == 1
    assert step.caught_up is True
    exhausted = ledger.refresh(store, step.state, step.cursor)
    assert exhausted.applied == 0
    assert exhausted.caught_up is True
    walked = ledger.catch_up(store, ReadModels(), cursor)
    assert walked.applied == 1

    written = ledger.record_projections(store, step.state, updated_at=WHEN)
    assert written == ("submission_day/2026-08-01",)
    assert ledger.verify_startup(store).commands_enabled is True
    assert set(ledger.DELEGATE_SOURCES) == set(delegates())


def test_a_missing_delegate_is_refused_not_an_empty_dto(gapped: ReadModels) -> None:
    """§11.1: a read model another part owns is a refusal when nobody wired that part in.

    An empty `QuartermasterDTO` would render as a system with no capacity and no reservations — a
    measurement, and wrong in the direction that makes a researcher act. The refusal names the module
    that owns the delegate, which is what `DELEGATE_SOURCES` is for.

    `check=False` is the default on `provider_for` for the same reason this test exists:
    `assert_contract` calls all eighteen methods, so a single-panel refresh with two delegates wired
    would fail a check it never needed.
    """
    bare = RealReadModelProvider(ProviderSnapshot(state=gapped, last_updated=WHEN))
    with pytest.raises(ProviderContractBroken) as raised:
        bare.quartermaster()
    assert raised.value.reason_code == "DELEGATE_MISSING"
    assert bare.council().unavailable_count == 1
    assert bare.compliance().rules
    with pytest.raises(ProviderContractBroken):
        assert_contract(bare)


def test_supplied_rows_and_absent_rows_are_different_answers(gapped: ReadModels) -> None:
    """§24 step 8 and R-8 at the provider's seam: `None` rows and no rows are not the same.

    `COUNCIL_ASSEMBLED`'s payload carries the result and the quorum, not the seats, so seat counts come
    from `cn_seat_outcome` rows the ledger pre-reads. That makes "nobody supplied seats" a real state,
    and it must not render as `0 failed` — `len(())` is `0`, which is indistinguishable from a measured
    zero unless the two cases are kept apart. They are: `unavailable_count` is `1` when nothing was
    supplied and a count of the actually-unavailable seats when rows were.
    """
    without = RealReadModelProvider(
        ProviderSnapshot(state=gapped, delegates=delegates(), last_updated=WHEN)
    )
    assert without.snapshot.table("council_seats") is None
    assert without.snapshot.supplied("council_seats") is False
    assert without.council().unavailable_count == 1

    supplied = RealReadModelProvider(ProviderSnapshot(
        state=gapped,
        delegates=delegates(),
        tables={"council_seats": (
            {"seat": "s1", "status": "COMPLETED"},
            {"seat": "s2", "status": "FAILED"},
            {"seat": "s3", "status": ""},
        )},
        last_updated=WHEN,
    ))
    seated = supplied.council()
    assert supplied.snapshot.supplied("council_seats") is True
    assert (seated.completed_count, seated.failed_count, seated.unavailable_count) == (1, 1, 1)
    assert seated.human_review_required is True

    empty = RealReadModelProvider(ProviderSnapshot(
        state=gapped, delegates=delegates(), tables={"council_seats": ()}, last_updated=WHEN
    ))
    assert empty.snapshot.table("council_seats") == ()
    assert empty.council().unavailable_count == 0


def test_the_provider_is_a_function_of_its_snapshot(provider: RealReadModelProvider) -> None:
    """§5.10's byte-for-byte property carried to the surface, not stopping at `ReadModels`.

    Two calls to a folded method return equal DTOs — including `provenance_block`, which is why
    `created_at` is passed explicitly rather than left to `Provenance`'s own `_now` factory. A provider
    that stamped its own time would make a rendered screen unequal to itself, and every test comparing
    a screen across a rebuild would have to exclude the timestamp and would stop noticing when
    something else changed.
    """
    for name in ("alpha_portfolio", "system_health", "compliance", "audit_log", "council"):
        first = getattr(provider, name)()
        second = getattr(provider, name)()
        assert first == second, name
        assert first.provenance_block.created_at == WHEN, name


def test_settled_words_survive_the_fold() -> None:
    """§15 rules 2 and 3: `NOT_EVALUATED`, `WITHDRAWN` and `INVALIDATED` are not overwritten.

    A payload merge alone leaves the *previous* word in place — a withdrawn approval still reading
    `BOUND`, a gate that could not be evaluated still reading `PASS`. `SETTLED` writes the word last,
    after the payload and after the collected lists, because the event's identity was validated against
    B2's registry and its body was not.
    """
    bound = event("candidate", "cand-1", 1, event_type="APPROVAL_BOUND")
    withdrawn = event(
        "candidate", "cand-1", 2, event_type="APPROVAL_WITHDRAWN",
        payload={"approval_state": "BOUND"},
    )
    state = rebuild((bound, withdrawn))
    found = state.state_for("candidate", "cand-1")
    assert found.value("approval_state") == "WITHDRAWN"
    assert found.value("last_event_type") == "APPROVAL_WITHDRAWN"

    ungraded = rebuild((event("candidate", "cand-2", 1, event_type="GATE_NOT_EVALUATED"),))
    assert ungraded.state_for("candidate", "cand-2").value("gate_state") == "NOT_EVALUATED"

    private = event(
        "candidate", "cand-3", 1, event_type="APPROVAL_BOUND",
        payload={"_retry": 3, "last_event_type": "LIES", "region": "USA"},
    )
    kept = rebuild((private,)).state_for("candidate", "cand-3")
    assert "_retry" not in kept.values
    assert kept.value("last_event_type") == "APPROVAL_BOUND"
    assert kept.value("region") == "USA"


# -- the structural family every B8 stage carries --------------------------------------------


def test_package_module_inventory_is_the_module_list() -> None:
    """Every file in the package is on one of the two lists, and nothing else.

    The guard for the guards. A module added tomorrow would otherwise be exempt from every structural
    test below simply by not being named.
    """
    found = {path.stem for path in _module_paths()}
    assert found == set(PURE_MODULES) | {STORE_MODULE}


@pytest.mark.parametrize("module", PURE_MODULES + (STORE_MODULE,))
def test_all_declared_in_house_order(module: str) -> None:
    """`__all__` sorted the way every other B8 stage sorts it, and covering what it names."""
    imported = __import__(f"core.readmodels.{module}", fromlist=["__all__"])
    declared = list(getattr(imported, "__all__"))
    assert declared == sorted(declared, key=_house_key), module
    for name in declared:
        assert hasattr(imported, name), f"{module}.{name}"


def test_package_exports_are_in_house_order_and_resolve() -> None:
    """The package surface, sorted, complete, and free of the one module that holds a store."""
    import core.readmodels as package

    declared = list(package.__all__)
    assert declared == sorted(declared, key=_house_key)
    for name in declared:
        assert hasattr(package, name), name


def test_exactly_one_module_touches_the_store() -> None:
    """One writer per stage, visible in an import line — the house rule `sentinel_ledger` set.

    `readmodel_ledger` is the only file here that names `core.b8_store`, and it holds the class behind
    `if TYPE_CHECKING` so even it does not import a connection at runtime. The narrow exception is the
    one value it *does* import: `PROJECTION_STATES`, for the drift guard. A constant is not a
    connection, and the allow-list is what stops that from becoming "the ledger imports whatever it
    likes".
    """
    offenders: list[str] = []
    for path in _module_paths():
        if path.stem == STORE_MODULE:
            continue
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.ImportFrom) and "b8_store" in str(node.module or ""):
                offenders.append(f"{path.name}:{node.lineno}:{node.module}")
            if isinstance(node, ast.Import):
                offenders.extend(
                    f"{path.name}:{node.lineno}:{alias.name}"
                    for alias in node.names if "b8_store" in alias.name
                )
    assert offenders == []
    source = (PACKAGE / f"{STORE_MODULE}.py").read_text(encoding="utf-8")
    assert "if TYPE_CHECKING:" in source
    assert "from ..b8_store import PROJECTION_STATES" in source


def test_projection_states_match_the_store() -> None:
    """The copy is checked: `FRESHNESS_STATES` equals `b8_store.PROJECTION_STATES`, in order.

    `contracts.py` mirrors the store's word list instead of importing it, because case 198 forbids a DB
    module anywhere in `apply`'s import graph. A copy is a real risk, so it is paid for in the two
    places that can afford it — `readmodel_ledger` asserts it at import time, and this asserts it again
    where a reader will see it. Order matters as well as membership: `advance_projection` writes the
    word into a `CHECK`ed column, and a reordered tuple would still pass a set comparison.
    """
    assert tuple(FRESHNESS_STATES) == tuple(PROJECTION_STATES)
    assert tuple(item.value for item in Freshness) == tuple(FRESHNESS_STATES)


def test_ledger_names_are_not_re_exported_from_the_package() -> None:
    """`from core.readmodels import startup` fails, and the docstring says why.

    The store seam stays off the package surface, so "did something impure creep into the fold?" is
    answerable by reading one import line rather than a call graph.
    """
    import core.readmodels as package

    for name in ("startup", "rebuild_from_store", "record_projections", "verify_startup",
                 "provider_for", "readmodel_snapshot", "events_from", "envelope_from_row",
                 "refresh", "catch_up", "DELEGATE_SOURCES"):
        assert not hasattr(package, name), name
    assert STORE_MODULE in str(package.__doc__)
    with pytest.raises(ImportError):
        exec("from core.readmodels import startup", {})


def test_no_http_client_and_no_environment_read() -> None:
    """No network and no `os.environ` in any module here, including the one with a store.

    A read model answers from rows that are already local. A module that could reach a network is a
    module one refactor away from a screen that blocks on a timeout, and one that could read
    `os.environ` is one refactor away from holding a credential it never needed (I7).
    """
    forbidden_roots = {"requests", "httpx", "urllib", "http", "socket", "aiohttp", "openai",
                       "anthropic", "os"}
    offenders: list[str] = []
    for path in _module_paths():
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Import):
                offenders.extend(
                    f"{path.name}:{node.lineno}:{alias.name}"
                    for alias in node.names if alias.name.split(".")[0] in forbidden_roots
                )
            if isinstance(node, ast.ImportFrom):
                if str(node.module or "").split(".")[0] in forbidden_roots:
                    offenders.append(f"{path.name}:{node.lineno}:{node.module}")
            if isinstance(node, ast.Attribute) and node.attr in {"environ", "getenv"}:
                offenders.append(f"{path.name}:{node.lineno}:{node.attr}")
    assert offenders == []


def test_no_clock_in_the_package() -> None:
    """Every timestamp is a caller argument, in the module with a store as much as in the fold.

    `datetime.now`, `time.time` and `uuid4` are absent everywhere here. A ledger that stamped its own
    `updated_at` would make two identical rebuilds write two different rows, and §5.10's byte-for-byte
    property would be untestable through the real path.
    """
    offenders: list[str] = []
    for path in _module_paths():
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Attribute) and node.attr in {
                "now", "utcnow", "time", "uuid4", "monotonic",
            }:
                owner = getattr(node.value, "id", "") or getattr(node.value, "attr", "")
                if owner in {"datetime", "date", "time", "uuid"}:
                    offenders.append(f"{path.name}:{node.lineno}:{owner}.{node.attr}")
    assert offenders == []


def test_every_error_carries_a_code_and_a_docstring() -> None:
    """Each refusal in `errors.py` is nameable in an incident, and its `code` is unique.

    A shared code would make two different refusals indistinguishable in an audit — and one of these
    is `FATAL` while the others are recorded outcomes, which is exactly the distinction a shared code
    would erase.
    """
    from core.readmodels import errors

    classes = [getattr(errors, name) for name in errors.__all__]
    codes = [cls.code for cls in classes]
    assert len(set(codes)) == len(codes), codes
    for cls in classes:
        assert cls.__doc__ and len(cls.__doc__.strip()) > 40, cls.__name__
        assert issubclass(cls, errors.ReadModelError)
    assert errors.ReplayMismatch.code == "REPLAY_MISMATCH"


def test_every_module_documents_its_reasoning() -> None:
    """A docstring on every module, and the spec citation a reader follows back."""
    from core.readmodels import READ_MODEL_CITATION

    for module in PURE_MODULES + (STORE_MODULE,):
        imported = __import__(f"core.readmodels.{module}", fromlist=["__doc__"])
        assert imported.__doc__ and len(imported.__doc__.strip()) > 200, module
    assert "§9.9" in READ_MODEL_CITATION
    assert "§5.10" in READ_MODEL_CITATION
    assert "R-8" in READ_MODEL_CITATION


def test_the_three_spec_signatures_exist_with_the_spec_shape() -> None:
    """§9.9's three: `apply`, `rebuild`, `staleness` — with the one documented divergence.

    §9.9 writes `staleness(aggregate_id)`, and this package's takes the state first. The spec's
    signature would have to reach for state it was not given, and §5.10 puts everything derived from
    `apply` under "no connection", so the state is a parameter. Recorded in
    `docs/backend/B8_RESULTS.md`; the return type is the spec's literal exactly.
    """
    assert list(inspect.signature(apply).parameters) == ["state", "event"]
    assert list(inspect.signature(rebuild).parameters)[:1] == ["events"]
    assert list(inspect.signature(staleness).parameters)[:2] == ["state", "aggregate_id"]
    assert staleness(ReadModels(), "x") in set(FRESHNESS_STATES)
    assert MAX_REPLAY_WINDOW == 2000
    assert inspect.signature(rebuild).parameters["initial"].default is None
