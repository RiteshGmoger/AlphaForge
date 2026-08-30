"""B8's bounded sweep: enumeration, authorisation, and the caps that bound both.

§8.2 says G1's `THIN_EVIDENCE` is "the one place in B8 where 'we don't know' produces *more
work* rather than a stop", and this package is that work. Which makes the caps in
:mod:`core.sweep.limits` the load-bearing part: an unbounded response to uncertainty is how a
research programme overfits itself, and `2.md:3491` prohibits it rather than discouraging it.

The limits are exported here first and separately because the durable store's cap triggers are
generated from them, so the database and the enumerator cannot disagree about what twelve
means.

Two shapes to keep in view while reading the rest:

- **The model names a dimension; code enumerates the variants.** `enumerate_variants` takes a
  dimension *name* and there is no parameter through which values can be supplied — so §32 case
  167 is a claim about the signature rather than about behaviour. The values come from the frozen
  preregistration, because the only value vocabulary any B8 document transcribes is `2.md:3481`'s
  canonical lookbacks and inventing the rest would be fabricating platform facts.
- **`sweep_ledger` is not re-exported**, the same omission `core/council` makes about
  `council_ledger` and `core/judges` about `decision_journal`. It is the only module here that
  writes, and a caller that persists a sweep names it in its own import line where a reviewer sees
  it. `from ..sweep import record_round` would put a writer one autocomplete away from the caps.

Everything re-exported below is pure: no clock, no store, no provider, no randomness. §3.2's
"importable with the model chain poisoned out of `sys.modules`" holds for the whole surface.
"""

from __future__ import annotations

from .authorisation import (
    authorise_round,
    authorise_variants,
    counts_from_rows,
    headroom,
    refuse_a_machine_signing_as_a_human,
)
from .contracts import (
    AUTHORISATION_KINDS,
    CONFIG_FIELD_FOR,
    DIMENSION_NAMES,
    EXPRESSION_DIMENSIONS,
    NEVER_SWEEPABLE,
    SETTINGS_DIMENSIONS,
    AuthorisationKind,
    Dimension,
    RoundAuthorisation,
    SweepCounts,
    Variant,
    VariantSet,
)
from .enumerator import (
    CANONICAL_LOOKBACKS,
    DAY_COUNT_DIMENSIONS,
    GRID_KEYS,
    LOOKBACK_CITATION,
    base_config,
    declared_values,
    enumerate_sweep,
    enumerate_variants,
    normalise,
    sweepable,
)
from .errors import (
    DimensionNotSweepable,
    PreregistrationNotFrozen,
    ReauthorisationRequired,
    SweepError,
    SweepGridCollapsed,
    SweepVocabularyUnknown,
    VariantsNotProposable,
)
from .limits import (
    CANDIDATES_PER_VERSION,
    CAP_CITATION,
    ROUNDS_WITHOUT_REAUTH,
    SWEEP_CAPS,
    VARIANTS_PER_ROUND,
)

__all__ = [
    "AUTHORISATION_KINDS",
    "CANDIDATES_PER_VERSION",
    "CANONICAL_LOOKBACKS",
    "CAP_CITATION",
    "CONFIG_FIELD_FOR",
    "DAY_COUNT_DIMENSIONS",
    "DIMENSION_NAMES",
    "EXPRESSION_DIMENSIONS",
    "GRID_KEYS",
    "LOOKBACK_CITATION",
    "NEVER_SWEEPABLE",
    "ROUNDS_WITHOUT_REAUTH",
    "SETTINGS_DIMENSIONS",
    "SWEEP_CAPS",
    "VARIANTS_PER_ROUND",
    "AuthorisationKind",
    "Dimension",
    "DimensionNotSweepable",
    "PreregistrationNotFrozen",
    "ReauthorisationRequired",
    "RoundAuthorisation",
    "SweepCounts",
    "SweepError",
    "SweepGridCollapsed",
    "SweepVocabularyUnknown",
    "Variant",
    "VariantSet",
    "VariantsNotProposable",
    "authorise_round",
    "authorise_variants",
    "base_config",
    "counts_from_rows",
    "declared_values",
    "enumerate_sweep",
    "enumerate_variants",
    "headroom",
    "normalise",
    "refuse_a_machine_signing_as_a_human",
    "sweepable",
]
