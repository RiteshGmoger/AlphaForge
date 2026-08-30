"""§14 tests 26-31: the fan-out, where one submission stops being one answer.

A multisim is the only place in the system where a single POST produces ten research results,
and §30.5's rule is that all ten survive as themselves — "6 COMPLETE / 1 WARNING / 1 ERROR /
1 TIMEOUT / 1 UNKNOWN" is the whole outcome, with no boolean underneath it. So most of what is
asserted here is a refusal to collapse:

- a child that could not be read becomes `UNKNOWN` rather than `ERROR` (F-19), and prices its
  quota as a word rather than as a number nobody can defend;
- a `WARNING` child stays a success with its complaint attached (N-22, N-23);
- a `children[]` array whose length disagrees with what we submitted attributes *nothing* —
  not even the indexes that do line up (F-18);
- and a fan-out interrupted at six of ten resumes at seven (F-20), because the committed rows
  are the resume point and the checkpoint is only how an operator sees one.

`ChildFanout` writes three tables and calls B5's ledger, so every test here drives the real
`SimStore`. What is doubled is the platform — `Scripted`, which answers per child id and records
every read — and the ledger, which is a list.
"""

from __future__ import annotations

from typing import Any

import pytest

from core.compliance.untrusted_text import FENCE_CLOSE, FENCE_OPEN, wrap
from core.simulation import child_fanout as fanout_module
from core.simulation import status_map
from core.simulation.child_fanout import (
    UNKNOWN_REASONS, ChildFanout, child_quota_cost, location_from, location_to_dict, promotable,
    tally,
)
from core.simulation.contracts import (
    UNKNOWN_QUOTA, ChildResult, ErrorLocation, ParentState, PlatformResponse, SimulationPath,
    Wrapped,
)
from core.simulation.determinism import fp6
from core.simulation.errors import (
    AuthRequired, ChildCountMismatch, ChildrenNotFinal, JournalStateError, MalformedResponse,
)
from core.simulation.unknown_state import Quarantine
from core.worldquant.capability_profile import (
    CHILD_FETCH_MAX_ATTEMPTS, POLL_INTERVAL_MIN_SECONDS, SIMULATION_STATUSES,
)

from .b7_support import (
    PROGRESS_URL, Checkpoint, Clock, Events, ReadGateway, Sleeps, Token, progress, sent,
)


def child_id(index: int) -> str:
    """The platform's own id for a child — the one id in B7 that we do not have to derive."""
    return f"SIM-CHILD-{index}"


def answer(
    status: str = "COMPLETE",
    *,
    alpha: str | None = "ALPHA-0",
    body: dict[str, Any] | None = None,
    **extra: Any,
) -> PlatformResponse:
    """One child read. `alpha=None` is F-17's shape: a success that names nothing."""
    shape = dict(body or {})
    if alpha is not None:
        shape["alpha"] = alpha
    return progress(status, body=shape, **extra)


def alpha_for(index: int, status: str) -> str | None:
    """The alpha id a status implies, or `None`.

    Guarded on `is_child_unknown` first, which is not defensive: `carries_alpha` is a question
    about one of the platform's eight, and B7's own `UNKNOWN` makes it *raise* rather than answer
    false. Every caller of these predicates owes the same guard, and this is the one place these
    tests pay it.
    """
    if status_map.is_child_unknown(status) or not status_map.carries_alpha(status):
        return None
    return f"ALPHA-{index}"


def completes(count: int) -> tuple[PlatformResponse, ...]:
    """`count` clean children, each naming its own alpha."""
    return tuple(answer(alpha=f"ALPHA-{index}") for index in range(count))


def mixed(*statuses: str) -> tuple[PlatformResponse, ...]:
    """One answer per status, with an alpha id exactly where the status implies one.

    Derived from `carries_alpha` rather than from a literal list, so a `WARNING` that stopped
    carrying an alpha would change these fixtures instead of quietly passing against them.
    """
    return tuple(
        answer(status, alpha=alpha_for(index, status))
        for index, status in enumerate(statuses)
    )


