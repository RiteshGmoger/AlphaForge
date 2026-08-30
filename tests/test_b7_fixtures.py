"""The four §3.2 fixtures, asserted against the code they claim to describe.

A fixture that nobody checks is documentation, and documentation drifts. Each file states an
expectation in a field — a classification, a terminal flag, a packet hash — and every one of
those fields is read here and compared with what the implementation actually does. So a change
to `classify`, to `status_map`, to `packet_schema.decode` or to `PACKET_HASHED_FIELDS` breaks a
test in this file rather than quietly making a fixture wrong.

`packet_hashes.json` is the one file that must NOT be recomputed at test time. Rebuilding the
expected hash from the same code under test proves only self-consistency; the checked-in value
is what makes a hash change visible in a diff. `tests/fixtures/generate_packet_hashes.py`
regenerates it deliberately, and that script is not run from here.

No test in this file opens a socket, and none needs the BrainLabs SDK.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from core.contracts.dtos import RecordSetAvailability, RecordSetRef, SimulationPath
from core.evidence import packet_builder
from core.evidence.packet_schema import ResponseTooLarge, decode
from core.evidence.record_sets import RECORD_SET_COUNT, RECORD_SET_NAMES, title_for
from core.simulation import classify as classify_module
from core.simulation import status_map
from core.simulation.classify import classify, classify_poll_404, is_resource_error
from core.simulation.contracts import (
    ChildResult, Classification, PlatformResponse,
)
from core.simulation.errors import MalformedResponse, UnknownStatus

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


MULTISIM = load("multisim_responses")
PARENTS = load("parent_states")
RECORD_SETS = load("record_sets_sample")
HASHES = load("packet_hashes")


def response_for(case: dict) -> PlatformResponse:
    """A fixture case as the eight facts `classify` reads — never the body itself.

    The message travels through `body_shape` because that is where a real response's prose
    lands after redaction, and it is the field `is_resource_error` searches. Nothing here
    reconstructs a URL: `location_header` is deliberately not passed.
    """
    body = case.get("body") or {}
    return PlatformResponse(
        http_status=case.get("http_status"),
        platform_status=case.get("b3_state") or None,
        transport=case.get("transport", "OK"),
        retry_after_seconds=(
            int(case["retry_after"]) if case.get("retry_after") is not None else None
        ),
        body_shape={"message": body.get("message")} if body.get("message") else {},
        reason_code=case.get("b3_error_code") or None,
    )


# -- multisim_responses.json --------------------------------------------------


@pytest.mark.parametrize("name", sorted(MULTISIM["responses"]))
def test_every_multisim_case_classifies_as_the_fixture_says(name: str) -> None:
    case = MULTISIM["responses"][name]
    verdict = classify(response_for(case))
    assert verdict.value == case["classification"], (
        f"{name}: fixture says {case['classification']}, classify says {verdict.value}"
        f" -- {case['why']}"
    )


def test_the_fixture_covers_every_classification_a_post_reply_can_produce() -> None:
    """Four of the five appear, and the absent one is absent for a reason.

    `TERMINAL` comes from :func:`classify`'s 2xx arm reading a *platform* status, which is
    the poll shape — a `POST /simulations` reply carries a `Location` and B3's own word for
    what it did, never one of the platform's eight. Asserting the four here and the fifth
    below keeps every arm exercised without pretending a submission can come back COMPLETE.
    """
    seen = {case["classification"] for case in MULTISIM["responses"].values()}
    assert seen == {"UNKNOWN", "VALIDATION", "RESOURCE", "RETRYABLE"}, seen
    assert Classification.TERMINAL.value not in seen
    terminal_read = PlatformResponse(http_status=200, platform_status="COMPLETE")
    assert classify(terminal_read) is Classification.TERMINAL
    pending_read = PlatformResponse(http_status=200, platform_status="SIMULATING")
    assert classify(pending_read) is Classification.RETRYABLE


def test_a_resource_phrase_is_matched_inside_longer_prose() -> None:
    """F-2: the phrase arrives inside a sentence, so the match is a substring one."""
    inside = MULTISIM["responses"]["resource_error_inside_a_sentence"]
    assert is_resource_error(response_for(inside))
    assert classify(response_for(inside)) is Classification.RESOURCE


def test_a_resource_shaped_message_that_does_not_match_is_not_a_shrink() -> None:
    """U-12. `Simulation exceeded memory limit` reads like a resource error and is not one of
    B1's phrases, so it must fall through to the 400's definitive negative. Treating it as
    RESOURCE would shrink a batch whose size was never the problem and lose the real cause."""
    case = MULTISIM["responses"]["unmatched_400_message"]
    response = response_for(case)
    assert not is_resource_error(response)
    assert classify(response) is Classification.VALIDATION


def test_a_401_or_403_is_retryable_not_a_validation_failure() -> None:
    """Nothing about the batch was wrong. Releasing its reservation on an expired session
    would throw away work that is still perfectly submittable, and B7 never authenticates."""
    case = MULTISIM["responses"]["permission_403"]
    assert classify(response_for(case)) is Classification.RETRYABLE
    assert case["expected_journal_edge"] is None
    for status in classify_module.AUTH_STATUSES:
        assert classify(PlatformResponse(http_status=status)) is Classification.RETRYABLE


def test_a_timeout_carries_no_status_and_is_never_compared_to_a_number() -> None:
    case = MULTISIM["responses"]["timeout"]
    assert case["http_status"] is None
    response = response_for(case)
    assert response.transport == "TIMEOUT"
    assert classify(response) is Classification.UNKNOWN


def test_the_two_cases_with_no_journal_edge_are_the_two_that_stay_live() -> None:
    """RESOURCE and RETRYABLE take no edge, because the ladder and the backoff both resubmit
    under the same `idempotency_key` — a terminal row would make the retry a second
    submission."""
    for name, case in MULTISIM["responses"].items():
        stays_live = case["classification"] in ("RESOURCE", "RETRYABLE")
        assert (case["expected_journal_edge"] is None) is stays_live, name


def test_the_fixture_never_asks_a_url_to_be_parsed() -> None:
    """S-4. A `location_header` is present so a test can store and compare it verbatim; no
    field in the file is a URL fragment, an id extracted from one, or a template."""
    for name, case in MULTISIM["responses"].items():
        header = case.get("location_header")
        if header is None:
            continue
        assert header.startswith("https://"), name
        assert "{" not in header and "%s" not in header, name


def test_the_array_request_shape_matches_the_documented_post_body() -> None:
    """2.md:4800. Eleven settings nested under `settings`, the code under `regular`, and
    `type` a sibling of `settings` rather than a member of it."""
    array = MULTISIM["request"]["array_of_three"]
    assert 2 <= len(array) <= 10
    for item in array:
        assert set(item) == {"type", "settings", "regular"}
        assert "expression" not in item["settings"]
        assert "type" not in item["settings"]
    shared = [
        (item["type"], item["settings"]["instrumentType"], item["settings"]["region"],
         item["settings"]["delay"], item["settings"]["language"])
        for item in array
    ]
    assert len(set(shared)) == 1, "2.md:4826 -- the five shared settings must agree"
    universes = {item["settings"]["universe"] for item in array}
    assert len(universes) == 3, "U-5: universe is NOT shared, so a sweep is one parent"


# -- parent_states.json ------------------------------------------------------


@pytest.mark.parametrize("name", sorted(PARENTS["states"]))
def test_every_parent_state_maps_as_the_fixture_says(name: str) -> None:
    case = PARENTS["states"][name]
    raw = case["body"]["status"]
    mapped = status_map.map_status(raw)
    assert status_map.is_terminal(mapped) is case["terminal"], name
    assert status_map.is_success(mapped) is case["success"], name
    assert status_map.is_warning(mapped) is case["warning"], name
    assert status_map.carries_alpha(mapped) is case["carries_alpha"], name
    assert ("alpha" in case["body"]) is case["alpha_in_body"], name


def test_the_array_parent_is_a_success_that_holds_no_alpha_of_its_own() -> None:
    """`carries_alpha` is a property of the status; an `alpha` field is a property of the
    body, and the array parent is where the two come apart. A caller that read the predicate
    and then reached for `body["alpha"]` would find nothing and could conclude the alpha was
    lost — the alphas are reached through `children[]`, one per child."""
    case = PARENTS["states"]["COMPLETE"]
    assert status_map.carries_alpha(case["body"]["status"])
    assert case["carries_alpha"] and not case["alpha_in_body"]
    assert "alpha" not in case["body"]
    assert case["body"]["children"], "and this is where they are"
    single = PARENTS["states"]["COMPLETE_single"]
    assert single["alpha_in_body"] and "children" not in single["body"]


def test_no_failing_status_claims_to_carry_an_alpha() -> None:
    """F-17's other half: `alpha_in_body` implies the status permits one, never the reverse."""
    for name, case in PARENTS["states"].items():
        if case["alpha_in_body"]:
            assert case["carries_alpha"], name
            assert status_map.is_success(case["body"]["status"]), name


