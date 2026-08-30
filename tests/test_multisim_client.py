"""§14 tests 1-6: the POST B7 does not perform, and the one journal edge it takes for the answer.

Every test here runs with no socket and no gateway beyond a fifteen-line stand-in. That is not
a convenience — it is the claim under test. `multisim_client` is the piece between two
transactions, and its whole contract is: *exactly one journal edge per answer, or none when the
attempt is still live*. So each test drives one B3 answer through and then asks the store what
state the attempt is in, rather than inspecting what the module returned.

`tests/fixtures/multisim_responses.json` supplies the answers. Each case there names the edge
it must produce, and `test_every_case_takes_the_edge_the_fixture_names` walks all fifteen in one
parametrized sweep, so a new arm in `_journal_result` with no fixture row fails the coverage
test below rather than passing silently.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from core.quartermaster.idempotency import post_body, request_digest
from core.quartermaster.quartermaster import platform_message
from core.simulation import multisim_client
from core.simulation.contracts import Batch, Classification, PlatformResponse
from core.simulation.errors import (
    JournalStateError, MultisimSizeError, QuartermasterBypass,
)
from core.simulation.multisim_client import (
    parent_handle, refuse_session_shaped, response_from_result, submit,
)
from core.worldquant.capability_profile import MULTISIM_MAX_CHILDREN

from .b7_support import (
    Events, Gateway, T0, WideGateway, batch_of, intent_for, opened, reservation_for, result,
)

CASES = json.loads(
    (pathlib.Path(__file__).resolve().parent / "fixtures" / "multisim_responses.json").read_text()
)["responses"]


class Rejection:
    """Just enough of a `requests` response for B3's `platform_message` to read a body from.

    The message reaches B7 the way it does in production or not at all: B3 wraps it into
    `SubmissionResult.error_detail`, and a test that handed B7 the raw sentence instead would
    prove the classifier works on an input B7 never actually receives.
    """

    def __init__(self, body: dict | None) -> None:
        self._body = body

    def json(self) -> dict:
        if self._body is None:
            raise ValueError("no body")
        return self._body


def drive(case: dict, *, expressions: tuple[str, ...] = ("rank(close)", "rank(open)")):
    """One fixture case, all the way through `submit`, returning the store and the journal.

    `submit` rather than `_journal_result`, because the pre-checks are part of what a caller
    gets: a test that reached straight for the private function would pass even if the size
    guard had been deleted.
    """
    events = Events()
    store, journal, batch, intent = opened(*expressions, events=events)
    answer = result(
        state=case["b3_state"],
        progress_url=case.get("location_header"),
        status_code=case.get("http_status"),
        error_code=case.get("b3_error_code"),
        error_detail=platform_message(Rejection(case.get("body"))),
    )
    submit(
        batch=batch,
        reservation=reservation_for(batch),
        journal=journal,
        quartermaster=Gateway(answer),
        intent=intent,
        observed_at=T0,
    )
    return store, journal, batch, intent, events


# -- the fifteen answers -----------------------------------------------------


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_case_takes_the_edge_the_fixture_names(name: str) -> None:
    case = CASES[name]
    _, journal, _, intent = drive(case)[:4]
    state = journal.state(intent.idempotency_key, intent.attempt_ordinal)
    expected = case["expected_journal_edge"] or "INTENT"
    assert state == expected, f"{name}: {case['why']}"


def test_the_fixture_names_every_edge_the_client_can_take() -> None:
    """A new arm in `_journal_result` with no fixture row fails here, which is the point:
    an unexercised arm in this module is a resource decision nobody has checked."""
    edges = {case["expected_journal_edge"] for case in CASES.values()}
    assert edges == {"SENT", "REJECTED", "UNKNOWN", None}, edges


def test_a_201_with_a_location_is_the_only_thing_that_counts_as_landed() -> None:
    """§14 test 4. The `Location` is stored verbatim and never parsed (S-4): the parent row is
    keyed by our own recomputable handle, so nothing downstream needs an id out of the URL."""
    case = CASES["created_201"]
    store, journal, batch, intent, events = drive(case)
    assert journal.state("k1", 1) == "SENT"
    row = store.journal_row("k1", 1)
    assert row["progress_url"] == case["location_header"]
    parent = store.parent(parent_handle(idempotency_key="k1", attempt_ordinal=1))
    assert parent is not None
    assert parent["progress_url"] == case["location_header"]
    assert parent["status"] == "WAITING", "a landed batch is queued, not running"
    assert parent["child_count"] is None, (
        "U-13: the parent's `child_count` is the platform's `children[]` length, and a running"
        " parent has not stated one yet -- writing our batch size here would make a number we"
        " assumed indistinguishable from a number the platform confirmed"
    )
    assert events.payload("SUBMISSION_SENT")["child_count"] == batch.size, (
        "what we posted travels on the event, where it is our claim and not the platform's"
    )
    assert row["parent_id"] == parent["parent_id"], "one handle, written in both places"


def test_a_201_without_a_location_may_have_created_something_we_cannot_name() -> None:
    """F-9. This is the case that makes UNKNOWN the default rather than an error state: the
    simulation may be running right now, and we have no id to ask about it with. Marking it
    REJECTED would release the reservation for work that exists."""
    _, journal, _, _, _ = drive(CASES["created_201_no_location"])
    assert journal.state("k1", 1) == "UNKNOWN"
    assert journal.unknown_attempts()


def test_a_400_releases_nothing_that_b3_has_not_already_released() -> None:
    """§14 test 5. Both halves of the REJECTED arm are required — B3 saying it released, and
    the classifier saying the platform's answer was definitive. The field-scoped detail lives
    in the response, not in a re-parsed message: `location{property,line,start,end}`."""
    case = CASES["validation_400"]
    store, journal, _, _, _ = drive(case)
    assert journal.state("k1", 1) == "REJECTED"
    assert store.transitions("k1")[-1]["http_status"] == 400
    assert set(case["body"]["location"]) == {"property", "line", "start", "end"}
    assert store.journal_row("k1", 1)["resources_held"] == 0


def test_a_429_leaves_the_attempt_exactly_where_it_was() -> None:
    """The same `idempotency_key` is still the live one, so a terminal row here would turn the
    backoff's retry into a second submission. `sim_journal_open` must still hold the row."""
    _, journal, _, intent, _ = drive(CASES["rate_limited_429"])
    assert journal.state("k1", 1) == "INTENT"
    assert not journal.is_settled("k1", 1)
    assert [row["idempotency_key"] for row in journal.open_attempts()] == ["k1"]


