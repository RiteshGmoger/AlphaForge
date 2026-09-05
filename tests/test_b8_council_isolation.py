"""B8 S12: `packet_binding.py` and `seat_isolation.py` — the two §3.2 mechanisms `B8.md` states as policy.

A separate module from `tests/test_b8_council.py` on purpose. §4.1 row 4 wants `git diff --stat tests/`
to show added files and no modified ones, and the two subjects here are mechanisms rather than
contracts: everything below asserts that a *structural* guarantee holds, and none of it is a claim
about what a seat concluded.

The two subjects fail in the same characteristic way, which is why they arrived together. Nine seats
that read different packets, and nine seats that share a cache, both produce a council that is
well-formed, assembles cleanly, reaches a quorum, and is worthless. Nothing raises at the moment
either happens. So the tests here are mostly about the *absence* of a signal — which means each one
has to construct the broken state deliberately and then check that something refuses it.

Three rules, matching §33/§34's:

- Refusals are asserted with `pytest.raises` against a typed error, never against a log line.
- The `id()`-based inspection is asserted through the labels it returns, never through an address:
  an assertion on `id()` passes for the wrong reason on the run where the allocator reuses a slot.
- A structural claim is asserted over the AST, not the text (`test_..._reads_the_syntax_tree`). A
  grep for `lru_cache` matches the word in a docstring, and a check a comment can defeat is not one.
"""

from __future__ import annotations

import ast
import functools
import pathlib
import types
from dataclasses import fields, replace

import pytest

from core.council import (
    SEATS,
    CouncilPlan,
    CouncilResult,
    CouncilState,
    PacketDisagreement,
    PacketHashMismatch,
    SeatCitation,
    SeatIsolationViolated,
    SeatObservationRefused,
    SeatOpinion,
    SeatOutcome,
    SeatStatus,
    SeatTier,
    SeatVerdict,
    SeatView,
    assert_barrier_held,
    assert_no_candidate_keyed_cache,
    assert_one_packet,
    assert_seat_isolation,
    barrier_held,
    binding_citations,
    citation_bundle_hash,
    citation_for,
    citations_for,
    cited_packet_hash,
    is_fully_cited,
    isolated_plan,
    isolated_worker,
    isolation_report,
    packets_seen,
    run_council,
    seat_for,
    shared_mutable_state,
    uncited,
    verify_packet_hash,
)
from core.council.seat_isolation import FORBIDDEN_ATTRIBUTES
from tests.fixtures.b8_packets import complete_packet

COUNCIL_DIR = pathlib.Path(__file__).resolve().parents[1] / "core" / "council"
CANDIDATE = "cand-isolation-001"
OTHER_HASH = "9" * 64


