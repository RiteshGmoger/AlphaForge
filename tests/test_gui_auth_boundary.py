import pytest

import core.credential_manager as credential_manager


def test_persona_state_is_not_collapsed_into_invalid_credentials(monkeypatch):
    manager = credential_manager.CredentialManager()
    manager.credentials = credential_manager.Credentials("user@example.com", "password")

    def require_persona(*args, **kwargs):
        raise credential_manager.AuthInteractionRequired("https://example.test/persona?inquiry=fixture")

    monkeypatch.setattr(credential_manager, "brain_authenticate", require_persona)
    with pytest.raises(credential_manager.AuthInteractionRequired) as caught:
        manager.validate_credentials()
    assert caught.value.location.endswith("inquiry=fixture")


def test_fixture_launcher_mode_is_explicit_and_credential_free():
    source = (credential_manager.Path(__file__).parents[1] / "gui" / "run_gui.py").read_text(encoding="utf-8")
    assert '"--fixture"' in source and "fixture_mode" in source


def test_persona_confirmation_reuses_the_original_session_and_inquiry():
    class Response:
        def __init__(self, status, payload=None):
            self.status_code = status
            self._payload = payload or {}
            self.headers = {}
            self.text = ""
            self.url = "https://api.worldquantbrain.com/authentication"

        def json(self):
            return self._payload

    class Session:
        def __init__(self):
            self.auth = None
            self.posts = []
            self.gets = []

        def post(self, url, **kwargs):
            self.posts.append((url, kwargs))
            if url.endswith("/authentication"):
                return Response(401, {"inquiry": "inq_fixture"})
            return Response(201)

        def get(self, url, **kwargs):
            self.gets.append((url, kwargs))
            return Response(200)

    session = Session()
    with pytest.raises(credential_manager.AuthInteractionRequired) as caught:
        credential_manager.brain_authenticate(session, "user@example.com", "password")
    challenge = caught.value
    assert challenge.location == "https://api.worldquantbrain.com/authentication/persona?inquiry=inq_fixture"
    assert credential_manager.complete_brain_authentication(session, challenge)
    assert [url for url, _ in session.posts] == [
        "https://api.worldquantbrain.com/authentication",
        "https://api.worldquantbrain.com/authentication/persona",
    ]
    assert session.posts[-1][1]["json"] == {"inquiry": "inq_fixture"}
