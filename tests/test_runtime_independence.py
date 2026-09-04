"""Two advisory opinions from one model are one voice, and the run now says so.

§5.2 row 3's floor is two model opinions, and `MINIMUM_MODEL_OPINIONS`' own docstring gives the
reason: "the Second Opinion seat exists precisely so that agreement can be agreement *between
providers*". `second_opinion`'s seat purpose says it again — "independent providers, so agreement is
not one model twice". Three mechanisms aim at the property (`SEAT_ROLES`, `PINNED_SINGLE_MODEL_ROLES`,
`--seat-model`) and none of them was checked at answer time, so a council answered three times by one
endpoint cleared a floor written to stop exactly that.

`quorum_report` is not the place to fix it and this module does not test it there. The floor is B8's
specified reducer, advisory seats hold no veto (I1), and no gate verdict moves when two opinions turn
out to be one — what moves is a human's reading of the seat rows. So the measurement is a runtime
observation and these tests assert what a reader is told: a warning naming the seats, the link and
the remedy, the same fact on the `COUNCIL` event, and the answering model printed beside each seat
row so the duplication is visible where the verdicts are.

Section 1 builds councils directly, because the branch table is the contract. Section 2 drives the
real rig from `tests/test_runtime_integration` — real stores, real queue, real gates, real council —
so the wiring is asserted against a run rather than a mock of one.
"""

from __future__ import annotations

from typing import Any

from core.council.contracts import (
    SEATS,
    CouncilResult,
    QuorumVerdict,
    SeatOutcome,
    SeatStatus,
    SeatVerdict,
)
from core.council.quorum import MINIMUM_MODEL_OPINIONS, quorum_report
from core.runtime.__main__ import render
from core.runtime.council_plan import ADVISORY_SEATS, BINDING_SEATS
from core.runtime.independence import (
    OpinionSources,
    advisory_sources,
    independence_note,
)

from .test_runtime_integration import Chains, answer, drive, rig, seats_of

PACKET = "p" * 64


def council(
    *,
    links: dict[str, str] | None = None,
    verdicts: dict[str, SeatVerdict] | None = None,
) -> CouncilResult:
    """A real nine-seat `CouncilResult`, so the reduction under test is the specified one.

    Defaults put every seat at a position: the four binding seats `SUPPORT` with no model (I1 —
    `SeatOutcome.__post_init__` refuses a binding row that names one), the two adversarial seats
    `OBJECT` because that is their function, and the three advisory seats `SUPPORT` behind whatever
    ``links`` names. ``quorum`` is passed as a literal only to satisfy §8.1's
    ``ASSEMBLED == quorum is not None`` equivalence; every assertion below reads `quorum_report`,
    which recomputes the table from the outcomes and never looks at this field.
    """
    links = links or {}
    verdicts = verdicts or {}
    outcomes = []
    for seat in SEATS:
        verdict = verdicts.get(
            seat.name,
            SeatVerdict.OBJECT if seat.adversarial else SeatVerdict.SUPPORT,
        )
        outcomes.append(
            SeatOutcome(
                seat_name=seat.name,
                tier=seat.tier,
                binding=seat.binding,
                status=SeatStatus.COMPLETED,
                packet_hash=PACKET,
                verdict=verdict,
                model_link=None if seat.binding else links.get(seat.name),
                reason="as scripted",
            )
        )
    return CouncilResult(
        candidate_id="cand-1",
        packet_hash=PACKET,
        input_hash="i" * 64,
        outcomes=tuple(sorted(outcomes, key=lambda item: item.seat_name)),
        quorum=QuorumVerdict.ADVISORY_CLEAR,
    )


# =============================================================================
# 1. The measurement, and the four things it can say.
# =============================================================================


