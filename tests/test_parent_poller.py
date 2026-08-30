"""§14 tests 19-25: polling, where the interval is never ours.

The three claims these tests exist for are all about *restraint*, so most of them assert what
the poller did **not** do:

- it never asks sooner than the platform's last `Retry-After` (test 19), even across a resume,
  because the floor is read from the poll rows rather than carried in a variable;
- an absent header is a *logged* fallback and not a zero (test 20);
- and it never invents a url (S-4) — `ReadGateway` raises on a `progress_url` it was not given,
  so a poller that built one fails here instead of asking the platform about something else.

The clock and the sleep are injected, which is what makes §21's six-hour abandonment bound
testable at all: `Sleeps` records the number instead of waiting it out.
"""

from __future__ import annotations

import pytest

from core.simulation import parent_poller, status_map
from core.simulation.contracts import ErrorLocation, ParentState, PlatformResponse, Wrapped
from core.simulation.errors import JournalStateError
from core.simulation.parent_poller import (
    NOT_FOUND, ParentPoller, PollOutcome, children_from, next_interval,
)
from core.simulation.unknown_state import Quarantine
from core.worldquant.capability_profile import (
    PARENT_POLL_MAX_SECONDS, POLL_INTERVAL_FALLBACK_SECONDS, POLL_INTERVAL_MIN_SECONDS,
    SIMULATION_STATUSES,
)

from .b7_support import (
    Checkpoint, Clock, Events, PROGRESS_URL, ReadGateway, Sleeps, T0, Token, at, progress, sent,
)


def poller(
    *responses: PlatformResponse,
    events: Events | None = None,
    max_total_seconds: int = PARENT_POLL_MAX_SECONDS,
    expressions: tuple[str, ...] = ("rank(close)", "rank(open)"),
    progress_url: str | None = PROGRESS_URL,
):
    """A poller over a `SENT` parent, returning everything a test needs to assert against.

    The store, journal and quarantine are one object by the time they reach the poller — a
    `Quarantine` holds the journal and a journal holds the store — so there is no way for a test
    to hand it a journal over a different database than the parent rows it polls.
    """
    events = events if events is not None else Events()
    store, journal, batch, intent, parent_id = sent(
        *expressions, events=events, progress_url=progress_url
    )
    gateway = ReadGateway(*responses)
    sleeps = Sleeps()
    engine = ParentPoller(
        gateway,
        Quarantine(journal, on_event=events),
        clock=Clock(),
        sleep=sleeps,
        on_event=events,
        max_total_seconds=max_total_seconds,
    )
    return engine, store, journal, parent_id, gateway, sleeps, events


# -- §14 test 19: the interval is the platform's -----------------------------


def test_the_interval_is_never_shorter_than_the_last_one_the_platform_asked_for() -> None:
    """§21 rule 3, as pure arithmetic. `next_interval` is separated out precisely so this can be
    read on its own: a retry never speeds polling up, so the floor is monotone across the run
    rather than chosen per response."""
    assert next_interval(observed=60, last_observed=None) == 60
    assert next_interval(observed=5, last_observed=60) == 60, "a smaller header does not lower it"
    assert next_interval(observed=None, last_observed=60) == 60, (
        "an absent header does not withdraw a request the platform already made"
    )
    assert next_interval(observed=None, last_observed=None) == POLL_INTERVAL_FALLBACK_SECONDS
    assert next_interval(observed=0, last_observed=None) == POLL_INTERVAL_MIN_SECONDS, (
        "a zero is floored, not honoured -- polling as fast as possible is the overburden"
    )


def test_progress_never_shortens_the_interval() -> None:
    """A parent at 95% is not a licence to poll every second. The interval is a function of the
    header and the history and of nothing else, which is why `progress` is not an argument to
    `next_interval` at all -- it cannot be read even by accident."""
    engine, store, _, parent_id, _, _, _ = poller(
        progress("SIMULATING", retry_after=30, progress_value=0.05),
        progress("SIMULATING", retry_after=30, progress_value=0.95),
    )
    first = engine.poll_once(parent_id=parent_id)
    second = engine.poll_once(parent_id=parent_id)
    assert first.sleep_seconds == second.sleep_seconds == 30


