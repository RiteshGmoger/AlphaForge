"""§6's sweep data models: a dimension, a variant, a round authorisation, and derived counts.

Four frozen dataclasses and two enums, and the type choices are the design:

- **`Dimension` is an enum and the values are strings the platform uses.** A `str` parameter would
  accept `"decy"` and enumerate nothing; an enum makes the typo a refusal at the boundary.
- **`Variant` carries a whole `SimulationConfig`, not a diff.** A diff has to be applied by
  somebody, and the somebody is where the base config quietly drifts between what was authorised
  and what was simulated. The config B7 posts *is* the variant.
- **`RoundAuthorisation` has no `granted_variants` list.** It authorises a *count*; the variants
  come from the enumerator, and a structure that carried both would let an authorisation for eight
  travel with twelve variants attached.
- **`SweepCounts` is derived, never stored.** §7.1: "counts are derived from rows, never from a
  stored counter". A counter survives a crash at the wrong value; rows do not lie.

Pure: no clock, no store, no provider, no randomness. Timestamps arrive as arguments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

from ..b8_hash import digest
from ..simulation.contracts import SimulationConfig
from .errors import SweepGridCollapsed
from .limits import (
    CANDIDATES_PER_VERSION,
    CAP_CITATION,
    ROUNDS_WITHOUT_REAUTH,
    VARIANTS_PER_ROUND,
)

__all__ = [
    "AUTHORISATION_KINDS",
    "CONFIG_FIELD_FOR",
    "DIMENSION_NAMES",
    "EXPRESSION_DIMENSIONS",
    "NEVER_SWEEPABLE",
    "SETTINGS_DIMENSIONS",
    "AuthorisationKind",
    "Dimension",
    "RoundAuthorisation",
    "SweepCounts",
    "Variant",
    "VariantSet",
]


class Dimension(str, Enum):
    """The eight sweepable dimensions of `B8.md` §6, spelled as the platform spells them.

    `LIQUIDITY_FILTER` and `GROUP_OPERATOR` are in the list and are *not* settings — they are parts
    of the alpha expression. They are kept here rather than split out because `B8.md` lists all
    eight as sweepable, and a dimension missing from this enum is a dimension the enumerator would
    refuse for the wrong reason.
    """

    DECAY = "decay"
    TRUNCATION = "truncation"
    NEUTRALIZATION = "neutralization"
    DELAY = "delay"
    UNIVERSE = "universe"
    LIQUIDITY_FILTER = "liquidity_filter"
    REGION = "region"
    GROUP_OPERATOR = "group_operator"


class AuthorisationKind(str, Enum):
    """Who signed a round. The store's CHECK accepts exactly these two words.

    `JUDGE` is allowed to name a machine; `HUMAN` is not, and the database enforces the difference
    (`CHECK(authorisation_kind <> 'HUMAN' OR ...)`). A `HUMAN` row signed `"automation"` is the
    specific forgery both layers refuse.
    """

    HUMAN = "HUMAN"
    JUDGE = "JUDGE"


#: The two kinds as data, for a report that renders them without a third copy of the words.
AUTHORISATION_KINDS: tuple[str, ...] = tuple(kind.value for kind in AuthorisationKind)

#: Every sweepable dimension's name, for the allow-list check and for an error's `details`.
DIMENSION_NAMES: tuple[str, ...] = tuple(item.value for item in Dimension)

#: Never sweepable, per `B8.md` §6 and B5's confirmation firewall. Stored in the normalised form
#: :func:`normalise` produces — lowercased with separators removed — because the interesting
#: attacks are spelling variants (`test_period`, `startDate`, `brainlabs_start_date`) rather than
#: the canonical name, and a deny-list that only knew the canonical spelling would be decoration.
NEVER_SWEEPABLE: frozenset[str] = frozenset(
    {"testperiod", "startdate", "enddate", "insampleperiod", "outofsampleperiod"}
)

#: Which of `SimulationConfig`'s thirteen settings a dimension writes.
#: Both expression dimensions map to `expression`: a liquidity filter and a group operator are
#: written *in* the alpha, and only its author writes an alpha (I4). So the preregistration carries
#: the alternative expressions literally, and the enumerator's job is to pick them in a fixed
#: order — never to compose one.
CONFIG_FIELD_FOR: Mapping[Dimension, str] = {
    Dimension.DECAY: "decay",
    Dimension.TRUNCATION: "truncation",
    Dimension.NEUTRALIZATION: "neutralization",
    Dimension.DELAY: "delay",
    Dimension.UNIVERSE: "universe",
    Dimension.REGION: "region",
    Dimension.LIQUIDITY_FILTER: "expression",
    Dimension.GROUP_OPERATOR: "expression",
}

#: The two dimensions whose declared values are whole expressions rather than setting values.
EXPRESSION_DIMENSIONS: frozenset[Dimension] = frozenset(
    {Dimension.LIQUIDITY_FILTER, Dimension.GROUP_OPERATOR}
)

#: The six that change one of the platform's settings.
SETTINGS_DIMENSIONS: frozenset[Dimension] = frozenset(Dimension) - EXPRESSION_DIMENSIONS


@dataclass(frozen=True)
class Variant:
    """One enumerated variant: the dimension, the value, and the config it produces.

    ``variant_hash`` covers the dimension, the value **and** the resulting `config_hash`. Covering
    the config alone would make two variants of different dimensions that landed on the same
    settings hash the same row, and the whole point of a round is which dimension was searched.
    """

    dimension: Dimension
    ordinal: int
    value: Any
    config: SimulationConfig
    variant_hash: str = ""

    def __post_init__(self) -> None:
        if int(self.ordinal) < 1:
            raise ValueError("a variant ordinal starts at 1; the store's CHECK agrees")
        object.__setattr__(self, "dimension", Dimension(self.dimension))
        if not self.variant_hash:
            object.__setattr__(self, "variant_hash", self._derived_hash())
        elif self.variant_hash != self._derived_hash():
            raise ValueError(
                "variant_hash does not match the variant; a supplied hash must be the derived one"
            )

    def _derived_hash(self) -> str:
        return digest(
            {
                "dimension": self.dimension.value,
                "value": self.value,
                "config_hash": self.config.config_hash,
            }
        )

    @property
    def config_field(self) -> str:
        """Which of the thirteen settings this variant moved."""
        return CONFIG_FIELD_FOR[self.dimension]

    def as_row(self) -> dict[str, Any]:
        """The variant as `B8Store.authorise_round` wants it.

        `enumerated_at` is absent: the writer supplies it from the authorisation's timestamp, so a
        variant and the round that authorised it cannot disagree about when it came into being.
        """
        return {
            "variant_hash": self.variant_hash,
            "parameters": {
                "dimension": self.dimension.value,
                "field": self.config_field,
                "value": self.value,
                "config_hash": self.config.config_hash,
            },
        }


@dataclass(frozen=True)
class VariantSet:
    """Everything one call to the enumerator produced.

    Returned by `enumerate_sweep`; `enumerate_variants` returns only :attr:`configs`, because
    §9.4's published signature returns the configs and a caller that wanted the word should not
    have to reach into a dataclass to get it.

    ``input_hash`` covers the base config, the dimension and the declared values in order — so two
    enumerations of the same declared grid are provably the same enumeration, which is what makes
    §22's "a re-enumeration inserts nothing new" a checkable claim rather than a hope.
    """

    hypothesis_version_id: str
    dimension: Dimension
    variants: tuple[Variant, ...]
    base_config_hash: str
    declared: tuple[Any, ...] = ()
    input_hash: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "dimension", Dimension(self.dimension))
        hashes = [variant.variant_hash for variant in self.variants]
        if len(set(hashes)) != len(hashes):
            raise SweepGridCollapsed(
                "two declared values enumerated the same variant; the sweep is narrower than it "
                "claims",
                reason_code="SWEEP_GRID_COLLAPSED",
                dimension=self.dimension.value,
                variants=len(hashes),
                distinct=len(set(hashes)),
            )
        if not self.input_hash:
            object.__setattr__(
                self,
                "input_hash",
                digest(
                    {
                        "hypothesis_version_id": self.hypothesis_version_id,
                        "dimension": self.dimension.value,
                        "base_config_hash": self.base_config_hash,
                        "declared": list(self.declared),
                    }
                ),
            )

    @property
    def configs(self) -> tuple[SimulationConfig, ...]:
        """§9.4's return: the configs, in enumeration order."""
        return tuple(variant.config for variant in self.variants)

    @property
    def hashes(self) -> tuple[str, ...]:
        return tuple(variant.variant_hash for variant in self.variants)

    @property
    def count(self) -> int:
        return len(self.variants)

    def rows(self) -> tuple[dict[str, Any], ...]:
        return tuple(variant.as_row() for variant in self.variants)


