"""Grouping candidates into legal parents, losing none of them (§5.1, §9.1).

Pure. No clock, no database, no network, no randomness — the same candidates in the same
order produce byte-identical batches, batch hashes, and correlation ids in any process.

The group key is `(type, instrumentType, region, delay, language)` and **`universe` is not
in it** (U-5). That absence is the point of the module: the platform's own recommended
robustness sweep is TOP500/1000/2000/3000 (`2.md:3480`), and a key that included `universe`
would split that sweep into four parents while looking more careful. Four parents instead of
one is four times the concurrency budget for the same research.

Two rules a naive packer gets wrong, both enforced here:

**Ordering inside a parent is deterministic** (I6). Children are sorted by `config_hash`,
never by dict order, a set, or `id()`. Child order feeds the `batch_hash`, and a determinism
replay that cannot reproduce a hash byte-for-byte fails a platform gate.

**The packer never drops a candidate** (§9.1's postcondition). Anything that cannot be
packed comes back as an :class:`~core.simulation.contracts.Unpackable` with a reason code.
A packer that silently loses one makes the trial count wrong, and a wrong trial count
corrupts B5's multiple-comparison accounting — quietly, and in the direction that flatters
the results.

The signature takes ``hypothesis_version_id``, which §9.1's does not. It has to: §5.2
derives the correlation id from it, and the ids are minted here because they must exist
before the POST. Recorded as a deviation in `docs/backend/B7_RESULTS.md`.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Sequence

from ..worldquant.capability_profile import MULTISIM_SHARED_SETTINGS
from . import correlation_ids as correlation
from .contracts import Batch, GroupKey, PackLimits, PackResult, SimulationConfig, Unpackable
from .determinism import fp6

#: Why a candidate did not make it into a batch. Every value is a *fact about the input*,
#: never "the packer was full": a full packer emits more parents and lets the reservation
#: decide how many go now (§5.1), because a candidate dropped for capacity is a candidate
#: that silently never ran.
#:
#: There is deliberately no `DUPLICATE_CONFIG` reason. E-7 is explicit that two identical
#: configurations are two children with two `child_index` values, and that the packer must
#: not collapse them — B3 answers the second as a cache hit. Refusing the second is the same
#: loss as deduplicating it: a trial that B5's accounting never sees (I3).
REASON_NOT_A_CONFIG = "NOT_A_CONFIG"
REASON_INCOMPLETE_SETTINGS = "INCOMPLETE_SETTINGS"


def group_key_of(config: SimulationConfig) -> GroupKey:
    """The five shared settings, in `MULTISIM_SHARED_SETTINGS` order.

    Delegates to the config so there is one spelling of the key. A second implementation
    here would be the obvious place for `universe` to get added back "for safety".
    """
    return config.group_key


def _sort_key(item: tuple[int, SimulationConfig]) -> tuple[str, int]:
    """`(config_hash, original position)`.

    §5.1 asks for `(config_hash, correlation_id)`, and the correlation id is a function of
    the child index, which is a function of this sort — so the second component is
    unreachable until the first has already decided the order. The original position is the
    tie-break that stands in for it, and it *does* fire: E-7 keeps two identical
    configurations as two children, so `config_hash` is not unique within a group and a sort
    on it alone would not be total. Position is the only remaining discriminator that is
    stable across processes.
    """
    index, config = item
    return (config.config_hash, index)


def _chunk(size: int, maximum: int) -> tuple[int, ...]:
    """Split ``size`` children into parent-sized runs.

    Straight chunking, which is what §2 describes for the awkward case: eleven becomes ten
    and one, and the one goes out on the single-object path. The tempting alternative —
    rebalance to six and five so nothing is lonely — sends two array POSTs where one array
    and one object would do, and it changes which children share a parent for reasons that
    have nothing to do with the research.
    """
    runs: list[int] = []
    remaining = size
    while remaining > 0:
        take = min(remaining, maximum)
        runs.append(take)
        remaining -= take
    return tuple(runs)


def _junk_fingerprint(candidate: object) -> str:
    """A deterministic fingerprint for something that is not a `SimulationConfig` at all.

    `fp6` canonicalises before it hashes, and canonicalisation refuses a type it has no rule
    for. That refusal must not escape: a single unrecognised object in the list would take the
    whole `pack` down with a `TypeError`, and §9.1's postcondition would be defeated not by a
    silent drop but by losing every candidate at once.

    The fallback is the type *name* rather than `repr`, because a default `repr` carries a
    memory address and would make the packer non-deterministic across processes (I6). Content
    is still used whenever it can be: the common mistake is passing a settings dict instead of
    a config, and a dict canonicalises perfectly well.
    """
    try:
        return fp6(candidate)
    except TypeError:
        return fp6(f"{type(candidate).__module__}.{type(candidate).__name__}")


def pack(
    candidates: Sequence[SimulationConfig],
    *,
    limits: PackLimits | None = None,
    hypothesis_version_id: str,
) -> PackResult:
    """Group ``candidates`` into size-legal batches; return the rest as unpackable.

    Postcondition, asserted by §32 and checkable via
    :attr:`~core.simulation.contracts.PackResult.accounted`: every input appears exactly
    once across ``batches`` ∪ ``unpackable``.

    Groups are emitted in first-appearance order, and children within a group in
    `config_hash` order. First-appearance rather than sorted-by-key, because the caller's
    order carries intent — the first group is usually the one the researcher cares about —
    and it is still deterministic for a given input.
    """
    active = limits or PackLimits()
    groups: "OrderedDict[GroupKey, list[tuple[int, SimulationConfig]]]" = OrderedDict()
    unpackable: list[Unpackable] = []

    for position, candidate in enumerate(candidates):
        if not isinstance(candidate, SimulationConfig):
            unpackable.append(
                Unpackable(config_hash=_junk_fingerprint(candidate), reason_code=REASON_NOT_A_CONFIG)
            )
            continue
        try:
            key = group_key_of(candidate)
        except AttributeError:  # pragma: no cover - a frozen dataclass cannot reach this
            unpackable.append(
                Unpackable(config_hash=candidate.config_hash, reason_code=REASON_INCOMPLETE_SETTINGS)
            )
            continue
        if any(not str(part) for part in key):
            # A blank shared setting cannot be grouped: it would share a parent with every
            # other blank, and the platform's own grouping rule would then be decided by
            # our missing data rather than by the configuration.
            unpackable.append(
                Unpackable(config_hash=candidate.config_hash, reason_code=REASON_INCOMPLETE_SETTINGS)
            )
            continue
        # An identical configuration is deliberately *not* filtered here (E-7). Two identical
        # children are two simulations the platform will run and charge for, and they are two
        # trials B5 has to count; the second gets its own `child_index`, its own correlation
        # id, and its own answer from B3 — which is where a cache hit is recognised.
        groups.setdefault(key, []).append((position, candidate))

    batches: list[Batch] = []
    for key, members in groups.items():
        ordered = [config for _, config in sorted(members, key=_sort_key)]
        offset = 0
        for ordinal, run in enumerate(_chunk(len(ordered), active.max_children)):
            children = tuple(ordered[offset : offset + run])
            offset += run
            ids = correlation.assign(
                hypothesis_version_id=hypothesis_version_id,
                config_hashes=[child.config_hash for child in children],
            )
            batches.append(
                Batch(
                    batch_id=batch_id_for(
                        hypothesis_version_id=hypothesis_version_id,
                        group_key=key,
                        ordinal=ordinal,
                        config_hashes=[child.config_hash for child in children],
                    ),
                    group_key=key,
                    children=children,
                    correlation_ids=ids,
                    path="SINGLE" if run == 1 else "ARRAY",
                )
            )

    return PackResult(batches=tuple(batches), unpackable=tuple(unpackable))


def batch_id_for(
    *,
    hypothesis_version_id: str,
    group_key: GroupKey,
    ordinal: int,
    config_hashes: Sequence[str],
) -> str:
    """A deterministic, readable batch id.

    Derived rather than random for the same reason the correlation id is (§5.2): after a
    crash, §24's sweeps have to recognise the batch they are looking at from surviving
    state. The group fingerprint keeps it short; the ordinal distinguishes the ten from the
    one when a group of eleven splits.

    `config_hashes` is in the fingerprint because `sim_batch.batch_id` is a primary key and a
    campaign submits in waves. Two `SUBMIT_BATCH` jobs carrying *different* candidates under one
    hypothesis version very often share a group key — that is what a group key is for — and an id
    built from the group alone would be identical for both, so the second wave would die on
    `CONSTRAINT_REFUSED` inside §23.1's unit 1 with a batch it had every right to submit. Folding
    the children in costs nothing that matters: a *replay* of the same wave re-derives the same
    id, which is the property §24 needs, and the ordinal is kept so a split group still reads
    left to right.
    """
    return f"{hypothesis_version_id}:{fp6([*group_key, *config_hashes])}:{int(ordinal)}"


def shared_settings_report(candidates: Sequence[SimulationConfig]) -> dict[str, int]:
    """How many distinct values each shared setting takes across ``candidates``.

    A diagnostic, not a decision. It answers the question an operator actually asks when a
    sweep packs into more parents than expected — *which setting is splitting my batch?* —
    and it deliberately reports `universe` too, with a count that is allowed to be greater
    than one, so the U-5 asymmetry is visible rather than surprising.
    """
    report: dict[str, int] = {}
    for name in tuple(MULTISIM_SHARED_SETTINGS) + ("universe",):
        report[name] = len({str(getattr(item, name)) for item in candidates})
    return report