def test_the_floor_survives_a_resume_because_it_is_read_from_the_rows() -> None:
    """§14 test 25's other half. A checkpoint that lost the last `Retry-After` would resume at
    the fallback and poll faster than the platform asked — so the floor is read out of
    `sim_parent_poll` rather than carried in memory, and a brand-new poller inherits it."""
    engine, store, journal, parent_id, _, _, _ = poller(
        progress("SIMULATING", retry_after=120),
    )
    engine.poll_once(parent_id=parent_id)
    assert store.last_retry_after(parent_id) == 120

    fresh = ParentPoller(
        ReadGateway(progress("SIMULATING", retry_after=None)),
        Quarantine(journal),
        clock=Clock(),
        sleep=Sleeps(),
    )
    outcome = fresh.poll_once(parent_id=parent_id)
    assert outcome.sleep_seconds == 120, "the fallback did not lower the floor after a restart"


# -- §14 test 20: an absent header is news -----------------------------------


def test_an_absent_retry_after_is_the_fallback_and_is_logged() -> None:
    """§14 test 20. `2.md:4870` makes the header mandatory, so its absence is a platform fact
    worth a line in the log — and the row records `retry_after_present` separately from the
    value, because a fallback stored as though the platform had asked for it licenses the same
    interval next time with nothing saying it was our choice."""
    engine, store, _, parent_id, _, _, events = poller(progress("SIMULATING", retry_after=None))
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.retry_after_present is False
    assert outcome.sleep_seconds == POLL_INTERVAL_FALLBACK_SECONDS
    assert "RETRY_AFTER_ABSENT" in events.names()
    assert events.payload("RETRY_AFTER_ABSENT")["fallback_seconds"] == (
        POLL_INTERVAL_FALLBACK_SECONDS
    )
    row = store.polls(parent_id)[-1]
    assert row["retry_after_present"] == 0 and row["retry_after_seconds"] is None


def test_a_present_retry_after_is_not_logged_as_absent() -> None:
    engine, store, _, parent_id, _, _, events = poller(progress("SIMULATING", retry_after=15))
    engine.poll_once(parent_id=parent_id)
    assert "RETRY_AFTER_ABSENT" not in events.names()
    assert store.polls(parent_id)[-1]["retry_after_present"] == 1


# -- §14 test 21: all eight statuses -----------------------------------------


@pytest.mark.parametrize("raw", sorted(SIMULATION_STATUSES))
def test_every_documented_status_is_polled_without_a_refusal(raw: str) -> None:
    """§14 test 21. Every one of the eight, through the real store, because the interesting half
    is not the mapping (that is `status_map`'s test) but that each one leaves a poll row and a
    parent row that agree — a status that mapped but failed a CHECK constraint would pass a pure
    test and fail in production."""
    terminal = status_map.is_terminal(raw)
    engine, store, journal, parent_id, _, _, _ = poller(
        progress(raw, children=["c1", "c2"] if terminal else None)
    )
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.state is not None and outcome.state.status == raw
    assert store.parent(parent_id)["status"] == raw
    assert store.polls(parent_id)[-1]["status"] == raw
    assert outcome.resolution == ("TERMINAL" if terminal else "PENDING")


def test_a_ninth_status_is_quarantined_rather_than_mapped_to_a_failure() -> None:
    """F-13. A pure function that silently mapped news to `FAIL` would make the ninth status
    invisible, and the whole point is that a human reads it. The poll row is still written: the
    decision to stop asking needs its evidence (§26)."""
    engine, store, journal, parent_id, _, _, events = poller(progress("SOMETHING_NEW"))
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome == PollOutcome(state=None, resolution="STATUS_UNKNOWN")
    assert store.polls(parent_id)[-1]["reason_code"] == "STATUS_UNKNOWN"
    assert journal.state("k1", 1) == "UNKNOWN"
    quarantine = store.quarantine("k1")
    assert quarantine is not None and quarantine["state"] == "OPEN"


