"""B3 §12 criteria that the focused Quartermaster suites do not already cover.

Every test here uses a stubbed session (B3 §14). Nothing reaches WorldQuant.
"""

import json
import sqlite3
import subprocess
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.compliance.backoff import CoordinatedBackoff
from core.contracts.dtos import QuartermasterDTO
from core.quartermaster import (
    HumanReviewRequired,
    Quartermaster,
    Reconciler,
    Reservation,
    batch_hash,
    post_body,
    request_digest,
)
from core.scheduling.slot_budget_negotiator import SimulationCandidate, SlotBudgetNegotiator
from core.simulation_counter import SimulationCounter
from core.simulator_tester import SimulationSettings, SimulatorTester
from core.slot_manager import SlotManager

from tests.test_quartermaster_integration import Response, Session
from tests.test_quartermaster_reservation import config, quartermaster

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKOFF_KEY = "worldquant-simulations"
QUOTA = {"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"}


# --------------------------------------------------------------------------- #
# §12.7 the transaction really is BEGIN IMMEDIATE
# --------------------------------------------------------------------------- #

def test_reserve_transaction_takes_an_immediate_write_lock(tmp_path):
    """A DEFERRED begin acquires nothing until its first write; IMMEDIATE locks now."""
    qm = quartermaster(tmp_path)
    with qm.store.transaction():
        competitor = sqlite3.connect(qm.store.db_path, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                competitor.execute("BEGIN IMMEDIATE")
        finally:
            competitor.close()


# --------------------------------------------------------------------------- #
# §12.9 two processes, one DB file
# --------------------------------------------------------------------------- #

_CHILD_RESERVE = """
import json, sys
sys.path.insert(0, {root!r})
from core.quartermaster import Quartermaster, Reservation

qm = Quartermaster(
    sys.argv[1],
    project_parent_ceiling=2,
    safety_floor=0,
    quota_headers={{"X-Ratelimit-Limit": "5000", "X-Ratelimit-Remaining": "500"}},
)
result = qm.reserve([{{
    "type": "REGULAR",
    "settings": {{"region": "USA", "universe": "TOP3000", "delay": 1,
                 "language": "FASTEXPR", "decay": 0}},
    "regular": "rank(field_" + sys.argv[2] + ")",
}}])
print("RESULT " + json.dumps({{
    "granted": isinstance(result, Reservation),
    "slots": list(result.slot_ids) if isinstance(result, Reservation) else [],
}}))
"""


def test_two_processes_against_one_db_never_double_book(tmp_path):
    """§12.9 — the processes share no memory, so only SQLite can coordinate them."""
    db_path = str(tmp_path / "qm.db")
    script = _CHILD_RESERVE.format(root=str(REPO_ROOT))
    runs = [
        subprocess.run(
            [sys.executable, "-c", script, db_path, str(index)],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=180,
        )
        for index in range(5)
    ]
    for run in runs:
        assert run.returncode == 0, run.stderr
    results = [
        json.loads(line[len("RESULT "):])
        for run in runs
        for line in run.stdout.splitlines()
        if line.startswith("RESULT ")
    ]
    assert len(results) == 5
    granted = [item["slots"] for item in results if item["granted"]]
    assert len(granted) == 2, "the parent ceiling held across the process boundary"
    claimed = [slot for slots in granted for slot in slots]
    assert len(claimed) == len(set(claimed)), "no slot was handed out twice"


# --------------------------------------------------------------------------- #
# §12.14 the header is authoritative
# --------------------------------------------------------------------------- #

def test_a_header_observation_overrides_the_local_estimate(tmp_path):
    """The header sets the base; local state may only subtract cost we are holding."""
    qm = quartermaster(tmp_path, remaining=100)
    reserved = qm.reserve([config(index) for index in range(3)])
    assert isinstance(reserved, Reservation) and reserved.cost == 3
    assert qm.capacity().quota_remaining == 97

    # A smaller header wins even though nothing local changed.
    qm.observe_headers({"X-Ratelimit-Limit": "5000", "X-Ratelimit-Remaining": "40"})
    assert qm.capacity().quota_remaining == 37

    # And so does a larger one: we never keep a monotonic local guess.
    qm.observe_headers({"X-Ratelimit-Limit": "5000", "X-Ratelimit-Remaining": "500"})
    assert qm.capacity().quota_remaining == 497


def test_quota_spend_survives_terminal_reconcile_without_new_header(tmp_path):
    """Accepted spend stays deducted until a newer header observation arrives."""
    session = Session(Response(201, headers={"Location": "https://progress/no-header"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers=QUOTA)
    reserved = qm.reserve([config(42)])
    assert qm.submit(reserved).state == "SUBMITTED"
    assert qm.capacity().quota_remaining == 99

    qm.record_simulation_result(reserved.key, alpha_ids=("alpha-42",), simulation_ids=("sim-42",))
    assert qm.capacity().quota_remaining == 99


def test_reserved_parents_reflects_real_slot_state(tmp_path):
    """`reserved_parents` is counted from qm_slots, never reported as a flat zero."""
    qm = quartermaster(tmp_path)
    assert qm.capacity().reserved_parents == 0
    reserved = qm.reserve([config(1)])
    snapshot = qm.capacity()
    assert snapshot.reserved_parents == 1
    assert snapshot.active_parents == 0
    assert snapshot.idle_parents == snapshot.parent_limit - 1
    qm.release(reserved.key, reason="test")
    assert qm.capacity().reserved_parents == 0


# --------------------------------------------------------------------------- #
# §4 request_digest is the digest of the exact POST body
# --------------------------------------------------------------------------- #

def test_request_digest_describes_the_wire_body_not_the_batch(tmp_path):
    """§4 — the digest must carry information the reservation key does not."""
    single = [config(1)]
    assert post_body(single) == single[0]
    assert request_digest(single) != batch_hash(single)

    multi = [config(1), config(2)]
    assert post_body(multi) == multi
    assert request_digest(multi) == batch_hash(multi)

    qm = quartermaster(tmp_path)
    reserved = qm.reserve(single)
    row = qm.store.row(reserved.key)
    assert row["request_digest"] == request_digest(single)
    assert row["request_digest"] != row["key"]


def test_the_submitted_body_is_the_body_the_digest_described(tmp_path):
    """The digest and the wire body come from one helper, so they cannot drift."""
    session = Session(Response(201, headers={"Location": "https://progress/1"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers=QUOTA)
    payload = [config(7)]
    reserved = qm.reserve(payload)
    assert qm.submit(reserved).state == "SUBMITTED"
    method, url, kwargs = session.calls[0]
    assert method == "POST" and url.endswith("/simulations")
    assert kwargs["json"] == post_body(payload)
    assert request_digest([kwargs["json"]]) == reserved.request_digest


# --------------------------------------------------------------------------- #
# §8 universe concurrency narrows slot availability without probing
# --------------------------------------------------------------------------- #

def test_idle_slot_selection_respects_the_universe_cap(tmp_path):
    """An observed cap narrows the idle set; an UNKNOWN cap narrows nothing."""
    qm = quartermaster(tmp_path, parents=6)
    qm.universe_limits.observed_caps["TOP3000"] = 2
    assert isinstance(qm.reserve([config(1)]), Reservation)
    assert isinstance(qm.reserve([config(2)]), Reservation)
    refused = qm.reserve([config(3)])
    assert refused.code == "NO_CAPACITY"

    # A different universe is unaffected: the cap is per universe, not global.
    assert isinstance(qm.reserve([config(4, universe="TOP1000")]), Reservation)

    # MINVOL1M's real cap is unknown, so only the project ceiling applies and the
    # idle set is returned untruncated.
    with qm.store.transaction() as connection:
        unknown = qm.store.idle_slots(connection, universe="MINVOL1M", universe_cap=None)
        every_idle = [
            int(row["slot_id"])
            for row in connection.execute("SELECT slot_id FROM qm_slots WHERE state='IDLE'").fetchall()
        ]
    assert unknown == sorted(every_idle) and len(unknown) == qm.max_parents - 3


# --------------------------------------------------------------------------- #
# §12.25 Retry-After is honoured when polling
# --------------------------------------------------------------------------- #

class ThrottledSession:
    """Answers every poll with 429 + Retry-After, the way a rate-limited API does."""

    def __init__(self, seconds="30"):
        self.calls = []
        self.seconds = seconds
        self.cookies = {"session": "fixture"}

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        return Response(429, headers={"Retry-After": self.seconds})


class FirstCall429Then200Session:
    def __init__(self):
        self.calls = []
        self.cookies = {"session": "fixture"}

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        if len(self.calls) == 1:
            return Response(429, headers={"Retry-After": "30"})
        return Response(200, headers={})


def test_progress_polling_honours_retry_after(tmp_path):
    """A Retry-After defers the next pass instead of hammering the endpoint."""
    CoordinatedBackoff.clear_all()
    try:
        session = ThrottledSession()
        qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers=QUOTA)
        reservation = qm.reserve([config()])
        qm.store.update(
            reservation.key, state="UNKNOWN_EXTERNAL_STATE",
            progress_url="https://progress/throttled",
        )

        first_pass = Reconciler(qm)
        first = first_pass.run(raise_on_human_review=False)
        assert first.held == 1
        assert first_pass.deferred_by_retry_after["https://progress/throttled"] == 30.0
        assert CoordinatedBackoff().blocked_until(BACKOFF_KEY) is not None

        # Second pass: still blocked, so it must not poll again.
        second = Reconciler(qm).run(raise_on_human_review=False)
        assert second.held == 1
        assert any(item["reason"] == "RETRY_AFTER_DEFERRED" for item in second.details)
        assert len(session.calls) == 1
        assert {method for method, _ in session.calls} == {"GET"}
        assert qm.store.row(reservation.key)["state"] == "UNKNOWN_EXTERNAL_STATE"
    finally:
        CoordinatedBackoff.clear_all()


def test_retry_after_from_one_row_throttles_other_rows_in_same_pass(tmp_path):
    """A newly observed Retry-After must apply immediately, not next reconcile pass."""
    CoordinatedBackoff.clear_all()
    try:
        session = FirstCall429Then200Session()
        qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers=QUOTA)
        first = qm.reserve([config(101)])
        second = qm.reserve([config(102)])
        qm.store.update(first.key, state="UNKNOWN_EXTERNAL_STATE", progress_url="https://progress/one")
        qm.store.update(second.key, state="UNKNOWN_EXTERNAL_STATE", progress_url="https://progress/two")

        report = Reconciler(qm).run(raise_on_human_review=False)
        assert report.held == 2
        assert len(session.calls) == 1
        reasons = [item["reason"] for item in report.details]
        assert reasons.count("RETRY_AFTER_DEFERRED") == 2
    finally:
        CoordinatedBackoff.clear_all()


# --------------------------------------------------------------------------- #
# §12.28 a crash mid-submit leaves a recoverable row
# --------------------------------------------------------------------------- #

class DyingSession:
    """Dies the way a killed process does — not with an exception submit() handles."""

    def __init__(self):
        self.calls = []
        self.cookies = {"session": "fixture"}

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        raise KeyboardInterrupt("process killed mid-POST")


def test_a_crash_mid_submit_leaves_a_recoverable_row(tmp_path):
    """The identity is durable before the POST, and recovery never resubmits."""
    CoordinatedBackoff.clear_all()
    try:
        dying = DyingSession()
        db_path = tmp_path / "qm.db"
        qm = Quartermaster(db_path, session=dying, quota_headers=QUOTA)
        reservation = qm.reserve([config()])
        with pytest.raises(KeyboardInterrupt):
            qm.submit(reservation)

        row = qm.store.row(reservation.key)
        assert row["state"] == "SUBMITTING"
        assert row["request_digest"] == reservation.request_digest
        assert row["payload_json"], "the exact request survives for comparison"
        assert [method for method, _ in dying.calls] == ["POST"]

        # A fresh process reopens the same file, ages out the row, and escalates.
        survivor = Session(Response(200))
        reopened = Quartermaster(db_path, session=survivor, quota_headers=QUOTA)
        reopened.store.update(
            reservation.key,
            created_at=(datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(),
        )
        with pytest.raises(HumanReviewRequired) as raised:
            reopened.reconcile()
        assert raised.value.keys == (reservation.key,)
        assert reopened.store.row(reservation.key)["state"] == "UNKNOWN_EXTERNAL_STATE"
        assert survivor.calls == [], "recovery issued no request at all"

        # Resources stay held: an ambiguous row may not free a slot or quota.
        assert reopened.capacity().reserved_parents == 1
        with pytest.raises(ValueError):
            reopened.release(reservation.key, reason="cannot be forced")
    finally:
        CoordinatedBackoff.clear_all()


# --------------------------------------------------------------------------- #
# §12.36-39 the compatibility seams
# --------------------------------------------------------------------------- #

def test_submit_simulation_refuses_without_a_reservation(tmp_path):
    """§12.36 — an unobserved quota refuses, and no POST is attempted."""
    session = Session(Response(201, headers={"Location": "https://progress/never"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session)
    assert qm.reserve([config()]).code == "QUOTA_UNKNOWN"
    tester = SimulatorTester(
        session, {"USA": SimpleNamespace(universe="TOP3000")}, quartermaster=qm
    )
    assert tester.submit_simulation(
        template="rank(close)", region="USA", settings=SimulationSettings(region="USA")
    ) is None
    assert [call for call in session.calls if call[0] == "POST"] == []


def test_slot_manager_public_api_reads_database_state(tmp_path):
    """§12.37 — the same method names, with qm_slots as the source of truth."""
    session = Session(Response(201, headers={"Location": "https://progress/1"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers=QUOTA)
    manager = SlotManager(max_slots=8, quartermaster=qm)

    assert manager.get_slots_required("GLB") == 1, "the GLB=2 heuristic is gone"
    assert manager.get_active_slots_count() == 0
    baseline_idle = manager.get_available_slots_count()

    reserved = qm.reserve([config(1)])
    assert manager.get_available_slots_count() == baseline_idle - 1
    assert qm.submit(reserved).state == "SUBMITTED"
    assert manager.get_active_slots_count() == 1

    available = manager.find_available_slots(1)
    assert available and reserved.slot_ids[0] not in available
    assert isinstance(manager.get_all_slots_status()[0], type(manager.slots[0]))


def test_simulation_counter_public_api_reads_quartermaster_state(tmp_path):
    """§12.38 — the counter became a view; it can no longer burn quota by itself."""
    qm = quartermaster(tmp_path, remaining=100)
    counter = SimulationCounter(db_path=str(tmp_path / "counter.db"), quartermaster=qm)
    assert counter.can_simulate() is True
    status = counter.get_status()
    assert status["remaining"] == 100 and status["quota_source"].startswith("x-ratelimit")

    reserved = qm.reserve([config(index) for index in range(4)])
    assert isinstance(reserved, Reservation)
    assert counter.get_status()["remaining"] == 96

    floored = SimulationCounter(
        db_path=str(tmp_path / "floored.db"),
        quartermaster=quartermaster(tmp_path / "low", remaining=10),
    )
    assert floored.can_simulate() is False


def test_existing_gui_callers_function_unchanged(tmp_path):
    """§12.39 — the scheduler still consumes SlotManager + SimulationCounter."""
    qm = quartermaster(tmp_path, remaining=100)
    negotiator = SlotBudgetNegotiator(
        SlotManager(max_slots=8, quartermaster=qm),
        SimulationCounter(db_path=str(tmp_path / "counter.db"), quartermaster=qm),
    )
    candidates = [
        SimulationCandidate(f"cand-{index}", f"rank(field_{index})", "USA", priority=float(index))
        for index in range(4)
    ]
    result = negotiator.schedule(candidates)
    assert result.daily_remaining == 100
    assert result.capacity_slots == qm.capacity().idle_parents
    assert len(result.scheduled) == min(len(candidates), result.capacity_requests)
    assert [c.candidate_id for c in result.scheduled][0] == "cand-3"


# --------------------------------------------------------------------------- #
# §12.41 the read model comes from real state
# --------------------------------------------------------------------------- #

def test_quartermaster_dto_is_populated_from_real_state(tmp_path):
    """§12.41 — the DTO is real data, so it carries no MOCK marker."""
    session = Session(Response(201, headers={"Location": "https://progress/1"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers=QUOTA)
    submitted = qm.reserve([config(1)])
    assert qm.submit(submitted).state == "SUBMITTED"
    ambiguous = qm.reserve([config(2)])
    qm.store.update(ambiguous.key, state="UNKNOWN_EXTERNAL_STATE")

    dto = qm.quartermaster_dto()
    assert isinstance(dto, QuartermasterDTO)
    assert dto.mock_marker == "" and QuartermasterDTO.MOCK_MARKER not in json.dumps(dto.to_json_dict())
    assert dto.active_parents == 1 and dto.reserved_parents == 1
    assert dto.platform_capacity["max_parents"] == qm.max_parents
    assert dto.project_capacity["parent_ceiling"] == qm.project_parent_ceiling
    assert dto.rate_limit_headers["X-Ratelimit-Limit"] == 100
    assert dto.safety_floor == qm.capacity_ledger.safety_floor
    keys = {item["reservation_id"] for item in dto.reservations}
    assert keys == {submitted.key, ambiguous.key}
    assert [item["reservation_id"] for item in dto.reconciliation_items] == [ambiguous.key]
    constraints = {item["universe"]: item["concurrency_cap"] for item in dto.universe_constraints}
    assert constraints["MINVOL1M"] == "UNKNOWN", "an unknown cap is never rendered as a number"
    assert {item["bucket"] for item in dto.submission_buckets} >= {"alphas_per_day"}


def test_quartermaster_dto_reports_unknown_quota_as_unknown(tmp_path):
    """An unobserved header must never be rendered as a number in the read model."""
    dto = Quartermaster(tmp_path / "qm.db").quartermaster_dto()
    assert dto.rate_limit_headers["X-Ratelimit-Remaining"] == "UNKNOWN"
    assert dto.simulation_quota["remaining"] == "UNKNOWN"


def test_record_simulation_result_is_atomic_on_failure(tmp_path, monkeypatch):
    """Partial completion writes must roll back together on any exception."""
    qm = quartermaster(tmp_path, remaining=100)
    reservation = qm.reserve([config(901)])

    def _explode(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(qm.store, "release_resources", _explode)
    with pytest.raises(RuntimeError, match="boom"):
        qm.record_simulation_result(
            reservation.key,
            alpha_ids=("alpha-901",),
            simulation_ids=("sim-901",),
        )

    row = qm.store.row(reservation.key)
    assert row is not None and row["state"] == "RESERVED"
    connection = qm.store._connect()
    try:
        cache = connection.execute(
            "SELECT pending,alpha_id,simulation_id FROM qm_simulation_hash_cache WHERE reservation_key=?",
            (reservation.key,),
        ).fetchone()
    finally:
        connection.close()
    assert cache is not None
    assert cache["pending"] == 1
    assert cache["alpha_id"] is None and cache["simulation_id"] is None


# --------------------------------------------------------------------------- #
# §15 compliance and security
# --------------------------------------------------------------------------- #

SECRET = "s3cr3t-worldquant-password"


class LeakySession:
    """Carries a credential the way a real authenticated session does."""

    def __init__(self, response):
        self.response = response
        self.calls = []
        self.cookies = {"t": SECRET}
        self.auth = ("analyst@example.com", SECRET)

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.response


def _database_text(qm):
    connection = qm.store._connect()
    try:
        tables = [
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'qm_%'"
            ).fetchall()
        ]
        return "\n".join(
            str(tuple(row))
            for table in tables
            for row in connection.execute(f"SELECT * FROM {table}").fetchall()
        )
    finally:
        connection.close()


def test_a_forced_failure_leaks_no_credential(tmp_path):
    """§15 / invariant I7 — not in a row, an error, a repr, or a traceback."""
    session = LeakySession(Response(400, text=f"rejected for {SECRET}"))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers=QUOTA)
    reserved = qm.reserve([config()])
    result = qm.submit(reserved)
    assert result.error_code == "PRE_ACCEPTANCE_FAILURE" and result.quota_cost == 0

    assert SECRET not in repr(result)
    assert SECRET not in _database_text(qm)

    biometric = LeakySession(Response(401, headers={"Location": "https://brain/biometric"}))
    locked = Quartermaster(tmp_path / "auth.db", session=biometric, quota_headers=QUOTA)
    pending = locked.reserve([config(5)])
    try:
        locked.submit(pending)
    except Exception as exc:  # AuthInteractionRequired
        rendered = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    else:  # pragma: no cover - the 401 path must raise
        pytest.fail("a biometric 401 must raise AuthInteractionRequired")
    assert SECRET not in rendered
    assert SECRET not in _database_text(locked)
    assert locked.store.row(pending.key)["state"] == "FAILED", "auth refusal consumes nothing"
    assert locked.capacity().reserved_parents == 0


def test_the_reconciler_cannot_be_used_to_resubmit(tmp_path):
    """§12.24 — the guard is structural, not a convention."""
    from core.quartermaster import ResubmissionAttempted

    qm = Quartermaster(tmp_path / "qm.db", session=Session(Response(200)), quota_headers=QUOTA)
    with pytest.raises(ResubmissionAttempted):
        Reconciler(qm).submit(qm.reserve([config()]))






