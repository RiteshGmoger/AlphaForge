from types import SimpleNamespace

import pytest

from core.credential_manager import AuthInteractionRequired
from core.quartermaster import Quartermaster, Refusal, Reservation
from core.simulator_tester import SimulationResult, SimulationSettings, SimulatorTester

from tests.test_quartermaster_reservation import config, quartermaster


class Response:
    def __init__(self, status, *, headers=None, data=None, text=""):
        self.status_code = status
        self.headers = headers or {}
        self._data = data or {}
        self.text = text

    def json(self):
        return self._data


class Session:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []
        self.cookies = {"session": "fixture"}

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.error:
            raise self.error
        return self.response


def test_quartermaster_submission_states_and_quota_semantics(tmp_path):
    accepted_session = Session(Response(201, headers={"Location": "https://progress/1", "X-Ratelimit-Remaining": "98"}))
    accepted = Quartermaster(tmp_path / "accepted.db", session=accepted_session, quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = accepted.reserve([config()])
    result = accepted.submit(reservation)
    assert result.state == "SUBMITTED"
    assert accepted.store.row(reservation.key)["state"] == "SUBMITTED"
    assert accepted.capacity().quota_remaining == 98

    rejected = Quartermaster(tmp_path / "rejected.db", session=Session(Response(400)), quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = rejected.reserve([config()])
    result = rejected.submit(reservation)
    assert result.state == "FAILED" and result.quota_cost == 0
    assert rejected.capacity().idle_parents == 6

    unknown = Quartermaster(tmp_path / "unknown.db", session=Session(Response(503)), quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = unknown.reserve([config()])
    result = unknown.submit(reservation)
    assert result.state == "UNKNOWN_EXTERNAL_STATE"
    assert unknown.capacity().idle_parents == 5


def test_crash_and_auth_have_asymmetric_resource_handling(tmp_path):
    crashed = Quartermaster(tmp_path / "crash.db", session=Session(error=TimeoutError("lost response")), quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = crashed.reserve([config()])
    result = crashed.submit(reservation)
    assert result.state == "UNKNOWN_EXTERNAL_STATE"
    assert crashed.store.row(reservation.key)["state"] == "UNKNOWN_EXTERNAL_STATE"

    auth = Quartermaster(tmp_path / "auth.db", session=Session(error=AuthInteractionRequired("https://verify.test")), quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = auth.reserve([config()])
    with pytest.raises(AuthInteractionRequired):
        auth.submit(reservation)
    assert auth.store.row(reservation.key)["state"] == "FAILED"
    assert auth.capacity().idle_parents == 6


def test_simulator_routes_through_injected_quartermaster(tmp_path):
    session = Session(Response(201, headers={"Location": "https://progress/1", "X-Ratelimit-Remaining": "98"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    simulator = SimulatorTester(session, {"USA": SimpleNamespace(universe="TOP3000")}, quartermaster=qm)
    progress = simulator.submit_simulation("rank(close)", "USA", SimulationSettings())
    assert progress == "https://progress/1"
    assert session.calls[0][0:2] == ("POST", "https://api.worldquantbrain.com/simulations")


def test_simulator_refusal_makes_no_http_call(tmp_path):
    session = Session(Response(201, headers={"Location": "unused"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session)
    simulator = SimulatorTester(session, {"USA": SimpleNamespace(universe="TOP3000")}, quartermaster=qm)
    assert simulator.submit_simulation("rank(close)", "USA", SimulationSettings()) is None
    assert session.calls == []


def test_monitor_timeout_marks_reservation_unknown_for_reconcile(tmp_path, monkeypatch):
    session = Session(Response(201, headers={"Location": "https://progress/1", "X-Ratelimit-Remaining": "98"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    simulator = SimulatorTester(session, {"USA": SimpleNamespace(universe="TOP3000")}, quartermaster=qm)
    settings = SimulationSettings(region="USA")
    progress = simulator.submit_simulation("rank(close)", "USA", settings)

    monkeypatch.setattr(
        simulator,
        "_monitor_simulation_unfinalized",
        lambda *args, **kwargs: SimulationResult(
            template="rank(close)",
            region="USA",
            settings=settings,
            success=False,
            error_message="Simulation timeout",
            remote_terminal=False,
        ),
    )
    simulator.monitor_simulation(progress, "rank(close)", "USA", settings)
    row = qm.store.row(simulator._reservation_keys_by_progress_url[progress])
    assert row["state"] == "UNKNOWN_EXTERNAL_STATE"


def test_terminal_monitor_result_without_alpha_releases_slot(tmp_path, monkeypatch):
    session = Session(Response(201, headers={"Location": "https://progress/1", "X-Ratelimit-Remaining": "98"}))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    simulator = SimulatorTester(session, {"USA": SimpleNamespace(universe="TOP3000")}, quartermaster=qm)
    settings = SimulationSettings(region="USA")
    progress = simulator.submit_simulation("rank(close)", "USA", settings)

    monkeypatch.setattr(
        simulator,
        "_monitor_simulation_unfinalized",
        lambda *args, **kwargs: SimulationResult(
            template="rank(close)",
            region="USA",
            settings=settings,
            success=False,
            error_message="remote failed",
            remote_terminal=True,
        ),
    )
    simulator.monitor_simulation(progress, "rank(close)", "USA", settings)
    row = qm.store.row(simulator._reservation_keys_by_progress_url[progress])
    assert row["state"] == "RECONCILED"
    assert qm.capacity().reserved_parents == 0