def test_a_body_with_no_status_is_the_in_progress_shape_and_not_news() -> None:
    """`{"progress": 0.4}` is the platform's documented way of saying "still going". Treating a
    missing key as a ninth status would quarantine every running parent."""
    engine, store, journal, parent_id, _, _, _ = poller(progress(None, progress_value=0.4))
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.resolution == "PENDING"
    assert outcome.state is not None and outcome.state.status == "WAITING", (
        "the stored status stands in for the absent one"
    )
    assert store.parent(parent_id)["progress"] == pytest.approx(0.4)
    assert journal.state("k1", 1) == "SENT"


# -- §14 test 22: WARNING ----------------------------------------------------


def test_warning_is_a_terminal_success_with_a_complaint_and_never_a_clean_pass() -> None:
    """§14 test 22. The distinction is the reason `is_clean` exists next to `is_success`: a
    `WARNING` alpha is real and carries an id, and a promotion path that read `is_success` alone
    would ship it without the complaint ever being seen."""
    engine, store, _, parent_id, _, _, events = poller(
        progress("WARNING", children=["c1", "c2"], retry_after=15)
    )
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.resolution == "TERMINAL"
    assert outcome.state is not None
    assert outcome.state.terminal and status_map.is_success("WARNING")
    assert status_map.is_warning("WARNING") and not status_map.is_clean("WARNING")
    assert status_map.carries_alpha("WARNING")
    assert store.parent(parent_id)["fanout_state"] == "CHILDREN_PENDING", (
        "a WARNING parent fans out like any other terminal one"
    )


def test_a_warnings_message_is_stored_wrapped_and_never_bare() -> None:
    """S-5: the complaint is platform prose. It arrives already fenced by B1's wrapper and is
    stored as it arrived — the poller has no scrubber and must not pretend to."""
    fenced = Wrapped("<<<UNTRUSTED_DATA source=simulations kind=message>>>slow<<<END_UNTRUSTED_DATA>>>")
    engine, store, _, parent_id, _, _, _ = poller(
        PlatformResponse(
            http_status=200, retry_after_seconds=15, message_wrapped=fenced,
            body_shape={"status": "WARNING", "children": ["c1", "c2"]},
        )
    )
    engine.poll_once(parent_id=parent_id)
    stored = store.parent(parent_id)["message_wrapped"]
    assert stored is not None and stored.startswith("<<<UNTRUSTED_DATA")


# -- §14 test 23: ERROR's location -------------------------------------------


def test_an_error_carries_the_field_scoped_location_through_to_the_state() -> None:
    """§14 test 23. `location{property,line,start,end}` is what makes a validation failure
    actionable, and it travels as a typed record rather than as a re-parsed sentence — B7 never
    holds the body the sentence came from."""
    where = ErrorLocation(property="regular", line=1, start=7, end=12)
    engine, store, _, parent_id, _, _, _ = poller(
        PlatformResponse(
            http_status=200, retry_after_seconds=15, location=where,
            body_shape={"status": "ERROR", "children": ["c1", "c2"]},
        )
    )
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.state is not None and outcome.state.location == where
    assert status_map.requires_location("ERROR"), "ERROR is the only status that must carry one"
    assert outcome.resolution == "TERMINAL"


# -- §14 test 24: the 404 ----------------------------------------------------