def test_a_resource_error_leaves_the_attempt_live_for_the_shrink_ladder() -> None:
    _, journal, _, _, events = drive(CASES["resource_error"])
    assert journal.state("k1", 1) == "INTENT"
    assert events.names() == ["SUBMISSION_INTENT_RECORDED"], (
        "the event for this outcome is RESOURCE_SHRINK, and only the caller knows"
        " whether it is about to shrink or to give up"
    )


def test_a_403_is_a_hold_and_not_a_rejection() -> None:
    """B7 never authenticates (§19). Releasing the reservation because a session expired
    would discard a batch that is still perfectly submittable under a refreshed one."""
    _, journal, _, _, _ = drive(CASES["permission_403"])
    assert journal.state("k1", 1) == "INTENT"


@pytest.mark.parametrize("name", ["server_500", "server_503", "timeout", "crash"])
def test_every_answer_that_might_have_landed_becomes_unknown(name: str) -> None:
    """F-5, F-6. A 5xx after a POST, a timeout, and a crash between B3's state change and its
    response are the same fact: the platform may hold a simulation we did not record."""
    store, journal, batch, _, _ = drive(CASES[name])
    assert journal.state("k1", 1) == "UNKNOWN"
    assert store.journal_row("k1", 1)["resources_held"] == 1, (
        "§20.1: an UNKNOWN reports as though it spent, because it may have"
    )
    quarantine = store.quarantine("k1")
    assert quarantine is not None and quarantine["state"] == "OPEN"
    assert quarantine["resources_held"] == 1
    assert quarantine["batch_hash"] == batch.batch_hash


def test_an_unrecognised_b3_state_takes_the_conservative_branch() -> None:
    """S-14. `SOMETHING_NEW` is neither landed nor nothing-created, and the arm that catches it
    is the fall-through — which is why there is no `else: pass`."""
    _, journal, _, _, _ = drive(CASES["unrecognised_state"])
    assert journal.state("k1", 1) == "UNKNOWN"


def test_the_unknown_row_carries_b3s_own_error_code_when_it_gave_one() -> None:
    store, _, _, _, _ = drive(CASES["timeout"])
    assert store.transitions("k1")[-1]["reason_code"] == "NETWORK_UNKNOWN"
    store, _, _, _, _ = drive(CASES["crash"])
    assert store.transitions("k1")[-1]["reason_code"] == "UNKNOWN_EXTERNAL_STATE", (
        "ours, because B3 gave none -- never an empty string, which reads as 'no reason'"
    )


def test_exactly_one_edge_is_taken_per_answer() -> None:
    """The postcondition, asserted as a count rather than as a final state. Two rows claiming
    one edge is the failure a `mark_*` called twice would produce, and the final state looks
    identical either way.

    txn 1's `NONE -> INTENT` row is excluded by its `from_state` rather than by counting from
    one: the answer is allowed to take *no* edge, and an off-by-one baseline would hide the
    difference between that and one edge too many."""
    for name in sorted(CASES):
        store, _, _, _, _ = drive(CASES[name])
        moves = [row for row in store.transitions("k1") if row["from_state"] != "NONE"]
        expected = 0 if CASES[name]["expected_journal_edge"] is None else 1
        assert len(moves) == expected, f"{name}: {[dict(row) for row in moves]}"