def test_all_eight_documented_statuses_appear_in_the_fixture() -> None:
    covered = {case["body"]["status"] for case in PARENTS["states"].values()}
    assert covered == set(status_map.SIMULATION_STATUSES), covered


def test_warning_is_a_terminal_success_with_a_complaint() -> None:
    """§14 test 22. Three flags at once, and dropping any one of them is a real failure:
    not terminal means we keep polling a finished simulation, not a success means we throw
    away a real alpha, not a warning means the complaint never reaches the council."""
    case = PARENTS["states"]["WARNING"]
    assert case["terminal"] and case["success"] and case["warning"]
    assert case["carries_alpha"], "2.md:4900 -- WARNING carries an alpha"
    assert case["body"]["message"], "and a message, which travels beside the metrics"
    assert not status_map.is_clean("WARNING"), "clean is what COMPLETE is and WARNING is not"
    assert status_map.is_clean("COMPLETE")


def test_error_is_the_only_status_that_requires_a_location() -> None:
    """§14 test 23."""
    assert status_map.requires_location("ERROR")
    for status in status_map.SIMULATION_STATUSES:
        if status != "ERROR":
            assert not status_map.requires_location(status), status
    location = PARENTS["states"]["ERROR"]["body"]["location"]
    assert set(location) == {"property", "line", "start", "end"}
    assert location["property"] in ("regular", "combo", "selection")