def test_a_404_on_a_held_progress_url_releases_the_reservation() -> None:
    """§14 test 24, F-10, §30.3, and §32 case 85. The basis of the conclusion is *whose* url it
    is: the platform handed us this string, so a `404` against it is the platform contradicting
    itself about a simulation it named. A url we had built would make the same `404` mean "we
    asked the wrong question", and releasing quota on that reading is how a duplicate is born.

    Two edges in one call, on purpose: `SENT → UNKNOWN` and then `UNKNOWN → REJECTED`. §8.1 gives
    `SENT` no `REJECTED` edge, and the transition history that results says the true thing — we
    stopped knowing, then a read told us."""
    engine, store, journal, parent_id, _, _, events = poller(
        PlatformResponse(http_status=NOT_FOUND)
    )
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.resolution == "PROVEN_NEGATIVE"
    assert journal.state("k1", 1) == "REJECTED"
    assert store.journal_row("k1", 1)["resources_held"] == 0, "the reservation is released"
    states = [(row["from_state"], row["to_state"]) for row in store.transitions("k1")]
    assert states == [
        ("NONE", "INTENT"), ("INTENT", "SENT"), ("SENT", "UNKNOWN"), ("UNKNOWN", "REJECTED"),
    ], states
    assert store.polls(parent_id)[-1]["reason_code"] == "PROGRESS_404"
    quarantine = store.quarantine("k1")
    assert quarantine is not None and quarantine["state"] != "OPEN", (
        "F-10's anti-pattern is quarantine-forever: the read that opened it also closed it"
    )
    assert quarantine["evidence_kind"] == "PROGRESS_READ"


def test_a_second_404_on_a_settled_attempt_records_the_observation_and_no_edge() -> None:
    """B4 re-runs jobs. The poll row is written because a second `404` is a second observation,
    but there is no edge left to take and re-taking one would rewrite a settled resolution."""
    engine, store, journal, parent_id, _, _, _ = poller(PlatformResponse(http_status=NOT_FOUND))
    engine.poll_once(parent_id=parent_id)
    before = len(store.transitions("k1"))
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.resolution == "PROVEN_NEGATIVE"
    assert len(store.transitions("k1")) == before, "no fourth transition"
    assert len(store.polls(parent_id)) == 2


def test_a_404_is_the_only_status_that_proves_absence() -> None:
    """A `410` is not F-10's case. It might mean the simulation existed and was removed, which
    is not the same as never having been created, so it takes the conservative arm."""
    engine, store, journal, parent_id, _, _, _ = poller(PlatformResponse(http_status=410))
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.resolution != "PROVEN_NEGATIVE"
    assert journal.state("k1", 1) != "REJECTED"


def test_a_parent_with_no_progress_url_is_not_polled_at_all() -> None:
    """F-9 already journalled this attempt `UNKNOWN` at submission time, so there is nothing for
    the poller to add — and nothing to ask, since the only legal url is one we were given."""
    engine, store, _, parent_id, gateway, _, _ = poller(
        progress("SIMULATING"), progress_url=None
    )
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome == PollOutcome(state=None, resolution="NO_PROGRESS_URL")
    assert gateway.progress_reads == []


def test_an_unregistered_parent_is_a_missing_row_and_not_a_read() -> None:
    engine, _, _, _, gateway, _, _ = poller(progress("SIMULATING"))
    assert engine.poll_once(parent_id="b7p-nothing") == PollOutcome(
        state=None, resolution="PARENT_MISSING"
    )
    assert gateway.progress_reads == []


# -- transport failures ------------------------------------------------------


@pytest.mark.parametrize("transport", ["TIMEOUT", "CONNECTION", "CRASH"])
def test_a_failed_read_changes_nothing_about_the_parent(transport: str) -> None:
    """§21 bounds the total duration, not the number of failures: a read that failed tells us
    nothing about the simulation, so the loop waits rather than concluding."""
    engine, store, journal, parent_id, _, _, _ = poller(
        PlatformResponse(http_status=None, transport=transport, retry_after_seconds=None)  # type: ignore[arg-type]
    )
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.resolution == "READ_FAILED"
    assert outcome.sleep_seconds >= POLL_INTERVAL_MIN_SECONDS
    assert store.polls(parent_id)[-1]["reason_code"] == f"TRANSPORT_{transport}"
    assert journal.state("k1", 1) == "SENT", "a failed read is not an outcome"
    assert store.parent(parent_id)["status"] == "WAITING"


