"""Crowding as the platform reports it (B6.md §6, ``8.md``) — scoped, stored, honest.

Three rules shape this module, and each one is a refusal to guess:

* **No read without a full scope.** ``userCount`` for ``USA/TOP3000/delay 1`` is a
  different number from the same field in ``CHN/TOP2000U``, so §3.1 forbids calling this
  without one. A scope-free crowding number is not a weaker fact, it is a different fact.
* **The multiplier is never invented.** ``multiplier()`` returns ``None`` when the platform
  reported none. Returning ``1.0`` would read as "no pyramid boost", which is a
  measurement, and B6 does not manufacture measurements (§6.2).
* **Every read is persisted.** ``fld_crowding_read`` is this module's table (§3.1). A read
  that informed a shortlist and then vanished cannot be replayed, and §9.9's ``explain()``
  would have nothing to show.

``is_crowded`` is tri-state for the same reason: with no threshold preregistered, or no
``alpha_count`` reported, the answer is ``None`` — not ``False``.
"""
from __future__ import annotations

from typing import Any, Callable

from .contracts import CrowdingRead, DataFieldRecord, FieldScope
from .errors import FieldNotInSnapshot, ScopeRequired

#: What ``user_count``/``alpha_count`` were measured against, recorded on the row so a
#: later reader knows whether two numbers are comparable (§9.4).
BASIS_PLATFORM_REPORTED = "PLATFORM_REPORTED_IN_SCOPE"
BASIS_UNKNOWN = "UNKNOWN"

CITATION = "8.md:200"


def require_full_scope(scope: FieldScope | None) -> FieldScope:
    """§3.1: this module "may NOT be called without a full scope"."""
    if scope is None:
        raise ScopeRequired("a crowding read requires a full field scope",
                            reason_code="SCOPE_REQUIRED")
    missing = [
        name for name, value in (
            ("instrument_type", scope.instrument_type),
            ("region", scope.region),
            ("universe", scope.universe),
        ) if not str(value or "").strip()
    ]
    if scope.delay is None:
        missing.append("delay")
    if missing:
        raise ScopeRequired(
            "a crowding read requires a full field scope; missing: " + ",".join(missing),
            reason_code="SCOPE_REQUIRED",
        )
    return scope


def crowded_by_count(alpha_count: int | None, threshold: float | None) -> bool | None:
    """The crowding test on the two numbers it actually needs.

    ``None`` means unanswerable, and is not the same answer as ``False``. The comparison
    is ``>=`` so a preregistered threshold of 100 alphas means "100 is crowded", matching
    every other inclusive boundary in B6 (E-7).
    """
    if threshold is None or alpha_count is None:
        return None
    return int(alpha_count) >= float(threshold)


def is_crowded(read: CrowdingRead, *, threshold: float | None) -> bool | None:
    """:func:`crowded_by_count` for a read that has already been taken."""
    return crowded_by_count(read.alpha_count, threshold)