def test_the_counted_set_is_the_same_set_the_opinion_floor_counted() -> None:
    """The drift guard. If B8 changes which seats count, this fails instead of quietly diverging.

    `advisory_sources` rebuilds `quorum_report`'s predicate from the two public names that function
    reads rather than importing its private `_is_adversarial`, which keeps `core/council/` unedited
    and leaves exactly one way for the two to disagree: an upstream change to the rule. Asserted in
    both directions — with three seats taking a side and with one of them declining to — because a
    predicate that is right about the full set and wrong about a subset is the interesting failure.
    """
    full = council(links={name: f"p{index}:m" for index, name in enumerate(ADVISORY_SEATS)})
    sources = advisory_sources(full.outcomes)
    assert sources.counted == quorum_report(full).opinions_counted == 3
    assert sorted(sources.seats) == sorted(ADVISORY_SEATS)
    # Not the binding four and not the adversarial two: the first hold no model by invariant, and
    # the second are supposed to object, so counting either would measure the wrong thing.
    assert not set(sources.seats) & set(BINDING_SEATS)

    partial = council(
        links={name: "deepseek:v4" for name in ADVISORY_SEATS},
        verdicts={"critic": SeatVerdict.UNDECIDED},
    )
    narrowed = advisory_sources(partial.outcomes)
    assert narrowed.counted == quorum_report(partial).opinions_counted == 2
    assert "critic" not in narrowed.seats


def test_one_model_in_three_seats_is_reported_as_one_voice_with_the_remedy() -> None:
    """The default shape of a single-credential deployment, named for what it is.

    Four things have to be in the sentence: how many opinions were counted, which link answered all
    of them, that the floor was met by one model, and what to do about it. The fifth is the one a
    reader needs most and would otherwise supply themselves incorrectly — that no verdict moves —
    because the alternative reading is "my result is invalid", and it is not: the gate chain is
    deterministic and the four binding seats hold no model.
    """
    sources = advisory_sources(council(links={name: "deepseek:v4" for name in ADVISORY_SEATS}).outcomes)

    assert (sources.distinct_models, sources.distinct_providers) == (1, 1)
    assert sources.shared_links == ("deepseek:v4",)
    assert sources.seats_for("deepseek:v4") == tuple(sorted(ADVISORY_SEATS))

    note = independence_note(sources)
    assert note is not None
    assert "3 advisory opinions were counted" in note
    assert "deepseek:v4" in note
    for name in ADVISORY_SEATS:
        assert name in note
    assert "one voice" in note and "not corroboration" in note
    assert "No verdict is affected" in note
    assert "--seat-model SEAT=MODEL" in note


def test_two_models_at_one_provider_are_not_the_two_providers_the_floor_assumes() -> None:
    """Distinct links, one lab. The floor is satisfied and the property behind it is not.

    This is the case a per-seat pin produces when every configured model belongs to the same
    provider — including the pin B8 ships, since `PINNED_MODEL_BY_ROLE` names a DeepSeek model for
    the seat whose whole purpose is an independent one.
    """
    sources = advisory_sources(
        council(
            links={
                "critic": "deepseek:v4",
                "explainer": "deepseek:r2",
                "second_opinion": "deepseek:v4-pro",
            }
        ).outcomes
    )

    assert (sources.distinct_models, sources.distinct_providers) == (3, 1)
    assert sources.shared_links == ()

    note = independence_note(sources)
    assert note is not None
    assert "3 models at one provider (deepseek)" in note
    assert "training lineage" in note
    assert "independent providers" in note
    # Every seat and its link, so the reader does not have to open the seat rows to check.
    assert "explainer=deepseek:r2" in note


def test_one_shared_link_among_distinct_providers_still_names_the_pair() -> None:
    """Two of three were the same model. That is one voice out of two, and it is worth a line."""
    sources = advisory_sources(
        council(
            links={
                "critic": "deepseek:v4",
                "explainer": "openai:o5",
                "second_opinion": "deepseek:v4",
            }
        ).outcomes
    )

    assert (sources.distinct_models, sources.distinct_providers) == (2, 2)
    assert sources.shared_links == ("deepseek:v4",)

    note = independence_note(sources)
    assert note is not None
    assert "critic, second_opinion = deepseek:v4" in note
    assert "one voice rather than two" in note
    assert "explainer" not in note


def test_three_distinct_providers_have_nothing_to_report() -> None:
    """The good case is silent. A warning that fires every run is a warning nobody reads."""
    sources = advisory_sources(
        council(
            links={
                "critic": "deepseek:v4",
                "explainer": "openai:o5",
                "second_opinion": "anthropic:opus",
            }
        ).outcomes
    )

    assert (sources.distinct_models, sources.distinct_providers) == (3, 3)
    assert independence_note(sources) is None