# -- U-13: children --------------------------------------------------------


def test_children_are_read_only_from_a_terminal_parent() -> None:
    """U-13, and the `None`/`()` distinction that the rest of B7 depends on. `2.md:4836` says the
    list is available when the parent is complete and says nothing about partial population, so
    anything else is absent rather than empty."""
    running = PlatformResponse(body_shape={"children": ["c1", "c2"]})
    assert children_from(running, terminal=False) is None
    assert children_from(running, terminal=True) == ("c1", "c2")
    assert children_from(PlatformResponse(body_shape={}), terminal=True) is None
    assert children_from(
        PlatformResponse(body_shape={"children": "c1"}), terminal=True
    ) is None, "a string is not a one-element list, and slicing it would invent two children"
    assert children_from(
        PlatformResponse(body_shape={"children": []}), terminal=True
    ) == (), "terminal and genuinely empty is a real answer"


def test_a_terminal_poll_records_the_child_count_and_opens_the_fan_out() -> None:
    """§8.2's `CHILDREN_PENDING` is a state, not an error (§14 test 26). The count is written at
    the moment it becomes trustworthy and not before."""
    engine, store, _, parent_id, _, _, events = poller(
        progress("SIMULATING"), progress("COMPLETE", children=["c1", "c2"])
    )
    engine.poll_once(parent_id=parent_id)
    assert store.parent(parent_id)["child_count"] is None
    outcome = engine.poll_once(parent_id=parent_id)
    assert outcome.resolution == "TERMINAL"
    row = store.parent(parent_id)
    assert row["child_count"] == 2 and row["fanout_state"] == "CHILDREN_PENDING"
    assert row["terminal_at"] is not None
    assert events.payload("PARENT_TERMINAL")["child_count"] == 2
    assert "CHILDREN_PENDING" in events.names()


def test_the_platforms_own_id_is_recorded_when_a_body_states_it() -> None:
    """Two ids, both real, neither guessed: ours is recomputable from the attempt, the
    platform's is stated in the body (`2.md:4884`). S-4 is why the second one is not parsed out
    of the `Location` we were given at submission time."""
    engine, store, _, parent_id, _, _, _ = poller(
        progress("SIMULATING", platform_id="PLATFORM-77")
    )
    engine.poll_once(parent_id=parent_id)
    assert store.parent(parent_id)["platform_parent_id"] == "PLATFORM-77"


def test_a_body_naming_a_different_simulation_is_refused_rather_than_overwritten() -> None:
    """S-14. A `progress_url` that answers about a different simulation than the one we
    submitted is an ambiguity nobody should paper over — and silently overwriting the id would
    attribute one run's children to another."""
    engine, store, _, parent_id, _, _, _ = poller(
        progress("SIMULATING", platform_id="PLATFORM-77"),
        progress("SIMULATING", platform_id="PLATFORM-88"),
    )
    engine.poll_once(parent_id=parent_id)
    with pytest.raises(Exception):
        engine.poll_once(parent_id=parent_id)
    assert store.parent(parent_id)["platform_parent_id"] == "PLATFORM-77"


# -- §26: last_progress_at ---------------------------------------------------


def test_last_progress_at_advances_only_when_something_moved() -> None:
    """§32 case 161's basis. A parent answering `SIMULATING 40%` fifty times has not progressed,
    and a timestamp refreshed on every poll would make the staleness detector report health for
    ever — which is how a stuck parent goes unnoticed for six hours."""
    engine, store, _, parent_id, _, _, _ = poller(
        progress("SIMULATING", progress_value=0.4),
        progress("SIMULATING", progress_value=0.4),
        progress("SIMULATING", progress_value=0.9),
    )
    engine.poll_once(parent_id=parent_id)
    first = store.parent(parent_id)["last_progress_at"]
    engine.poll_once(parent_id=parent_id)
    assert store.parent(parent_id)["last_progress_at"] == first, "nothing moved"
    engine.poll_once(parent_id=parent_id)
    assert store.parent(parent_id)["last_progress_at"] != first
    assert store.parent(parent_id)["poll_count"] == 3, "every GET is still counted"