class Scripted(ReadGateway):
    """`ReadGateway` with a per-child script, because a retry needs a *second* answer.

    A child id maps to one response or to a list of them, and the last one repeats: a test that
    scripts a single `404` gets that `404` for every attempt rather than falling through to some
    other shape at attempt three. An id with no script at all answers `404`, which is both what
    the platform does for an id that does not exist and the honest answer for one we invented.
    """

    def __init__(self, script: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.script = {
            key: list(value) if isinstance(value, list) else [value]
            for key, value in script.items()
        }

    def read_simulation(self, *, simulation_id: str) -> PlatformResponse:
        self.simulation_reads.append(simulation_id)
        queue = self.script.get(simulation_id)
        if not queue:
            return PlatformResponse(http_status=fanout_module.NOT_FOUND)
        return queue.pop(0) if len(queue) > 1 else queue[0]

class Ledger:
    """B5's attempt ledger as a list. Every resolved child must appear here exactly once (I3)."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def __call__(self, row: Any) -> None:
        self.rows.append(dict(row))

    def keys(self) -> list[str]:
        return [str(row["ledger_row_key"]) for row in self.rows]


def made(index: int, status: str) -> ChildResult:
    """A `ChildResult` built without a platform, for the pure helpers above the fan-out."""
    return ChildResult(
        child_id=child_id(index),
        parent_id="b7p-test",
        child_index=index,
        correlation_id=f"corr-k1-{index}",
        alpha_id=alpha_for(index, status),
        status=status,
        simulation_path=SimulationPath.REMOTE_API,
        quota_cost=child_quota_cost(status),
        promotion_eligible=promotable(status),
    )


def world(
    *answers: PlatformResponse,
    status: str = "COMPLETE",
    children: Any = ...,
    events: Events | None = None,
    ledger: Ledger | None = None,
    sleep: Any = None,
    max_attempts: int = CHILD_FETCH_MAX_ATTEMPTS,
) -> tuple[ChildFanout, ParentState, Any, Any, Scripted, Events]:
    """A terminal parent with `len(answers)` submitted children and a scripted platform.

    `children` defaults to the ids we submitted; passing a different tuple is the only way to
    write F-18's mismatch, since the store's `sim_batch_child` rows come from *our* batch and the
    array being compared against them is the parent body's. `None` is a parent that has not
    stated any children at all, which is only legal below terminal.
    """
    events = events if events is not None else Events()
    store, journal, batch, intent, parent_id = sent(
        *[f"rank(close+{index})" for index in range(len(answers))], events=events
    )
    ids = tuple(child_id(index) for index in range(len(answers)))
    gateway = Scripted(dict(zip(ids, answers)))
    engine = ChildFanout(
        gateway,
        Quarantine(journal, on_event=events),
        clock=Clock(),
        sleep=sleep,
        on_event=events,
        ledger=ledger,
        max_attempts=max_attempts,
    )
    parent = ParentState(
        parent_id=parent_id,
        progress_url=PROGRESS_URL,
        status=status,
        children=ids if children is ... else children,
    )
    return engine, parent, store, journal, gateway, events


def again(journal: Any, *answers: PlatformResponse, events: Events, ledger: Ledger | None = None):
    """A second `ChildFanout` over the same store — a re-run of the job after a crash.

    A fresh object rather than the same one, because F-20's guarantee is that the *rows* are the
    resume point: an engine that remembered where it got to in an attribute would pass a resume
    test that a restarted process fails.
    """
    gateway = Scripted({child_id(index): item for index, item in enumerate(answers)})
    engine = ChildFanout(
        gateway,
        Quarantine(journal, on_event=events),
        clock=Clock(start=100),
        on_event=events,
        ledger=ledger,
    )
    return engine, gateway


def run(engine: ChildFanout, parent: ParentState, *, token: Token | None = None) -> Any:
    """`fetch_all` with the two collaborators every call needs, and a checkpoint nobody reads."""
    return engine.fetch_all(
        parent=parent, token=token or Token(), checkpoint=Checkpoint()
    )

# -- the pure helpers: price, promotability, location ------------------------


@pytest.mark.parametrize("status", SIMULATION_STATUSES)
def test_every_child_the_platform_reported_costs_one_unit(status: str) -> None:
    """§30.1 prices all four children of its worked example at 1, the `ERROR` included: it ran,
    it consumed capacity, and it produced a research result. A cost that varied by outcome would
    make the quota arithmetic depend on how the simulation went."""
    assert child_quota_cost(status) == 1


def test_a_child_we_could_not_read_is_priced_as_a_word() -> None:
    """`UNKNOWN` rather than `0` or `None`, and the difference is not stylistic: B5 divides by
    this figure, and both numbers are the claim that the run was free."""
    assert child_quota_cost(status_map.CHILD_UNKNOWN) == UNKNOWN_QUOTA
    assert child_quota_cost(status_map.CHILD_UNKNOWN) != 0


@pytest.mark.parametrize(
    "status,expected",
    [
        ("COMPLETE", True), ("WARNING", True), ("ERROR", False), ("TIMEOUT", False),
        ("FAIL", False), ("CANCELLED", False), ("WAITING", False), ("SIMULATING", False),
        (status_map.CHILD_UNKNOWN, False),
    ],
)
def test_only_the_two_statuses_that_carry_an_alpha_are_promotable(
    status: str, expected: bool
) -> None:
    """I8. `WARNING` is in because it has an alpha, and dropping it would shrink the search
    without saying so (N-23). `UNKNOWN` is out for a different reason than `ERROR` — not "it
    failed" but "we never learned" — which is the combination `ChildResult` refuses outright."""
    assert promotable(status) is expected


def test_an_all_none_location_is_not_evidence() -> None:
    """Storing one would make "does this child carry a location?" a question about emptiness
    rather than presence, and §8.3's claim that syntax triage needs no model rests on that."""
    assert location_from(PlatformResponse(location=ErrorLocation())) is None
    assert location_from(PlatformResponse()) is None


def test_a_real_location_travels_whole() -> None:
    where = ErrorLocation(property=Wrapped("regular"), line=1, start=7, end=12)
    assert location_from(PlatformResponse(location=where)) is where
    assert location_to_dict(where) == {
        "property": Wrapped("regular"), "line": 1, "start": 7, "end": 12
    }


def test_a_coordinate_the_platform_did_not_state_stays_absent() -> None:
    """"column 0" and "the platform did not say" are different facts, and a zero substituted for
    the second is a location a UI would happily draw a caret at."""
    assert location_to_dict(None) == {
        "property": None, "line": None, "start": None, "end": None
    }
    assert location_to_dict(ErrorLocation(line=4))["start"] is None


def test_the_tally_counts_statuses_and_refuses_to_add_them_up() -> None:
    """§30.5's UI line, and §14 test 29's rule that a parent is never one boolean. Every natural
    spelling of "did the batch work?" gets `WARNING` wrong, so the aggregate is the surface's own
    decision to make and to defend, not one this function makes on its behalf."""
    statuses = ["COMPLETE", "COMPLETE", "WARNING", "ERROR", "TIMEOUT", status_map.CHILD_UNKNOWN]
    counts = tally(tuple(made(index, status) for index, status in enumerate(statuses)))
    assert counts == {"COMPLETE": 2, "WARNING": 1, "ERROR": 1, "TIMEOUT": 1, "UNKNOWN": 1}
    assert "succeeded" not in counts and "failed" not in counts and "ok" not in counts

# -- §14 test 26: a running parent's children[] is a pending state ------------


def test_a_running_parent_is_refused_before_a_single_child_is_read() -> None:
    """§14 test 26, U-13, N-24. An absent `children[]` is "not yet trustworthy", never "this
    parent produced nothing" — and the two license opposite decisions. The pending *state* is the
    poller's `CHILDREN_PENDING` row; what this side owes is a refusal that writes nothing, because
    a silent empty tuple here would resolve the submission with no children fetched at all."""
    engine, parent, store, journal, gateway, events = world(
        *completes(2), status="SIMULATING", children=None
    )
    with pytest.raises(ChildrenNotFinal) as caught:
        run(engine, parent)
    assert caught.value.details["children_present"] == "False"
    assert gateway.simulation_reads == []
    assert store.children_for(parent.parent_id) == ()
    assert journal.state("k1", 1) == "SENT", "the attempt is untouched, not failed"


def test_children_cannot_be_attached_to_a_parent_that_is_still_running() -> None:
    """The same rule one layer earlier: the contract refuses the object rather than trusting the
    fan-out to check, so there is no route to a fetched child whose parent never finished."""
    with pytest.raises(ChildrenNotFinal):
        ParentState(
            parent_id="b7p-x", progress_url=PROGRESS_URL, status="SIMULATING",
            children=(child_id(0),),
        )


# -- §14 test 27: each child fetched individually -----------------------------


def test_each_child_is_fetched_individually_and_in_index_order() -> None:
    """§14 test 27, I-17. There is no bulk child endpoint: the parent body names ids and each is
    its own GET. Index order matters because the resume point is the lowest unresolved index, so a
    fan-out that fetched out of order would leave a hole that reads as a finished parent."""
    engine, parent, store, journal, gateway, events = world(*completes(4))
    results = run(engine, parent)
    assert gateway.simulation_reads == [child_id(index) for index in range(4)]
    assert [result.child_index for result in results] == [0, 1, 2, 3]
    stored = store.children_for(parent.parent_id)
    assert [row["child_id"] for row in stored] == [child_id(index) for index in range(4)]
    assert [row["correlation_id"] for row in stored] == [f"corr-k1-{i}" for i in range(4)]


def test_a_child_row_carries_the_correlation_id_it_was_submitted_under() -> None:
    """§22. The correlation id is the only thing that ties a result back to the candidate that
    produced it, and it is read from the `sim_batch_child` mapping rather than recomputed here —
    a fan-out that re-derived it would attribute every child to a config it re-hashed."""
    engine, parent, store, journal, gateway, events = world(*completes(3))
    results = run(engine, parent)
    submitted = store.batch_children(store.parent(parent.parent_id)["batch_id"])
    assert [result.correlation_id for result in results] == [
        row["correlation_id"] for row in submitted
    ]

# -- §14 test 28 / §32 case 119: the partial batch ----------------------------


def test_a_partial_batch_resolves_per_child() -> None:
    """§14 test 28, §32 case 119. `COMPLETE, COMPLETE, ERROR, TIMEOUT` is four outcomes and four
    rows: the two that worked are promotable evidence, the `ERROR` is a research result about an
    expression, and the `TIMEOUT` is a result about capacity. Any single verdict over the four
    throws away three of them."""
    engine, parent, store, journal, gateway, events = world(
        *mixed("COMPLETE", "COMPLETE", "ERROR", "TIMEOUT")
    )
    results = run(engine, parent)
    assert [result.status for result in results] == ["COMPLETE", "COMPLETE", "ERROR", "TIMEOUT"]
    assert [result.promotion_eligible for result in results] == [True, True, False, False]
    assert [result.alpha_id for result in results] == ["ALPHA-0", "ALPHA-1", None, None]
    assert [result.quota_cost for result in results] == [1, 1, 1, 1], (
        "§30.1: the ERROR and the TIMEOUT both consumed capacity and are priced for it"
    )
    assert tally(results) == {"COMPLETE": 2, "ERROR": 1, "TIMEOUT": 1}


def test_a_parent_is_never_flattened_to_one_boolean() -> None:
    """§14 test 29. The completion event carries the per-status map and an unknown count, and
    nothing anywhere in it answers "did it work?" — because for a batch containing a `WARNING` and
    an `UNKNOWN` there is no answer to that question that is not a lie in one direction."""
    engine, parent, store, journal, gateway, events = world(
        *mixed("COMPLETE", "WARNING", "ERROR")
    )
    run(engine, parent)
    payload = events.payload("CHILD_FANOUT_COMPLETED")
    assert payload["statuses"] == {"COMPLETE": 1, "WARNING": 1, "ERROR": 1}
    assert payload["child_count"] == 3 and payload["unknown_count"] == 0
    assert not {"succeeded", "failed", "ok", "success"} & set(payload)


def test_a_warning_child_is_a_success_with_its_complaint_attached() -> None:
    """N-22, N-23. A `WARNING` has an alpha and is promotable; what must not happen is it being
    counted as a failure and dropped, or shown as clean with the complaint stripped off. The
    complaint is stored still fenced (S-5) and travels on the event as a fingerprint (S-8)."""
    complaint = Wrapped(
        wrap("matrix is nearly singular", source="platform", kind="simulation_message")
    )
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(
            http_status=200,
            body_shape={"status": "WARNING", "alpha": "ALPHA-0"},
            message_wrapped=complaint,
        )
    )
    (result,) = run(engine, parent)
    assert result.succeeded and result.promotion_eligible and not result.clean
    assert result.alpha_id == "ALPHA-0"
    stored = str(store.children_for(parent.parent_id)[0]["message_wrapped"])
    assert stored.startswith(FENCE_OPEN) and stored.endswith(FENCE_CLOSE)
    assert "nearly singular" in stored, "the complaint is kept, because a WARNING is not clean"
    assert events.count("CHILD_WARNING") == 1
    payload = events.payload("CHILD_WARNING")
    assert set(payload) == {"child_id", "alpha_id", "warning_fp6"}
    assert payload["warning_fp6"] == fp6(complaint)
    assert "singular" not in repr(payload), "S-8: on the event it is a fingerprint, not prose"


