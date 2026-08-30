"""B7 — the simulation engine and multisim (`docs/backend/B7.md`).

Nothing is re-exported. Every module here is imported by its own name, and the reason is
`sdk_gate` and `brainlabs_screen`: §5.8 forbids touching the BrainLabs SDK at import time, and
a package `__init__` that pulled the submodules in for convenience would run whatever
`core.simulation` transitively imports the moment anything in B7 was imported. An
`__all__`-and-re-export module is also the usual way an HTTP library sneaks into a package that
banned one (S-1) — the import graph stays flat and greppable instead.

The layout, and the one rule that decides which file a thing belongs in — **pure or impure**:

Pure (no I/O, no clock, no store; safe to call from a test with no fixtures):
    `contracts` · `determinism` · `status_map` · `classify` · `correlation_ids` · `batch_packer`
    `resource_shrink` · `sdk_gate` · `errors`

Impure, and each one names its seams in its own docstring:
    `sim_store` (the database) · `submission_journal` · `unknown_state` · `multisim_client`
    `parent_poller` · `child_fanout` · `reconciler` · `brainlabs_screen` · `jobs`
    `read_models` (reads only: `SimStore` rows as B2's two DTOs, §16's only two adapters)

`core.evidence` holds the packet side of the same boundary: pure evaluators plus the one
module that calls the gateway for record sets. B3 holds the third side:
`core.quartermaster.b7_boundary` supplies the `SubmissionHandle` and the `PlatformGateway`,
because those are the two objects that must hold a session and build a URL, and both are
things B7 is not allowed to do.

Importing any module here loads no HTTP library, and that is checked rather than assumed:
`contracts` borrows four names from B3 (§13) through a PEP 562 `__getattr__` precisely so that
`import core.simulation.contracts` does not drag `requests` into the interpreter behind them.
"""