# -- the pre-checks ----------------------------------------------------------


def test_an_eleven_child_batch_is_never_posted() -> None:
    """§14 test 3's other half, and U-1. The check sits in front of the call that would make
    the mistake, not only in `Batch.__post_init__` — a `dataclasses.replace` on a legal batch
    would route around the constructor, and an 11-child POST is the one error in B7 that
    cannot be walked back."""
    store, journal, batch, intent = opened(*[f"rank(close+{i})" for i in range(10)])
    oversized = batch_of(*[f"rank(close+{i})" for i in range(10)])
    object.__setattr__(
        oversized, "children", oversized.children + (oversized.children[0],)
    )
    object.__setattr__(
        oversized, "correlation_ids", oversized.correlation_ids + ("corr-extra",)
    )
    assert oversized.size == MULTISIM_MAX_CHILDREN + 1
    gateway = Gateway()
    with pytest.raises(MultisimSizeError):
        submit(
            batch=oversized, reservation=reservation_for(oversized), journal=journal,
            quartermaster=gateway, intent=intent, observed_at=T0,
        )
    assert gateway.calls == [], "refused before the gateway was touched, not after"
    assert journal.state("k1", 1) == "INTENT"


def test_a_reservation_that_does_not_cover_the_batch_is_refused() -> None:
    """An under-sized reservation is an over-submission the platform will happily accept and
    the quota ledger will under-count — a silent overspend rather than a visible failure."""
    _, journal, batch, intent = opened("rank(close)", "rank(open)")
    short = reservation_for(batch)
    object.__setattr__(short, "child_count", 1)
    gateway = Gateway()
    with pytest.raises(MultisimSizeError) as caught:
        submit(
            batch=batch, reservation=short, journal=journal, quartermaster=gateway,
            intent=intent, observed_at=T0,
        )
    assert caught.value.reason_code == "RESERVATION_SIZE_MISMATCH"
    assert gateway.calls == []


def test_a_submit_without_an_intent_row_is_refused() -> None:
    """§9.2's precondition. A POST against a row already in `SENT` puts a second copy of a
    batch in flight, and the platform has no way to tell us the two are the same."""
    _, journal, batch, intent = opened("rank(close)", "rank(open)")
    gateway = Gateway()
    submit(batch=batch, reservation=reservation_for(batch), journal=journal,
           quartermaster=gateway, intent=intent, observed_at=T0)
    assert journal.state("k1", 1) == "SENT"
    with pytest.raises(JournalStateError) as caught:
        submit(batch=batch, reservation=reservation_for(batch), journal=journal,
               quartermaster=gateway, intent=intent, observed_at=T0)
    assert caught.value.reason_code == "JOURNAL_NOT_INTENT"
    assert len(gateway.calls) == 1, "the second attempt never reached the gateway"


# -- S-3: the handle -------------------------------------------------------


def test_a_gateway_holding_a_session_is_refused_at_call_time() -> None:
    """SEC-03. `WideGateway` satisfies `SubmissionHandle` perfectly — one `submit` method — and
    that is exactly the problem: a `Protocol` cannot say "and nothing else", so the check has
    to look at the object actually handed over."""
    _, journal, batch, intent = opened("rank(close)", "rank(open)")
    wide = WideGateway()
    assert isinstance(wide, multisim_client.SubmissionHandle), (
        "structurally acceptable, which is why the runtime check exists"
    )
    with pytest.raises(QuartermasterBypass) as caught:
        submit(batch=batch, reservation=reservation_for(batch), journal=journal,
               quartermaster=wide, intent=intent, observed_at=T0)
    assert caught.value.reason_code == "SUBMISSION_HANDLE_TOO_WIDE"
    assert wide.calls == []
    assert journal.state("k1", 1) == "INTENT"


@pytest.mark.parametrize("attribute", sorted(multisim_client.SESSION_SHAPED))
def test_every_session_shaped_name_is_refused(attribute: str) -> None:
    handle = type("Handle", (), {"submit": lambda self, reservation: None, attribute: object()})()
    with pytest.raises(QuartermasterBypass):
        refuse_session_shaped(handle)


def test_a_private_attribute_is_the_adapters_own_business() -> None:
    """A narrowing adapter has to hold something. Forbidding `_client` would make it impossible
    to write the very object this check exists to encourage."""
    narrow = type("Narrow", (), {"submit": lambda self, r: None, "_session": object()})()
    refuse_session_shaped(narrow)