@dataclass(frozen=True)
class SweepCounts:
    """§7.1's derived counts: what the rows say, never what a counter remembers.

    ``rounds_since_authorisation`` is not `rounds_recorded`. §5.8's middle cap is three rounds
    *before somebody signs again*, so a re-authorised round resets the run-length and leaves the
    total alone — and both numbers are needed, because the total is what the audit reads and the
    run-length is what the refusal is about.
    """

    rounds_recorded: int = 0
    rounds_since_authorisation: int = 0
    candidates_used: int = 0

    def __post_init__(self) -> None:
        for name in ("rounds_recorded", "rounds_since_authorisation", "candidates_used"):
            value = int(getattr(self, name))
            if value < 0:
                raise ValueError(f"{name} cannot be negative; counts come from rows")
            object.__setattr__(self, name, value)

    @property
    def next_ordinal(self) -> int:
        """The ordinal the next round would take. `UNIQUE(version, ordinal)` does the rest."""
        return self.rounds_recorded + 1

    @property
    def reauthorisation_due(self) -> bool:
        return self.rounds_since_authorisation >= ROUNDS_WITHOUT_REAUTH

    @property
    def rounds_remaining(self) -> int:
        return max(0, ROUNDS_WITHOUT_REAUTH - self.rounds_since_authorisation)

    @property
    def candidates_remaining(self) -> int:
        return max(0, CANDIDATES_PER_VERSION - self.candidates_used)

    @property
    def variants_allowed(self) -> int:
        """The largest round that could be authorised right now, both caps considered.

        Reported rather than applied: a caller that asks for more gets `CapExceeded`, never this
        number silently. §5.8's refusal "raises; it does not truncate", and a function that handed
        back a smaller allowance would be truncation with a friendlier name.
        """
        return min(VARIANTS_PER_ROUND, self.candidates_remaining)


