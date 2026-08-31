"""B8's security package: redaction, coordinated backoff, credential pools, leak guard.

Nothing in here holds a key. The pool holds *handles*; the models hold *fingerprints*;
the leak guard reports *locations*. That split is what makes SEC-01…SEC-11 assertable
rather than aspirational — there is no field to leak from.

**This module re-exports `redaction` and nothing else, and that is a constraint rather than a
preference.** `core/b8_errors.py` imports `from .security.redaction import scrub` at line 26,
before `B8Error` exists — every B8 exception scrubs its own message, so the redactor has to be
available while the error base class is still being defined. That import runs *this* file. If it
re-exported `contracts`, `errors`, `credential_pool`, `leak_guard`, `backoff` or
`security_ledger` — each of which imports `..b8_errors` for `B8Error` — then `import
core.b8_errors` as the first B8 import would fail with `ImportError: cannot import name
'B8Error' from partially initialized module`. The cycle is real, it is load-bearing, and it is
why the reach-for-the-module-path discipline every other B8 stage adopts by choice is enforced
here by the import graph::

    from core.security.credential_pool import choose        # yes
    from core.security.security_ledger import select_key    # yes
    from core.security import select_key                    # ImportError, on purpose

Two tests hold that in place: one asserts the `ImportError`, and one imports `core.b8_errors`
in a fresh subprocess as the very first B8 import, which is the order that would break.

The store seam is `security_ledger.py`, following `tracking_ledger`, `submission_ledger`,
`gate_ledger`, `council_ledger`, `decision_journal`, `sweep_ledger`, `strategy_ledger` and
`sentinel_ledger`: a writer should be visible in an import line.
"""

from .redaction import on_write, safe_row, scrub

__all__ = ["on_write", "safe_row", "scrub"]