def test_a_ninth_status_raises_rather_than_being_guessed() -> None:
    """F-13. The raise is the point: a ninth status is news, and a read model that guessed
    `terminal` for it would resolve children against a status nobody has read."""
    trap = PARENTS["traps"]["ninth_status"]
    raw = trap["body"]["status"]
    assert raw not in status_map.SIMULATION_STATUSES
    with pytest.raises(UnknownStatus):
        status_map.map_status(raw)
    assert not status_map.is_known(raw)


def test_a_body_with_no_status_is_not_a_waiting_body() -> None:
    trap = PARENTS["traps"]["status_absent"]
    assert "status" not in trap["body"]
    for absent in (None, "", trap["body"].get("status")):
        with pytest.raises(UnknownStatus):
            status_map.map_status(absent)


def test_a_non_terminal_parent_listing_children_is_still_non_terminal() -> None:
    """§10.1's trap. The platform lists child ids before it has finished with them, so the
    presence of `children[]` is not permission to fan out — only a terminal parent is."""
    trap = PARENTS["traps"]["non_terminal_with_children"]
    assert trap["body"]["children"], "the ids are there"
    assert not status_map.is_terminal(status_map.map_status(trap["body"]["status"]))
    assert status_map.is_pending(status_map.map_status(trap["body"]["status"]))


def test_a_terminal_parent_whose_progress_reads_low_is_still_terminal() -> None:
    """2.md:4901 -- progress is meaningful while SIMULATING. A stale 0.6 on a COMPLETE parent
    does not reopen it."""
    trap = PARENTS["traps"]["progress_beyond_terminal"]
    assert trap["body"]["progress"] < 1.0
    assert status_map.is_terminal(status_map.map_status(trap["body"]["status"]))


def test_the_child_count_mismatch_trap_is_a_mismatch_and_not_a_partial() -> None:
    """Case 117's shape, stated in data: two children back from a batch of three."""
    trap = PARENTS["traps"]["child_count_mismatch"]
    assert len(trap["body"]["children"]) != trap["submitted_size"]
    assert "quarantine" in trap["expected"]


def test_the_poll_sequence_never_asks_for_a_shorter_wait_than_the_platform_did() -> None:
    """§14 test 19, asserted on the fixture's own numbers rather than on a poller run.

    The terminal step is exempt: there is no next poll to wait for, so a `Retry-After` on it
    would govern nothing.
    """
    for step in PARENTS["polls"]["sequence"]:
        if status_map.is_known(step["body"].get("status") if step["body"] else None) and (
            status_map.is_terminal(step["body"]["status"])
        ):
            continue
        asked = step["retry_after"]
        if asked is None:
            assert "fall back" in step["expect"], step
            continue
        assert f"sleep {int(asked)}" in step["expect"], step