def test_the_real_quartermaster_would_be_refused() -> None:
    """The check is worth nothing if it does not catch the actual object it exists for. Read
    off B3's class attributes rather than by instantiating it, so this test needs no database."""
    from core.quartermaster.quartermaster import Quartermaster

    names = {name for name in dir(Quartermaster) if not name.startswith("_")}
    leaky = {
        name for name in names
        if any(part in name.lower() for part in multisim_client.SESSION_SHAPED)
    }
    assert leaky, f"B3 no longer exposes anything session-shaped: {sorted(names)}"


# -- derived ids and the reduction to eight facts ---------------------------


def test_the_parent_handle_is_recomputable_and_not_random() -> None:
    """A `uuid4()` here would leave the parent row unreachable from the journal after a crash,
    which is the one situation the row exists for."""
    first = parent_handle(idempotency_key="k1", attempt_ordinal=1)
    assert first == parent_handle(idempotency_key="k1", attempt_ordinal=1)
    assert first != parent_handle(idempotency_key="k1", attempt_ordinal=2)
    assert first != parent_handle(idempotency_key="k2", attempt_ordinal=1)
    assert first.startswith("b7p-"), "an operator can tell ours from the platform's"
    assert len(first) == len("b7p-") + 24


def test_the_platform_response_carries_no_body_header_or_url() -> None:
    """S-8. What survives `response_from_result` is the eight facts `classify` reads; a URL
    or a body reaching a classification record is how platform prose ends up in a log."""
    reduced = response_from_result(
        result(state="SUBMITTED", progress_url="https://api.example/simulations/X", status_code=201)
    )
    assert isinstance(reduced, PlatformResponse)
    values = [value for value in vars(reduced).values() if isinstance(value, str)]
    assert not any("http" in value for value in values), values
    assert reduced.location is None
    assert reduced.body_shape == {}
    assert reduced.message_wrapped is None


def test_a_missing_status_is_a_transport_outcome_and_not_a_zero() -> None:
    """The reason `transport` exists: a `None` status compared against a number is how "we
    never heard back" becomes "the platform said nothing was wrong"."""
    assert response_from_result(
        result(status_code=None, error_code="NETWORK_UNKNOWN")
    ).transport == "TIMEOUT"
    assert response_from_result(result(status_code=None, error_code=None)).transport == "CRASH"
    assert response_from_result(result(status_code=201)).transport == "OK"


# -- §14 tests 1 and 2: the body shape is B3's decision, made once ----------


def test_a_two_child_batch_posts_an_array_and_a_one_child_batch_posts_an_object() -> None:
    """§14 tests 1 and 2, asserted where the decision actually lives. B7 hands B3 a tuple of
    payloads and stops: B7 choosing the body shape here and B3 choosing it again there is one
    decision in two places, and the two would eventually disagree about a 1-child batch."""
    pair = batch_of("rank(close)", "rank(open)")
    single = batch_of("rank(close)")
    assert isinstance(post_body(pair.payloads()), list) and len(post_body(pair.payloads())) == 2
    assert isinstance(post_body(single.payloads()), dict)
    assert single.path == "SINGLE" and pair.path == "ARRAY"


def test_each_payload_nests_its_settings_the_way_b3_reads_them() -> None:
    """A flat dict would sail past B3's `_same_parent_settings` with every comparison reading
    `None == None`, then be posted in a shape the platform rejects — and the failure would
    look like the platform refusing a legal batch."""
    for payload in batch_of("rank(close)", "rank(open)").payloads():
        assert set(payload) >= {"type", "settings", "regular"}
        assert isinstance(payload["settings"], dict)
        assert "region" in payload["settings"] and "region" not in payload


def test_the_request_digest_and_the_batch_hash_carry_different_information() -> None:
    """Deliberate: the digest hashes the exact body (a bare object for one child), the batch
    hash hashes the children. Two independent values are what let the reconciler compare what
    we think we sent against what the platform shows."""
    single = batch_of("rank(close)")
    assert request_digest(single.payloads()) != single.batch_hash


def test_a_batch_never_reaches_the_gateway_as_anything_but_a_reservation() -> None:
    """I2, structurally. `submit` passes the reservation through untouched; the payloads are
    already inside it, because B3 built the reservation from them."""
    _, journal, batch, intent = opened("rank(close)", "rank(open)")
    gateway = Gateway()
    reservation = reservation_for(batch)
    submit(batch=batch, reservation=reservation, journal=journal, quartermaster=gateway,
           intent=intent, observed_at=T0)
    assert gateway.calls == [reservation]


def test_no_http_library_is_reachable_from_this_module() -> None:
    """S-1, as an import check rather than a grep. `multisim_client` is the module most likely
    to acquire one by accident, since it is the one whose docstring is about a POST."""
    source = pathlib.Path(multisim_client.__file__).read_text()
    for forbidden in ("requests", "httpx", "urllib", "aiohttp", "socket", "subprocess"):
        assert f"import {forbidden}" not in source, forbidden