def errored(where: ErrorLocation | None) -> PlatformResponse:
    """An `ERROR` child read, with or without the `location{}` object (`2.md:4886`)."""
    return PlatformResponse(http_status=200, body_shape={"status": "ERROR"}, location=where)


def test_an_error_child_carries_the_location_the_platform_gave() -> None:
    """§14 test 23's other half, I1: syntax triage needs no model. The event is emitted for the
    one status that requires a location, and the three integers are the platform's own."""
    where = ErrorLocation(property=Wrapped("regular"), line=1, start=7, end=12)
    engine, parent, store, journal, gateway, events = world(errored(where))
    (result,) = run(engine, parent)
    assert result.location == where
    payload = events.payload("CHILD_ERROR_LOCATED")
    assert payload == {
        "child_id": child_id(0), "property": Wrapped("regular"), "line": 1, "start": 7, "end": 12
    }
    assert '"line":1' in str(store.children_for(parent.parent_id)[0]["location_json"])


def test_an_error_child_with_no_location_emits_no_location_event() -> None:
    """An event whose four coordinates are all `None` is not evidence of anything, and a reader
    that received one would have to distinguish "located at nothing" from "not located"."""
    engine, parent, store, journal, gateway, events = world(errored(None))
    (result,) = run(engine, parent)
    assert result.status == "ERROR" and result.location is None
    assert events.count("CHILD_ERROR_LOCATED") == 0
    assert store.children_for(parent.parent_id)[0]["location_json"] is None