# -- the loop: §14 test 25, §18, §21 -----------------------------------------


def test_the_loop_polls_until_terminal_and_saves_a_checkpoint_every_lap() -> None:
    """§9.3's postcondition. The checkpoint is saved after every poll and *before* the sleep,
    because the sleep is where a worker is killed — one written afterwards would lose the lap
    that had already happened."""
    engine, store, _, parent_id, _, sleeps, _ = poller(
        progress("SIMULATING", retry_after=15, progress_value=0.1),
        progress("SIMULATING", retry_after=15, progress_value=0.5),
        progress("COMPLETE", retry_after=15, children=["c1", "c2"]),
    )
    checkpoint = Checkpoint()
    state = engine.poll(parent_id=parent_id, token=Token(), checkpoint=checkpoint)
    assert state.status == "COMPLETE" and state.children == ("c1", "c2")
    assert len(store.polls(parent_id)) == 3, "one row per GET"
    assert len(checkpoint.saves) == 3, "one checkpoint per lap"
    assert sleeps.seen == [15, 15], "no sleep after the terminal lap"
    assert [save["resolution"] for save in checkpoint.saves] == [
        "PENDING", "PENDING", "TERMINAL",
    ]
    assert checkpoint.saves[-1]["last_retry_after"] == 15


def test_a_crash_mid_poll_resumes_without_resubmitting() -> None:
    """§14 test 25. The resumed poller is a *new object* with the checkpoint's state and nothing
    else, and what it must not do is start another submission: the journal row is still `SENT`,
    the parent row is still there, and polling continues from the stored ordinal."""
    engine, store, journal, parent_id, _, _, _ = poller(
        progress("SIMULATING", retry_after=20, progress_value=0.3),
    )
    crashed = Checkpoint()
    engine.poll_once(parent_id=parent_id)
    crashed.save({"parent_id": parent_id, "elapsed_seconds": 20, "poll_count": 1})

    resumed = ParentPoller(
        ReadGateway(progress("COMPLETE", retry_after=20, children=["c1", "c2"])),
        Quarantine(journal),
        clock=Clock(start=60),
        sleep=Sleeps(),
    )
    state = resumed.poll(parent_id=parent_id, token=Token(), checkpoint=crashed)
    assert state.status == "COMPLETE"
    assert [row["poll_ordinal"] for row in store.polls(parent_id)] == [1, 2], (
        "the ordinal continues rather than restarting, so the history has no duplicate"
    )
    assert journal.state("k1", 1) == "SENT", "resuming a poll is not a second submission"
    assert store.transitions("k1")[-1]["to_state"] == "SENT"


def test_a_cancelled_poll_stops_without_calling_the_parent_cancelled() -> None:
    """§18 and E-29 together. The parent has been POSTed, so `CANCELLED` is not ours to write:
    the simulation is still running at WorldQuant and will produce alphas whether or not anyone
    reads them. What *is* true is that we have stopped watching, and E-29 names that state —
    `UNKNOWN`, quarantined, units held, a human decides. The parent's own status column keeps the
    last thing the platform said, because that observation has not stopped being true."""
    engine, store, journal, parent_id, _, sleeps, events = poller(
        progress("SIMULATING", retry_after=15, progress_value=0.2),
    )
    state = engine.poll(parent_id=parent_id, token=Token(after=1), checkpoint=Checkpoint())
    assert state.status == "SIMULATING"
    assert journal.state("k1", 1) == "UNKNOWN", "E-29: the outcome is unknown, not cancelled"
    assert journal.state("k1", 1) != "CANCELLED"
    assert store.quarantine("k1")["reason_code"] == "CANCEL_REQUESTED"
    assert int(store.journal_row("k1", 1)["resources_held"]) == 1, (
        "§20.1: a simulation we stopped watching is still holding real quota"
    )
    assert store.parent(parent_id)["status"] == "SIMULATING"
    assert events.payload("PARENT_POLL_ABANDONED")["reason_code"] == "CANCEL_REQUESTED"
    assert len(store.polls(parent_id)) == 1