@dataclass(frozen=True)
class RoundAuthorisation:
    """§9.4's return: permission for a bounded round, with who signed it and why.

    There is no `granted` field that differs from ``requested``. A round is authorised for exactly
    what was asked or it is refused — a partial grant is the truncation §5.8 prohibits, wearing an
    authorisation's clothes.

    ``round_id`` is derived from the version, the ordinal and the request, so a retried
    authorisation of the same round is the same row (§22) rather than a second one that would take
    an ordinal the `UNIQUE` constraint has already spent.
    """

    hypothesis_version_id: str
    round_ordinal: int
    requested: int
    kind: AuthorisationKind
    authorised_by: str
    rationale: str
    reauthorisation: bool = False
    dimensions: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    counts: SweepCounts = field(default_factory=SweepCounts)
    round_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", AuthorisationKind(self.kind))
        object.__setattr__(self, "dimensions", tuple(str(item) for item in self.dimensions))
        object.__setattr__(self, "reasons", tuple(str(item) for item in self.reasons))
        if not str(self.authorised_by).strip():
            raise ValueError("an authorisation names its authoriser; the store's CHECK agrees")
        if not str(self.rationale).strip():
            raise ValueError(
                "an authorisation says why; an empty rationale makes a round indistinguishable "
                "from a counter reset (§5.8)"
            )
        if int(self.round_ordinal) < 1:
            raise ValueError("a round ordinal starts at 1")
        if int(self.requested) < 1:
            raise ValueError("a round of zero variants is not a round")
        if not self.round_id:
            object.__setattr__(self, "round_id", self._derived_id())

    def _derived_id(self) -> str:
        return digest(
            {
                "hypothesis_version_id": self.hypothesis_version_id,
                "round_ordinal": int(self.round_ordinal),
                "requested": int(self.requested),
                "kind": self.kind.value,
                "reauthorisation": bool(self.reauthorisation),
                "dimensions": list(self.dimensions),
            }
        )

    @property
    def caps(self) -> dict[str, Any]:
        """The three numbers this authorisation was measured against, with their citation."""
        return {
            "variants_per_round": VARIANTS_PER_ROUND,
            "rounds_without_reauth": ROUNDS_WITHOUT_REAUTH,
            "candidates_per_version": CANDIDATES_PER_VERSION,
            "cap_citation": CAP_CITATION,
        }

    def as_row(self) -> dict[str, Any]:
        """The authorisation as `B8Store.authorise_round`'s keyword arguments, minus the clock.

        The keys are the store's parameter names rather than this dataclass's, because the mapping
        living in one place is what stops two callers spelling `authorisation_kind` differently.
        """
        return {
            "round_id": self.round_id,
            "hypothesis_version_id": self.hypothesis_version_id,
            "round_ordinal": int(self.round_ordinal),
            "authorisation_kind": self.kind.value,
            "authorised_by": str(self.authorised_by),
            "reauthorisation": bool(self.reauthorisation),
            "dimensions": list(self.dimensions),
            "rationale": str(self.rationale),
        }

    def covers(self, variants: Sequence[Any]) -> bool:
        """Whether this authorisation permits exactly this many variants.

        Equality, not `<=`. An authorisation for twelve carrying eight variants is a round that
        enumerated less than it was authorised for, and the honest record of that is a new
        authorisation for eight — not a permissive comparison here.
        """
        return len(variants) == int(self.requested)