# -- §32 case 121 / F-19: a child we could not read ---------------------------


def test_a_child_404_past_its_retry_bound_is_unknown_and_not_an_error() -> None:
    """§32 case 121, F-19. A `404` on a child id the platform itself just handed us is the
    platform not yet agreeing with its own answer, so it is retried — and when it still will not
    resolve, the honest row says "we asked and could not tell". `ERROR` would be a claim about the
    expression, and a promotion decision would then be made about a simulation nobody read."""
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=404), max_attempts=3
    )
    (result,) = run(engine, parent)
    assert result.status == status_map.CHILD_UNKNOWN and result.unknown
    assert result.quota_cost == UNKNOWN_QUOTA and result.promotion_eligible is False
    assert result.alpha_id is None
    assert gateway.simulation_reads == [child_id(0)] * 3, "retried to the bound, then answered"
    payload = events.payload("CHILD_RESOLVED")
    assert payload["reason_code"] == "CHILD_404_AFTER_RETRIES"
    assert payload["reason_code"] in UNKNOWN_REASONS
    assert events.count("CHILD_WARNING") == 0 and events.count("CHILD_ERROR_LOCATED") == 0


def test_a_404_that_resolves_on_a_later_attempt_is_a_normal_child() -> None:
    """Which is why the `404` is retried rather than believed: the `children[]` array is ahead of
    the per-simulation endpoint often enough that giving up on the first read would manufacture
    `UNKNOWN` children out of children that finished cleanly."""
    engine, parent, store, journal, gateway, events = world(
        [PlatformResponse(http_status=404), answer(alpha="ALPHA-0")], max_attempts=3
    )
    (result,) = run(engine, parent)
    assert result.status == "COMPLETE" and result.alpha_id == "ALPHA-0"
    assert len(gateway.simulation_reads) == 2
    assert events.payload("CHILD_RESOLVED")["reason_code"] == "CHILD_READ"


@pytest.mark.parametrize("transport", ["TIMEOUT", "CONNECTION", "CRASH"])
def test_a_transport_failure_names_the_kind_it_was(transport: str) -> None:
    """"Unknown" without saying what we asked and what came back is an unanswerable operator
    question, so the kind is part of the reason code rather than flattened into one word."""
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(transport=transport), max_attempts=2  # type: ignore[arg-type]
    )
    (result,) = run(engine, parent)
    assert result.unknown
    assert events.payload("CHILD_RESOLVED")["reason_code"] == f"CHILD_TRANSPORT_{transport}"


def test_a_server_error_is_retried_and_a_client_error_is_not() -> None:
    """A `5xx` is the platform being unavailable and a second ask is reasonable. A `400` is an
    answer about our *request*, and asking four more times cannot change it — the difference is
    worth a test because "retry everything" is the change someone makes to quieten a flaky run."""
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=500), max_attempts=4
    )
    (result,) = run(engine, parent)
    assert len(gateway.simulation_reads) == 4
    assert events.payload("CHILD_RESOLVED")["reason_code"] == "CHILD_HTTP_500"

    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=400), max_attempts=4
    )
    (result,) = run(engine, parent)
    assert len(gateway.simulation_reads) == 1
    assert result.unknown
    assert events.payload("CHILD_RESOLVED")["reason_code"] == "CHILD_HTTP_400"

def test_a_body_with_no_status_is_unknown_rather_than_assumed_finished() -> None:
    """The read answered, so there is no transport reason to give — what is missing is the one
    field the row is about. `CHILD_STATUS_ABSENT` says exactly that, and `COMPLETE` inferred from
    a `200` would promote a simulation on the strength of an HTTP code."""
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=200, body_shape={"alpha": "ALPHA-0"})
    )
    (result,) = run(engine, parent)
    assert result.unknown and result.promotion_eligible is False
    assert events.payload("CHILD_RESOLVED")["reason_code"] == "CHILD_STATUS_ABSENT"