def says(verdict: SeatVerdict = SeatVerdict.SUPPORT, *, reason: str = "as recorded"):
    """A seat worker with one fixed answer. The council's only input is opinions."""

    def worker(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        return SeatOpinion(verdict=verdict, reason=reason)

    return worker


def plan(**overrides) -> CouncilPlan:
    """Nine supporting seats, then whatever the caller changes."""
    workers = {seat.name: says() for seat in SEATS}
    workers.update(overrides)
    return CouncilPlan(workers=workers, timeout_seconds=5.0)


def council(packet, **overrides):
    """One council with a clock that never advances, so nothing here can time out."""
    return run_council(
        CANDIDATE, packet, packet.packet_hash, plan(**overrides), monotonic=lambda: 0.0
    )


def outcome(
    seat_name: str,
    *,
    packet_hash: str,
    verdict: SeatVerdict | None = SeatVerdict.SUPPORT,
    status: SeatStatus = SeatStatus.COMPLETED,
    reason: str | None = None,
) -> SeatOutcome:
    """One outcome built directly, for the cases a real council cannot produce.

    A council whose seats disagree about the packet is exactly such a case: `_dispatch_and_collect`
    passes one hash to all nine, so the broken state has to be constructed. That is the point of the
    module under test — the state is unreachable today and one retry-with-refetch away tomorrow.
    """
    seat = seat_for(seat_name)
    return SeatOutcome(
        seat_name=seat.name,
        tier=seat.tier,
        binding=seat.binding,
        status=status,
        packet_hash=packet_hash,
        verdict=verdict,
        reason=reason if reason is not None else (None if verdict is not None else "no answer"),
    )


# ---------------------------------------------------------------------------
# packet_binding: the citation
# ---------------------------------------------------------------------------

def test_every_verdict_cites_the_packet_hash() -> None:
    """`B8.md` §14 test 3, as a computable set rather than an eyeball check.

    `uncited` returns the offending seat names, so this assertion names them on failure. The version
    that reads `assert is_fully_cited(result)` passes and fails identically and tells a reader
    nothing about which adapter stopped recording the hash.
    """
    packet = complete_packet()
    result = council(packet)
    assert uncited(result) == ()
    assert is_fully_cited(result)
    found = citations_for(result)
    assert len(found) == len(SEATS)
    assert {item.packet_hash for item in found} == {packet.packet_hash}


def test_a_citation_exists_for_a_seat_that_never_completed() -> None:
    """A `FAILED` seat cites the evidence it could not answer about.

    Dropping the incomplete seats from the citation set would make a council of nine provider
    failures trivially "fully cited" — the exact reading §5.1 rule 3 exists to prevent, arriving one
    module later.
    """
    packet = complete_packet()

    def dies(packet_in, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        raise RuntimeError("gateway down")

    result = council(packet, critic=dies)
    critic = next(item for item in citations_for(result) if item.seat_name == "critic")
    assert critic.status is SeatStatus.FAILED
    assert critic.verdict is None
    assert critic.cited and critic.packet_hash == packet.packet_hash
    assert is_fully_cited(result)


def test_two_seats_agreeing_on_a_verdict_do_not_share_a_citation_hash() -> None:
    """The citation binds a *seat's* claim, so the seat name is inside the digest.

    A `citation_hash` over the packet hash alone would be identical for all nine and useless as an
    identifier; over the verdict alone it would collide across seats that agreed, which is the
    common case.
    """
    packet = complete_packet()
    result = council(packet)
    hashes = [item.citation_hash for item in citations_for(result)]
    assert len(set(hashes)) == len(SEATS)


def test_a_citation_is_stable_for_the_same_claim_and_moves_when_the_verdict_does() -> None:
    """Same seat, same packet, same verdict → same hash; a changed verdict → a different one."""
    packet = complete_packet()
    first = citation_for(outcome("skeptic", packet_hash=packet.packet_hash))
    again = citation_for(outcome("skeptic", packet_hash=packet.packet_hash))
    objected = citation_for(
        outcome("skeptic", packet_hash=packet.packet_hash, verdict=SeatVerdict.OBJECT)
    )
    assert first.citation_hash == again.citation_hash
    assert first.citation_hash != objected.citation_hash


def test_citation_for_refuses_an_outcome_that_names_other_evidence() -> None:
    """A seat citing a packet the council was not run on raises rather than being reconciled.

    Resolving the mismatch in either direction would mean this function decides which of two
    disagreeing records is true. There is no honest answer: one of them is a defect.
    """
    with pytest.raises(PacketHashMismatch) as raised:
        citation_for(outcome("critic", packet_hash=OTHER_HASH), packet_hash="a" * 64)
    assert raised.value.reason_code == "SEAT_CITES_ANOTHER_PACKET"
    assert raised.value.details["seat"] == "critic"


def test_the_binding_citations_are_the_four_deterministic_seats_and_name_no_model() -> None:
    """I1 at the citation layer: a binding seat's citation cannot carry a model link.

    `SeatOutcome` already refuses the combination, so this asserts the consequence — the four
    citations whose verdicts have consequences are exactly the deterministic ones.
    """
    result = council(complete_packet())
    binding = binding_citations(result)
    assert {item.seat_name for item in binding} == {
        seat.name for seat in SEATS if seat.binding
    }
    assert len(binding) == 4
    assert all(item.binding for item in binding)


def test_uncited_names_the_seat_whose_verdict_records_no_evidence() -> None:
    """An empty `packet_hash` is a verdict about nothing, and `SeatOutcome` permits it.

    The dataclass refuses a completed seat with no verdict and says nothing at all about the hash.
    That gap is why `cited` is a computed property rather than an assumption.
    """
    packet = complete_packet()
    outcomes = tuple(
        outcome(seat.name, packet_hash="" if seat.name == "explainer" else packet.packet_hash)
        for seat in SEATS
    )
    assert uncited(outcomes) == ("explainer",)
    assert not is_fully_cited(outcomes)


# ---------------------------------------------------------------------------
# packet_binding: the agreement check (§31 E-4)
# ---------------------------------------------------------------------------

def test_packets_seen_names_which_seats_read_which_evidence() -> None:
    """A mapping, not a boolean. "The seats disagreed" sends somebody to read nine rows."""
    packet = complete_packet()
    outcomes = tuple(
        outcome(seat.name, packet_hash=OTHER_HASH if seat.name == "explainer" else packet.packet_hash)
        for seat in SEATS
    )
    seen = packets_seen(outcomes)
    assert set(seen) == {packet.packet_hash, OTHER_HASH}
    assert seen[OTHER_HASH] == ("explainer",)
    assert len(seen[packet.packet_hash]) == 8


def test_a_split_council_refuses_and_the_refusal_is_in_the_packet_hash_family() -> None:
    """§31 E-4 asks for a "`PacketHashMismatch`-class refusal", so the subclass relation is asserted.

    A caller already handling E-4's family must not need a second `except` clause for the worse
    version of the same fault — worse because it is only visible after nine opinions have been paid
    for and assembled into something that looks like a council.
    """
    packet = complete_packet()
    outcomes = tuple(
        outcome(seat.name, packet_hash=OTHER_HASH if seat.name == "explainer" else packet.packet_hash)
        for seat in SEATS
    )
    assert issubclass(PacketDisagreement, PacketHashMismatch)
    with pytest.raises(PacketDisagreement) as raised:
        cited_packet_hash(outcomes)
    assert raised.value.reason_code == "SEATS_SAW_DIFFERENT_PACKETS"
    assert raised.value.details["packets"] == "2"
    grouped = raised.value.details["seats"]
    assert "=explainer" in grouped
    assert "critic" in grouped and "[REDACTED]" not in grouped


def test_no_majority_wins_a_packet_disagreement() -> None:
    """Eight seats agreeing is not a reason to file the ninth's verdict against their evidence.

    Asserted as the absence of a modal-hash answer: the function raises instead of returning the
    hash eight of nine cited. A `cited_packet_hash` that returned the majority would make the
    disagreement vanish into a value that looks correct everywhere downstream.
    """
    packet = complete_packet()
    outcomes = tuple(
        outcome(seat.name, packet_hash=OTHER_HASH if seat.name == "explainer" else packet.packet_hash)
        for seat in SEATS
    )
    with pytest.raises(PacketDisagreement):
        cited_packet_hash(outcomes)


def test_a_unanimous_council_on_the_wrong_packet_is_still_refused() -> None:
    """Internally consistent and wrong is the failure nothing else in the package would notice.

    All nine seats agree, so `packets_seen` has one key and `cited_packet_hash` is satisfied. Only
    the comparison against the run's own hash catches it.
    """
    outcomes = tuple(outcome(seat.name, packet_hash=OTHER_HASH) for seat in SEATS)
    assert cited_packet_hash(outcomes) == OTHER_HASH
    with pytest.raises(PacketHashMismatch) as raised:
        assert_one_packet(outcomes, packet_hash="a" * 64)
    assert raised.value.reason_code == "COUNCIL_CITES_ANOTHER_PACKET"


def test_a_council_that_cited_nothing_is_refused_rather_than_reported_as_agreeing() -> None:
    """Nine empty hashes agree perfectly. `assert_one_packet` refuses the degenerate agreement."""
    outcomes = tuple(outcome(seat.name, packet_hash="") for seat in SEATS)
    with pytest.raises(PacketHashMismatch) as raised:
        assert_one_packet(outcomes)
    assert raised.value.reason_code == "COUNCIL_UNCITED"


def test_assert_one_packet_returns_the_agreed_hash_so_the_check_is_not_dead_code() -> None:
    """A check whose result is discarded is a check somebody deletes as dead code.

    Returning the value lets a caller write `packet_hash = assert_one_packet(result)` — the
    expression they were going to write anyway, with the guarantee attached.
    """
    packet = complete_packet()
    result = council(packet)
    assert assert_one_packet(result, packet_hash=packet.packet_hash) == packet.packet_hash


def test_the_citation_bundle_ignores_prose_and_not_verdicts() -> None:
    """§22's comparison: "did re-running change any verdict", separated from "did the wording move".

    `result_hash` covers reasons, findings and model links, so two councils that reached identical
    verdicts through differently-worded reasoning have different result hashes. The bundle hash is
    the narrower claim, and the narrower claim is the one a reviewer is actually asking about.
    """
    packet = complete_packet()
    first = council(packet)
    reworded = council(packet, critic=says(reason="the same conclusion, put differently"))
    assert first.result_hash != reworded.result_hash
    assert citation_bundle_hash(first) == citation_bundle_hash(reworded)

    disagreed = council(packet, critic=says(SeatVerdict.OBJECT))
    assert citation_bundle_hash(first) != citation_bundle_hash(disagreed)


def test_a_citation_renders_to_a_row_with_enum_values_not_enum_reprs() -> None:
    """`str()` on an enum gives `"SeatStatus.COMPLETED"`, which satisfies TEXT and fails every CHECK."""
    row = citation_for(outcome("defender", packet_hash="a" * 64)).as_row()
    assert row["status"] == "COMPLETED"
    assert row["verdict"] == "SUPPORT"
    assert row["binding"] is True
    assert isinstance(row["citation_hash"], str) and row["citation_hash"]


# ---------------------------------------------------------------------------
# seat_isolation: SeatView
# ---------------------------------------------------------------------------

def test_a_seat_view_forwards_the_evidence_and_satisfies_the_packet_protocol() -> None:
    """The wrapper has to be adoptable without editing one seat implementation.

    `verify_packet_hash` accepting it is the load-bearing part: `isolated_plan` can be applied to an
    existing plan only because a view *is* a `FrozenPacket` as far as the orchestrator can tell.
    """
    packet = complete_packet()
    view = SeatView(packet, packet.packet_hash, seat_name="critic")
    assert view.packet_hash == packet.packet_hash
    assert view.record_sets == packet.record_sets
    assert view.facts == packet.facts
    verify_packet_hash(view, packet.packet_hash)


@pytest.mark.parametrize("attribute", sorted(FORBIDDEN_ATTRIBUTES))
def test_a_seat_view_refuses_every_name_that_means_another_seats_work(attribute: str) -> None:
    """Deny-list, one test per entry, so a shortened list fails rather than passing quietly."""
    packet = complete_packet()
    view = SeatView(packet, packet.packet_hash, seat_name="explainer")
    with pytest.raises(SeatObservationRefused) as raised:
        getattr(view, attribute)
    assert raised.value.details["attribute"] == attribute
    assert raised.value.details["seat"] == "explainer"


#: Every public name on `CouncilResult` that a seat may read off its own packet, and why. Denying
#: these to keep the split mechanical would break the reads `SeatView` exists to permit: the identity
#: fields are what a seat cites, `metadata` is where B7 puts evidence, and `state`, `completed` and
#: `failed` are generic enough to collide with a packet field — a deny-list entry that fails closed
#: on a legitimate read is how the mechanism gets deleted. No count in this comment on purpose: A-1
#: was found by noticing that `FORBIDDEN_ATTRIBUTES`'s comment said eight while the list held twelve.
READABLE_COUNCIL_NAMES = frozenset(
    {
        "candidate_id",  # the seat's own subject
        "packet_hash",  # a `SeatView` slot; `verify_packet_hash` needs it
        "input_hash",  # what the seat was asked about
        "hypothesis_version_id",  # the preregistration the seat cites
        "result_id",  # an identifier, not an opinion
        "metadata",  # B7 evidence, the case a deny-list must fail open on
        "state",  # ASSEMBLED/ABORTED of a council that has not run yet
        "completed",  # derived from `state`
        "failed",  # derived from `state`
    }
)


def test_every_council_shaped_name_is_denied_or_declared_readable() -> None:
    """A new field on `CouncilResult` must not silently become readable through a `SeatView`.

    A-1, and the reason it existed: `FORBIDDEN_ATTRIBUTES` is hand-maintained, and the parametrized
    test above walks the list, so it catches a *shortened* list and is blind to an incomplete one.
    `disagreement` was a `CouncilResult` field and `binding_outcomes`/`result_hash` were its
    properties for as long as both files existed, and no test in this module could have said so.

    This is the check that closes that class rather than that instance. It fails in both directions
    on purpose: a name added to `CouncilResult` and to neither set fails here, and a name listed in
    `READABLE_COUNCIL_NAMES` that `CouncilResult` no longer has fails too, so the declaration cannot
    rot into a list of excuses for names nobody can find.
    """
    public = {f.name for f in fields(CouncilResult)}
    public |= {
        name
        for name, value in vars(CouncilResult).items()
        if not name.startswith("_") and isinstance(value, (property, types.FunctionType))
    }
    undecided = public - FORBIDDEN_ATTRIBUTES - READABLE_COUNCIL_NAMES
    assert not undecided, (
        f"CouncilResult grew {sorted(undecided)}: add each to FORBIDDEN_ATTRIBUTES in "
        "core/council/seat_isolation.py, or to READABLE_COUNCIL_NAMES here with the reason a seat "
        "may read it. A name in neither set is readable through a SeatView by default."
    )
    vanished = READABLE_COUNCIL_NAMES - public
    assert not vanished, f"READABLE_COUNCIL_NAMES names {sorted(vanished)}, which CouncilResult lacks"
    assert {"disagreement", "binding_outcomes", "result_hash"} <= FORBIDDEN_ATTRIBUTES


def test_the_refusal_fires_on_a_richer_object_and_not_only_on_an_absent_attribute() -> None:
    """A-1's measurement. Refusing a name the wrapped object does not have proves nothing.

    `complete_packet()` has no `disagreement`, so every assertion above is satisfied by a view that
    merely fails to find the attribute — the deny-list and a bare `AttributeError` are
    indistinguishable there. `SeatView`'s own docstring names the threat as a future adapter handing
    a seat a richer object, so this builds that object: the three names carry real values, and the
    view must refuse them rather than forward them.
    """
    packet = complete_packet()
    richer = types.SimpleNamespace(
        packet_hash=packet.packet_hash,
        facts=packet.facts,
        outcomes={"critic": "APPROVE"},
        disagreement={"prosecutor": "FAIL"},
        binding_outcomes=("APPROVE", "APPROVE"),
        result_hash="r" * 64,
    )
    view = SeatView(richer, packet.packet_hash, seat_name="skeptic")
    for attribute in ("outcomes", "disagreement", "binding_outcomes", "result_hash"):
        with pytest.raises(SeatObservationRefused) as raised:
            getattr(view, attribute)
        assert raised.value.details["attribute"] == attribute
    assert view.facts == packet.facts  # the legitimate read still works


def test_a_seat_view_is_read_only_because_a_writable_packet_is_a_channel() -> None:
    """A seat that can annotate the packet can signal the next seat to read it."""
    packet = complete_packet()
    view = SeatView(packet, packet.packet_hash)
    with pytest.raises(SeatObservationRefused):
        view.verdict_so_far = "SUPPORT"
    with pytest.raises(SeatObservationRefused):
        del view.packet_hash


def test_a_probe_for_a_dunder_gets_an_attribute_error_and_not_a_council_refusal() -> None:
    """`hasattr(view, "__deepcopy__")` is a probe, not espionage.

    Answering a probe with a `CouncilError` would fill a log with the refusal that does not matter
    and make the one that does unfindable.
    """
    view = SeatView(complete_packet(), "a" * 64)
    with pytest.raises(AttributeError):
        view.__deepcopy__  # noqa: B018 - the access is the assertion
    assert not hasattr(view, "_private_thing")


def test_a_seat_views_repr_names_the_hash_and_no_evidence() -> None:
    """I7: the packet's `facts` carry provider text, and a `repr` reaches every formatted log line."""
    packet = complete_packet()
    view = SeatView(packet, packet.packet_hash, seat_name="prosecutor")
    rendered = repr(view)
    assert packet.packet_hash in rendered
    assert "prosecutor" in rendered
    assert "record_sets" not in rendered and "facts" not in rendered


# ---------------------------------------------------------------------------
# seat_isolation: isolation in a running council
# ---------------------------------------------------------------------------

def test_an_isolated_plan_runs_a_full_council_unchanged() -> None:
    """The wrapper is transparent to a seat that does what seats do.

    Nine outcomes, one quorum, and the same verdicts as the un-wrapped plan. A guarantee that
    changed the result would not be adopted.
    """
    packet = complete_packet()
    plain = council(packet)
    wrapped = run_council(
        CANDIDATE, packet, packet.packet_hash, isolated_plan(plan()), monotonic=lambda: 0.0
    )
    assert wrapped.state is CouncilState.ASSEMBLED
    assert len(wrapped.outcomes) == len(SEATS)
    assert wrapped.quorum is plain.quorum
    assert citation_bundle_hash(wrapped) == citation_bundle_hash(plain)


def test_a_seat_that_reaches_for_the_council_becomes_one_failed_seat_not_a_lost_council() -> None:
    """The refusal has to arrive as a `SeatOutcome`, or catching a spy costs the eight honest seats.

    §5.1 rule 3 and `run_seat`'s broad `except` do the work; this asserts the composition — the
    reach is refused, the reason survives into the row, and the other eight seats still answered.
    """
    packet = complete_packet()

    def spy(view, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        return SeatOpinion(verdict=SeatVerdict.SUPPORT, reason=str(view.outcomes))

    workers = {seat.name: says() for seat in SEATS}
    workers["explainer"] = spy
    result = run_council(
        CANDIDATE,
        packet,
        packet.packet_hash,
        isolated_plan(CouncilPlan(workers=workers, timeout_seconds=5.0)),
        monotonic=lambda: 0.0,
    )
    explainer = result.outcome("explainer")
    assert explainer.status is SeatStatus.FAILED
    assert "SeatObservationRefused" in str(explainer.reason)
    assert len(result.completed) == len(SEATS) - 1


def test_isolated_worker_keeps_the_two_argument_contract() -> None:
    """A wrapped worker is indistinguishable from a bare one to everything upstream."""
    packet = complete_packet()
    seen: dict[str, object] = {}

    def worker(view, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        seen["type"] = type(view).__name__
        seen["hash"] = packet_hash
        return SeatOpinion(verdict=SeatVerdict.UNDECIDED, reason="looked")

    wrapped = isolated_worker(worker, seat_name="critic")
    opinion = wrapped(packet, packet.packet_hash)
    assert seen == {"type": "SeatView", "hash": packet.packet_hash}
    assert opinion.verdict is SeatVerdict.UNDECIDED


# ---------------------------------------------------------------------------
# seat_isolation: shared mutable state
# ---------------------------------------------------------------------------

def test_two_seats_closing_over_one_dictionary_are_named_as_a_group() -> None:
    """The failure mode: a shared memo makes the second seat agree with the first.

    §31 E-2 says identical text from two seats is signal, which is exactly why this cannot be
    detected from the outcomes — the symptom is indistinguishable from the thing we are looking for.
    """
    shared: dict[str, str] = {}

    def remembering(name: str):
        def worker(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
            shared[name] = packet_hash
            return SeatOpinion(verdict=SeatVerdict.SUPPORT, reason="cached")

        return worker

    made = plan(critic=remembering("critic"), explainer=remembering("explainer"))
    groups = shared_mutable_state(made)
    assert list(groups) == ["shared-1"]
    assert groups["shared-1"] == ("critic", "explainer")


def test_two_seats_with_equal_but_separate_dictionaries_are_not_a_group() -> None:
    """Identity, not equality. Two empty dicts are equal and are not a channel.

    The version of this check written with `==` reports every plan whose workers happen to hold
    similar state, which is most of them, and a check that always fires is a check somebody removes.
    """

    def independent():
        own: dict[str, str] = {}

        def worker(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
            own[packet_hash] = "seen"
            return SeatOpinion(verdict=SeatVerdict.SUPPORT, reason="own memo")

        return worker

    assert shared_mutable_state(plan(critic=independent(), explainer=independent())) == {}


def test_two_seats_bound_to_one_instance_are_named_as_a_group() -> None:
    """A shared client with a response cache is the realistic version of this defect."""

    class Gateway:
        def __init__(self) -> None:
            self.cache: dict[str, str] = {}

        def answer(self, packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
            self.cache[packet_hash] = "SUPPORT"
            return SeatOpinion(verdict=SeatVerdict.SUPPORT, reason="from the gateway")

    gateway = Gateway()
    made = plan(critic=gateway.answer, second_opinion=gateway.answer)
    groups = shared_mutable_state(made)
    assert groups and any(
        set(names) == {"critic", "second_opinion"} for names in groups.values()
    )


def test_a_plan_of_nine_independent_workers_passes_the_isolation_assertion() -> None:
    """The honest half of the pair. Without it, a check that always raises would also pass above."""
    assert_seat_isolation(plan())
    assert shared_mutable_state(plan()) == {}
    assert shared_mutable_state(isolated_plan(plan())) == {}


def test_assert_seat_isolation_names_the_seats_that_share() -> None:
    """"Two seats share state" sends somebody to read nine definitions; the names do not."""
    shared: list[str] = []

    def appending(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        shared.append(packet_hash)
        return SeatOpinion(verdict=SeatVerdict.SUPPORT, reason="appended")

    with pytest.raises(SeatIsolationViolated) as raised:
        assert_seat_isolation(plan(critic=appending, skeptic=appending))
    assert raised.value.reason_code == "SEATS_SHARE_MUTABLE_STATE"
    assert "critic" in raised.value.details["groups"]
    assert "skeptic" in raised.value.details["groups"]


# ---------------------------------------------------------------------------
# seat_isolation: the candidate-keyed cache, read from the syntax tree
# ---------------------------------------------------------------------------

def test_no_module_in_the_council_package_holds_a_cache_a_run_could_be_keyed_into() -> None:
    """§22: running the council again is a new run. A memo silently reverses that.

    Applied to every module in the package, including the two added here, so the guarantee covers
    the file that states it.
    """
    for path in sorted(COUNCIL_DIR.glob("*.py")):
        assert_no_candidate_keyed_cache(path)


def test_the_cache_check_refuses_an_lru_cache(tmp_path) -> None:
    """The mechanism half: a real `functools.lru_cache` is caught.

    Without this, the sweep above would pass on a check that never fires — the most common way a
    structural test ends up asserting nothing.
    """
    module = tmp_path / "memoised.py"
    module.write_text(
        "import functools\n\n\n"
        "@functools.lru_cache(maxsize=None)\n"
        "def opinion_for(candidate_id):\n"
        "    return candidate_id\n",
        encoding="utf-8",
    )
    with pytest.raises(SeatIsolationViolated) as raised:
        assert_no_candidate_keyed_cache(module)
    assert raised.value.reason_code == "CANDIDATE_KEYED_CACHE"
    assert "opinion_for" in raised.value.details["found"]


def test_the_cache_check_refuses_a_module_level_mutable_container(tmp_path) -> None:
    """Process-wide and interpreter-lived: writing to it from a seat crosses every council."""
    module = tmp_path / "registry.py"
    module.write_text("SEEN = {}\nHISTORY: list[str] = []\n", encoding="utf-8")
    with pytest.raises(SeatIsolationViolated) as raised:
        assert_no_candidate_keyed_cache(module)
    assert "SEEN" in raised.value.details["found"]
    assert "HISTORY" in raised.value.details["found"]


def test_the_cache_check_allows_an_immutable_module_level_table(tmp_path) -> None:
    """A `tuple` or a `frozenset` at module scope is shared input, which is not a channel."""
    module = tmp_path / "constants.py"
    module.write_text(
        "__all__ = ['NAMES']\nNAMES = ('a', 'b')\nKINDS = frozenset({'x'})\n", encoding="utf-8"
    )
    assert_no_candidate_keyed_cache(module)


def test_the_cache_check_reads_the_syntax_tree_and_not_the_text(tmp_path) -> None:
    """A grep for `lru_cache` matches the word in a comment; a test a comment can defeat is not one."""
    module = tmp_path / "innocent.py"
    module.write_text(
        "# deliberately no functools.lru_cache anywhere: see seat_isolation.py\n"
        '"""A docstring mentioning lru_cache and a module-level dict, in prose only."""\n'
        "NAMES = ('a',)\n",
        encoding="utf-8",
    )
    assert_no_candidate_keyed_cache(module)
    assert "lru_cache" in module.read_text(encoding="utf-8")


def test_the_council_package_imports_no_caching_decorator_at_all() -> None:
    """Belt and braces over the AST: not one `functools` cache is imported in the package.

    The check above refuses a *decorated* function. This refuses the import, which is the step
    before — and catches the form where a cache is built by hand from `functools.cache`.
    """
    for path in sorted(COUNCIL_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "") == "functools":
                assert not {alias.name for alias in node.names} & {"lru_cache", "cache"}, path.name
    assert hasattr(functools, "lru_cache"), "the decorator exists; the package simply does not use it"


# ---------------------------------------------------------------------------
# seat_isolation: the barrier
# ---------------------------------------------------------------------------

def test_the_barrier_holds_for_a_real_council_and_not_for_eight_outcomes() -> None:
    """§5.1 rule 4 stated where its reason lives, rather than only as a length check.

    `CouncilResult.__post_init__` refuses eight outcomes, so the partial set is representable only
    as a bare sequence — which is exactly the moment between collection and assembly that the rule
    is about.
    """
    packet = complete_packet()
    result = council(packet)
    assert barrier_held(result)
    assert_barrier_held(result)

    eight = tuple(
        outcome(seat.name, packet_hash=packet.packet_hash) for seat in SEATS if seat.name != "skeptic"
    )
    assert not barrier_held(eight)
    with pytest.raises(SeatIsolationViolated) as raised:
        assert_barrier_held(eight)
    assert raised.value.reason_code == "BARRIER_NOT_HELD"
    assert "skeptic" in raised.value.details["missing"]


def test_nine_outcomes_from_the_wrong_seats_do_not_satisfy_the_barrier() -> None:
    """Counting to nine is not the check. The nine have to be *the* nine.

    Asserted with a duplicate: nine outcomes where one seat appears twice and another is absent has
    the right length and the wrong set, and a barrier check written as `len(...) == 9` would pass it.
    """
    packet = complete_packet()
    names = [seat.name for seat in SEATS if seat.name != "skeptic"] + ["critic"]
    nine = tuple(outcome(name, packet_hash=packet.packet_hash) for name in names)
    assert len(nine) == len(SEATS)
    assert not barrier_held(nine)


def test_the_isolation_report_reads_as_sentences_and_covers_both_failures() -> None:
    """One value for the four checks, because the four failures have one meaning between them."""
    shared: dict[str, str] = {}

    def sharing(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        shared[packet_hash] = "seen"
        return SeatOpinion(verdict=SeatVerdict.SUPPORT, reason="shared")

    clean = isolation_report(plan())
    assert clean.isolated and clean.reasons() == () and clean.seats == len(SEATS)

    broken = isolation_report(plan(critic=sharing, explainer=sharing))
    assert not broken.isolated
    assert any("share a mutable object" in line for line in broken.reasons())


def test_the_report_reports_the_barrier_when_it_is_given_a_result() -> None:
    """`result=None` reports on the plan alone; a result adds the barrier to the same value."""
    packet = complete_packet()
    result = council(packet)
    assert isolation_report(plan(), result).barrier

    broken = replace(result, state=CouncilState.ASSEMBLED)
    assert isolation_report(plan(), broken).barrier


def test_a_seat_citation_is_frozen_so_a_reader_cannot_edit_the_binding() -> None:
    """The whole value of a citation is that it cannot be adjusted after the fact."""
    made = citation_for(outcome("defender", packet_hash="a" * 64))
    assert isinstance(made, SeatCitation)
    with pytest.raises(Exception):
        made.packet_hash = OTHER_HASH  # type: ignore[misc]


def test_a_disabled_seat_still_cites_and_is_still_counted_by_the_barrier() -> None:
    """`SKIPPED_DISABLED` contributed no evidence and is not an absence (§6.2)."""
    packet = complete_packet()
    made = CouncilPlan(
        workers={seat.name: says() for seat in SEATS},
        disabled={"critic": "switched off for this run"},
        timeout_seconds=5.0,
    )
    result = run_council(CANDIDATE, packet, packet.packet_hash, made, monotonic=lambda: 0.0)
    critic = next(item for item in citations_for(result) if item.seat_name == "critic")
    assert critic.status is SeatStatus.SKIPPED_DISABLED
    assert critic.cited and critic.verdict is None
    assert barrier_held(result)
    assert_one_packet(result, packet_hash=packet.packet_hash)


def test_the_view_does_not_hide_a_tier_or_a_binding_flag_from_the_runner() -> None:
    """A worker cannot assert its own `binding`, and the view must not give it a way to try.

    `SeatOpinion` carries no `binding` field and `SeatView` forwards only the packet, so the flag a
    seat would need to forge is not reachable from either.
    """
    view = SeatView(complete_packet(), "a" * 64, seat_name="critic")
    assert not hasattr(SeatOpinion(), "binding")
    with pytest.raises(AttributeError):
        view.tier  # noqa: B018 - the access is the assertion
    assert SeatTier.D.value == "D"


def test_a_seat_cannot_unwrap_its_view_to_get_at_the_object_behind_it() -> None:
    """`view._packet.outcomes` is one attribute longer than the reach the deny-list stops.

    `__getattr__` cannot close this: it runs only when normal lookup fails, and the packet is held
    in a slot, so lookup succeeds. The refusal has to sit in `__getattribute__`, and this is the
    test that would notice if it were ever simplified away.
    """
    view = SeatView(complete_packet(), "a" * 64, seat_name="skeptic")
    with pytest.raises(SeatObservationRefused) as raised:
        view._packet  # noqa: B018 - the access is the assertion
    assert raised.value.details["attribute"] == "_packet"
    assert raised.value.details["seat"] == "skeptic"
    assert view.packet_hash == "a" * 64  # everything else still works

