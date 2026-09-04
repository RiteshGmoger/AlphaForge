"""The surfaces: the CLI, the pooled provider links, the status fold and the GUI's worker.

Four modules land a run in front of a human, and each of them can lie in a way the layers below
cannot. `status.py` can show an empty board for a crashed composition. `providers.py` can put a
credential in an event. `__main__.py` can return zero for a run that reached nothing.
`research_panel.ResearchRun` can swallow a failed run into a silent widget. So every test here is
one of four questions: does it say which state it is in, does it stay bounded, does it keep the key
out, and does it refuse rather than invent.

Nothing here opens a network connection, and the only Tk object built is none: the two GUI classes
are exercised through the parts that hold no widget — `ResearchRun` and the static
`RuntimeStatusPanel._lines` — which is the reason the panels were split that way. One test starts a
subprocess, because one fact in this file is a property of a whole interpreter rather than of a
call: `core.queue.job_kinds._HANDLERS` is module-level, so "fifteen kinds have no handler" is only
checkable in a process nothing else has registered into.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
import types
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

#: `gui/components/research_panel.py` reaches its runtime with `from ...core.runtime import …`, so
#: it resolves only when the module is `generation_two.gui.components.research_panel` — which is how
#: the application loads it (`gui/run_gui.py` imports `generation_two.gui.main_window`). That is the
#: two-parent condition `scripts/alphaforge_run.py` documents: `core` must be importable as a
#: top-level package *and* `generation_two` must be importable as one. pytest supplies the first
#: from the rootdir; this supplies the second, so these tests drive the module the shipped entry
#: point loads rather than a same-named copy of it that would fail on the first import inside a run.
WORKSPACE_ROOT = str(Path(__file__).resolve().parents[2])
if WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, WORKSPACE_ROOT)

import core.runtime.__main__ as cli  # noqa: E402 - after the path bootstrap above, deliberately
from core.b8_hash import fp6  # noqa: E402
from core.b8_store import B8Store  # noqa: E402
from core.readmodels.contracts import Event  # noqa: E402
from core.readmodels.projections import rebuild  # noqa: E402
from core.runtime import RunLimits  # noqa: E402
from core.runtime.council_plan import SEAT_ROLES  # noqa: E402
from core.runtime.providers import (  # noqa: E402
    COOLDOWN_FOR_STATUS,
    PooledLink,
    cooldown_reason_for,
    link_description,
    pooled_client_factory,
    retry_after_seconds,
)
from core.runtime.result import (  # noqa: E402
    TERMINAL_STATES,
    CandidateReport,
    GateOutcome,
    RunResult,
    TrialAccounting,
)
from core.runtime.status import (  # noqa: E402
    BACKOFF_FIELDS,
    FINDING_FIELDS,
    KEY_FIELDS,
    PENDING_FIELDS,
    PROJECTION_FIELDS,
    RuntimeStatus,
    candidate_choices,
    latest_candidate_id,
    runtime_status,
)
from core.runtime.wiring import RuntimePaths  # noqa: E402
from core.security.contracts import CooldownReason, ModelEndpoint  # noqa: E402
from core.security.errors import BackoffNotElapsed, PoolExhausted  # noqa: E402
from core.security.security_ledger import cool_down  # noqa: E402
from generation_two.gui.components.research_panel import (  # noqa: E402
    EVENT_LIMIT,
    ResearchRun,
    RunFields,
)
from generation_two.gui.components.runtime_status_panel import RuntimeStatusPanel  # noqa: E402

#: A value that must never appear in an event, a report, a rendered panel or a printed line. Every
#: assertion naming it asks the same question: did the six-character fingerprint stay the only
#: thing anybody outside the chain can see?
SECRET = "sk-live-do-not-print-1234567890"
FINGERPRINT = fp6(SECRET)

ENDPOINT = ModelEndpoint(gateway="acme", model="m1")


def _event(candidate_id: str, sequence: int, when: str) -> Event:
    """One outbox row as the fold sees it. `PACKET_BUILT` because it is a real candidate event.

    `entity_version` is the per-aggregate sequence, which is exactly the number
    :func:`candidate_choices` must *not* rank on — so the fixtures below give the older candidate
    more of them.
    """
    return Event(
        event_id=f"E-{candidate_id}-{sequence}",
        event_type="PACKET_BUILT",
        aggregate_type="candidate",
        aggregate_id=candidate_id,
        entity_version=sequence,
        occurred_at=when,
        payload={"n": sequence},
    )


class _Response:
    """The two attributes `providers` reads off a gateway's reply, and nothing else."""

    def __init__(self, status: int, headers: dict[str, str] | None = None) -> None:
        self.status_code = status
        self.headers = headers or {}


class _GatewayRefused(Exception):
    """A provider exception shaped like the ones `model_chain.should_escalate` reads.

    Its message carries :data:`SECRET` deliberately: a real provider error body can contain a key
    fragment, and the tests below check that the message is what stays out of the ledger.
    """

    def __init__(self, status: int, headers: dict[str, str] | None = None) -> None:
        super().__init__(f"gateway said no, body echoed {SECRET}")
        self.response = _Response(status, headers)


class _Client:
    """The client `model_chain._default_client` builds, reduced to what `PooledLink` touches."""

    timeout = 30.0
    provider_name = "acme"
    model = "m1"

    def __init__(self, answer: str = "an answer", failure: BaseException | None = None) -> None:
        self.answer = answer
        self.failure = failure
        self.calls = 0

    def complete(self, **options: object) -> str:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        return self.answer


def _rows(store: B8Store, reader: str) -> list[dict]:
    return [dict(row) for row in getattr(store, reader)()]


#: What `_drive` reads off a booted runtime, and nothing else: `b8` for the pooled chain (only
#: under ``--models``) and `attempts` for the trial ledger it hands to `run`. Substituted rather
#: than booted because these tests are about the exit code and the printed page, and a real `boot`
#: would put six sqlite files on disk to prove nothing about either.
_RUNTIME = types.SimpleNamespace(b8=None, attempts=None, report=None)
_STARTUP = types.SimpleNamespace(healthy=True, to_dict=lambda: {})


def _must_not_boot(**options: object):
    """A `boot` that fails the test if it is reached.

    Every refusal below is meant to happen on the way *in* — before a database is opened and
    before a credential is read. Asserting the exit code alone would pass just as well if the
    refusal happened after a full startup, which is a different and much slower contract.
    """
    raise AssertionError(f"boot was reached; the refusal came too late: {sorted(options)}")


def _join(run: ResearchRun, timeout: float = 10.0) -> None:
    """Wait for the worker thread, with a real deadline and no sleep-and-hope.

    A bare `time.sleep` here would make the suite slower on a fast machine and flaky on a loaded
    one, which is the same objection the runtime layer makes to an announced ETA: the wait is
    measured against the thing being waited on, or it is a guess.
    """
    thread = run._thread
    assert thread is not None, "start() reported a thread but none was recorded"
    thread.join(timeout)
    assert not thread.is_alive(), f"the run thread did not finish within {timeout}s"


# =============================================================================================
# 1. status.py — which candidate, and which of the three empty screens this is
# =============================================================================================


def test_the_latest_candidate_is_the_one_with_the_latest_instant_not_the_most_events():
    """The per-aggregate sequence trap, as a test.

    `b8_event_outbox` numbers sequences per aggregate behind
    `UNIQUE(aggregate_type, aggregate_id, sequence)`, so candidate A's sequence 3 and candidate B's
    sequence 3 are not comparable. Here the *older* candidate has three events and the newer one
    has a single event with a later `occurred_at`; a ranking on sequence would name the wrong one
    and a board would then be labelled with a candidate nobody is looking at.
    """
    older = [_event("cand-old", index, f"2026-08-0{index}T00:00:00+00:00") for index in (1, 2, 3)]
    newer = [_event("cand-new", 1, "2026-08-20T00:00:00+00:00")]
    state = rebuild(older + newer)

    assert candidate_choices(state) == (
        ("cand-new", "2026-08-20T00:00:00+00:00"),
        ("cand-old", "2026-08-03T00:00:00+00:00"),
    )
    assert latest_candidate_id(state) == "cand-new"


def test_an_empty_fold_names_no_candidate_rather_than_a_placeholder():
    """`""` and not `candidate-fixture-001`, which is the defect this function exists to close.

    A placeholder would be looked up, found missing, and reported as an *empty candidate* — which
    is a different sentence from "no run has produced one yet", and the wrong one.
    """
    assert latest_candidate_id(rebuild([])) == ""
    assert candidate_choices(rebuild([])) == ()


def test_two_candidates_written_in_the_same_instant_rank_deterministically():
    """The fixtures do write two in one instant, so the tie-break has to be stated, not incidental."""
    same = "2026-08-09T00:00:00+00:00"
    state = rebuild([_event("cand-a", 1, same), _event("cand-b", 1, same)])
    assert latest_candidate_id(state) == "cand-b"
    assert [pair[0] for pair in candidate_choices(state)] == ["cand-b", "cand-a"]


