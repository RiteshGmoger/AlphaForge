import logging

import pytest

from core.worldquant.permissions import (
    assert_multi_simulation, check_multi_simulation_at_startup, fetch, has_multi_simulation,
)


class Response:
    status_code = 200
    def json(self):
        return {"user": {"id": "u"}, "token": {"expiry": 120}, "permissions": ["MULTI_SIMULATION"]}


class Session:
    def __init__(self): self.calls = []
    def get(self, url): self.calls.append(url); return Response()


def test_permission_fetch_uses_only_authentication_and_passes_when_present():
    session = Session()
    permissions = fetch(session)
    assert session.calls == ["https://api.worldquantbrain.com/authentication"]
    assert has_multi_simulation(permissions)
    assert_multi_simulation(permissions)


def test_absent_multisim_permission_raises_actionable_error():
    with pytest.raises(PermissionError, match="single-simulation"):
        assert_multi_simulation([])


class _DegradedSession:
    def get(self, url):
        class R:
            status_code = 200
            @staticmethod
            def json(): return {"permissions": ["ALPHA_VIEW"]}
        return R()


def test_startup_check_degrades_loudly_instead_of_silently(caplog):
    with caplog.at_level(logging.WARNING):
        permissions = check_multi_simulation_at_startup(_DegradedSession())
    assert not has_multi_simulation(permissions)
    assert "DEGRADED" in caplog.text and "MULTI_SIMULATION" in caplog.text


def test_startup_check_never_breaks_authentication_when_the_read_fails(caplog):
    class Broken:
        def get(self, url): raise RuntimeError("network down")
    with caplog.at_level(logging.WARNING):
        assert check_multi_simulation_at_startup(Broken()) is None
    assert "UNKNOWN" in caplog.text