def test_the_poll_sequence_ends_terminal_and_only_then_fans_out() -> None:
    steps = PARENTS["polls"]["sequence"]
    assert [step["ordinal"] for step in steps] == list(range(1, len(steps) + 1))
    last = steps[-1]
    assert status_map.is_terminal(status_map.map_status(last["body"]["status"]))
    assert "fan out" in last["expect"]
    for step in steps[:-1]:
        assert "fan out" not in step["expect"], step


# -- record_sets_sample.json -------------------------------------------------


def test_the_fixture_names_all_nineteen_record_sets() -> None:
    """§14 test 32."""
    assert set(RECORD_SETS["availability"]) == set(RECORD_SET_NAMES)
    assert len(RECORD_SET_NAMES) == RECORD_SET_COUNT == 19


def test_availability_is_per_set_and_all_four_states_appear() -> None:
    """§14 tests 33 and 34. The four are not interchangeable: MISSING is the platform saying
    it has nothing, NOT_FETCHED is us not asking, UNKNOWN is a read that failed, and
    AVAILABLE is the only one a decision may rest on."""
    values = set(RECORD_SETS["availability"].values())
    assert values == {value.value for value in RecordSetAvailability}, values
    for name, value in RECORD_SETS["availability"].items():
        assert RecordSetAvailability(value), name


@pytest.mark.parametrize(
    "name", sorted(n for n, c in RECORD_SETS["sets"].items() if c.get("body"))
)
def test_every_sample_body_decodes_under_its_own_name(name: str) -> None:
    table = decode(RECORD_SETS["sets"][name]["body"], expected_name=name)
    assert table.name == name
    assert table.title == title_for(name)
    assert table.row_count == len(RECORD_SETS["sets"][name]["body"]["records"])
    assert len(table.properties) == len(table.types)
    for row in table.rows:
        assert len(row) == len(table.properties), "a padded row is a measured None"


def test_the_two_404_sets_are_missing_and_the_500_set_is_unknown() -> None:
    """A 404 on a record set is an answer; a 5xx is not. Asking three times for a set the
    platform has already refused spends three requests to learn nothing, and calling a failed
    read MISSING claims knowledge we do not have."""
    for name in ("coverage-by-industry", "coverage-by-sector"):
        assert RECORD_SETS["sets"][name]["http_status"] == 404
        assert RECORD_SETS["availability"][name] == "MISSING"
    assert RECORD_SETS["sets"]["sharpe-by-capitalization"]["http_status"] == 500
    assert RECORD_SETS["availability"]["sharpe-by-capitalization"] == "UNKNOWN"


def test_the_cumulative_pnl_sample_really_is_the_running_sum_of_the_daily_one() -> None:
    """2.md:3077. The fixture would not be a trap if the two series were unrelated; the
    cumulative one is built from the daily one so that correlating on it produces the high,
    meaningless number the rule exists to prevent."""
    daily = decode(RECORD_SETS["sets"]["daily-pnl"]["body"], expected_name="daily-pnl")
    cumulative = decode(RECORD_SETS["sets"]["pnl"]["body"], expected_name="pnl")
    running = 0.0
    for (date, value), (cum_date, cum_value) in zip(
        zip(daily.column("date"), daily.column("pnl")),
        zip(cumulative.column("date"), cumulative.column("pnl")),
    ):
        running += float(value)
        assert date == cum_date
        assert abs(running - float(cum_value)) < 1e-6, date
    assert RECORD_SETS["availability"]["pnl"] == "AVAILABLE", (
        "available and still refused as a basis -- availability is not permission"
    )


def test_the_coverage_sample_fails_the_sixty_percent_rule_computably() -> None:
    """§14 test 37, 7.md:732. The first row must be below 60% of the final count, so the
    verdict is arithmetic rather than a judgement about a chart."""
    from core.worldquant.capability_profile import COVERAGE_MIN_RATIO_OF_FINAL

    table = decode(RECORD_SETS["sets"]["coverage"]["body"], expected_name="coverage")
    counts = [int(value) for value in table.column("instruments")]
    assert counts[0] / counts[-1] < COVERAGE_MIN_RATIO_OF_FINAL
    assert counts == sorted(counts), "a real universe entry ramps up"