def test_freshness_does_not_filter_the_candidate_choice():
    """A stale current candidate is still the current candidate.

    Preferring a `FRESH` one would hand a screen an older candidate while the one being worked on
    sat `STALE` and unmentioned. The gap is reported separately — `not_fresh` carries it — so the
    screen can show the right candidate *and* the reason not to compute with it.
    """
    state = rebuild([_event("cand-gap", 1, "2026-08-01T00:00:00+00:00"),
                     _event("cand-gap", 3, "2026-08-05T00:00:00+00:00")])
    assert [found.key for found in state.not_fresh()] == ["candidate/cand-gap"]
    assert latest_candidate_id(state) == "cand-gap"

    status = runtime_status(state=state, now="2026-09-03T00:00:00+00:00")
    assert status.candidate_id == "cand-gap"
    assert status.not_fresh == ("candidate/cand-gap",)


def test_an_empty_store_is_not_a_broken_one():
    """Zero counts, no error, and `blocked` false. The ordinary state before the first run."""
    status = runtime_status(state=rebuild([]), now="2026-09-03T00:00:00+00:00")
    assert status.read_errors == ()
    assert status.composition_error == ""
    assert status.not_composed == ""
    assert status.blocked is False
    assert status.headline.startswith("0 program(s)")
    assert "FAILED" not in status.headline


def test_a_failed_composition_and_an_absent_one_are_different_sentences():
    """The distinction the two fields exist for, and the reason `blocked` excludes one of them.

    A demo with no runtime behind it is not a broken installation, and an operator who is shown the
    same red line for both learns to ignore the line.
    """
    crashed = runtime_status(composition_error="ImportError: no module named x", now="N")
    absent = runtime_status(not_composed="fixture/demo mode — no live runtime was composed", now="N")

    assert crashed.headline.startswith("COMPOSITION FAILED — ")
    assert crashed.blocked is True
    assert absent.headline.startswith("NO RUNTIME — ")
    assert absent.blocked is False
    assert "FAILED" not in absent.headline


def test_one_failing_read_costs_only_itself_and_is_named():
    """Eight reads across three databases; a status screen whose only failure mode is "empty" is
    the confusion this module exists to remove, so the failure is carried with the read's name."""

    class HalfBroken:
        def pending_actions(self):
            raise RuntimeError("entities.db is locked")

        def open_findings(self):
            return [{"finding_id": "F-1", "kind": "LADDER_DRIFT", "severity": "HIGH",
                     "target": "cand-1", "detail": "grade fell"}]

        def stale_projections(self):
            return []

        def backoffs(self):
            return []

        def key_pool(self):
            return []

    status = runtime_status(b8=HalfBroken(), state=rebuild([]), now="N")
    assert len(status.read_errors) == 1
    assert status.read_errors[0].startswith("pending_actions: RuntimeError:")
    assert status.headline.startswith("1 READ(S) FAILED — pending_actions:")
    assert status.blocked is True
    # The seven reads that worked still produced their rows.
    assert [row["finding_id"] for row in status.open_findings] == ["F-1"]


def test_a_read_error_is_truncated_so_a_row_dump_cannot_become_the_headline():
    class Loud:
        def pending_actions(self):
            raise RuntimeError("x" * 5000)

        open_findings = stale_projections = backoffs = key_pool = staticmethod(lambda: [])

    status = runtime_status(b8=Loud(), state=rebuild([]), now="N")
    assert len(status.read_errors[0]) <= 200


def test_a_widened_table_cannot_push_a_new_column_onto_a_screen():
    """PHASE 12, as the allow-list rather than as a review promise.

    `_project` names the columns a status screen may see. A `dict(row)` would carry whatever a
    future migration adds — including, on `sec_key_usage`, whatever somebody decides to store next
    to a fingerprint — straight to a panel.
    """

    class Widened:
        def key_pool(self):
            return [{"gateway": "acme", "model": "m1", "fingerprint": FINGERPRINT,
                     "health": "HEALTHY", "api_key": SECRET, "base_url": "https://acme/v1"}]

        pending_actions = open_findings = stale_projections = backoffs = staticmethod(lambda: [])

    status = runtime_status(b8=Widened(), state=rebuild([]), now="N")
    row = status.keys[0]
    assert set(row) <= set(KEY_FIELDS)
    assert "api_key" not in row and "base_url" not in row
    assert SECRET not in json.dumps(status.to_dict(), default=str)
    assert row["fingerprint"] == FINGERPRINT


def test_a_missing_column_is_omitted_rather_than_defaulted_to_none():
    """A screen given `{"severity": None}` renders a severity of nothing; one given no key can say
    `UNKNOWN`. B8 keeps that distinction everywhere and the projection is not the place to lose it."""

    class Sparse:
        def open_findings(self):
            return [{"finding_id": "F-1", "kind": "LADDER_DRIFT"}]

        pending_actions = stale_projections = backoffs = key_pool = staticmethod(lambda: [])

    status = runtime_status(b8=Sparse(), state=rebuild([]), now="N")
    assert dict(status.open_findings[0]) == {"finding_id": "F-1", "kind": "LADDER_DRIFT"}
    assert "severity" not in status.open_findings[0]


def test_open_findings_and_pending_actions_are_shown_but_do_not_block():
    """Both are real and both belong on the screen; neither prevents the next round from starting.

    A health word that goes red for a `LOW` finding is a health word an operator learns to ignore.
    """
    status = RuntimeStatus(
        observed_at="N",
        open_findings=({"severity": "LOW", "kind": "COVERAGE_THIN"},),
        pending_actions=({"journal_id": "J-1", "decision": "REJECT"},),
    )
    assert status.blocked is False
    assert status.open_findings and status.pending_actions


def test_a_standing_gateway_backoff_does_block_because_it_stops_work_now():
    status = RuntimeStatus(observed_at="N", backoffs=({"scope": "acme", "attempt": 2},))
    assert status.blocked is True
    assert "1 gateway backoff(s)" in status.headline


def test_the_headline_counts_and_never_declares_health():
    status = RuntimeStatus(
        observed_at="N",
        programs=2,
        active_hypotheses=3,
        candidates=(("cand-1", "2026-08-01T00:00:00+00:00"),),
        keys=({"health": "HEALTHY"}, {"health": "COOLDOWN"}, {"health": "DISABLED"}),
        stale_projections=({"aggregate_kind": "candidate"},),
    )
    assert status.usable_keys == 1
    assert status.cooling_keys == 1
    assert status.headline == (
        "2 program(s) · 3 active hypothesis(es) · 1 candidate(s) · 1 key(s) ready"
        " · 1 cooling · 1 stale projection(s)"
    )
    for word in ("healthy", "HEALTHY", "OK", "fine"):
        assert word not in status.headline


def test_the_status_reads_a_real_store_and_shows_a_fingerprint_and_no_credential(tmp_path):
    """The live path, against a real `B8Store` with one healthy key and one cooling key."""
    store = B8Store(tmp_path / "b8.db")
    store.observe_key(gateway="acme", model="m1", fingerprint=FINGERPRINT, updated_at="N1")
    other = fp6("sk-second-key-value-0987654321")
    store.observe_key(gateway="acme", model="m2", fingerprint=other, updated_at="N1")
    cool_down(store, ModelEndpoint(gateway="acme", model="m2"), other, CooldownReason.HTTP429,
              now="2026-09-03T00:00:00+00:00", seconds=60.0)

    status = runtime_status(b8=store, state=rebuild([]), now="2026-09-03T00:00:00+00:00")
    assert status.read_errors == ()
    assert status.usable_keys == 1
    assert status.cooling_keys == 1
    health = {row["fingerprint"]: row["health"] for row in status.keys}
    assert health == {FINGERPRINT: "HEALTHY", other: "COOLDOWN"}
    assert all(len(row["fingerprint"]) == 6 for row in status.keys)

    rendered = json.dumps(status.to_dict(), default=str)
    assert SECRET not in rendered
    assert "sk-second-key-value-0987654321" not in rendered
    assert "base_url" not in rendered


def test_to_dict_is_json_serialisable_and_declares_its_own_key_set():
    payload = RuntimeStatus(observed_at="N").to_dict()
    assert json.loads(json.dumps(payload, default=str)) == payload
    assert set(payload) == {
        "observed_at", "candidate_id", "candidates", "programs", "active_hypotheses",
        "hypothesis_states", "pending_actions", "open_findings", "stale_projections", "backoffs",
        "keys", "not_fresh", "unhandled_job_kinds", "open_human_items", "not_composed",
        "composition_error", "read_errors", "usable_keys", "cooling_keys", "blocked", "headline",
    }


@pytest.mark.parametrize(
    "table, fields",
    [
        ("sec_key_usage", KEY_FIELDS),
        ("sec_backoff", BACKOFF_FIELDS),
        ("sn_finding", FINDING_FIELDS),
        ("jd_decision_journal", PENDING_FIELDS),
        ("rm_projection_state", PROJECTION_FIELDS),
    ],
)
def test_every_allow_listed_column_exists_in_the_table_it_projects(tmp_path, table, fields):
    """An allow-list of names that are not columns filters every row down to `{}` and reads green.

    This is the failure mode of the pattern: `_project` omits a key it does not find, so a
    misspelled field name is not an error — it is a silently empty panel. The five tuples are
    checked against the schema rather than against a written row so a table nobody has written to
    yet is still covered.
    """
    store = B8Store(tmp_path / f"{table}.db")
    with store.connect() as connection:
        columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    assert columns, f"{table} is not in the B8 schema"
    assert set(fields) <= columns, f"{table} has no column(s) {sorted(set(fields) - columns)}"


