"""Root-level guardrail for the environment-declared model chain.

`tests/conftest.py` strips three fixed credential prefixes — `DEEPSEEK_`, `CLAUDE_GATEWAY_`,
`OLLAMA_` — and states the reason: a test that "unconfigures" one gateway must not silently fall
through to another configured link and make a real network call. That reasoning is right and this
file exists because the list cannot stay fixed.

`core.model_chain.CHAIN_ENV` lets an operator declare their gateways in `.env`, so the variables
holding credentials are whatever those names imply: `JUSTWORKER_API_KEY`, `AGENTROUTER_API_KEY_3`,
whatever the next site is called. A hard-coded prefix tuple structurally cannot cover them. So the
set is *asked for* — `chain_env_names()` returns exactly the variables the resolver would read —
and only those are removed. Deleting everything sharing a prefix would be worse than not trying:
a link named `path` would take `PATH` with it.

This sits at the rootdir rather than in `tests/` so that the guard for a `core/` mechanism lives
beside the code whose environment it is about, and so the sibling fixture keeps its own scope.
Both are autouse; between them, no test can reach a live, billed gateway by inheriting a shell.
"""

from __future__ import annotations

import os

import pytest

from core.model_chain import chain_env_names


@pytest.fixture(autouse=True)
def isolate_declared_chain(monkeypatch):
    """Remove the declared chain and every credential it names, for the duration of one test."""
    for name in chain_env_names(os.environ):
        monkeypatch.delenv(name, raising=False)