def test_a_ninth_status_becomes_one_unknown_child_and_not_a_stopped_fan_out() -> None:
    """F-13's raise stays where it is; what changes here is who absorbs it. Quarantining the whole
    attempt would strand two finished research results behind a human decision about the third, so
    the unrecognised status is one permanent `UNKNOWN` row and the others resolve normally."""
    engine, parent, store, journal, gateway, events = world(
        answer(alpha="ALPHA-0"), progress("QUANTUM"), answer(alpha="ALPHA-2")
    )
    results = run(engine, parent)
    assert [result.status for result in results] == ["COMPLETE", "UNKNOWN", "COMPLETE"]
    reasons = [
        payload["reason_code"] for name, payload in events.seen if name == "CHILD_RESOLVED"
    ]
    assert reasons == ["CHILD_READ", "CHILD_STATUS_UNRECOGNISED", "CHILD_READ"]
    assert store.quarantine("k1") is None, "one child's odd answer is not a human's problem"
    assert journal.state("k1", 1) == "RESOLVED", "the other two children are still research"


def test_a_child_retry_never_asks_faster_than_the_platform_allowed() -> None:
    """§21. A child GET has no lap history to be monotone against — that is a parent-poll concern —
    but the platform's own pace is still the platform's, so a `Retry-After` on a child read is
    waited out and a `0` is floored rather than becoming a spin."""
    sleeps = Sleeps()
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=404, retry_after_seconds=7), max_attempts=3, sleep=sleeps
    )
    run(engine, parent)
    assert sleeps.seen == [7, 7], "one pause between attempts, never after the last"

    sleeps = Sleeps()
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=404, retry_after_seconds=0), max_attempts=2, sleep=sleeps
    )
    run(engine, parent)
    assert sleeps.seen == [POLL_INTERVAL_MIN_SECONDS]


def test_an_absent_retry_after_on_a_child_read_uses_the_configured_fallback() -> None:
    """B1's number, not a literal here: §21's fallback is a capability fact, and a module-local
    default would drift from the one an operator tuned."""
    sleeps = Sleeps()
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=500), max_attempts=2, sleep=sleeps
    )
    run(engine, parent)
    assert sleeps.seen == [fanout_module.POLL_INTERVAL_FALLBACK_SECONDS]

# -- the two answers that stop the fan-out ------------------------------------


@pytest.mark.parametrize("http_status", [401, 403])
def test_an_unauthenticated_child_read_holds_the_whole_fan_out(http_status: int) -> None:
    """§19 rule 7. B7 cannot re-authenticate, so every remaining child would hit the same wall and
    each would leave a permanent row saying "unreadable" about a simulation that in fact finished.
    Raising keeps the children already fetched as the real rows they are and the journal in `SENT`,
    so the job re-runs once B2 has fixed the session."""
    engine, parent, store, journal, gateway, events = world(
        answer(alpha="ALPHA-0"), PlatformResponse(http_status=http_status), answer(alpha="ALPHA-2")
    )
    with pytest.raises(AuthRequired) as caught:
        run(engine, parent)
    assert caught.value.reason_code == "AUTH_REQUIRED"
    assert caught.value.details["endpoint"] == "simulations"
    assert len(store.children_for(parent.parent_id)) == 1, "child 0 is a real result, kept"
    assert journal.state("k1", 1) == "SENT", "nothing is resolved and nothing is quarantined"
    assert store.quarantine("k1") is None
    assert events.payload("AUTH_REQUIRED") == {
        "endpoint": "simulations", "http_status": http_status
    }
    assert PROGRESS_URL not in repr(events.seen), "§19 rule 6: endpoint names, never urls"


def test_a_child_read_is_not_retried_past_the_credential_wall() -> None:
    """A `401` is not a `5xx`. Retrying it four more times is four more requests with a session the
    platform has already rejected, which is how a rate limit becomes a lockout."""
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=401), max_attempts=5
    )
    with pytest.raises(AuthRequired):
        run(engine, parent)
    assert gateway.simulation_reads == [child_id(0)]


def test_a_success_with_no_alpha_id_quarantines_and_stops() -> None:
    """F-17, and the one child-level failure that is not allowed to become a row. Every other bad
    answer describes a child we can be honest about; this one says an alpha may exist in the account
    that nothing points at, and §22's recomputable correlation ids exist so that such an alpha stays
    findable. The operator's queue is the right home for "we may have made something unnamed"."""
    engine, parent, store, journal, gateway, events = world(
        answer(alpha="ALPHA-0"), answer(alpha=None)
    )
    with pytest.raises(MalformedResponse) as caught:
        run(engine, parent)
    assert caught.value.details["child_status"] == "COMPLETE"
    assert caught.value.details["correlation_id"] == "corr-k1-1"
    assert len(store.children_for(parent.parent_id)) == 1, "the alpha-less child has no row"
    assert journal.state("k1", 1) == "UNKNOWN"
    quarantine = store.quarantine("k1")
    assert quarantine["state"] == "OPEN"
    assert quarantine["reason_code"] == "CHILD_SUCCESS_WITHOUT_ALPHA"
    assert quarantine["resources_held"] == 1, (
        "the parent is terminal but the reservation is what the journal tracks: releasing it here"
        " would report the batch as settled while a child is unattributed"
    )

# -- §32 case 117 / F-18: the count mismatch ----------------------------------