def test_cancellation_is_checked_after_the_response_and_before_the_sleep() -> None:
    """Both places, and the failure modes are different: checking only before the sleep means a
    cancel lands one full interval late, and checking only after the response means a cancel
    during a fifteen-second sleep is noticed only after the next GET."""
    engine, _, _, parent_id, _, sleeps, _ = poller(
        progress("SIMULATING", retry_after=15),
    )
    token = Token(after=2)
    engine.poll(parent_id=parent_id, token=token, checkpoint=Checkpoint())
    assert token.checks >= 2, "one check per position, not one per lap"
    assert sleeps.seen == [15], "the cancel after the sleep stopped the second GET"


def test_running_out_of_patience_is_an_unknown_and_never_a_failure() -> None:
    """§21's bound. Calling it `FAIL` would release quota against a simulation that is very
    likely still running, and the platform would then produce an alpha nobody is polling for —
    a duplicate in waiting. So the units stay held and a human gets an event."""
    engine, store, journal, parent_id, _, sleeps, events = poller(
        progress("SIMULATING", retry_after=30),
        max_total_seconds=45,
    )
    state = engine.poll(parent_id=parent_id, token=Token(), checkpoint=Checkpoint())
    assert state.status == "SIMULATING"
    assert sleeps.seen == [30], "it stopped before a sleep that would exceed the budget"
    payload = events.payload("PARENT_POLL_ABANDONED")
    assert payload["reason_code"] == "POLL_BUDGET_EXHAUSTED"
    assert payload["budget_seconds"] == 45
    assert journal.state("k1", 1) == "UNKNOWN"
    quarantine = store.quarantine("k1")
    assert quarantine is not None and quarantine["state"] == "OPEN"
    assert quarantine["resources_held"] == 1, (
        "§20.1: held, because the work may exist. The column is a flag and not a unit count --"
        " a quarantine either holds its reservation or it has been resolved, and there is no"
        " code path that opens one at 0"
    )


def test_the_loop_ends_on_a_404_without_sleeping() -> None:
    engine, store, journal, parent_id, _, sleeps, _ = poller(PlatformResponse(http_status=NOT_FOUND))
    with pytest.raises(JournalStateError) as caught:
        engine.poll(parent_id="b7p-nothing", token=Token(), checkpoint=Checkpoint())
    assert caught.value.reason_code == "PARENT_MISSING"
    engine.poll(parent_id=parent_id, token=Token(), checkpoint=Checkpoint())
    assert sleeps.seen == []
    assert journal.state("k1", 1) == "REJECTED"


# -- S-1, S-4 ----------------------------------------------------------------


def test_no_http_library_is_reachable_from_the_poller() -> None:
    """S-1. The poller is the module a socket would be most tempting in, since it is the one
    that waits: `time.sleep` is injected for the same reason."""
    import pathlib

    source = pathlib.Path(parent_poller.__file__).read_text()
    for forbidden in ("requests", "httpx", "urllib", "aiohttp", "socket"):
        assert f"import {forbidden}" not in source, forbidden
    assert "import time" not in source, "the sleep is injected, so no clock lives in here"


def test_the_url_is_handed_back_exactly_as_it_was_stored() -> None:
    """S-4, asserted from the gateway's side: `ReadGateway` raises on anything it did not hand
    out, so a poller that normalised a trailing slash or appended a query would fail here."""
    engine, store, _, parent_id, gateway, _, _ = poller(progress("SIMULATING"))
    engine.poll_once(parent_id=parent_id)
    assert gateway.progress_reads == [PROGRESS_URL]
    assert store.parent(parent_id)["progress_url"] == PROGRESS_URL