class CrowdingReader:
    """Reads crowding metadata off the pinned snapshot and records what it read.

    No network. The numbers come from the snapshot the catalogue already paid for, so a
    crowding read costs zero requests and cannot drift from the funnel that used it.
    ``estimator`` is optional and is the *only* place similarity comes from —
    ``crowding_estimator.py``'s own behaviour is untouched (§2.4), it is merely consulted.
    """

    def __init__(
        self,
        catalogue: Any,
        *,
        store: Any | None = None,
        estimator: Any | None = None,
        clock: Callable[[], str] | None = None,
        crowded_threshold: float | None = None,
    ) -> None:
        self.catalogue = catalogue
        self.store = store if store is not None else getattr(catalogue, "store", None)
        self.estimator = estimator
        self._clock = clock
        self.crowded_threshold = crowded_threshold

    def _now(self) -> str:
        if self._clock is not None:
            return str(self._clock())
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    def _similarity(self, field_id: str) -> float | None:
        """Ask the estimator, and treat a failure as "unknown" rather than as zero.

        A similarity of 0.0 would claim the field resembles nothing in the portfolio. An
        estimator that raised, or that has no corpus at all (E-35), has told us nothing.
        """
        if self.estimator is None:
            return None
        method = getattr(self.estimator, "estimate", None)
        if method is None and callable(self.estimator):
            method = self.estimator
        if method is None:
            return None
        try:
            value = method(field_id)
        except Exception:
            return None
        return None if value is None else float(value)

    def _record(self, field_id: str, *, scope: FieldScope, snapshot_id: str) -> DataFieldRecord:
        """The snapshot row, or E-33's refusal.

        ``catalogue.field`` already raises ``FieldNotInSnapshot`` for an id the pin does
        not contain; this re-raise exists so a catalogue that answers with ``None``
        instead cannot turn E-33 into an ``AttributeError`` three frames later.
        """
        record = self.catalogue.field(field_id, snapshot_id=snapshot_id)
        if record is None:
            raise FieldNotInSnapshot(
                f"{field_id} is not in the pinned snapshot", reason_code="FIELD_NOT_IN_SNAPSHOT",
            )
        return record

    def crowding(
        self,
        field_id: str,
        *,
        scope: FieldScope,
        snapshot_id: str,
        threshold: float | None = None,
        persist: bool = True,
    ) -> CrowdingRead:
        """One field's crowding in one scope, stored before it is returned.

        A scope that disagrees with the record's own scope is a ``ScopeRequired`` refusal,
        not a silent substitution: the caller asked about a scope the snapshot cannot
        answer for, and answering with the other scope's numbers would be wrong in a way
        nothing downstream could detect.
        """
        require_full_scope(scope)
        record = self._record(field_id, scope=scope, snapshot_id=snapshot_id)
        if record.scope != scope:
            raise ScopeRequired(
                "the snapshot holds this field under a different scope",
                reason_code="SCOPE_REQUIRED",
            )
        limit = self.crowded_threshold if threshold is None else threshold
        measured = record.user_count is not None or record.alpha_count is not None
        read = CrowdingRead(
            field_id=record.field_id,
            scope=scope,
            user_count=record.user_count,
            alpha_count=record.alpha_count,
            pyramid_multiplier=record.pyramid_multiplier,
            estimator_similarity=self._similarity(record.field_id),
            snapshot_id=str(snapshot_id),
            read_at=self._now(),
            count_basis=BASIS_PLATFORM_REPORTED if measured else BASIS_UNKNOWN,
            is_crowded=crowded_by_count(record.alpha_count, limit),
            threshold_used=None if limit is None else float(limit),
        )
        if persist and self.store is not None:
            self.store.upsert_crowding_read(read)
        return read

    def crowding_many(
        self,
        field_ids: tuple[str, ...] | list[str],
        *,
        scope: FieldScope,
        snapshot_id: str,
        threshold: float | None = None,
        persist: bool = True,
    ) -> tuple[CrowdingRead, ...]:
        """Reads for several ids, in the order given, skipping none silently.

        An id outside the snapshot still raises: E-33 is a caller error worth surfacing,
        and quietly dropping it would let a shortlist be justified by a field that was
        never in the pin.
        """
        return tuple(
            self.crowding(field_id, scope=scope, snapshot_id=snapshot_id,
                          threshold=threshold, persist=persist)
            for field_id in field_ids
        )

    def multiplier(
        self, field_id: str, *, scope: FieldScope, snapshot_id: str, persist: bool = False,
    ) -> float | None:
        """The pyramid multiplier, or ``None``. **Never ``1.0`` as a stand-in.**

        ``persist`` defaults to ``False`` here because a multiplier lookup is a cheap
        read used inside scoring loops; the durable record belongs to ``crowding()``,
        which is the call that means "we consulted crowding for this decision".
        """
        read = self.crowding(field_id, scope=scope, snapshot_id=snapshot_id, persist=persist)
        return read.pyramid_multiplier

    def stored_reads(
        self, *, field_id: str | None = None, snapshot_id: str | None = None,
    ) -> tuple[dict[str, Any], ...]:
        """What was actually written, for ``explain()`` and for the tests."""
        if self.store is None:
            return ()
        return tuple(self.store.crowding_rows(field_id=field_id, snapshot_id=snapshot_id))


__all__ = [
    "BASIS_PLATFORM_REPORTED", "BASIS_UNKNOWN", "CITATION", "CrowdingReader",
    "crowded_by_count", "is_crowded", "require_full_scope",
]