def test_the_yearly_stats_columns_are_undocumented_and_the_fixture_says_so() -> None:
    """§14 test 36. The names are the platform's own; 2.md's record-set section documents the
    other sets and not these, which is why a packet built from this set carries a caveat
    rather than treating the labels as known."""
    case = RECORD_SETS["sets"]["yearly-stats"]
    assert "NOT documented" in case["note"]
    table = decode(case["body"], expected_name="yearly-stats")
    assert "sharpe" in table.properties and "fitness" in table.properties
    assert table.row_count >= 2, "an IS ladder needs more than one year"


@pytest.mark.parametrize("name", sorted(RECORD_SETS["malformed"]))
def test_every_malformed_case_is_refused_rather_than_partially_accepted(name: str) -> None:
    """S-9. A partial accept is the failure mode: a table with a padded row or a duplicate
    column still answers `column()`, with the wrong data."""
    if name == "_comment":
        return
    case = RECORD_SETS["malformed"][name]
    expected = {"MalformedResponse": MalformedResponse, "ResponseTooLarge": ResponseTooLarge}
    with pytest.raises(expected[case["expected"]]):
        decode(case["body"], expected_name=case.get("expected_name"))


def test_the_index_lists_fewer_than_nineteen_and_that_is_not_an_error() -> None:
    """An unlisted set is not a missing one. The distinction is between 'the platform has
    nothing' and 'we never asked', and they support different decisions."""
    body = RECORD_SETS["index"]["body"]
    listed = {entry["name"] for entry in body["results"]}
    assert body["count"] == len(body["results"])
    assert listed < set(RECORD_SET_NAMES)
    assert len(listed) == 12
    for name in listed:
        assert name in RECORD_SET_NAMES, name


def test_every_set_the_scenario_reads_is_one_the_index_listed() -> None:
    """`fetch` decides `SET_NOT_LISTED` before it reads, so a scenario whose 500 arm sat on an
    unlisted set would come back `MISSING` and never exercise the retry it was written for."""
    listed = {entry["name"] for entry in RECORD_SETS["index"]["body"]["results"]}
    assert set(RECORD_SETS["sets"]) <= listed


# -- packet_hashes.json ------------------------------------------------------


def _child(**overrides) -> ChildResult:
    fields = dict(
        child_id="CHILD-0001", parent_id="PARENT-0001", child_index=0,
        correlation_id="corr-fixture-0", alpha_id="ALPHA-0001", status="COMPLETE",
        simulation_path=SimulationPath.REMOTE_API, quota_cost=10, promotion_eligible=True,
        resolved_at="2026-01-15T10:00:00Z",
    )
    fields.update(overrides)
    return ChildResult(**fields)


def _refs(availability: dict) -> tuple[RecordSetRef, ...]:
    created = HASHES["inputs"]["created_at"]
    return tuple(
        RecordSetRef(
            name=name, title=title_for(name),
            availability=RecordSetAvailability(availability.get(name, "NOT_FETCHED")),
            source="recordsets",
            fetched_at=created if availability.get(name) == "AVAILABLE" else None,
        )
        for name in RECORD_SET_NAMES
    )


def _tables() -> dict:
    return {
        name: decode(case["body"], expected_name=name)
        for name, case in RECORD_SETS["sets"].items()
        if case.get("body")
    }


def _build(**overrides):
    fields = dict(
        child=_child(), prereg_id=HASHES["inputs"]["prereg_id"],
        rule_bundle_hash=HASHES["inputs"]["rule_bundle_hash"],
        config_hash=HASHES["inputs"]["config_hash"],
        created_at=HASHES["inputs"]["created_at"],
        record_sets=_refs(RECORD_SETS["availability"]), tables=_tables(),
    )
    fields.update(overrides)
    return packet_builder.build(**fields)


def test_the_mixed_availability_packet_hashes_to_the_checked_in_value() -> None:
    """§14 test 40, and I6. The expected value is read from disk, not recomputed: a test that
    rebuilds it from the code under test proves only that the code agrees with itself."""
    expected = HASHES["cases"]["mixed_availability"]
    packet = _build()
    assert packet.packet_hash == expected["packet_hash"]
    assert packet.packet_id == expected["packet_id"]
    assert packet.sample_count == expected["sample_count"]
    assert packet.pnl_window_start == expected["pnl_window_start"]
    assert packet.pnl_window_end == expected["pnl_window_end"]
    assert sorted(packet.missing_evidence) == sorted(expected["missing_evidence"])


def test_the_empty_packet_hashes_to_its_own_checked_in_value() -> None:
    expected = HASHES["cases"]["nothing_fetched"]
    packet = _build(record_sets=_refs({}), tables={})
    assert packet.packet_hash == expected["packet_hash"]
    assert packet.sample_count == 0
    assert packet.pnl_window_start is None and packet.pnl_window_end is None