@pytest.mark.parametrize("reported", [3, 5])
def test_a_children_count_mismatch_quarantines_before_anything_is_written(reported: int) -> None:
    """§32 case 117, F-18. Both directions are the same failure. A short array means a child we
    submitted has no id in the answer and may exist unattributed; a long one means the platform is
    reporting a child we did not submit, whose result would be filed by index under one of ours.
    Neither is recoverable by arithmetic, so nothing is written and no child is read at all."""
    engine, parent, store, journal, gateway, events = world(
        *completes(4), children=tuple(child_id(index) for index in range(reported))
    )
    with pytest.raises(ChildCountMismatch) as caught:
        run(engine, parent)
    assert caught.value.reason_code == "CHILD_COUNT_MISMATCH"
    assert caught.value.details["reported"] == str(reported)
    assert caught.value.details["submitted"] == "4"
    assert gateway.simulation_reads == [], "not even the indexes that line up are attributed"
    assert store.children_for(parent.parent_id) == ()
    assert journal.state("k1", 1) == "UNKNOWN"
    assert store.quarantine("k1")["reason_code"] == "CHILD_COUNT_MISMATCH"


def test_a_terminal_parent_with_no_children_at_all_is_the_same_mismatch() -> None:
    """E-12. `children=()` on a terminal parent is a trustworthy answer — the platform is saying it
    produced nothing — and against a batch of four that is still an unattributed submission, not an
    empty result set to record and move on from."""
    engine, parent, store, journal, gateway, events = world(*completes(4), children=())
    with pytest.raises(ChildCountMismatch) as caught:
        run(engine, parent)
    assert caught.value.details["reported"] == "0"
    assert store.quarantine("k1")["state"] == "OPEN"


def test_a_re_run_over_a_mismatch_already_recorded_adds_nothing() -> None:
    """A `FETCH_CHILDREN` job is re-run — that is B4's normal behaviour — so the second pass must
    raise the same refusal without attempting a `UNKNOWN → UNKNOWN` edge that §8.1 does not have."""
    engine, parent, store, journal, gateway, events = world(*completes(4), children=())
    with pytest.raises(ChildCountMismatch):
        run(engine, parent)
    before = len(store.transitions("k1"))
    second, _ = again(journal, *completes(4), events=events)
    with pytest.raises(ChildCountMismatch):
        second.fetch_all(parent=parent, token=Token(), checkpoint=Checkpoint())
    assert len(store.transitions("k1")) == before


def test_a_fan_out_with_no_parent_row_refuses_rather_than_inventing_one() -> None:
    """A parent that is not in the store is not a parent with no children; it is a simulation
    running somewhere that nothing is watching, and writing child rows against it would fail on the
    foreign key at best and attribute them to the wrong parent at worst."""
    engine, parent, store, journal, gateway, events = world(*completes(2))
    stray = ParentState(
        parent_id="b7p-never-registered", progress_url=PROGRESS_URL, status="COMPLETE",
        children=(child_id(0), child_id(1)),
    )
    with pytest.raises(JournalStateError) as caught:
        run(engine, stray)
    assert caught.value.reason_code == "PARENT_MISSING"
    assert gateway.simulation_reads == []

# -- §14 test 31 / §32 case 125: the ledger row -------------------------------


def test_every_child_gets_a_ledger_row_keyed_by_the_platforms_own_id() -> None:
    """§14 test 31, §32 case 125, I3. A resolved child that is not in the ledger is an uncounted
    trial, and an uncounted trial makes every multiple-comparison correction B5 applies too
    generous — in the direction that flatters the results. §22 forbids a fresh uuid for the same
    reason as arithmetic: a uuid would make every replay of a `FETCH_CHILD` job a new trial."""
    ledger = Ledger()
    engine, parent, store, journal, gateway, events = world(
        *mixed("COMPLETE", "ERROR", "TIMEOUT"), ledger=ledger
    )
    results = run(engine, parent)
    assert ledger.keys() == [child_id(index) for index in range(3)]
    assert [row["ledger_row_key"] for row in store.children_for(parent.parent_id)] == ledger.keys()
    assert [result.child_id for result in results] == ledger.keys()
    assert [row["outcome"] for row in ledger.rows] == ["COMPLETE", "ERROR", "TIMEOUT"]
    assert [row["quota_cost"] for row in ledger.rows] == [1, 1, 1]
    assert all(row["simulation_path"] == "REMOTE_API" for row in ledger.rows)


def test_a_ledger_row_names_the_candidate_the_child_came_from() -> None:
    """The whole point of the row: B5 needs the config it counted a trial *for*, and the correlation
    id is what makes a result traceable back to a candidate without either side inventing an id."""
    ledger = Ledger()
    engine, parent, store, journal, gateway, events = world(*completes(2), ledger=ledger)
    run(engine, parent)
    submitted = store.batch_children(store.parent(parent.parent_id)["batch_id"])
    assert [row["config_hash"] for row in ledger.rows] == [
        row["config_hash"] for row in submitted
    ]
    assert [row["correlation_id"] for row in ledger.rows] == [
        row["correlation_id"] for row in submitted
    ]
    assert {row["hypothesis_version_id"] for row in ledger.rows} == {"hv-1"}


def test_an_unknown_child_is_still_a_counted_trial() -> None:
    """The one that is easy to get wrong: a child we could not read still *ran*, so it is a trial.
    Leaving it out of the ledger would make the denominator smaller than the number of simulations
    the account actually paid for, which is the flattering direction again."""
    ledger = Ledger()
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(http_status=404), max_attempts=1, ledger=ledger
    )
    run(engine, parent)
    assert len(ledger.rows) == 1
    assert ledger.rows[0]["outcome"] == status_map.CHILD_UNKNOWN
    assert ledger.rows[0]["quota_cost"] == UNKNOWN_QUOTA
    assert ledger.rows[0]["reason_code"] == "CHILD_404_AFTER_RETRIES"


