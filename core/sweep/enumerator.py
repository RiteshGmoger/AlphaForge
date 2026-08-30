"""§6: the model names a dimension; **code** enumerates the variants.

`B8.md` states it in one line and the whole module is that line made structural:

> The LLM proposes *which dimension* to sweep. Code enumerates the exact variants.

Which means the signature is the enforcement. `enumerate_variants(dimension, prereg)` has no
parameter through which a model can supply concrete values — not a list, not a range, not a step
size — so `test_enumerator_accepts_a_dimension_not_a_variant_list` (§32 case 167) is a statement
about the type signature rather than about behaviour. A list arriving in the `dimension` position is
`VariantsNotProposable`, which is what a model's JSON reaching an unvalidated call site looks like.

Where the values come from, and why not from here:

The only value vocabulary any B8 document transcribes is `2.md:3481`'s canonical lookbacks
`{5, 10, 20, 60, 120, 252}`. There is no platform list of universes, neutralizations, regions or
truncations anywhere B8 can read — `core/worldquant/capability_profile.py` does not carry them, the
same gap `core/sweep/limits.py` records for the caps. So the values come from the **frozen
preregistration**, which is where a human declared what this hypothesis is a search over, and the
enumerator's contribution is to walk them in a fixed order and refuse to invent one. A default
vocabulary here would be six fabricated platform facts of exactly the kind U-8 forbids elsewhere
("never 1.0").

The deny-list is checked **before** the allow-list (§32 case 173). Order matters and it is not
stylistic: a future dimension added to `Dimension` cannot accidentally readmit `testPeriod`,
because the refusal happens before anything consults what is permitted.

Pure: no clock, no store, no provider, no randomness. A `Preregistration` is read, never written.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Mapping, Sequence

from ..b8_errors import CapExceeded
from ..simulation.contracts import SimulationConfig
from .contracts import (
    CONFIG_FIELD_FOR,
    EXPRESSION_DIMENSIONS,
    NEVER_SWEEPABLE,
    Dimension,
    Variant,
    VariantSet,
)
from .errors import (
    DimensionNotSweepable,
    PreregistrationNotFrozen,
    SweepVocabularyUnknown,
    VariantsNotProposable,
)
from .limits import CAP_CITATION, VARIANTS_PER_ROUND

__all__ = [
    "CANONICAL_LOOKBACKS",
    "DAY_COUNT_DIMENSIONS",
    "GRID_KEYS",
    "LOOKBACK_CITATION",
    "base_config",
    "declared_values",
    "enumerate_sweep",
    "enumerate_variants",
    "normalise",
    "sweepable",
]

#: `2.md:3481`, quoted in `B8.md` §2.3: "DO restrict parameter search to simple & reasonable ones.
#: For example 5, 20, 60, 120, 252 in case of days, instead of 37, 14 etc." `B8.md` §6 states the
#: set with `10` included, which is the spelling used here.
#:
#: This is the one vocabulary B8 transcribes, and it is a *fallback*: a preregistration that
#: declares its own decay values is searched over those, because the prereg is what a human froze.
CANONICAL_LOOKBACKS: tuple[int, ...] = (5, 10, 20, 60, 120, 252)

#: Where that number comes from, in `capability_profile.CITATIONS`' spelling.
LOOKBACK_CITATION = "2.md:3481"

#: The dimensions measured in days, and therefore the ones `CANONICAL_LOOKBACKS` applies to.
#: `delay` is **not** one of them: BRAIN's delay is a 0/1 setting, not a lookback, and a delay of
#: 252 is not a slower signal — it is a nonsense payload. Nothing here guesses what the legal
#: delays are; an undeclared `delay` sweep raises.
DAY_COUNT_DIMENSIONS: frozenset[Dimension] = frozenset({Dimension.DECAY})

#: The keys a preregistration may declare its grid under, in precedence order. Several spellings
#: are accepted because B0's `Preregistration.fields` is a free-form mapping and three parts write
#: into it; a single accepted key would make this module correct and unusable.
GRID_KEYS: tuple[str, ...] = ("sweep_grid", "sweep_dimensions", "dimensions", "grid")

#: The keys a base `SimulationConfig` may be declared under, same reasoning.
_CONFIG_KEYS: tuple[str, ...] = ("simulation_config", "config", "base_config", "settings")

#: Preregistration states that may be swept. Exactly one.
_FROZEN = "FROZEN"


def normalise(name: Any) -> str:
    """A dimension name reduced to letters, for comparison only.

    Lowercased with `_`, `-`, `.` and spaces removed, so `test_period`, `testPeriod` and
    `TEST PERIOD` are one string. Comparison only: the *original* spelling is what an error reports,
    because the near-misses are the interesting cases and a refusal that echoed the canonical name
    would hide which one a caller actually sent.

    An `Enum` member is read through `.value`. `str(Dimension.DECAY)` is `"Dimension.DECAY"` on
    Python 3.11 and `"decay"` on 3.12, and a normaliser whose answer depends on the interpreter
    version is a deny-list that works on one machine.
    """
    raw = name.value if isinstance(name, Enum) else name
    text = str(raw).strip().lower()
    for character in ("_", "-", ".", " "):
        text = text.replace(character, "")
    return text


def _refuse_a_variant_list(dimension: Any) -> None:
    """F-19: values arrived where a name belongs.

    Checked first, before the deny-list, because a list of forbidden values is both errors at once
    and the more informative refusal is the one that says "there is no parameter for these".
    """
    if isinstance(dimension, (list, tuple, set, frozenset, dict)):
        raise VariantsNotProposable(
            "the enumerator takes a dimension name; code enumerates the values (§6). There is no "
            "parameter through which a model can supply them",
            reason_code="VARIANTS_NOT_PROPOSABLE",
            offered=type(dimension).__name__,
            count=len(dimension),
        )


def sweepable(dimension: Any) -> Dimension:
    """``dimension`` as a `Dimension`, or a refusal. Deny-list first (§32 case 173).

    The order is the test. `NEVER_SWEEPABLE` is consulted before `Dimension` is, so adding a member
    to the enum can never readmit `testPeriod` or a BrainLabs date — and a test that patches the
    allow-list to contain `testPeriod` still gets `DimensionNotSweepable`.
    """
    _refuse_a_variant_list(dimension)
    asked = dimension.value if isinstance(dimension, Enum) else str(dimension)
    reduced = normalise(asked)
    for denied in NEVER_SWEEPABLE:
        if denied in reduced:
            raise DimensionNotSweepable(
                f"{asked} is never sweepable: B5's confirmation firewall covers the test window "
                "and the BrainLabs dates, and moving one turns a failed hypothesis into a passed "
                "one with no visible change",
                reason_code="DIMENSION_NOT_SWEEPABLE",
                dimension=asked,
                matched=denied,
                citation=CAP_CITATION,
            )
    for candidate in Dimension:
        if normalise(candidate.value) == reduced:
            return candidate
    raise DimensionNotSweepable(
        f"{asked} is not one of the eight sweepable dimensions (§6)",
        reason_code="DIMENSION_NOT_SWEEPABLE",
        dimension=asked,
        sweepable=", ".join(item.value for item in Dimension),
    )


def _fields(prereg: Any) -> Mapping[str, Any]:
    """A preregistration's declared fields, whether it is a mapping or a record.

    Structural rather than typed against one class, for `trial_judge.Arbitration`'s reason: B0's
    `core/entities/models.Preregistration` and B5's `core/governance.PreregistrationRecord` are
    both preregistrations, and importing either into B8 would pick a winner for no benefit.
    """
    if isinstance(prereg, Mapping):
        source: Any = prereg.get("fields", prereg)
    else:
        source = getattr(prereg, "fields", None)
    if not isinstance(source, Mapping):
        raise SweepVocabularyUnknown(
            "a preregistration declares its grid in a `fields` mapping; this one has none",
            reason_code="SWEEP_VOCABULARY_UNKNOWN",
            offered=type(prereg).__name__,
        )
    return source


def _state(prereg: Any) -> str:
    if isinstance(prereg, Mapping):
        return str(prereg.get("state") or prereg.get("status") or "").strip().upper()
    return str(getattr(prereg, "state", None) or getattr(prereg, "status", "") or "").strip().upper()


def _require_frozen(prereg: Any) -> None:
    """Only a `FROZEN` preregistration may be swept.

    A draft's declared grid can be edited after the results are in, and the edited grid is
    indistinguishable from the one the round was authorised for. B5 freezes the test window for the
    same reason one step later.
    """
    state = _state(prereg)
    if state != _FROZEN:
        raise PreregistrationNotFrozen(
            "variants are enumerated against a FROZEN preregistration; a draft grid can be edited "
            "after the results are in",
            reason_code="PREREGISTRATION_NOT_FROZEN",
            state=state or "(absent)",
        )


def base_config(prereg: Any) -> SimulationConfig:
    """The configuration the variants are variations *of*.

    Accepted as a `SimulationConfig` or as the thirteen settings in a mapping — the second because
    a preregistration is stored as JSON and comes back as a dict. Rebuilt through
    `SimulationConfig` either way, so B7's `config_hash` verification runs on the way in and a
    stored config that disagrees with its stored hash is a `DeterminismViolation` here rather than
    a silently wrong variant later.
    """
    fields = _fields(prereg)
    for key in _CONFIG_KEYS:
        found = fields.get(key)
        if isinstance(found, SimulationConfig):
            return found
        if isinstance(found, Mapping):
            return SimulationConfig(**dict(found))
    raise SweepVocabularyUnknown(
        "the preregistration declares no base simulation configuration to vary",
        reason_code="SWEEP_VOCABULARY_UNKNOWN",
        looked_for=", ".join(_CONFIG_KEYS),
    )


def _grid(prereg: Any) -> Mapping[str, Any]:
    fields = _fields(prereg)
    for key in GRID_KEYS:
        found = fields.get(key)
        if isinstance(found, Mapping):
            return found
    return {}


def declared_values(dimension: Any, prereg: Any) -> tuple[Any, ...]:
    """What the preregistration says this dimension is a search over, in declared order.

    Order is preserved rather than sorted. The prereg's order is a human's order — a control value
    first, then the perturbations — and sorting it would renumber the variants on a whim, which
    matters because `variant_ordinal` is in the store's primary key.

    Falls back to `CANONICAL_LOOKBACKS` for `decay` only, and raises for everything else. The
    asymmetry is deliberate: `2.md:3481` states the lookbacks and states nothing about universes.
    """
    wanted = sweepable(dimension)
    grid = _grid(prereg)
    for key, values in grid.items():
        if normalise(key) != normalise(wanted.value):
            continue
        _refuse_a_scalar(wanted, values)
        collected = tuple(values)
        if not collected:
            break
        return collected
    if wanted in DAY_COUNT_DIMENSIONS:
        return CANONICAL_LOOKBACKS
    raise SweepVocabularyUnknown(
        f"the preregistration declares no values for {wanted.value}, and no B8 document "
        f"transcribes a platform vocabulary for it — inventing one would be a fabricated fact",
        reason_code="SWEEP_VOCABULARY_UNKNOWN",
        dimension=wanted.value,
        declared=", ".join(sorted(str(key) for key in grid)) or "(nothing)",
        fallback_available=", ".join(item.value for item in DAY_COUNT_DIMENSIONS),
    )


def _refuse_a_scalar(dimension: Dimension, values: Any) -> None:
    """A grid entry has to be a sequence of values, and a string is not one.

    `{"universe": "TOP3000"}` would otherwise enumerate seven variants, one per character. Refused
    as `SweepVocabularyUnknown` rather than silently wrapped, because a one-value sweep declared by
    accident and a one-value sweep declared on purpose look identical afterwards.
    """
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise SweepVocabularyUnknown(
            f"{dimension.value} declares a single value, not a sequence to search over",
            reason_code="SWEEP_VOCABULARY_UNKNOWN",
            dimension=dimension.value,
            offered=type(values).__name__,
        )


def enumerate_sweep(
    dimension: Any, prereg: Any, *, base: SimulationConfig | None = None
) -> VariantSet:
    """The full result of one enumeration: variants, hashes, and the input hash that identifies it.

    ``base`` overrides the preregistration's declared configuration. Present because a later round
    of the same sweep varies a *candidate's* config rather than the original one, and keyword-only
    because a positional third argument next to `prereg` is how the base and the prereg get swapped.

    Raises `CapExceeded` on a grid wider than twelve, before building anything. §5.8: the refusal
    "raises; it does not truncate" — a twelve-variant round quietly taken from a twenty-value grid
    would leave a researcher believing they had searched twenty.
    """
    wanted = sweepable(dimension)
    _require_frozen(prereg)
    configuration = base if base is not None else base_config(prereg)
    values = declared_values(wanted, prereg)
    if len(values) > VARIANTS_PER_ROUND:
        raise CapExceeded(
            f"at most {VARIANTS_PER_ROUND} variants per round; the declared grid for "
            f"{wanted.value} has {len(values)} and a sweep is refused rather than truncated",
            cap="variants_per_round",
            limit=VARIANTS_PER_ROUND,
            requested=len(values),
            citation=CAP_CITATION,
            dimension=wanted.value,
        )
    field_name = CONFIG_FIELD_FOR[wanted]
    coerced = tuple(_coerce(configuration, field_name, value, wanted) for value in values)
    variants = tuple(
        Variant(
            dimension=wanted,
            ordinal=ordinal,
            value=value,
            config=_with(configuration, field_name, value),
        )
        for ordinal, value in enumerate(coerced, start=1)
    )
    return VariantSet(
        hypothesis_version_id=_version_id(prereg),
        dimension=wanted,
        variants=variants,
        base_config_hash=configuration.config_hash,
        declared=tuple(values),
    )


def enumerate_variants(
    dimension: str, prereg: Any, *, base: SimulationConfig | None = None
) -> tuple[SimulationConfig, ...]:
    """§9.4's signature exactly: a dimension name in, the configs out.

    One line over `enumerate_sweep`, for `trial_verdict`'s reason — two implementations of the same
    enumeration is one too many, and this is the spelling §9.4 publishes.
    """
    return enumerate_sweep(dimension, prereg, base=base).configs


def _coerce(
    configuration: SimulationConfig, field_name: str, value: Any, dimension: Dimension
) -> Any:
    """``value`` as the type the base setting already holds.

    A preregistration is stored as JSON, so `"5"` and `5` both arrive for `decay` — and `decay` is
    an INTEGER on the platform. The target type is read off the *base configuration* rather than
    from a table of platform types, so nothing here invents a fact about BRAIN's schema.

    Coercion happens **before** the `Variant` is built, not inside the config rebuild, because
    `Variant.value` is part of `variant_hash`. With the declared spelling recorded instead of the
    coerced one, `{"decay": ["5", 5]}` would be two variants carrying one identical config — a
    collapsed grid that `VariantSet.__post_init__` could not see, reported afterwards as a
    two-value search.
    """
    settings = configuration.settings
    if field_name not in settings:
        raise SweepVocabularyUnknown(
            f"{dimension.value} maps to {field_name}, which is not one of the thirteen settings",
            reason_code="SWEEP_VOCABULARY_UNKNOWN",
            dimension=dimension.value,
            field=field_name,
        )
    if dimension in EXPRESSION_DIMENSIONS:
        return str(value)
    current = settings[field_name]
    if isinstance(current, bool):
        return bool(value)
    if isinstance(current, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(current, float):
        return float(value)
    return value


def _with(configuration: SimulationConfig, field_name: str, value: Any) -> SimulationConfig:
    """``configuration`` with one setting replaced, rebuilt so the hash is recomputed.

    `dataclasses.replace` would work and is not used: `SimulationConfig.__post_init__` *verifies* a
    supplied `config_hash`, and `replace` carries the old one forward — which raises
    `DeterminismViolation` on every variant. Dropping the hash and letting it recompute is the
    intended path, and doing it explicitly here says so.
    """
    settings = dict(configuration.settings)
    settings[field_name] = value
    return SimulationConfig(**settings)


def _version_id(prereg: Any) -> str:
    if isinstance(prereg, Mapping):
        return str(prereg.get("hypothesis_version_id") or "")
    return str(getattr(prereg, "hypothesis_version_id", "") or "")
