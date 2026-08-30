"""B8's bounded sweep: enumeration, authorisation, and the caps that bound both.

§8.2 says G1's `THIN_EVIDENCE` is "the one place in B8 where 'we don't know' produces *more
work* rather than a stop", and this package is that work. Which makes the caps in
:mod:`core.sweep.limits` the load-bearing part: an unbounded response to uncertainty is how a
research programme overfits itself, and `2.md:3491` prohibits it rather than discouraging it.

The limits are exported here first and separately because the durable store's cap triggers are
generated from them, so the database and the enumerator cannot disagree about what twelve
means.
"""

from __future__ import annotations

from .limits import (
    CANDIDATES_PER_VERSION,
    CAP_CITATION,
    ROUNDS_WITHOUT_REAUTH,
    SWEEP_CAPS,
    VARIANTS_PER_ROUND,
)

__all__ = [
    "CANDIDATES_PER_VERSION",
    "CAP_CITATION",
    "ROUNDS_WITHOUT_REAUTH",
    "SWEEP_CAPS",
    "VARIANTS_PER_ROUND",
]