def test_a_fan_out_wired_without_a_ledger_says_so_on_every_child() -> None:
    """The optional argument exists so the fan-out is testable with no governance database, and
    that is its only legitimate use. A production wiring that omits it produces children whose
    `ledger_row_key` points at a row nobody wrote, so the omission is recorded per child rather
    than once — a single startup warning is the thing nobody reads."""
    engine, parent, store, journal, gateway, events = world(*completes(3), ledger=None)
    run(engine, parent)
    flags = [
        payload["ledger_recorded"] for name, payload in events.seen if name == "CHILD_RESOLVED"
    ]
    assert flags == [False, False, False]

# -- §14 test 30 / F-20: the resume -------------------------------------------


def test_a_crash_after_six_of_ten_children_resumes_at_seven() -> None:
    """§14 test 30, F-20. The interruption is a cancellation here because that is the shape a test
    can drive, but the resume path is the same one a killed process takes: the committed rows are
    the only state, so the second engine is a *new* object with a new gateway and it still asks for
    exactly the four children that are missing."""
    events = Events()
    engine, parent, store, journal, gateway, _ = world(*completes(10), events=events)
    partial = engine.fetch_all(parent=parent, token=Token(after=6), checkpoint=Checkpoint())
    assert len(gateway.simulation_reads) == 6
    assert len(partial) == 6
    assert journal.state("k1", 1) == "SENT", "six children in is not a resolved submission"

    second, resumed = again(journal, *completes(10), events=events)
    results = second.fetch_all(parent=parent, token=Token(), checkpoint=Checkpoint())
    assert resumed.simulation_reads == [child_id(index) for index in range(6, 10)]
    assert len(results) == 10, "every child of the parent, not only the four this call fetched"
    assert [result.child_index for result in results] == list(range(10))
    assert journal.state("k1", 1) == "RESOLVED"


def test_a_resume_returns_the_children_it_did_not_fetch_as_full_results() -> None:
    """Which is why the return value is read back from the rows. A caller handed only the four new
    results would build four packets and call the parent done — six research results lost to an
    off-by-a-resume."""
    events = Events()
    engine, parent, store, journal, gateway, _ = world(
        *mixed("COMPLETE", "WARNING", "ERROR", "TIMEOUT"), events=events
    )
    engine.fetch_all(parent=parent, token=Token(after=2), checkpoint=Checkpoint())
    second, _ = again(journal, *mixed("COMPLETE", "WARNING", "ERROR", "TIMEOUT"), events=events)
    results = second.fetch_all(parent=parent, token=Token(), checkpoint=Checkpoint())
    assert [result.status for result in results] == ["COMPLETE", "WARNING", "ERROR", "TIMEOUT"]
    assert results[0].alpha_id == "ALPHA-0" and results[1].promotion_eligible is True
    assert results[3].quota_cost == 1


def test_a_completed_fan_out_re_run_closes_the_journal_without_re_reading() -> None:
    """§24 step 6. Three `FETCH_CHILD` jobs can write every row without any of them taking the
    closing edge — which is also the state a crash between the last child row and the journal write
    leaves. The re-run has to finish it from the rows it can see, or a fully fetched batch holds its
    reservation until a human looks at it."""
    events = Events()
    engine, parent, store, journal, gateway, _ = world(*completes(3), events=events)
    row = store.parent(parent.parent_id)
    for index, mapping in enumerate(store.batch_children(str(row["batch_id"]))):
        engine.fetch_one(
            parent_id=parent.parent_id,
            child_index=index,
            platform_child_id=child_id(index),
            correlation_id=str(mapping["correlation_id"]),
            config_hash=str(mapping["config_hash"]),
            journal_row=row,
        )
    assert journal.state("k1", 1) == "SENT", "a per-child job never closes the submission"

    second, quiet = again(journal, *completes(3), events=events)
    results = second.fetch_all(parent=parent, token=Token(), checkpoint=Checkpoint())
    assert quiet.simulation_reads == [], "every row is already here"
    assert len(results) == 3
    assert journal.state("k1", 1) == "RESOLVED"
    assert store.parent(parent.parent_id)["fanout_state"] == "CHILDREN_FETCHED"

# -- the closing edge and the pending one -------------------------------------


def test_a_complete_fan_out_marks_the_parent_fetched_then_resolves_the_submission() -> None:
    """That order, not the other one. A crash between the two leaves a parent marked fetched with a
    `SENT` journal, which the next run closes; the reverse leaves a released reservation on a parent
    still claiming children are outstanding, and nothing later can tell that it was wrong."""
    engine, parent, store, journal, gateway, events = world(*completes(4))
    run(engine, parent)
    row = store.parent(parent.parent_id)
    assert row["fanout_state"] == "CHILDREN_FETCHED"
    assert row["child_count"] == 4, "now it is the platform's own count, not our batch size"
    assert journal.state("k1", 1) == "RESOLVED"
    assert events.names().index("SUBMISSION_RESOLVED") < events.names().index(
        "CHILD_FANOUT_COMPLETED"
    )
    assert events.payload("SUBMISSION_RESOLVED") == {
        "idempotency_key": "k1", "reason_code": "CHILDREN_FETCHED",
        "resolution": "CHILDREN_FETCHED",
    }
    assert store.transitions("k1")[-1]["to_state"] == "RESOLVED"


def test_a_fan_out_that_could_not_read_a_child_still_resolves_the_submission() -> None:
    """§21's "bounded, then child `UNKNOWN`" is a per-child policy: nine clean children must not
    wait behind the tenth. So an unreadable child is a row like any other and the batch settles —
    the uncertainty lives on that child, where it can be reconciled, not on the reservation."""
    engine, parent, store, journal, gateway, events = world(
        answer(alpha="ALPHA-0"), PlatformResponse(http_status=404), max_attempts=1
    )
    run(engine, parent)
    assert journal.state("k1", 1) == "RESOLVED"
    assert events.payload("CHILD_FANOUT_COMPLETED")["unknown_count"] == 1
    assert store.quarantine("k1") is None