def test_the_entity_side_counts_hypotheses_by_state_and_survives_a_broken_read():
    """`control_tower_dto` is the only entity read, so its failure must not empty the B8 half."""

    class Tower:
        programs = ({"program_id": "P-1"}, {"program_id": "P-2"})
        active_hypotheses = ({"status": "ANALYZING"}, {"status": "RUNNING"}, {"status": "RUNNING"})

    class Entities:
        def control_tower_dto(self):
            return Tower()

    status = runtime_status(entities=Entities(), state=rebuild([]), now="N")
    assert status.programs == 2
    assert status.active_hypotheses == 3
    assert status.hypothesis_states == {"ANALYZING": 1, "RUNNING": 2}

    class Broken:
        def control_tower_dto(self):
            raise RuntimeError("entities.db is locked")

    degraded = runtime_status(entities=Broken(), state=rebuild([]), now="N")
    assert degraded.programs == 0
    assert degraded.read_errors[0].startswith("control_tower: RuntimeError:")


# =============================================================================================
# 2. providers.py — B8's key pool around each link, and no retry anywhere
# =============================================================================================


@pytest.mark.parametrize(
    "status, expected",
    [
        (401, CooldownReason.HTTP401),
        (403, CooldownReason.HTTP403),
        (429, CooldownReason.HTTP429),
        (500, CooldownReason.HTTP5XX),
        (503, CooldownReason.HTTP5XX),
    ],
)
def test_a_credential_failure_names_the_status_it_came_from(status, expected):
    assert cooldown_reason_for(_GatewayRefused(status)) is expected
    assert COOLDOWN_FOR_STATUS.get(status, expected) is expected


@pytest.mark.parametrize("status", [400, 404, 422])
def test_a_status_that_is_not_about_the_credential_cools_nothing(status):
    """Taking a healthy key out of the pool because a model returned bad JSON is a self-inflicted
    outage, so a 400 is the model's answer being wrong rather than the key being in trouble."""
    assert cooldown_reason_for(_GatewayRefused(status)) is None


@pytest.mark.parametrize(
    "failure, expected",
    [
        (TimeoutError("slow"), CooldownReason.TIMEOUT),
        (ConnectionError("refused"), CooldownReason.TIMEOUT),
        (ValueError("the model answered prose where JSON was asked for"), None),
        (KeyError("missing field"), None),
    ],
)
def test_a_transport_fault_is_a_timeout_and_a_parser_failure_is_not_a_credential_fact(
    failure, expected
):
    assert cooldown_reason_for(failure) is expected


