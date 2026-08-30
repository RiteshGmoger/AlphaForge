"""B8's security package: redaction, coordinated backoff, credential pools, leak guard.

Nothing in here holds a key. The pool holds *handles*; the models hold *fingerprints*;
the leak guard reports *locations*. That split is what makes SEC-01…SEC-11 assertable
rather than aspirational — there is no field to leak from.
"""

from .redaction import on_write, safe_row, scrub

__all__ = ["on_write", "safe_row", "scrub"]