def test_a_cancelled_fan_out_journals_nothing_and_reports_what_is_outstanding() -> None:
    """§18 has no edge that turns an already-run simulation into a cancellation. The children
    fetched are committed rows and the rest are still on the platform, so the honest report is the
    pending count — inventing an edge here would file a research result that exists as one that
    never happened."""
    engine, parent, store, journal, gateway, events = world(*completes(10))
    results = engine.fetch_all(
        parent=parent, token=Token(after=4), checkpoint=Checkpoint()
    )
    assert len(results) == 4
    assert journal.state("k1", 1) == "SENT"
    assert events.count("SUBMISSION_RESOLVED") == 0
    assert events.payload("CHILDREN_PENDING") == {
        "parent_id": parent.parent_id, "pending_count": 6, "child_count": 10
    }
    assert store.parent(parent.parent_id)["fanout_state"] == "NONE", (
        "the fan-out state is only ever advanced by something that finished: a cancelled pass"
        " leaves whatever the poller last wrote, and claims nothing of its own"
    )


def test_a_replayed_child_is_a_no_op_rather_than_a_second_research_record() -> None:
    """`UNIQUE(parent_simulation_id, child_index)` is what makes a `FETCH_CHILD` job replayable, and
    the events are skipped with the row. The ledger call is *not* skipped: it is keyed by the same
    string, so B5 decides for itself whether it has seen this trial — assuming that on B5's behalf
    is the one thing this path must never do."""
    ledger = Ledger()
    engine, parent, store, journal, gateway, events = world(*completes(2), ledger=ledger)
    row = store.parent(parent.parent_id)
    mapping = store.batch_children(str(row["batch_id"]))[0]
    for _ in range(2):
        engine.fetch_one(
            parent_id=parent.parent_id, child_index=0, platform_child_id=child_id(0),
            correlation_id=str(mapping["correlation_id"]),
            config_hash=str(mapping["config_hash"]), journal_row=row,
        )
    assert len(store.children_for(parent.parent_id)) == 1
    assert events.count("CHILD_RESOLVED") == 1
    assert ledger.keys() == [child_id(0), child_id(0)]

# -- the checkpoint and the security surface ----------------------------------


def test_a_checkpoint_is_written_before_the_first_child_and_after_every_one() -> None:
    """§9.3. The stored `next_index` is advisory — `next_child_index` recomputes it from the rows,
    and the rows are the truth — so what the checkpoint buys is an operator seeing how far a stalled
    job got without querying, which §15's unknown view needs. Hence one save per child *plus* the
    one before any read: a job that died on child 0 must still say which parent it was working on."""
    checkpoint = Checkpoint()
    engine, parent, store, journal, gateway, events = world(*completes(3))
    engine.fetch_all(parent=parent, token=Token(), checkpoint=checkpoint)
    assert [save["next_index"] for save in checkpoint.saves] == [0, 1, 2, None]
    assert {save["kind"] for save in checkpoint.saves} == {"FETCH_CHILDREN"}
    assert {save["child_count"] for save in checkpoint.saves} == {3}
    assert {save["parent_id"] for save in checkpoint.saves} == {parent.parent_id}
    assert [save.get("last_status") for save in checkpoint.saves] == [
        None, "COMPLETE", "COMPLETE", "COMPLETE"
    ]


def test_a_cancelled_pass_checkpoints_the_index_it_stopped_at() -> None:
    """The resume point an operator reads. It is the *unfetched* index rather than the last fetched
    one, because a human comparing it against `next_child_index` should see the same number."""
    checkpoint = Checkpoint()
    engine, parent, store, journal, gateway, events = world(*completes(5))
    engine.fetch_all(parent=parent, token=Token(after=2), checkpoint=checkpoint)
    assert checkpoint.saves[-1]["next_index"] == 2
    assert store.next_child_index(parent.parent_id, child_count=5) == 2


def test_the_fan_out_never_opens_a_socket_and_never_reads_a_credential() -> None:
    """S-1 and S-2 as a grep, because they are structural claims rather than behavioural ones: the
    fan-out reads the platform through the injected gateway, and a module that imported an HTTP
    client would satisfy every other test in this file while bypassing B3 entirely."""
    source = (
        __import__("pathlib").Path(fanout_module.__file__).read_text(encoding="utf-8")
    )
    for forbidden in (
        "import requests", "import httpx", "import urllib", "import http.client",
        "import socket", "import time", "os.environ", "getenv", "eval(", "exec(",
        "pickle", "yaml.load",
    ):
        assert forbidden not in source, forbidden


def test_no_event_the_fan_out_emits_carries_a_url_or_platform_prose() -> None:
    """§19 rule 6 and S-8. The gateway is handed the child's id and the events name the endpoint;
    the `progress_url` the parent row holds never reaches a payload, and the platform's warning text
    travels as a fingerprint. Asserted over every event of a mixed fan-out rather than one, since a
    single new payload field is how prose gets into a log."""
    engine, parent, store, journal, gateway, events = world(
        PlatformResponse(
            http_status=200,
            body_shape={"status": "WARNING", "alpha": "ALPHA-0"},
            message_wrapped=Wrapped(wrap("singular", source="p", kind="simulation_message")),
        ),
        errored(ErrorLocation(property=Wrapped("regular"), line=1, start=7, end=12)),
        PlatformResponse(http_status=404),
        max_attempts=1,
    )
    run(engine, parent)
    blob = repr(
        [payload for name, payload in events.seen if name.startswith("CHILD")]
    )
    assert "http" not in blob and "worldquantbrain" not in blob
    assert PROGRESS_URL not in repr(events.seen), "no event anywhere carries the parent's url"
    assert "singular" not in blob
    assert "rank(" not in blob, "no candidate text on any event either"

# APPEND-MARKER
