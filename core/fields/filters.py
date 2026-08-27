"""The six deterministic stages, one pure function each (§9.2).

**Pure means pure** (§3.1's purity rule): this module imports no ``sqlite3``, no HTTP
client, no ``open()``, no clock and no model client, and it holds no state between calls.
That is not tidiness — it is what makes "the same snapshot produces the same
``deterministic_hash``" a property a test can assert rather than a claim in a docstring
(test 55, test 65).

Every stage takes its thresholds **as arguments**. B5 owns the numbers; a funnel that
supplies its own has escaped preregistration, so ``None`` here always means "the
preregistration did not say" and never "use the usual value".

Two shapes of output, and the difference matters:

* a **rejection** removes the field and names an enum reason;
* an **annotation** keeps the field and records something unmeasured about it.

``COVERAGE_UNKNOWN`` is an annotation for exactly that reason (§9.2, E-8): a field with no
reported coverage is not a field with low coverage, and collapsing the two would delete
fields on the strength of missing metadata.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Sequence

from .contracts import Annotation, DataFieldRecord, FieldScope, Rejection, StageOutput
from .reason_codes import ReasonCode
from .snapshot import stage_hash

#: Stage 6 ranks on the reduced set; the cutoff is the caller's, and 0 is a legitimate
#: value (a hypothesis may leave nothing worth screening).
MIN_CUTOFF = 0

VECTOR_TYPE = "VECTOR"
MATRIX_TYPE = "MATRIX"

#: Categories whose usage cap is documented (§5.5). Everything else is ``UNKNOWN``, which
#: is why stage 5 never rejects a field for a category nobody has a rule about.
_UNSET = (None, "")


def _reject(field: DataFieldRecord, stage: int, reason: ReasonCode, detail: str) -> Rejection:
    return Rejection(field.field_id, stage, reason, reason.citation, detail, field.snapshot_id)


def _annotate(field: DataFieldRecord, stage: int, reason: ReasonCode, detail: str) -> Annotation:
    return Annotation(field.field_id, stage, reason, reason.citation, detail)


def _out(
    fields: Sequence[DataFieldRecord],
    survivors: Sequence[DataFieldRecord],
    rejections: Sequence[Rejection],
    annotations: Sequence[Annotation] = (),
) -> StageOutput:
    """Assemble the output and witness the transformation.

    The hash is taken over ``(sorted input ids, sorted output ids)`` — not over the order
    the stage happened to emit — so a stage that reorders its survivors without changing
    the set is correctly reported as the same transformation.
    """
    kept = tuple(survivors)
    return StageOutput(
        survivors=kept,
        rejections=tuple(rejections),
        deterministic_hash=stage_hash(
            (item.field_id for item in fields), (item.field_id for item in kept)
        ),
        annotations=tuple(annotations),
    )


def _dedupe(fields: Sequence[DataFieldRecord]) -> tuple[DataFieldRecord, ...]:
    """E-5: one field id is one field, even if it reaches us twice.

    Dropping a duplicate is not a rejection — the field is still in the funnel — so no
    reason row is written. The first occurrence wins, which is deterministic because the
    snapshot is read in ``field_id`` order.
    """
    seen: set[str] = set()
    unique: list[DataFieldRecord] = []
    for field in fields:
        if field.field_id in seen:
            continue
        seen.add(field.field_id)
        unique.append(field)
    return tuple(unique)


def stage1_availability(
    fields: Sequence[DataFieldRecord],
    *,
    scope: FieldScope,
    disabled_categories: frozenset[str] = frozenset(),
) -> StageOutput:
    """Stage 1 — availability in scope, and the category kill-switch.

    Two distinct refusals, deliberately not merged:

    ``UNAVAILABLE_IN_SCOPE`` is E-32 — the platform reported this field with a *different*
    scope component (usually ``delay``), so it is not the field we asked for. Scope
    components are never coerced, which is why ``catalogue.record_from_mapping`` keeps the
    reported values.

    ``NOT_IN_SCOPE`` is the weaker case: the record carries no scope at all, so nothing
    establishes that it belongs here. Passing it through would let an unscoped row inherit
    the caller's scope by accident.

    ``CATEGORY_DISABLED_IN_REGION`` implements §5.5's last bullet: a disabled category is
    removed **at the top of the funnel**, not discovered at simulation time, and it is a
    distinct reason from any coverage or tier failure. The comparison splits the record's
    ``category`` first, because a field filed under ``"fundamental,news"`` belongs to a
    disabled ``fundamental`` just as much as one filed under ``"fundamental"`` alone — an
    exact-string test would let every multi-category field walk past the kill-switch.
    """
    unique = _dedupe(fields)
    keep: list[DataFieldRecord] = []
    rejected: list[Rejection] = []
    for field in unique:
        found = field.scope
        if not str(found.region or "").strip() or not str(found.universe or "").strip():
            rejected.append(_reject(
                field, 1, ReasonCode.NOT_IN_SCOPE, "the record carries no scope",
            ))
            continue
        differing = [
            name for name, mine, theirs in (
                ("instrument_type", scope.instrument_type, found.instrument_type),
                ("region", scope.region, found.region),
                ("universe", scope.universe, found.universe),
                ("delay", scope.delay, found.delay),
            ) if mine != theirs
        ]
        if differing:
            rejected.append(_reject(
                field, 1, ReasonCode.UNAVAILABLE_IN_SCOPE,
                "reported scope differs: " + ",".join(differing),
            ))
            continue
        if disabled_categories and set(field_categories(field)) & set(disabled_categories):
            rejected.append(_reject(
                field, 1, ReasonCode.CATEGORY_DISABLED_IN_REGION,
                f"category disabled in {scope.region}",
            ))
            continue
        keep.append(field)
    return _out(unique, keep, rejected)


def stage2_tier(
    fields: Sequence[DataFieldRecord],
    *,
    tier: str,
    availability_table: Mapping[str, Iterable[str]] | None = None,
) -> StageOutput:
    """Stage 2 — Genius tier availability.

    §3.1 forbids this stage's module from "assuming 50% as a rule", and the same applies
    here: **an absent tier list is not evidence of unavailability.** "Gold is about half
    the catalogue" is an observation about a population, not a fact about any one field,
    so a field nobody has tier data for survives with a ``NOT_AVAILABLE_AT_TIER``
    annotation rather than being deleted on no evidence.

    A field that *does* have a tier list and is not in it is rejected outright. The
    three-way decision itself lives in ``tier_availability.availability`` so the rule has
    one home; this function only turns each answer into a rejection or an annotation.
    """
    from .tier_availability import UNAVAILABLE, UNKNOWN, availability

    wanted = str(tier)
    keep: list[DataFieldRecord] = []
    rejected: list[Rejection] = []
    annotations: list[Annotation] = []
    for field in fields:
        status = availability(field, wanted, availability_table)
        if status == UNKNOWN:
            annotations.append(_annotate(
                field, 2, ReasonCode.NOT_AVAILABLE_AT_TIER,
                f"no tier data for tier={wanted}",
            ))
            keep.append(field)
        elif status == UNAVAILABLE:
            rejected.append(_reject(
                field, 2, ReasonCode.NOT_AVAILABLE_AT_TIER, f"tier={wanted}",
            ))
        else:
            keep.append(field)
    return _out(fields, keep, rejected, annotations)


def stage3_type(fields: Sequence[DataFieldRecord]) -> StageOutput:
    """Stage 3 — type. **Flags, never rejects.**

    17.6% of the catalogue is VECTOR, and a VECTOR field is perfectly usable once a
    ``vec_*`` wrapper reduces it (``8.md:190``). Rejecting them here would throw away
    15,321 fields to avoid an error that ``vector_validator.validate_expression`` catches
    for free before any quota is spent. So the stage annotates and moves on, and refusal
    stays with the pre-simulation gate that can actually see the expression.
    """
    annotations = [
        _annotate(field, 3, ReasonCode.VECTOR_REQUIRES_REDUCTION, "VECTOR requires a vec_* wrapper")
        for field in fields
        if str(field.type).upper() == VECTOR_TYPE
    ]
    return _out(fields, fields, (), annotations)


def stage4_coverage(
    fields: Sequence[DataFieldRecord], *, threshold: float | None,
) -> StageOutput:
    """Stage 4 — coverage, at the preregistered threshold or not at all.

    ``threshold=None`` means the preregistration specified none. Every field then survives
    with a ``COVERAGE_UNKNOWN`` annotation: inventing 0.5 here would make the funnel's
    output depend on a number no human preregistered (§9.2).

    Two boundaries the tests pin explicitly: ``>=`` passes (E-7), and ``coverage=0.0`` is
    ``LOW_COVERAGE`` rather than ``COVERAGE_UNKNOWN`` (E-8) — zero is a measurement.
    """
    keep: list[DataFieldRecord] = []
    rejected: list[Rejection] = []
    annotations: list[Annotation] = []
    for field in fields:
        if threshold is None:
            annotations.append(_annotate(
                field, 4, ReasonCode.COVERAGE_UNKNOWN, "no preregistered coverage threshold",
            ))
            keep.append(field)
        elif field.coverage is None:
            annotations.append(_annotate(
                field, 4, ReasonCode.COVERAGE_UNKNOWN, "the platform reported no coverage",
            ))
            keep.append(field)
        elif float(field.coverage) >= float(threshold):
            keep.append(field)
        else:
            rejected.append(_reject(
                field, 4, ReasonCode.LOW_COVERAGE,
                f"coverage={field.coverage} < {threshold}",
            ))
    return _out(fields, keep, rejected, annotations)


def field_categories(field: DataFieldRecord) -> tuple[str, ...]:
    """The distinct pyramid categories one field claims, sorted.

    A record's ``category`` may be a single value or a comma-separated list; E-5 says a
    field that appears in two datasets is still one field, so the set is deduplicated
    before it is counted against the cap.
    """
    raw = str(field.category or "")
    return tuple(sorted({part.strip() for part in raw.split(",") if part.strip()}))


def stage5_pyramid(
    fields: Sequence[DataFieldRecord], *, target_bucket: str | None, max_categories: int,
) -> StageOutput:
    """Stage 5 — pyramid category, and the >2-categories cliff.

    More than ``max_categories`` categories means **zero credit** (``B6.md`` §3 stage 5).
    That is a cliff, not a gradient, so it is a hard rejection (``TOO_MANY_CATEGORIES``)
    rather than a ranking penalty — a ranked-down field with zero credit still costs a
    simulation.

    A field with *no* category is ``CATEGORY_UNKNOWN`` and **survives** (E-6): unknown is
    not the same as too many, and the funnel does not delete a field because the platform
    was silent about it.

    ``target_bucket=None`` means the preregistration named no bucket, so no field is
    rejected for being in the wrong one.
    """
    if int(max_categories) < 1:
        raise ValueError("max_categories must be at least 1")
    keep: list[DataFieldRecord] = []
    rejected: list[Rejection] = []
    annotations: list[Annotation] = []
    for field in fields:
        categories = field_categories(field)
        if len(categories) > int(max_categories):
            rejected.append(_reject(
                field, 5, ReasonCode.TOO_MANY_CATEGORIES,
                f"categories={len(categories)} > {max_categories} (zero credit)",
            ))
            continue
        if not categories:
            annotations.append(_annotate(
                field, 5, ReasonCode.CATEGORY_UNKNOWN, "the platform reported no category",
            ))
            keep.append(field)
            continue
        if target_bucket not in _UNSET and str(target_bucket) not in categories:
            rejected.append(_reject(
                field, 5, ReasonCode.WRONG_PYRAMID_CATEGORY,
                f"target bucket {target_bucket} not among {len(categories)} categories",
            ))
            continue
        keep.append(field)
    return _out(fields, keep, rejected, annotations)


def stage6_retrieval(
    fields: Sequence[DataFieldRecord],
    *,
    hypothesis_text: str,
    seed: int,
    cutoff: int,
    scorer: object | None = None,
) -> StageOutput:
    """Stage 6 — ranked retrieval against the hypothesis, on the reduced set.

    Ranking is delegated to ``retrieval.rank`` so the scoring rule lives in one place and
    ``SmartSearchEngine`` stays untouched. ``seed`` is threaded through because a tie has
    to break the same way on a replay; it is used as a deterministic tiebreaker, never as
    a source of randomness.
    """
    from .retrieval import rank  # local import keeps the stage table flat and cycle-free

    if int(cutoff) < MIN_CUTOFF:
        raise ValueError("cutoff cannot be negative")
    ordered = rank(fields, hypothesis_text=hypothesis_text, seed=seed, scorer=scorer)
    by_id = {field.field_id: field for field in fields}
    keep = [by_id[scored.field_id] for scored in ordered[: int(cutoff)]]
    rejected = [
        _reject(
            by_id[scored.field_id], 6, ReasonCode.RANK_BELOW_CUTOFF,
            f"rank={scored.rank} > cutoff={cutoff}",
        )
        for scored in ordered[int(cutoff):]
    ]
    return _out(fields, keep, rejected)


__all__ = [
    "MATRIX_TYPE", "MIN_CUTOFF", "VECTOR_TYPE", "field_categories", "stage1_availability",
    "stage2_tier", "stage3_type", "stage4_coverage", "stage5_pyramid", "stage6_retrieval",
]
