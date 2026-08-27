from pathlib import Path
from types import SimpleNamespace

import pytest

from core.credential_manager import AuthInteractionRequired, brain_authenticate
from core.simulation_counter import SimulationCounter
from core.simulator_tester import SimulationSettings, SimulatorTester
from core.template_generator import TemplateGenerator
from core.worldquant.quota_model import SimulationQuotaModel
from core.worldquant.rate_limit import RateLimitStore


class Response:
    def __init__(self, status, *, headers=None, payload=None):
        self.status_code = status
        self.headers = headers or {}
        self._payload = payload or {}
        self.text = "auth response"
        self.url = "https://api.worldquantbrain.com/authentication"
    def json(self): return self._payload


class Session:
    def __init__(self, response):
        self.response = response
        self.calls = 0
        self.cookies = {"session": "fixture"}
        self.auth = None
    def post(self, *args, **kwargs): self.calls += 1; return self.response


def test_biometric_401_raises_distinct_state_without_retry():
    session = Session(Response(401, headers={"Location": "https://verify.test"}))
    with pytest.raises(AuthInteractionRequired, match="human biometric"):
        brain_authenticate(session, "user", "password")
    assert session.calls == 1


def test_plain_401_remains_ordinary_auth_failure():
    session = Session(Response(401, payload={"detail": "invalid"}))
    assert brain_authenticate(session, "user", "password") is False
    assert session.calls == 1


def test_simulator_captures_headers_and_propagates_biometric_state():
    store = RateLimitStore()
    response = Response(401, headers={"Location": "https://verify.test", "X-Ratelimit-Remaining": "77"})
    session = Session(response)
    tester = SimulatorTester(session, {"USA": SimpleNamespace(universe="TOP3000")}, rate_limit_store=store)
    with pytest.raises(AuthInteractionRequired):
        tester.submit_simulation("rank(close)", "USA", SimulationSettings())
    assert store.latest.remaining == 77
    assert session.calls == 1


def test_shared_request_wrapper_does_not_retry_biometric_401():
    session = Session(Response(401, headers={"Location": "https://verify.test"}))
    generator = TemplateGenerator.__new__(TemplateGenerator)
    generator.sess = session
    generator.setup_auth = lambda: pytest.fail("biometric 401 must not reauthenticate")
    with pytest.raises(AuthInteractionRequired):
        generator.make_api_request("POST", "https://api.worldquantbrain.com/simulations")
    assert session.calls == 1


def test_counter_api_is_stable_and_unknown_is_not_synthesised(tmp_path):
    counter = SimulationCounter(str(tmp_path / "counter.db"))
    assert callable(counter.increment_count) and callable(counter.can_simulate) and callable(counter.get_status)
    status = counter.get_status()
    assert status["limit"] is None and status["remaining"] is None
    assert counter.can_simulate() is False
    counter.observe_headers({"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "5", "X-Ratelimit-Reset": "10"})
    assert counter.get_status()["remaining"] == 5


def test_counter_sees_headers_captured_by_the_response_handlers(tmp_path):
    """The capture path must actually reach the quota the counter reports.

    `SimulatorTester` and `make_api_request()` capture into the process-wide store,
    so a counter that only listens to its own `observe_headers()` would stay UNKNOWN
    forever and `can_simulate()` would never return True in production.
    """
    store = RateLimitStore()
    counter = SimulationCounter(str(tmp_path / "counter.db"),
                                quota_model=SimulationQuotaModel(store=store))
    assert counter.can_simulate() is False
    tester = SimulatorTester(Session(Response(201)), {"USA": SimpleNamespace(universe="TOP3000")},
                             rate_limit_store=store)
    tester._capture_response(Response(201, headers={
        "X-Ratelimit-Limit": "5000", "X-Ratelimit-Remaining": "4999", "X-Ratelimit-Reset": "36652",
    }))
    assert counter.get_status()["remaining"] == 4999
    assert counter.can_simulate() is True


def test_mining_loop_does_not_compare_unknown_quota_to_a_number():
    """`remaining` is None until observed; the legacy loop must not raise on it."""
    source = (Path(__file__).parents[1] / "core/mining/mining_coordinator.py").read_text(encoding="utf-8")
    assert "if remaining is None or remaining <= 0:" in source