@pytest.mark.parametrize(
    "case,overrides",
    [
        ("different_config_hash", {"config_hash": "CFG-0002"}),
        ("different_rule_bundle", {"rule_bundle_hash": "RB-0002"}),
        ("different_prereg", {"prereg_id": "PREREG-0002"}),
        ("not_promotion_eligible", {"child": None}),
    ],
)
def test_one_changed_field_changes_the_hash(case: str, overrides: dict) -> None:
    """The sensitivity half of I6. A stable hash that does not move when the packet's claim
    moves is worse than no hash: a council verdict would cite a value that no longer
    describes what it approved."""
    if overrides.get("child", "keep") is None:
        overrides = {"child": _child(promotion_eligible=False)}
    packet = _build(**overrides)
    assert packet.packet_hash == HASHES["cases"][case]["packet_hash"]
    assert packet.packet_hash != HASHES["cases"]["mixed_availability"]["packet_hash"]


def test_a_warning_packet_is_not_interchangeable_with_a_complete_one() -> None:
    packet = _build(
        child=_child(
            child_id="CHILD-0002", child_index=1, correlation_id="corr-fixture-1",
            alpha_id="ALPHA-0002", status="WARNING", resolved_at="2026-01-15T10:00:01Z",
        )
    )
    assert packet.packet_hash == HASHES["cases"]["warning_child"]["packet_hash"]
    assert packet.packet_hash != HASHES["cases"]["mixed_availability"]["packet_hash"]


def test_the_only_difference_between_the_two_error_packets_is_the_path() -> None:
    """I8, at the hash. Two children identical in every field except `simulation_path` must
    not produce the same evidence hash, or a local screen's numbers could be cited where a
    platform read's were approved."""
    shared = dict(
        child_id="CHILD-0003", child_index=2, correlation_id="corr-fixture-2",
        alpha_id=None, status="ERROR", quota_cost="UNKNOWN", promotion_eligible=False,
        resolved_at="2026-01-15T10:00:02Z",
    )
    remote = _build(child=_child(simulation_path=SimulationPath.REMOTE_API, **shared))
    local = _build(child=_child(simulation_path=SimulationPath.BRAINLABS_LOCAL, **shared))
    assert remote.packet_hash == HASHES["cases"]["error_child_remote"]["packet_hash"]
    assert local.packet_hash == HASHES["cases"]["error_child_local"]["packet_hash"]
    assert remote.packet_hash != local.packet_hash
    assert remote.packet_id == local.packet_id, (
        "the id is f(child_id, config_hash, schema_version) and cannot tell them apart --"
        " which is exactly why a verdict cites the hash"
    )


def test_the_schema_version_is_not_hashed_material() -> None:
    """Deliberate, and asserted rather than left to be discovered. The hash covers what the
    packet claims; `schema_version` is storage metadata, and a hash that moved with it would
    change when nothing about the evidence had. The ids still differ, and
    UNIQUE(child_id, schema_version) keeps the two rows apart."""
    one = HASHES["cases"]["mixed_availability"]
    two = HASHES["cases"]["mixed_availability_v2"]
    assert one["packet_hash"] == two["packet_hash"]
    assert one["packet_id"] != two["packet_id"]
    assert _build(schema_version=2).packet_hash == two["packet_hash"]


def test_the_hashed_material_is_the_documented_field_list_and_nothing_else() -> None:
    """Two agreeing hashes over the wrong material is the failure `hash_material` exists to
    make visible, so the keys are asserted, not just the digest."""
    from core.simulation.contracts import PACKET_HASHED_FIELDS

    material = _build().hash_material()
    assert tuple(material) == PACKET_HASHED_FIELDS
    for required in ("simulation_path", "quota_cost", "promotion_eligible"):
        assert required in material, "F-24: provenance a verdict cites cannot be mutable"
    for excluded in ("packet_id", "packet_hash", "schema_version", "provenance"):
        assert excluded not in material, excluded


def test_a_poll_404_is_definitive_only_on_a_url_we_hold() -> None:
    """F-10, and the reason `classify_poll_404` is a separate function: the distinction is
    not visible in the status code."""
    assert classify_poll_404(progress_url_held=True) is Classification.VALIDATION
    assert classify_poll_404(progress_url_held=False) is Classification.UNKNOWN
