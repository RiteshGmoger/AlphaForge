"""Test-suite guardrails.

Provider credentials are removed from the environment for every test. Without
this, a test that "unconfigures" one gateway can silently fall through to
another configured link in the model chain and make a real network call --
which is both slow and a false pass. Tests that need a provider inject an
explicit stub or pass an explicit key.
"""

from __future__ import annotations

import pytest

_PROVIDER_ENV_PREFIXES = ("DEEPSEEK_", "CLAUDE_GATEWAY_", "OLLAMA_")


@pytest.fixture(autouse=True)
def isolate_provider_credentials(monkeypatch):
    """Strip provider credentials so no test can reach a live gateway."""
    for name in [
        key
        for key in list(__import__("os").environ)
        if key.startswith(_PROVIDER_ENV_PREFIXES)
    ]:
        monkeypatch.delenv(name, raising=False)
    # Point the loader at a path that cannot exist, so core.provider_config
    # does not re-populate the variables from the repository .env file.
    monkeypatch.setenv("ALPHAFORGE_ENV_FILE", "/nonexistent/alphaforge-test.env")