def test_a_single_opinion_is_left_to_the_quorum_to_refuse() -> None:
    """Below the floor there is nothing to add: `INCOMPLETE_EVIDENCE` already stopped this council.

    Saying "your one opinion was not independent" about a council that did not clear would spend a
    reader's attention on the second-worst thing about it.
    """
    result = council(
        links={name: "deepseek:v4" for name in ADVISORY_SEATS},
        verdicts={"critic": SeatVerdict.UNDECIDED, "explainer": SeatVerdict.UNDECIDED},
    )
    sources = advisory_sources(result.outcomes)

    assert sources.counted == 1 < MINIMUM_MODEL_OPINIONS
    assert quorum_report(result).verdict is QuorumVerdict.INCOMPLETE_EVIDENCE
    assert independence_note(sources) is None


def test_a_source_list_that_does_not_line_up_is_refused_at_construction() -> None:
    """Parallel tuples that are not parallel would attribute one seat's model to another seat.

    Which is this module's whole subject, arriving from the opposite direction — so it raises here
    rather than reporting a link the seat never used.
    """
    try:
        OpinionSources(seats=("critic", "explainer"), links=("deepseek:v4",))
    except ValueError as failure:
        assert "does not line up" in str(failure)
    else:  # pragma: no cover - the constructor is expected to refuse
        raise AssertionError("a mismatched source list was accepted")

    assert OpinionSources().to_dict() == {
        "counted": 0,
        "sources": {},
        "distinct_models": 0,
        "distinct_providers": 0,
        "shared_links": [],
    }


# =============================================================================
# 2. The same fact through a real run.
# =============================================================================


def _council_payloads(current: Any) -> list[dict[str, Any]]:
    return [dict(payload) for name, payload in current.events if name == "COUNCIL"]


def test_a_run_answered_by_one_model_warns_once_and_records_the_sources(tmp_path) -> None:
    """Two candidates, one model behind all six advisory answers, one warning.

    The count is the assertion. `_warn` deduplicates, and the fact is about how this process
    composed its chains rather than about either candidate, so a second identical line would be a
    second problem where there is one. The `COUNCIL` event carries the per-candidate detail, which is
    where a reader goes to see *which* seats shared the link.
    """
    current = rig(tmp_path, summary_row=True)
    chains = Chains({"*": answer("SUPPORT", reason="the measured gate passed")})

    result = drive(current, chain_factory=chains)

    duplicated = [note for note in result.warnings if "one model link answered every one" in note]
    assert len(duplicated) == 1, result.warnings
    assert "scripted:m1" in duplicated[0]

    payloads = _council_payloads(current)
    assert len(payloads) == 2
    for payload in payloads:
        advisory = payload["advisory"]
        assert advisory["counted"] == 3
        assert advisory["distinct_models"] == 1
        assert advisory["shared_links"] == ["scripted:m1"]
        assert advisory["sources"] == {name: "scripted:m1" for name in ADVISORY_SEATS}


def test_the_seat_rows_name_the_model_that_answered_them(tmp_path) -> None:
    """`render` prints the link beside the verdict, and prints none for the binding four.

    Without this the duplication is only in a warning, and a reader comparing three `SUPPORT` rows
    has no way to see that one endpoint produced all three. `provider:model` and nothing else reaches
    the line — `council_plan._model_link` leaves `base_url` out, so I7 holds on a rendered report.
    """
    current = rig(tmp_path, summary_row=True)
    chains = Chains({"*": answer("SUPPORT", reason="the measured gate passed")})

    result = drive(current, chain_factory=chains)
    text = render(result)

    seats = seats_of(result)
    for name in ADVISORY_SEATS:
        assert seats[name].model == "scripted:m1"
        assert f"seat {name:<24}" in text
    assert text.count("via scripted:m1") == 6
    for name in BINDING_SEATS:
        assert seats[name].model is None
    assert "never-read" not in text and "api_key" not in text


def test_a_run_with_no_model_configured_reports_no_sources_and_no_warning(tmp_path) -> None:
    """The unconfigured deployment. Nothing was laundered, so nothing is claimed.

    Three `SKIPPED_DISABLED` seats take no side, so the counted set is empty and the quorum refuses
    on `INCOMPLETE_EVIDENCE` — which is the honest outcome and is already reported. What this asserts
    is that the new measurement stays quiet there instead of reporting "0 distinct models" as a
    finding.
    """
    current = rig(tmp_path, summary_row=True)

    result = drive(current)

    assert not [note for note in result.warnings if "advisory opinions" in note]
    for payload in _council_payloads(current):
        assert payload["advisory"] == {
            "counted": 0,
            "sources": {},
            "distinct_models": 0,
            "distinct_providers": 0,
            "shared_links": [],
        }