@pytest.mark.parametrize(
    "header, expected",
    [
        ({"Retry-After": "12"}, 12.0),
        ({"Retry-After": "0"}, 0.0),
        ({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, None),
        ({"Retry-After": "-5"}, None),
        ({}, None),
    ],
)
def test_the_gateways_own_retry_after_is_honoured_and_a_malformed_one_is_absent(header, expected):
    """A header the gateway volunteered is a measurement, not a probe, so U-2 does not reach it.

    `None` rather than zero for a malformed value: "the gateway said nothing usable" must not read
    as "wait no time", which would be the one reading that produces a retry storm.
    """
    assert retry_after_seconds(_GatewayRefused(429, header)) == expected


def test_a_failure_carrying_no_response_has_no_retry_after():
    assert retry_after_seconds(ValueError("no response attribute at all")) is None


def test_a_link_describes_itself_with_a_fingerprint_and_never_a_url_or_a_key():
    """§19 rule 6: a gateway is a *name*. An endpoint that carried its URL would put that URL in
    every line about a cooldown, and one of them once carried a key in a query string."""

    class Endpoint:
        provider = "acme"
        model = "m1"
        api_key = SECRET
        base_url = "https://acme.example/v1?key=" + SECRET

    described = link_description(Endpoint())
    assert described == {
        "gateway": "acme", "model": "m1", "configured": True, "fingerprint": FINGERPRINT
    }
    assert SECRET not in repr(described)
    assert "base_url" not in described and "api_key" not in described


def test_an_unconfigured_link_says_so_instead_of_reporting_an_empty_fingerprint_as_a_key():
    class Endpoint:
        provider = "acme"
        model = "m1"
        api_key = None

    assert link_description(Endpoint()) == {
        "gateway": "acme", "model": "m1", "configured": False, "fingerprint": ""
    }


def test_a_successful_request_claims_a_key_releases_the_slot_and_clears_the_backoff(tmp_path):
    store = B8Store(tmp_path / "b8.db")
    client = _Client("an answer")
    link = PooledLink(client, store=store, endpoint=ENDPOINT, fingerprint=FINGERPRINT)

    assert link.complete(prompt="anything") == "an answer"
    assert client.calls == 1
    pool = _rows(store, "key_pool")
    assert [(row["fingerprint"], row["health"], row["in_flight"]) for row in pool] == [
        (FINGERPRINT, "HEALTHY", 0)
    ]
    assert _rows(store, "backoffs") == []


def test_the_link_proxies_the_timeout_the_request_budget_reads_and_writes(tmp_path):
    """`ChainedChatClient._call` reads and restores this attribute to fit the request budget. A
    wrapper that swallowed it would silently disable the budget rather than fail."""
    store = B8Store(tmp_path / "b8.db")
    client = _Client()
    link = PooledLink(client, store=store, endpoint=ENDPOINT, fingerprint=FINGERPRINT)

    assert link.timeout == 30.0
    link.timeout = 4.5
    assert client.timeout == 4.5
    assert link.model == "m1"  # anything else is forwarded unchanged


def test_a_429_cools_that_one_key_opens_one_wait_and_reraises_the_gateways_own_exception(tmp_path):
    """No retry. The chain's own bounded escalation tries the next *provider*, which is a different
    axis; re-presenting the same credential is how one throttled key becomes a ban."""
    store = B8Store(tmp_path / "b8.db")
    refused = _GatewayRefused(429, {"Retry-After": "12"})
    events: list[tuple[str, dict]] = []
    link = PooledLink(
        _Client(failure=refused), store=store, endpoint=ENDPOINT, fingerprint=FINGERPRINT,
        on_event=lambda name, payload: events.append((name, dict(payload))),
    )

    with pytest.raises(_GatewayRefused) as raised:
        link.complete(prompt="anything")
    assert raised.value is refused

    key = _rows(store, "key_pool")[0]
    assert (key["health"], key["cooldown_reason"], key["in_flight"]) == ("COOLDOWN", "HTTP429", 0)
    backoff = _rows(store, "backoffs")
    assert len(backoff) == 1
    assert backoff[0]["scope"] == "acme"
    assert backoff[0]["delay_seconds"] == 12.0  # the gateway's own figure, not the table's
    assert [name for name, _ in events] == ["PROVIDER_KEY_COOLED"]


def test_no_part_of_the_provider_error_body_reaches_the_ledger_or_the_event(tmp_path):
    """I7 and §6.8: bodies carry key fragments and account identifiers, so the vocabulary is closed
    and the only credential-shaped thing recorded anywhere is six hex characters."""
    store = B8Store(tmp_path / "b8.db")
    events: list[tuple[str, dict]] = []
    link = PooledLink(
        _Client(failure=_GatewayRefused(403)), store=store, endpoint=ENDPOINT,
        fingerprint=FINGERPRINT,
        on_event=lambda name, payload: events.append((name, dict(payload))),
    )
    with pytest.raises(_GatewayRefused):
        link.complete()

    written = json.dumps(_rows(store, "key_pool") + _rows(store, "backoffs"), default=str)
    assert SECRET not in written
    assert "gateway said no" not in written
    assert SECRET not in json.dumps(events, default=str)
    assert events[0][1]["fingerprint"] == FINGERPRINT
    assert events[0][1]["reason"] == "HTTP403"


def test_a_standing_wait_refuses_the_next_call_before_a_key_is_claimed(tmp_path):
    """§21 rule 3 before §9.10. Claiming first would take a concurrency slot on a credential this
    worker is not allowed to use yet, and the release lives in a `finally` that has nothing to
    release if the refusal happens on the way in."""
    store = B8Store(tmp_path / "b8.db")
    link = PooledLink(
        _Client(failure=_GatewayRefused(429, {"Retry-After": "600"})),
        store=store, endpoint=ENDPOINT, fingerprint=FINGERPRINT,
    )
    with pytest.raises(_GatewayRefused):
        link.complete()

    second = PooledLink(_Client("never asked"), store=store, endpoint=ENDPOINT,
                        fingerprint=FINGERPRINT)
    with pytest.raises(BackoffNotElapsed):
        second.complete()
    assert second.client.calls == 0
    assert _rows(store, "key_pool")[0]["in_flight"] == 0


def test_registering_a_key_that_is_already_cooling_does_not_return_it_to_service(tmp_path):
    """The bug `_register`'s membership read exists to prevent, driven from the outside.

    `observe_key`'s update clears `cooldown_until` and `cooldown_reason` for any row that is not
    `DISABLED`. So if `complete` observed unconditionally, the rested key would be usable again on
    the very next call and the cooldown would be decorative. Here the clock sits one minute into a
    ten-minute rest: the call must end in `PoolExhausted` with the cooldown intact and untouched.
    """
    store = B8Store(tmp_path / "b8.db")
    store.observe_key(gateway="acme", model="m1", fingerprint=FINGERPRINT,
                      updated_at="2026-09-03T00:00:00+00:00")
    cool_down(store, ENDPOINT, FINGERPRINT, CooldownReason.HTTP429,
              now="2026-09-03T00:00:00+00:00", seconds=600)
    before = _rows(store, "key_pool")[0]

    link = PooledLink(_Client(), store=store, endpoint=ENDPOINT, fingerprint=FINGERPRINT,
                      clock=lambda: "2026-09-03T00:01:00+00:00")
    with pytest.raises(PoolExhausted):
        link.complete(prompt="anything")

    assert link.client.calls == 0
    assert _rows(store, "key_pool")[0] == before  # `updated_at` included: nothing was written


def test_a_failed_cooldown_write_is_reported_and_never_replaces_the_provider_error(tmp_path):
    """`_refuse` runs inside an `except` block, so a store failure there is a chance to lose the
    cause. A seat recorded as `RuntimeError` instead of `HTTP429` is a rate limit that reads as a
    code defect, and the operator then goes looking in the wrong place.

    The event carries the exception's *type name* only. That is not brevity: the message is where a
    driver puts the query, the URL and — as here — the credential.
    """
    store = B8Store(tmp_path / "b8.db")

    class _WriteFails:
        """Every read the pool needs works; the one cooldown write does not."""

        def __init__(self, real: B8Store) -> None:
            self._real = real

        def __getattr__(self, name: str):
            return getattr(self._real, name)

        def cool_key(self, **fields: object):
            raise RuntimeError(f"disk full while writing {SECRET}")

    refused = _GatewayRefused(429, {"Retry-After": "12"})
    events: list[tuple[str, dict]] = []
    link = PooledLink(
        _Client(failure=refused), store=_WriteFails(store), endpoint=ENDPOINT,
        fingerprint=FINGERPRINT,
        on_event=lambda name, payload: events.append((name, dict(payload))),
    )

    with pytest.raises(_GatewayRefused) as raised:
        link.complete()
    assert raised.value is refused

    assert [name for name, _ in events] == ["PROVIDER_COOLDOWN_NOT_RECORDED"]
    assert events[0][1] == {
        "gateway": "acme", "model": "m1", "fingerprint": FINGERPRINT,
        "reason": "HTTP429", "error": "RuntimeError",
    }
    assert SECRET not in json.dumps(events)
    assert _rows(store, "backoffs") == []  # the wait was not opened either, and does not pretend


def test_a_failing_observer_cannot_fail_the_request_it_observes(tmp_path):
    """An event sink is the least important thing in the call. If a broken one could raise here it
    would turn an answered request into a failure and a 429 into whatever the sink threw."""
    store = B8Store(tmp_path / "b8.db")

    def _explode(name: str, payload: object) -> None:
        raise RuntimeError("observer down")

    ok = PooledLink(_Client("an answer"), store=store, endpoint=ENDPOINT,
                    fingerprint=FINGERPRINT, on_event=_explode)
    assert ok.complete(prompt="anything") == "an answer"

    refused = _GatewayRefused(429)
    bad = PooledLink(_Client(failure=refused), store=store, endpoint=ENDPOINT,
                     fingerprint=FINGERPRINT, on_event=_explode)
    with pytest.raises(_GatewayRefused) as raised:
        bad.complete()
    assert raised.value is refused


def test_an_endpoint_with_no_credential_is_returned_unwrapped(tmp_path):
    """There is nothing to fingerprint and nothing to claim. Wrapping it would put a row in the
    pool under `fp6("")` — a key handle for a key that does not exist — and `ChainedChatClient`
    already reports such a chain as unavailable, which `council_plan` turns into a disabled seat
    with a stated reason. That is the honest path.
    """
    store = B8Store(tmp_path / "b8.db")
    inner = object()
    factory = pooled_client_factory(store, inner=lambda endpoint, session, usage: inner)

    class _Configured:
        def __init__(self, provider: str, model: str, api_key: str) -> None:
            self.provider = provider
            self.model = model
            self.api_key = api_key

    assert factory(_Configured("acme", "m1", ""), None, None) is inner
    assert factory(_Configured("acme", "", SECRET), None, None) is inner
    assert factory(_Configured("", "m1", SECRET), None, None) is inner
    assert _rows(store, "key_pool") == []

    link = factory(_Configured("acme", "m1", SECRET), None, None)
    assert isinstance(link, PooledLink)
    assert link.client is inner
    assert link.fingerprint == FINGERPRINT
    assert link.endpoint == ENDPOINT


# =============================================================================================
# 3. __main__.py — one command in, an exit code a shell can act on out
# =============================================================================================


def _result(state: str, **fields: object) -> RunResult:
    """A valid `RunResult` in ``state``, with the minimum each state's contract demands."""
    return RunResult(state=state, reason="stated by the test", **fields)


def _passing_candidate() -> CandidateReport:
    return CandidateReport(
        candidate_id="cand-1",
        simulation_path="REMOTE_API",
        promotion_eligible=True,
        awaiting="APPROVE_FINAL_SUBMISSION",
        gates=(GateOutcome(gate="G1", verdict="PASS"),),
    )


def _minimum_for(state: str) -> dict:
    """What `RunResult.__post_init__` requires of each state, and nothing more."""
    if state == "QUALIFIED_RESULT":
        return {"candidates": (_passing_candidate(),)}
    if state == "BEST_AVAILABLE_RESULT":
        return {"candidates": (CandidateReport(candidate_id="cand-1", simulation_path="LOCAL"),)}
    if state == "BUDGET_EXHAUSTED":
        return {"trials": TrialAccounting(exhausted=True, remote=2)}
    return {}


def test_the_exit_code_table_covers_the_six_terminal_states_and_invents_no_seventh():
    """Written as an equality against `result.TERMINAL_STATES` rather than a literal list.

    A state added to `result.py` without a code here would fall through to
    `EXIT_CODES.get(state, REFUSED_EXIT)` and be reported as "refused before starting" — a run
    that reached a terminal state, described to the shell as one that never began.
    """
    assert set(cli.EXIT_CODES) == set(TERMINAL_STATES)
    assert [cli.EXIT_CODES[state] for state in TERMINAL_STATES] == [0, 0, 2, 3, 4, 5]
    assert cli.USAGE_EXIT not in set(cli.EXIT_CODES.values())
    assert cli.REFUSED_EXIT not in set(cli.EXIT_CODES.values())


@pytest.mark.parametrize("state", TERMINAL_STATES)
def test_each_terminal_state_leaves_the_shell_a_distinct_and_correct_code(monkeypatch, state):
    """The whole point of six codes: "the budget ran out" and "the process is blocked" are the
    difference between waiting and fixing something, and a shell can only tell them apart here."""
    result = _result(state, **_minimum_for(state))
    monkeypatch.setattr(cli, "boot", lambda **options: (_RUNTIME, _STARTUP))
    monkeypatch.setattr(cli, "run", lambda *args, **options: result)

    stdout = io.StringIO()
    with redirect_stdout(stdout):
        code = cli.main(["--research", "an idea", "--author", "Ritesh G. Moger",
                         "--expression", "rank(close)"])

    assert code == cli.EXIT_CODES[state]
    assert stdout.getvalue().startswith(state)  # the state is the first word on the first line


def test_a_run_without_an_expression_is_accepted_and_told_what_will_compose_one(tmp_path):
    """The refusal that used to live here was true when it was written and is false now.

    It said ``--expression is required`` because B4 declares `WRITE_TEMPLATES` and nothing
    implemented it. `core/runtime/proposer.py` implements the part that mattered — an expression
    composed from field names the platform's own catalogue listed — and
    `controller.run` routes an expression-less request through `pin_catalogue` before the freeze. A
    flag that stayed required after that was the single thing standing between "type a hypothesis,
    press start" and the run, so it is gone.

    What replaces it is a note, and the note is different depending on the link, because the two
    cases end differently. This one has no ``--connect``: there is no catalogue, so the run cannot
    compose anything and says so *before* spending anything, rather than after.
    """
    stderr = io.StringIO()
    stdout = io.StringIO()
    with redirect_stderr(stderr), redirect_stdout(stdout):
        code = cli.main(
            ["--research", "an idea", "--author", "Ritesh G. Moger", "--region", "USA",
             "--dry-run", "--root", str(tmp_path)]
        )
    note = stderr.getvalue()

    assert code == 0  # not USAGE_EXIT: the command is well formed
    assert "no --expression was given" in note
    assert "NO_PLATFORM_BOUNDARY" in note
    assert "invent a field name" in note
    assert "WRITE_TEMPLATES is required" not in note


def test_a_dry_run_derives_the_universe_a_real_run_would_freeze(tmp_path):
    """A preview that refuses input the real command accepts is worse than no preview.

    `controller.run` calls `region_defaults` before `admit`, so ``--region USA`` with no
    ``--universe`` freezes `region_config.REGION_DEFAULT_UNIVERSE`'s value. The dry run called
    `admit` directly and so refused the same input for a blank universe — the operator's conclusion
    being "my command is wrong" when the command was fine. Both paths now derive it, and the
    derivation is printed rather than applied silently.
    """
    stderr = io.StringIO()
    stdout = io.StringIO()
    with redirect_stderr(stderr), redirect_stdout(stdout):
        code = cli.main(
            ["--research", "post-earnings drift reverses", "--author", "Ritesh G. Moger",
             "--region", "USA", "--expression", "rank(close)",
             "--dry-run", "--root", str(tmp_path)]
        )

    assert code == 0
    assert "universe: TOP3000" in stdout.getvalue()
    assert "derived: no universe was declared" in stderr.getvalue()
    assert "REGION_DEFAULT_UNIVERSE" in stderr.getvalue()


def test_an_empty_hypothesis_is_refused_as_usage_and_not_as_a_run_that_found_nothing(monkeypatch):
    """`IntakeRefused` subclasses `ValueError`, so it lands on the usage path deliberately: the fix
    is to edit the command, not to look at a store. Exit 2 here would say the search failed."""
    monkeypatch.setattr(cli, "boot", _must_not_boot)
    stderr = io.StringIO()
    with redirect_stderr(stderr):
        code = cli.main(["--research", "   ", "--author", "Ritesh G. Moger", "--expression", "x"])

    assert code == cli.USAGE_EXIT
    assert "hypothesis" in stderr.getvalue()


def test_a_file_is_read_and_prose_is_taken_literally(tmp_path):
    """A path is tried first, and an *unreadable existing* path raises rather than becoming the
    hypothesis. A typo'd filename silently preregistered as the idea would be frozen, and the
    frozen declaration is the one thing a run cannot go back and fix.
    """
    document = tmp_path / "hypothesis.txt"
    document.write_text("earnings drift persists in TOP3000\n", encoding="utf-8")

    assert cli.research_text(str(document)) == "earnings drift persists in TOP3000\n"
    assert cli.research_text("earnings drift persists") == "earnings drift persists"
    assert cli.research_text(str(tmp_path / "absent.txt")) == str(tmp_path / "absent.txt")

    directory = cli.research_text(str(tmp_path))
    assert directory == str(tmp_path)  # a directory is not a file, so it stays prose

    with pytest.raises(OSError):
        document.chmod(0o000)
        try:
            cli.research_text(str(document))
        finally:
            document.chmod(0o600)


def test_a_binding_seat_cannot_be_given_a_model_from_the_command_line():
    """I1, refused at the flag. The four binding seats are deterministic and
    `Seat.__post_init__` already raises — but a `CouncilContractViolation` from three frames down
    does not tell the human which word they typed, and `prosecutor`/`devils_advocate` are
    deterministic in this repository too, so both are refused for the same reason.
    """
    assert cli.seat_model_map(["critic=claude-opus-4-8"]) == {"critic": "claude-opus-4-8"}
    assert cli.seat_model_map(None) == {}
    assert set(SEAT_ROLES) == {"critic", "explainer", "second_opinion"}

    for seat in ("defender", "experiment_statistician", "family_historian", "skeptic",
                 "prosecutor", "devils_advocate"):
        with pytest.raises(ValueError, match="not a model-backed seat"):
            cli.seat_model_map([f"{seat}=claude-opus-4-8"])

    with pytest.raises(ValueError, match="SEAT=MODEL"):
        cli.seat_model_map(["critic"])
    with pytest.raises(ValueError, match="names no model"):
        cli.seat_model_map(["critic="])


def test_a_sweep_dimension_keeps_its_values_as_typed_and_a_disabled_seat_needs_a_reason():
    """Two refusals with one cause: a value nobody typed must not enter a frozen declaration, and
    a seat that did not answer must not be silent about why. `SeatOutcome` refuses the second."""
    assert cli._sweep_grid(["decay=0,5,10"]) == {"decay": ["0", "5", "10"]}
    assert cli._sweep_grid([]) == {}

    for bad in ("decay", "decay=", "=0,5", "decay=,"):
        with pytest.raises(ValueError):
            cli._sweep_grid([bad])

    assert cli._disabled_seats(["critic=no key configured"]) == {"critic": "no key configured"}
    for bad in ("critic", "critic=", "=no key"):
        with pytest.raises(ValueError):
            cli._disabled_seats([bad])


def test_no_bound_typed_means_no_limits_object_rather_than_a_default_one():
    """`run` clamps `max_rounds` down to the preregistration's figure and never up. A constructed
    default here would assert a bound the human did not state and hide the declaration's own."""
    parser = cli.build_parser()
    bare = parser.parse_args(["--research", "an idea", "--author", "Ritesh G. Moger"])
    assert cli.limits_from_args(bare) is None

    bounded = parser.parse_args(
        ["--research", "an idea", "--author", "Ritesh G. Moger", "--max-rounds", "2",
         "--run-deadline", "45.5"]
    )
    limits = cli.limits_from_args(bounded)
    assert limits is not None
    assert (limits.max_rounds, limits.run_deadline_seconds) == (2, 45.5)


def _blocked_candidate() -> CandidateReport:
    """One candidate carrying all three verdicts and both kinds of missing measurement."""
    return CandidateReport(
        candidate_id="cand-7",
        expression="rank(close - open)",
        packet_hash="a" * 64,
        simulation_path="REMOTE_API",
        blocked_at="G4",
        gates=(
            GateOutcome(gate="G1", verdict="PASS"),
            GateOutcome(gate="G2", verdict="FAIL", reason_code="SHARPE_BELOW_FLOOR",
                        citation="B8.md §12.2"),
            GateOutcome(gate="G4", verdict="NOT_EVALUATED",
                        reasons=("no alias claims a drawdown column",), citation="B8.md §12.4"),
        ),
        unmapped_metrics=("pnl_drawdown_pct",),
        not_evaluated_metrics={"max_drawdown": "no alias claims 'pnl_drawdown_pct'"},
    )


def test_a_gate_that_never_ran_is_printed_as_itself_and_not_as_a_failure_or_a_blank():
    """The third verdict is the reason the adapter exists. A reader who cannot tell "this gate said
    no" from "this gate never ran" has been handed a number to trust instead of one to check, and
    the missing platform column that caused it is named on the same page so nobody opens a store.
    """
    text = cli.render(_result("INCONCLUSIVE", candidates=(_blocked_candidate(),)))

    assert "G1   PASS" in text
    assert "G2   FAIL           SHARPE_BELOW_FLOOR  [B8.md §12.2]" in text
    assert "G4   NOT_EVALUATED  no alias claims a drawdown column  [B8.md §12.4]" in text
    assert "platform columns no alias claims: pnl_drawdown_pct" in text
    assert "max_drawdown: NOT_EVALUATED — no alias claims 'pnl_drawdown_pct'" in text
    assert "path=REMOTE_API" in text  # I8: local and remote trials are never one number


def test_the_printed_page_never_declares_health_and_never_hides_the_human_step():
    """No "perfect", no "success", no "complete". The state is the first word, the open human-only
    items are printed even on a run that cleared every gate, and `APPROVE_FINAL_SUBMISSION` is
    named as something still awaited — B8 §11.3 keeps it inert, so a page that omitted it would
    read as an approved alpha.
    """
    text = cli.render(
        _result(
            "QUALIFIED_RESULT",
            candidates=(_passing_candidate(),),
            open_human_items=("B8 §36 item 13 — sign off the ladder thresholds",),
            unhandled_job_kinds=("WRITE_TEMPLATES", "SENTINEL_SWEEP"),
        )
    )

    assert text.startswith("QUALIFIED_RESULT")
    lowered = text.lower()
    for claim in ("perfect", "success", "optimal", "guaranteed", "complete", "healthy"):
        assert claim not in lowered, f"the page claims {claim!r}"
    assert "awaiting: APPROVE_FINAL_SUBMISSION" in text
    assert "open human-only items (a green run closes none of them):" in text
    assert "job kinds with no handler in this process (2):" in text


def test_a_run_that_reached_no_gate_says_so_rather_than_printing_an_empty_list():
    """"candidates: none reached a gate" and not "candidates (0)". The first is a fact about the
    run; the second reads as a measurement that came back empty."""
    text = cli.render(_result("INCONCLUSIVE", stop_reasons=("no template writer exists",)))

    assert "candidates: none reached a gate" in text
    assert "stopped because: no template writer exists" in text


def test_the_json_form_is_the_whole_result_and_survives_a_round_trip():
    """The JSON is what an operator pipes into a ticket, so it carries every field the page shows
    plus the ones it summarises. `sort_keys` is deliberate: two runs diff cleanly."""
    result = _result(
        "BUDGET_EXHAUSTED",
        candidates=(_blocked_candidate(),),
        trials=TrialAccounting(exhausted=True, remote=9, local=3, budget_total=12,
                               budget_remaining=0),
        rounds_run=2,
        max_rounds=3,
    )
    payload = json.loads(cli.render(result, as_json=True))

    assert payload == json.loads(json.dumps(result.to_dict(), default=str))
    assert payload["state"] == "BUDGET_EXHAUSTED"
    assert payload["trials"]["remote"] == 9 and payload["trials"]["local"] == 3
    gates = {row["gate"]: row["verdict"] for row in payload["candidates"][0]["gates"]}
    assert gates == {"G1": "PASS", "G2": "FAIL", "G4": "NOT_EVALUATED"}
    assert payload["candidates"][0]["unmapped_metrics"] == ["pnl_drawdown_pct"]
    assert SECRET not in json.dumps(payload)


def test_credentials_only_names_the_file_the_existing_loader_already_reads(monkeypatch, tmp_path):
    """``--credentials`` sets `ALPHAFORGE_ENV_FILE` and nothing else. That variable is
    `provider_config.load_project_env`'s own, it is read with `os.environ.setdefault` so a real
    shell environment still wins, and no value from the file is returned by anything here.

    The keys the loader then puts in this process's environment are cleaned by `conftest.py`'s
    autouse fixture before the next test, which is why this test may set them at all.
    """
    envfile = tmp_path / "creds.env"
    envfile.write_text(f"DEEPSEEK_API_KEY={SECRET}\n", encoding="utf-8")
    monkeypatch.setattr(cli, "boot", _must_not_boot)

    stderr = io.StringIO()
    with redirect_stderr(stderr):
        # No `--author`, so it refuses immediately *after* the flag was honoured — `--credentials`
        # is read at the top of `main`, before any run flag is validated, which is the ordering this
        # test is actually about. (It used to omit `--expression` for the same purpose; that is no
        # longer a refusal, because an expression is composed when none is typed.)
        code = cli.main(["--research", "an idea", "--credentials", str(envfile)])

    assert code == cli.USAGE_EXIT
    assert os.environ["ALPHAFORGE_ENV_FILE"] == str(envfile)
    assert SECRET not in stderr.getvalue()


def test_show_providers_prints_a_fingerprint_and_never_a_key_or_a_url(monkeypatch, tmp_path):
    """The one command a human runs to ask "which models am I configured for". It builds the chain
    for its endpoint resolution only and asks nothing, so there is no key to claim and no row to
    write — and what it prints is gateway, model, six hex characters and availability.
    """
    envfile = tmp_path / "creds.env"
    envfile.write_text(
        f"CLAUDE_GATEWAY_API_KEY={SECRET}\n"
        "CLAUDE_GATEWAY_BASE_URL=https://gateway.internal.example/v1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "boot", _must_not_boot)

    stdout = io.StringIO()
    with redirect_stdout(stdout):
        code = cli.main(["--research", "an idea", "--author", "Ritesh G. Moger",
                         "--credentials", str(envfile), "--show-providers"])
    printed = stdout.getvalue()

    assert code == 0
    assert SECRET not in printed
    assert "gateway.internal.example" not in printed and "https://" not in printed
    assert FINGERPRINT in printed
    assert "configured=True" in printed
    assert "chain available: True" in printed


def test_an_unconfigured_chain_is_an_answer_rather_than_a_crash(monkeypatch):
    """`conftest.py` strips every provider variable, so this is the state a fresh checkout is in.
    Exit 70 — refused before starting — and a named reason, not a traceback."""
    monkeypatch.setattr(cli, "boot", _must_not_boot)

    stdout = io.StringIO()
    with redirect_stdout(stdout):
        code = cli.main(["--research", "an idea", "--author", "Ritesh G. Moger",
                         "--show-providers"])

    assert code == cli.REFUSED_EXIT
    assert "no model chain resolved" in stdout.getvalue()


def test_a_dry_run_reaches_a_real_declaration_and_writes_no_production_database(tmp_path):
    """The full command, in this process, with no substitution anywhere: real wiring, both startup
    sequences, four real entities, a real `config_hash`.

    It asserts two absences. Nothing was frozen — `--dry-run` passes ``freeze=False``, and the
    warning about the draft is printed rather than swallowed. And the repository's own databases
    were not touched: `_root_for` is checked separately below, since a bug there is silent.

    What it deliberately does *not* assert is the number of unhandled job kinds.
    `job_kinds._HANDLERS` is module-level state, so any earlier test in the same interpreter that
    registered a B7 handler shrinks that count — the report is honest about *this process*, which
    is exactly what makes the figure a whole-process fact rather than a per-test one. The count is
    asserted in a clean interpreter by the subprocess test below.
    """
    stdout = io.StringIO()
    with redirect_stdout(stdout):
        code = cli.main(
            ["--research", "post-earnings drift reverses in TOP3000",
             "--author", "Ritesh G. Moger", "--region", "USA", "--universe", "TOP3000",
             "--dry-run", "--root", str(tmp_path)]
        )
    page = stdout.getvalue()

    assert code == 0
    assert page.startswith("DRY RUN — nothing was frozen")
    assert "config_hash: " in page and "UNKNOWN" not in page
    assert "region: USA" in page and "universe: TOP3000" in page
    assert "left at NOT_DECLARED" in page  # named, in the order to fix them
    assert "the preregistration was left DRAFT" in page
    assert "handlers registered (3): AUDIT_PROVENANCE, REFRESH_CATALOGUE_SNAPSHOT," in page
    assert "WRITE_TEMPLATES" in page  # still unhandled however much else this process registered

    written = {path.name for path in tmp_path.iterdir()}
    assert "generation_two_entities.db" in written
    repo = RuntimePaths.anchored()
    assert repo.root != tmp_path
    assert str(repo.entities) not in page  # the production path is not even named


def test_the_shipped_command_runs_in_a_clean_interpreter_and_reports_fifteen_gaps(tmp_path):
    """`python3 -m core.runtime`, as a shell runs it. The only test here that starts a process.

    Two things need a fresh interpreter to be true. `job_kinds._HANDLERS` is empty at import, so
    the registry report is only the runtime's own work — three B6 handlers registered and fifteen
    kinds with none, nine of them structurally unimplemented and six of them B7's, unregistrable
    without a platform boundary. And `-m core.runtime` is the entry point itself: a packaging or
    import-order mistake that no in-process test can see fails here.
    """
    environment = dict(os.environ)
    environment["ALPHAFORGE_ENV_FILE"] = str(tmp_path / "absent.env")
    finished = subprocess.run(
        [sys.executable, "-m", "core.runtime",
         "--research", "post-earnings drift reverses in TOP3000",
         "--author", "Ritesh G. Moger", "--region", "USA", "--universe", "TOP3000",
         "--dry-run", "--root", str(tmp_path / "root")],
        cwd=str(Path(__file__).resolve().parents[1]),
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert finished.returncode == 0, finished.stderr
    page = finished.stdout
    assert page.startswith("DRY RUN — nothing was frozen")
    assert "handlers registered (3): AUDIT_PROVENANCE, REFRESH_CATALOGUE_SNAPSHOT," in page
    assert "job kinds with no handler (15):" in page
    for kind in ("WRITE_TEMPLATES", "RUN_COUNCIL_SEAT", "RUN_GATE", "SENTINEL_SWEEP",
                 "SUBMIT_BATCH", "POLL_PARENT", "FETCH_CHILD", "FETCH_RECORD_SETS"):
        assert kind in page
    assert "platform boundary: False" in page
    assert SECRET not in page and SECRET not in finished.stderr


def test_a_dry_run_without_a_root_uses_a_temporary_one_and_removes_it():
    """`admit` writes four real entities before there is anything to show. Without this, every
    ``--dry-run`` anyone ever typed would leave a `ResearchProgram` in the production store.

    `--region`/`--universe` are absent on purpose here: this checks only where the files go.
    """
    parser = cli.build_parser()
    args = parser.parse_args(["--research", "an idea", "--author", "A", "--dry-run"])

    with cli._root_for(args) as root:
        assert root is not None
        assert root.is_dir()
        assert "alphaforge-dry-run-" in root.name
        assert root != RuntimePaths.anchored().root
        temporary = root
    assert not temporary.exists()

    real = parser.parse_args(["--research", "an idea", "--author", "A", "--expression", "x"])
    with cli._root_for(real) as root:
        assert root is None  # `boot` then uses the anchored repository paths


# =============================================================================================
# 4. research_panel.ResearchRun — the GUI's worker, with no widget and no display
# =============================================================================================


def test_the_form_reports_every_reason_it_cannot_start_rather_than_the_first():
    """A human who fixes one field, presses start, and is told about the next has been made to do
    the checking this method exists to do once. Three empty fields is three lines.

    The third line used to be the expression, on the `WRITE_TEMPLATES` grounds the CLI used. It is
    the region now, and the swap is the whole point of the change: an expression is composed from the
    platform's field list when none is typed, and a region is derivable from nothing — so a form
    holding a hypothesis, an author and a region is a form that can start a run.
    """
    problems = RunFields().problems()

    assert len(problems) == 3
    assert "a hypothesis is required" in problems[0]
    assert "named human author" in problems[1] and "(I4)" in problems[1]
    assert "a region is required" in problems[2] and "region_config" in problems[2]

    # No expression and no universe: the two the machine may derive. Nothing blocks.
    assert RunFields(hypothesis="an idea", author="Ritesh G. Moger", region="USA").problems() == ()

    typed = RunFields(
        hypothesis="an idea", author="Ritesh G. Moger", region="USA", expression="rank(close)"
    )
    assert typed.problems() == ()

    assert RunFields(
        hypothesis="i", author="a", region="USA", expression="x", max_rounds="0"
    ).problems() == ("max rounds must be a positive whole number, not '0'",)
    assert RunFields(
        hypothesis="i", author="a", region="USA", expression="x", trial_budget="ten"
    ).problems() == ("trial budget must be a positive whole number, not 'ten'",)
    # A blank bound is not a bad bound: it means "use the preregistration's own figure".
    assert RunFields(
        hypothesis="i", author="a", region="USA", expression="x", max_variants="  "
    ).problems() == ()


def _valid_fields(**overrides: object) -> RunFields:
    base = {
        "hypothesis": "post-earnings drift reverses",
        "author": "Ritesh G. Moger",
        "expression": "rank(close - open)",
        "region": "USA",
        "universe": "TOP3000",
    }
    base.update(overrides)
    return RunFields(**base)  # type: ignore[arg-type]


def _joined_run(**injected: object) -> ResearchRun:
    """A `ResearchRun` whose `schedule` runs inline, so the test needs no main loop."""
    return ResearchRun(schedule=lambda action: action(), **injected)  # type: ignore[arg-type]


def test_a_bad_form_is_refused_without_starting_a_thread():
    """`start` returns False, the state says `REFUSED`, and `problems` is what the panel shows.
    No `boot`, so an unusable form costs nothing — not a database, not a credential read."""
    run = _joined_run(booter=_must_not_boot, runner=_must_not_boot)
    changes: list[str] = []

    assert run.start(RunFields(), on_change=lambda: changes.append(run.state)) is False
    assert run.state == "REFUSED"
    assert len(run.problems) == 3
    assert run.live is False
    assert changes == ["REFUSED"]
    assert run.detail().startswith("- a hypothesis is required")
    assert run.status_line() == "REFUSED — 3 problem(s) with the form"


def test_a_successful_run_finishes_with_the_result_and_the_events_it_saw():
    """The injected runner stands in for `controller.run`. What is under test is the state machine
    around it: `RUNNING` while the thread lives, `FINISHED` with the result attached, and the
    runtime's own event names recorded in order — the panel's only progress signal.
    """
    result = _result("INCONCLUSIVE", candidates=(_blocked_candidate(),))

    def runner(request, **options):
        options["on_event"]("INTAKE_ADMITTED", {})
        options["on_event"]("ROUND_STARTED", {})
        return result

    run = _joined_run(booter=lambda **o: (_RUNTIME, _STARTUP), runner=runner)
    assert run.start(_valid_fields()) is True
    _join(run)

    assert run.state == "FINISHED"
    assert run.result is result
    assert list(run.events) == ["INTAKE_ADMITTED", "ROUND_STARTED"]
    assert run.event_count == 2
    assert run.error == ""
    assert run.status_line() == result.summary()
    assert "G4   NOT_EVALUATED" in run.detail()  # the CLI's renderer, so both surfaces say one thing


def test_the_provenance_line_says_who_wrote_the_expression(monkeypatch):
    """Three facts decide what a run's numbers mean, and the third one is new.

    "This formula was my idea" and "this formula was assembled from whatever fields the catalogue
    listed" are different claims about the same candidate, and a reviewer reading a rung cannot tell
    them apart from the rung. So the panel records which happened, on the same line as the link state
    and the decay prior — and it records it in both directions, because a note that only appears when
    something was composed teaches a reader to read its absence as "nothing to say".
    """
    seen: list[Any] = []
    run = _joined_run(
        booter=lambda **o: (_RUNTIME, _STARTUP),
        runner=lambda request, **options: seen.append(request) or _result("INCONCLUSIVE"),
    )

    assert run.start(_valid_fields(expression="")) is True
    _join(run)
    assert "expression: none was typed" in run.provenance()
    assert "NO_PLATFORM_BOUNDARY" in run.provenance()  # this window holds no session
    assert seen[-1].expression == ""  # nothing was substituted on the way through

    assert run.start(_valid_fields(expression="rank(close - open)")) is True
    _join(run)
    assert "expression: the one typed on this form" in run.provenance()
    assert "none was typed" not in run.provenance()  # reset between runs, not accumulated


def test_a_run_that_raises_becomes_a_named_refusal_and_never_a_dead_thread():
    """A worker thread that dies with a traceback on stderr leaves a widget saying `RUNNING`
    forever. Every exception ends as a state with a message a human can read."""
    run = _joined_run(
        booter=lambda **o: (_RUNTIME, _STARTUP),
        runner=lambda request, **options: (_ for _ in ()).throw(RuntimeError("no platform gateway")),
    )
    assert run.start(_valid_fields()) is True
    _join(run)

    assert run.state == "REFUSED"
    assert run.result is None
    assert run.error == "RuntimeError: no platform gateway"
    assert run.status_line() == "REFUSED — RuntimeError: no platform gateway"
    assert run.detail() == "RuntimeError: no platform gateway"


def test_a_second_start_is_refused_while_one_is_live_and_the_first_is_untouched():
    """Two runs against one family budget is the failure. B5's reservation is idempotent per key
    rather than per caller, so the second would either double-count or silently reuse the first's
    row — and both are wrong in a way no later read can distinguish.
    """
    released = threading.Event()
    started = threading.Event()

    def runner(request, **options):
        started.set()
        released.wait(5)
        return _result("INCONCLUSIVE")

    run = _joined_run(booter=lambda **o: (_RUNTIME, _STARTUP), runner=runner)
    assert run.start(_valid_fields()) is True
    assert started.wait(5)
    assert run.live is True

    assert run.start(_valid_fields()) is False
    assert run.state == "RUNNING"  # not REFUSED: the live run is what is being reported
    assert run.problems == ()

    released.set()
    _join(run)
    assert run.state == "FINISHED"


def test_a_cancel_reaches_the_runner_as_a_predicate_and_never_kills_the_thread():
    """`run` reads `cancelled()` between rounds, so a cancel lands where the journal, the budget
    reservation and B7's write-ahead log are all consistent. Killing the thread mid-POST would
    leave a submitted parent with nothing recording that it was sent.
    """
    asked: list[bool] = []
    seen = threading.Event()

    def runner(request, **options):
        cancelled = options["cancelled"]
        asked.append(cancelled())
        seen.set()
        for _ in range(500):
            if cancelled():
                break
            time.sleep(0.002)
        asked.append(cancelled())
        return _result("INCONCLUSIVE", stop_reasons=("cancelled by the operator",))

    run = _joined_run(booter=lambda **o: (_RUNTIME, _STARTUP), runner=runner)
    assert run.start(_valid_fields()) is True
    assert seen.wait(5)

    run.cancel()
    assert run.state == "CANCELLING"
    assert run.live is True
    assert "next round boundary" in run.status_line()

    _join(run)
    assert asked == [False, True]
    assert run.state == "FINISHED"

    run.cancel()  # idempotent, and a no-op once nothing is live
    assert run.state == "FINISHED"


def test_the_models_checkbox_is_the_only_thing_that_builds_a_chain():
    """Unchecked means `chain_factory=None`, which `council_plan` turns into three disabled seats
    with a stated reason. That is a fact about the invocation, not about the candidate — which is
    why it is recorded rather than silent, and why the default costs no credential read.
    """
    captured: dict[str, object] = {}

    def runner(request, **options):
        captured.update(options)
        captured["request"] = request
        return _result("INCONCLUSIVE")

    run = _joined_run(booter=lambda **o: (_RUNTIME, _STARTUP), runner=runner)
    assert run.start(_valid_fields(use_models=False)) is True
    _join(run)

    assert captured["chain_factory"] is None
    assert captured["limits"] is None  # no bound typed, so the declaration's own figures stand
    assert callable(captured["cancelled"])
    request = captured["request"]
    assert (request.region, request.universe) == ("USA", "TOP3000")
    assert request.hypothesis_text == "post-earnings drift reverses"


def test_the_typed_bounds_reach_the_runner_and_nothing_untyped_does():
    """`RunLimits` is constructed only from fields a human filled in. A default here would assert a
    ceiling nobody stated and hide the preregistration's."""
    captured: dict[str, object] = {}

    def runner(request, **options):
        captured.update(options)
        captured["request"] = request
        return _result("INCONCLUSIVE")

    run = _joined_run(booter=lambda **o: (_RUNTIME, _STARTUP), runner=runner)
    assert run.start(_valid_fields(max_rounds="2", trial_budget="6")) is True
    _join(run)

    limits = captured["limits"]
    assert limits is not None
    assert limits.max_rounds == 2
    assert limits.max_variants == RunLimits().max_variants  # untouched, not zeroed
    assert captured["request"].trial_budget == 6


def test_the_event_log_is_bounded_so_a_long_run_cannot_grow_without_limit():
    """A `deque(maxlen=…)`, and `event_count` keeps counting past it. The panel then shows a true
    total next to a bounded tail, rather than a widget that grows until the process is killed."""
    def runner(request, **options):
        for index in range(EVENT_LIMIT + 25):
            options["on_event"](f"EVENT_{index}", {})
        return _result("INCONCLUSIVE")

    run = _joined_run(booter=lambda **o: (_RUNTIME, _STARTUP), runner=runner)
    assert run.start(_valid_fields()) is True
    _join(run)

    assert run.event_count == EVENT_LIMIT + 25
    assert len(run.events) == EVENT_LIMIT
    assert run.events[-1] == f"EVENT_{EVENT_LIMIT + 24}"
    assert run.events[0] == "EVENT_25"  # the oldest were dropped, not the newest


def test_an_idle_run_says_so_and_shows_no_result_it_does_not_have():
    run = _joined_run(booter=_must_not_boot, runner=_must_not_boot)

    assert run.state == "IDLE"
    assert run.live is False
    assert run.status_line() == "IDLE — no run started"
    assert run.detail() == ""


# =============================================================================================
# 5. RuntimeStatusPanel._lines — the board, as text, with no Tk object anywhere
# =============================================================================================


def _lines(status: RuntimeStatus) -> str:
    """The panel's own renderer, called as the static method it is. No widget is constructed."""
    return "\n".join(RuntimeStatusPanel._lines(status))


def test_an_empty_board_names_each_absence_rather_than_leaving_a_blank_section():
    """Seven sections, seven sentences. A section that rendered nothing would read as a section
    that failed to load, and the whole purpose of this panel is telling those two apart."""
    page = _lines(RuntimeStatus(observed_at="2026-09-03T00:00:00+00:00"))

    assert "none — no run has produced an evidence packet in this store yet" in page
    assert "no key has been observed; the pool is empty, not unhealthy" in page
    assert "none standing" in page
    assert "no decision is decided-and-unacted" in page
    assert "none open" in page
    assert "every projection is FRESH" in page
    assert "observed at 2026-09-03T00:00:00+00:00" in page
    # The three conditional sections are absent because there is nothing to say, not empty.
    assert "JOB KINDS WITH NO HANDLER" not in page
    assert "READS THAT FAILED" not in page
    assert "NO RUNTIME WAS COMPOSED" not in page


def test_the_arrow_marks_the_candidate_the_rest_of_the_board_is_about():
    """A board labelled with one candidate while listing three is a board a reader has to guess
    at. The mark is on the row, so the guess is not needed."""
    status = RuntimeStatus(
        observed_at="2026-09-03T00:00:00+00:00",
        candidate_id="cand-b",
        candidates=(("cand-a", "2026-09-01T00:00:00+00:00"), ("cand-b", ""), ("cand-c", "x")),
    )
    rows = [row for row in _lines(status).splitlines() if "cand-" in row]

    assert rows[0].strip().startswith("cand-a")
    assert rows[1].strip().startswith("→ cand-b")
    assert "last event UNKNOWN" in rows[1]  # an unrecorded instant is named, not blanked
    assert rows[2].strip().startswith("cand-c")


def test_a_long_candidate_list_is_capped_and_says_how_many_it_did_not_show():
    """Twenty rows and a count. A silently truncated list is a list a reader believes is complete."""
    candidates = tuple((f"cand-{index:03d}", "2026-09-01T00:00:00+00:00") for index in range(26))
    page = _lines(RuntimeStatus(observed_at="now", candidates=candidates))

    assert page.count("cand-") == 20
    assert "… and 6 more" in page


def test_the_credential_pool_shows_a_fingerprint_a_health_and_never_a_key():
    """The row is the projection `status.py` built from an allow-list of columns. There is no
    column in `sec_key_usage` that holds a credential, and this asserts the rendering keeps it
    that way — including the cooling tail, which names the reason rather than restating the value.
    """
    status = RuntimeStatus(
        observed_at="now",
        keys=(
            {"gateway": "acme", "model": "m1", "fingerprint": FINGERPRINT, "health": "HEALTHY",
             "in_flight": 0, "rpm_used": 3, "rpm_limit": None},
            {"gateway": "acme", "model": "m2", "fingerprint": "abc123", "health": "COOLDOWN",
             "in_flight": 0, "rpm_used": 9, "rpm_limit": 60,
             "cooldown_until": "2026-09-03T00:10:00Z", "cooldown_reason": "HTTP429"},
        ),
    )
    page = _lines(status)

    assert SECRET not in page
    assert FINGERPRINT in page
    assert "rpm 3/UNMEASURED" in page  # an unmeasured ceiling is named, never guessed at
    assert "rpm 9/60" in page
    assert "cooling until 2026-09-03T00:10:00Z (HTTP429)" in page
    assert "CREDENTIAL POOL (fingerprints only)" in page


def test_a_missing_field_in_a_row_reads_as_unknown_and_not_as_a_zero():
    """`status.py` projects an allow-list, so a column that is `NULL` or absent arrives missing. A
    rendered `0` would be a measurement; `UNKNOWN` is the truth about what was read."""
    page = _lines(RuntimeStatus(observed_at="now", keys=({"fingerprint": "abc123"},)))

    assert "UNKNOWN/UNKNOWN" in page
    assert "in flight UNKNOWN" in page
    assert "rpm UNKNOWN/UNMEASURED" in page


def test_a_finding_a_pending_action_and_a_backoff_each_render_their_own_row():
    """Three different kinds of open item, and none of them is collapsed into the others: a
    `LOW` finding is not a stopped gateway and a decided-and-unacted journal row is neither."""
    status = RuntimeStatus(
        observed_at="now",
        open_findings=({"severity": "HIGH", "kind": "SHARPE_DRIFT", "target": "fam-1",
                        "detail": "measured 0.4 against a 0.7 floor"},),
        pending_actions=({"journal_id": "J-1", "decision": "RETIRE", "target_kind": "alpha",
                          "target_id": "A-1", "decided_at": "2026-09-02T00:00:00+00:00"},),
        backoffs=({"scope": "worldquant", "attempt": 2, "retry_after": "2026-09-03T00:05:00Z",
                   "reason": "HTTP429"},),
    )
    page = _lines(status)

    assert "HIGH      SHARPE_DRIFT  fam-1  measured 0.4 against a 0.7 floor" in page
    assert "J-1  RETIRE  on alpha A-1  decided 2026-09-02T00:00:00+00:00" in page
    assert "worldquant  attempt 2  retry after 2026-09-03T00:05:00Z  (HTTP429)" in page
    assert status.blocked is True  # the backoff, not the finding, is what stops work now


def test_a_stale_projection_and_a_not_fresh_fold_are_both_named():
    """Two different readers of the same question — the ledger's own row and the fold's freshness —
    and disagreement between them is information, so neither is dropped in favour of the other."""
    status = RuntimeStatus(
        observed_at="now",
        stale_projections=({"aggregate_kind": "candidate", "aggregate_id": "cand-1",
                            "state": "STALE", "gap_detail": "missing sequence 4"},),
        not_fresh=("candidate/cand-2",),
    )
    page = _lines(status)

    assert "candidate/cand-1  STALE  missing sequence 4" in page
    assert "fold reports not-fresh: candidate/cand-2" in page
    assert "every projection is FRESH" not in page


def test_the_three_empty_boards_are_three_different_sentences():
    """The defect this whole panel exists to close.

    Nothing in the store, no runtime behind the window, and a composition that raised all render
    as zeros. Each one is a different action for the operator — wait, ignore, investigate — so each
    one gets its own named section and its own headline.
    """
    empty = RuntimeStatus(observed_at="now")
    absent = RuntimeStatus(observed_at="now", not_composed="no credentials configured")
    broken = RuntimeStatus(observed_at="now", composition_error="OperationalError: locked")

    assert "NO RUNTIME WAS COMPOSED" not in _lines(empty)
    assert "PROVIDER COMPOSITION FAILED" not in _lines(empty)

    absent_page = _lines(absent)
    assert "NO RUNTIME WAS COMPOSED" in absent_page
    assert "no credentials configured" in absent_page
    assert "nothing is broken" in absent_page
    assert absent.headline.startswith("NO RUNTIME —")
    assert absent.blocked is False

    broken_page = _lines(broken)
    assert "PROVIDER COMPOSITION FAILED" in broken_page
    assert "OperationalError: locked" in broken_page
    assert "not because" in broken_page
    assert broken.headline.startswith("COMPOSITION FAILED —")
    assert broken.blocked is True


def test_only_a_fault_turns_the_headline_red():
    """`NO RUNTIME` is a mode, not a failure. A colour that goes red for it is a colour an operator
    learns to ignore, and then misses the read that actually failed."""
    assert RuntimeStatusPanel._is_bad("STATUS READ FAILED — OperationalError") is True
    assert RuntimeStatusPanel._is_bad("NO PROVIDER — built without a runtime") is True
    assert RuntimeStatusPanel._is_bad("2 READ(S) FAILED — sn_finding") is True
    assert RuntimeStatusPanel._is_bad("NO RUNTIME — no credentials configured") is False
    assert RuntimeStatusPanel._is_bad("3 program(s) | 1 active hypothesis(es)") is False


def test_the_unhandled_kinds_and_the_open_human_items_are_stated_as_open():
    """Fifteen kinds with no handler and five human-only items, printed as what they are. §36
    items 13–17 have no assigned owner and a green suite closes none of them — a board that
    omitted them would be the fabricated completeness the layer exists to refuse.
    """
    status = RuntimeStatus(
        observed_at="now",
        unhandled_job_kinds=("WRITE_TEMPLATES", "SENTINEL_SWEEP"),
        open_human_items=("B8 §36 item 13 — sign off the ladder thresholds",),
    )
    page = _lines(status)

    assert "declared by B4, implemented by nobody" in page
    assert "a stub would be a fabricated capability" in page
    assert "WRITE_TEMPLATES" in page and "SENTINEL_SWEEP" in page
    assert "OPEN, HUMAN-ONLY, NOT CLOSED BY A GREEN SUITE" in page
    assert "B8 §36 item 13 — sign off the ladder thresholds" in page


def test_a_failed_read_is_listed_as_a_failed_read_and_costs_only_itself():
    """One table that would not read does not empty the other four. The headline leads with the
    failure and the sections that did read still show what they found."""
    status = RuntimeStatus(
        observed_at="now",
        programs=3,
        active_hypotheses=1,
        read_errors=("sec_backoff: OperationalError: no such table",),
    )
    page = _lines(status)

    assert "READS THAT FAILED" in page
    assert "✗ sec_backoff: OperationalError: no such table" in page
    assert "programs            3" in page
    assert status.headline.startswith("1 READ(S) FAILED —")
