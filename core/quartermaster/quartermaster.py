"""B3 Quartermaster: the sole WorldQuant simulation submission façade."""

from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, TYPE_CHECKING
from uuid import uuid4

from ..credential_manager import AuthInteractionRequired, raise_for_auth_interaction
from ..compliance.backoff import CoordinatedBackoff
from ..worldquant.quota_model import BUCKETS
from ..worldquant.permissions import MULTI_SIMULATION
from ..worldquant.rate_limit import RateLimitSnapshot
from .capacity_ledger import CapacityLedger, CapacitySnapshot
from .errors import CacheHit, Refusal, ReservationNotFound, SubmissionResult
from .idempotency import batch_hash, config_hash, post_body, request_digest as body_digest
from .reservation_store import ReservationStore, now_iso
from .submission_buckets import BucketVerdict, SubmissionBuckets, buckets_consumed, normalize_classification
from .universe_limits import UNIVERSE_CONCURRENCY, UniverseLimits

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..contracts.dtos import QuartermasterDTO

logger = logging.getLogger(__name__)
SIMULATIONS_URL = "https://api.worldquantbrain.com/simulations"


def _canonical_payload(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError("simulation config must be a mapping or dataclass")


def platform_message(response: Any) -> str | None:
    """The platform's own `message` from a rejection body, scrubbed and fenced, or `None`.

    This exists because of what B7 cannot see. `SubmissionResult` carries a status and B3's own
    error code, and on a `4xx` that is enough for every decision except one: whether the
    platform said *"the simulation requires more resources than are available"*. That sentence
    is the entire input to B7's shrink ladder (§20.1, F-2), it arrives only in the body, and B3
    is the only side of the boundary that ever holds a body. Dropping it here made the ladder
    unreachable — a resource rejection looked exactly like a syntax error, so a batch that was
    merely too large was reported as invalid and never divided.

    Wrapped on this side of the line (S-5): by the time the text is inside a `SubmissionResult`
    it is already data-not-instructions, so no B7 code path can be the one that forgot. B7 keeps
    the *matching* — B1 owns the phrase list and `classify` owns the verdict — because a
    pre-classification here would put the decision in two modules with one phrase list between
    them.

    Returns `None` rather than an empty string on anything unreadable. An absent message is a
    fact ("the platform gave no reason"); an empty one would read as a reason it gave.
    """
    reader = getattr(response, "json", None)
    if not callable(reader):
        return None
    try:
        body = reader()
    except Exception:  # noqa: BLE001 - an unparsable rejection body is simply no message
        return None
    if not isinstance(body, Mapping):
        return None
    raw = body.get("message")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    from ..evidence.redaction import wrap_platform_text

    return wrap_platform_text(raw, source="simulations", kind="message")


@dataclass(frozen=True)
class Reservation:
    key: str
    cost: int
    parents: int
    child_count: int
    slot_ids: tuple[int, ...]
    request_digest: str
    payload: tuple[dict[str, Any], ...]
    state: str = "RESERVED"
    allowed: bool = True

    def __bool__(self) -> bool:
        return True


class Quartermaster:
    """Atomic capacity owner and only POST `/simulations` path."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        session: Any | None = None,
        request: Callable[..., Any] | None = None,
        permissions: Iterable[str] | None = None,
        max_parents: int = 8,
        project_parent_ceiling: int = 6,
        max_children: int = 10,
        safety_floor: int = 10,
        quota_headers: Mapping[str, object] | None = None,
    ) -> None:
        self.store = ReservationStore(db_path, max_parents=max_parents)
        self.session = session
        self.request = request
        self.permissions = None if permissions is None else frozenset(str(item) for item in permissions)
        self.max_parents = max_parents
        self.project_parent_ceiling = min(max_parents, project_parent_ceiling)
        self.max_children = max_children
        self.capacity_ledger = CapacityLedger(safety_floor=safety_floor)
        self.universe_limits = UniverseLimits(global_parent_cap=self.project_parent_ceiling)
        self.submission_buckets = SubmissionBuckets()
        self.backoff = CoordinatedBackoff()
        connection = self.store._connect()
        try:
            row = connection.execute(
                "SELECT * FROM qm_rate_limit_observations ORDER BY observed_at DESC LIMIT 1"
            ).fetchone()
            if row is not None:
                self.capacity_ledger.observe_headers(RateLimitSnapshot(
                    row["limit_value"], row["remaining"], row["reset_seconds"], row["observed_at"], row["source"]
                ))
        finally:
            connection.close()
        if quota_headers:
            self.observe_headers(quota_headers)

    def _remaining_in_transaction(self, connection) -> int | None:
        snapshot = self._latest_header_snapshot(connection)
        if snapshot is None or snapshot.remaining is None:
            return None
        held = int(connection.execute(
            "SELECT COALESCE(sum(cost),0) FROM qm_reservations WHERE state IN ('RESERVED','SUBMITTING','UNKNOWN_EXTERNAL_STATE','QUARANTINED')"
        ).fetchone()[0])
        spent_after = int(connection.execute(
            "SELECT COALESCE(sum(quota_cost),0) FROM qm_attempt_ledger WHERE outcome='SUBMITTED' AND recorded_at > ?",
            (snapshot.observed_at,),
        ).fetchone()[0])
        return max(0, snapshot.remaining - held - spent_after)

    def _latest_header_snapshot(self, connection) -> RateLimitSnapshot | None:
        """Synchronise this process with the latest durable header observation."""
        latest = connection.execute(
            "SELECT * FROM qm_rate_limit_observations ORDER BY observed_at DESC LIMIT 1"
        ).fetchone()
        if latest is not None:
            current = self.capacity_ledger.header_snapshot()
            if current is None or str(latest["observed_at"]) > str(current.observed_at):
                self.capacity_ledger.observe_headers(
                    RateLimitSnapshot(
                        latest["limit_value"],
                        latest["remaining"],
                        latest["reset_seconds"],
                        latest["observed_at"],
                        latest["source"],
                    )
                )
        return self.capacity_ledger.header_snapshot()

    def _cache_hits(self, connection, payloads: list[dict[str, Any]]) -> list[Any]:
        hashes = [config_hash(item) for item in payloads]
        return [
            connection.execute(
                "SELECT alpha_hashed,alpha_id,simulation_id,pending,reservation_key FROM qm_simulation_hash_cache WHERE alpha_hashed=?",
                (hashed,),
            ).fetchone()
            for hashed in hashes
        ]

    @staticmethod
    def _same_parent_settings(payloads: list[dict[str, Any]]) -> bool:
        """Validate the documented multisim parent settings before reserving."""
        if len(payloads) < 2:
            return True
        shared = ("instrumentType", "region", "delay", "language")
        first = payloads[0].get("settings") or {}
        return all(
            all((payload.get("settings") or {}).get(name) == first.get(name) for name in shared)
            for payload in payloads[1:]
        )

    def reserve(
        self,
        batch: list[Any],
        *,
        hypothesis_version_id: str = "UNKNOWN",
        family_id: str = "UNKNOWN",
    ) -> Reservation | Refusal | CacheHit:
        if not batch:
            return Refusal("batch is empty", "INVALID_BATCH")
        payloads = [_canonical_payload(item) for item in batch]
        if len(payloads) > self.max_children:
            return Refusal("batch exceeds documented maximum", "INVALID_BATCH", len(payloads))
        if not self._same_parent_settings(payloads):
            return Refusal(
                "multisim children do not share documented parent settings",
                "INVALID_BATCH",
                len(payloads),
            )
        first = payloads[0]
        settings = first.get("settings") or {}
        region = str(settings.get("region") or "UNKNOWN")
        delay = int(settings.get("delay", 1))
        universe = str(settings.get("universe") or "UNKNOWN")
        language = str(settings.get("language") or "FASTEXPR")
        parents = math.ceil(len(payloads) / self.max_children)
        key = batch_hash(payloads)
        payload_json = json.dumps(payloads, sort_keys=True, separators=(",", ":"))
        # sha256 of the exact body we will POST, not of the batch. See idempotency.py.
        request_digest = body_digest(payloads)

        with self.store.transaction() as connection:
            hits = self._cache_hits(connection, payloads)
            if all(row is not None and not row["pending"] and row["alpha_id"] for row in hits):
                return CacheHit(
                    key,
                    tuple(str(row["alpha_id"]) for row in hits),
                    tuple(str(row["simulation_id"]) for row in hits if row["simulation_id"]),
                )
            existing = connection.execute("SELECT state FROM qm_reservations WHERE key=?", (key,)).fetchone()
            if existing is not None and existing["state"] in {
                "RESERVED",
                "SUBMITTING",
                "SUBMITTED",
                "UNKNOWN_EXTERNAL_STATE",
                "QUARANTINED",
            }:
                return Refusal("identical request is already reserved or unresolved", "DUPLICATE_PENDING", len(payloads))
            if existing is not None:
                connection.execute("DELETE FROM qm_reservations WHERE key=?", (key,))
            if any(row is not None and row["pending"] for row in hits):
                return Refusal(
                    "one or more simulation configs are already pending",
                    "DUPLICATE_PENDING",
                    len(payloads),
                )
            if any(row is not None and row["alpha_id"] for row in hits):
                return Refusal(
                    "mixed cached and uncached batches must be split before reservation",
                    "PARTIAL_CACHE_HIT",
                    len(payloads),
                )
            if len(payloads) > 1 and self.permissions is not None and MULTI_SIMULATION not in self.permissions:
                return Refusal("MULTI_SIMULATION permission is absent", "NO_MULTISIM_PERMISSION", len(payloads))
            remaining = self._remaining_in_transaction(connection)
            if remaining is None:
                return Refusal("simulation quota is unknown", "QUOTA_UNKNOWN", len(payloads), None)
            if remaining - len(payloads) < self.capacity_ledger.safety_floor:
                return Refusal("simulation quota safety floor would be crossed", "QUOTA_FLOOR", len(payloads), remaining)
            active = self.store.active_parent_count(connection)
            if active + parents > self.project_parent_ceiling:
                return Refusal("no project parent capacity", "NO_CAPACITY", len(payloads), remaining)
            if not self.universe_limits.allows(universe, active, parents):
                return Refusal("universe concurrency is unavailable", "NO_CAPACITY", len(payloads), remaining, {"universe": universe})
            slots = self.store.idle_slots(
                connection,
                universe=universe,
                universe_cap=self.universe_limits.cap_for(universe),
            )[:parents]
            if len(slots) < parents:
                return Refusal("no platform parent capacity", "NO_CAPACITY", len(payloads), remaining)
            try:
                self.store.insert_reservation(
                    connection,
                    key=key,
                    state="RESERVED",
                    cost=len(payloads),
                    parents=parents,
                    child_count=len(payloads),
                    region=region,
                    delay=delay,
                    universe=universe,
                    language=language,
                    request_digest=request_digest,
                    payload_json=payload_json,
                    hypothesis_version_id=hypothesis_version_id,
                    family_id=family_id,
                    slots=slots,
                )
                for child_index, item in enumerate(payloads):
                    connection.execute(
                        """INSERT INTO qm_simulation_hash_cache
                        (alpha_hashed,date_created,reservation_key,pending,child_index)
                        VALUES(?,?,?,1,?)""",
                        (config_hash(item), now_iso(), key, child_index),
                    )
            except Exception:
                raise
        return Reservation(key, len(payloads), parents, len(payloads), tuple(slots), request_digest, tuple(payloads))

    def _http_request(self, method: str, url: str, **kwargs: Any) -> Any:
        if self.request is not None:
            return self.request(method, url, **kwargs)
        if self.session is None:
            raise RuntimeError("Quartermaster has no authenticated HTTP transport")
        request = getattr(self.session, "request", None)
        if request is not None:
            return request(method, url, **kwargs)
        if method.upper() == "POST":
            return self.session.post(url, **kwargs)
        if method.upper() == "GET":
            return self.session.get(url, **kwargs)
        raise RuntimeError(f"unsupported transport method: {method}")

    def submit(self, reservation: Reservation) -> SubmissionResult:
        row = self.store.row(reservation.key)
        if row is None:
            raise ReservationNotFound(reservation.key)
        if row["state"] != "RESERVED":
            return SubmissionResult(reservation.key, row["state"], row["progress_url"], allowed=False, error_code="INVALID_RESERVATION_STATE")
        self.store.update(reservation.key, state="SUBMITTING")
        body: Any = post_body(reservation.payload)
        try:
            response = self._http_request("POST", SIMULATIONS_URL, json=body)
            response_headers = getattr(response, "headers", {}) or {}
            observed = self.observe_headers(response_headers)
            raise_for_auth_interaction(response)
        except AuthInteractionRequired:
            self._release_pre_acceptance(reservation.key, reservation.cost, "AUTH_INTERACTION_REQUIRED")
            raise
        except Exception as exc:
            self.store.update(reservation.key, state="UNKNOWN_EXTERNAL_STATE", error_code="NETWORK_UNKNOWN", error_detail=type(exc).__name__)
            return SubmissionResult(reservation.key, "UNKNOWN_EXTERNAL_STATE", error_code="NETWORK_UNKNOWN", error_detail=type(exc).__name__, quota_cost=reservation.cost)

        status = int(getattr(response, "status_code", 0))
        if status in {403, 429} or status >= 500:
            self.backoff.record_429("worldquant-simulations")
        elif 200 <= status < 300:
            self.backoff.record_success("worldquant-simulations")
        progress_url = (getattr(response, "headers", {}) or {}).get("Location")
        if status == 201 and progress_url:
            has_remaining = any(str(key).lower() == "x-ratelimit-remaining" for key in response_headers)
            submitted_at = observed.observed_at if observed is not None and has_remaining else now_iso()
            self.store.update(reservation.key, state="SUBMITTED", progress_url=progress_url, submitted_at=submitted_at)
            with self.store.transaction() as connection:
                connection.execute("UPDATE qm_slots SET state='ACTIVE' WHERE reservation_key=?", (reservation.key,))
                connection.execute(
                    "INSERT INTO qm_attempt_ledger VALUES(?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        reservation.key,
                        row["hypothesis_version_id"],
                        row["family_id"],
                        "SUBMITTED",
                        reservation.cost,
                        "REMOTE_API",
                        submitted_at,
                    ),
                )
            return SubmissionResult(reservation.key, "SUBMITTED", progress_url, status, quota_cost=reservation.cost)
        if 400 <= status < 500:
            # The message travels with the refusal (see `platform_message`): B7's shrink ladder
            # has no other way to tell "too large" from "invalid", and the two license opposite
            # actions — divide and resubmit, or stop.
            detail = platform_message(response)
            self._release_pre_acceptance(reservation.key, reservation.cost, "HTTP_4XX", status)
            return SubmissionResult(
                reservation.key, "FAILED", status_code=status,
                error_code="PRE_ACCEPTANCE_FAILURE", error_detail=detail,
                quota_cost=0, allowed=False,
            )
        self.store.update(reservation.key, state="UNKNOWN_EXTERNAL_STATE", error_code=f"HTTP_{status or 'UNKNOWN'}", error_detail="ambiguous platform response")
        return SubmissionResult(reservation.key, "UNKNOWN_EXTERNAL_STATE", status_code=status or None, error_code="UNKNOWN_EXTERNAL_STATE", quota_cost=reservation.cost, allowed=False)

    def _release_pre_acceptance(self, key: str, cost: int, error_code: str, status: int | None = None) -> None:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT hypothesis_version_id,family_id FROM qm_reservations WHERE key=?",
                (key,),
            ).fetchone()
            self.store.release_resources(connection, key)
            connection.execute(
                "UPDATE qm_reservations SET state='FAILED', resolved_at=?, error_code=?, error_detail=? WHERE key=?",
                (now_iso(), error_code, f"HTTP {status}" if status else error_code, key),
            )
            connection.execute("DELETE FROM qm_simulation_hash_cache WHERE reservation_key=? AND pending=1", (key,))
            connection.execute(
                "INSERT INTO qm_attempt_ledger VALUES(?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    key,
                    row["hypothesis_version_id"] if row else "UNKNOWN",
                    row["family_id"] if row else "UNKNOWN",
                    "PRE_ACCEPTANCE_FAILURE",
                    0,
                    "REMOTE_API",
                    now_iso(),
                ),
            )

    def release(self, key: str, *, reason: str) -> None:
        row = self.store.row(key)
        if row is None:
            raise ReservationNotFound(key)
        if row["state"] in {"RECONCILED", "RELEASED", "FAILED"}:
            return
        if row["state"] in {"SUBMITTED", "UNKNOWN_EXTERNAL_STATE", "QUARANTINED"}:
            raise ValueError("ambiguous or accepted reservations cannot be manually released")
        with self.store.transaction() as connection:
            self.store.release_resources(connection, key)
            connection.execute("UPDATE qm_reservations SET state='RELEASED', resolved_at=?, error_detail=? WHERE key=?", (now_iso(), reason, key))
            connection.execute("DELETE FROM qm_simulation_hash_cache WHERE reservation_key=? AND pending=1", (key,))

    def record_simulation_result(
        self,
        key: str,
        *,
        alpha_ids: Iterable[str] = (),
        simulation_ids: Iterable[str] = (),
    ) -> None:
        """Finalize pending hash-cache rows after monitoring discovers IDs."""
        row = self.store.row(key)
        if row is None:
            raise ReservationNotFound(key)
        alpha_values = tuple(str(value) for value in alpha_ids)
        simulation_values = tuple(str(value) for value in simulation_ids)
        with self.store.transaction() as connection:
            hashes = connection.execute(
                """SELECT alpha_hashed FROM qm_simulation_hash_cache
                WHERE reservation_key=? ORDER BY child_index""",
                (key,),
            ).fetchall()
            for index, item in enumerate(hashes):
                alpha_id = alpha_values[index] if index < len(alpha_values) else None
                simulation_id = simulation_values[index] if index < len(simulation_values) else None
                if alpha_id is None and simulation_id is None:
                    connection.execute(
                        "DELETE FROM qm_simulation_hash_cache WHERE alpha_hashed=?",
                        (item["alpha_hashed"],),
                    )
                else:
                    connection.execute(
                        "UPDATE qm_simulation_hash_cache SET alpha_id=?, simulation_id=?, pending=0 WHERE alpha_hashed=?",
                        (alpha_id, simulation_id, item["alpha_hashed"]),
                    )
            # A terminal monitor result resolves the remote ambiguity. Release
            # the parent slot, but keep the cache row so a known alpha can be
            # reused without spending quota again.
            self.store.release_resources(connection, key)
            connection.execute(
                "UPDATE qm_reservations SET state='RECONCILED', resolved_at=? WHERE key=?",
                (now_iso(), key),
            )

    def mark_monitoring_unknown(self, key: str, *, error_detail: str) -> None:
        row = self.store.row(key)
        if row is None:
            raise ReservationNotFound(key)
        if row["state"] in {"FAILED", "RECONCILED", "RELEASED", "QUARANTINED"}:
            return
        self.store.update(
            key,
            state="UNKNOWN_EXTERNAL_STATE",
            error_code="MONITORING_UNKNOWN",
            error_detail=error_detail,
        )

    def observe_headers(self, headers: Mapping[str, object]):
        snapshot = self.capacity_ledger.observe_headers(headers)
        if snapshot is None:
            return None
        with self.store.transaction() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO qm_rate_limit_observations VALUES(?,?,?,?,?)",
                (snapshot.observed_at, snapshot.limit, snapshot.remaining, snapshot.reset_seconds, snapshot.source),
            )
        return snapshot

    def capacity(self) -> CapacitySnapshot:
        with self.store.transaction() as connection:
            active = int(connection.execute("SELECT count(*) FROM qm_slots WHERE state='ACTIVE'").fetchone()[0])
            reserved = int(connection.execute("SELECT count(*) FROM qm_slots WHERE state='RESERVED'").fetchone()[0])
            remaining = self._remaining_in_transaction(connection)
        return self.capacity_ledger.snapshot(
            active_parents=active,
            reserved_parents=reserved,
            parent_limit=self.project_parent_ceiling,
            quota_remaining=remaining,
        )

    def can_submit_alpha(self, classification: str, *, when: date | datetime | str | None = None) -> BucketVerdict:
        with self.store.transaction() as connection:
            return self._submission_verdict(connection, classification, when=when)

    def _submission_verdict(self, connection, classification: str,
                            *, when: date | datetime | str | None = None) -> BucketVerdict:
        kind = normalize_classification(classification)
        buckets = buckets_consumed(
            kind,
            pure_caps_apply=self.submission_buckets.pure_caps_apply,
        )
        day = SubmissionBuckets._day(when)
        rows = connection.execute(
            """SELECT submitted_on_date,consumed_buckets FROM qm_submission_ledger
            WHERE submitted_on_date=? OR submitted_on_date LIKE ?""",
            (day, day[:7] + "-%"),
        ).fetchall()
        for bucket in buckets:
            monthly = bucket.endswith("month")
            used = sum(
                1
                for row in rows
                if (monthly or row["submitted_on_date"] == day)
                and bucket in json.loads(row["consumed_buckets"])
            )
            if used >= BUCKETS[bucket]:
                return BucketVerdict(
                    False,
                    kind,
                    buckets,
                    f"{bucket} exhausted",
                    {bucket: used},
                )
        return BucketVerdict(True, kind, buckets)

    def record_submission(self, alpha_id: str, classification: str, approver: str, approval_hash: str,
                          *, when: date | datetime | str | None = None) -> BucketVerdict:
        if not all((alpha_id, approver, approval_hash)):
            raise ValueError("record_submission requires alpha id, human approver, and approval hash")
        day = SubmissionBuckets._day(when)
        kind = normalize_classification(classification)
        with self.store.transaction() as connection:
            verdict = self._submission_verdict(connection, kind, when=day)
            if not verdict:
                return verdict
            connection.execute(
                "INSERT INTO qm_submission_ledger VALUES(?,?,?,?,?,?,?)",
                (uuid4().hex, alpha_id, day, kind, json.dumps(verdict.buckets), approver, approval_hash),
            )
        return verdict

    def distinct_submission_days(self, quarter_prefix: str | None = None) -> int:
        connection = self.store._connect()
        try:
            if quarter_prefix:
                return int(connection.execute("SELECT count(DISTINCT submitted_on_date) FROM qm_submission_ledger WHERE submitted_on_date LIKE ?", (quarter_prefix + "%",)).fetchone()[0])
            return int(connection.execute("SELECT count(DISTINCT submitted_on_date) FROM qm_submission_ledger").fetchone()[0])
        finally:
            connection.close()

    def reconcile(self, *, now: datetime | None = None, raise_on_human_review: bool = True):
        """Resolve non-terminal reservations. Raises HumanReviewRequired by default.

        Pass `raise_on_human_review=False` for a periodic background pass that wants the
        report without an exception; the report's `human_review_keys` carry the same
        information and resources stay held either way.
        """
        from .reconciler import Reconciler

        return Reconciler(self).run(now=now, raise_on_human_review=raise_on_human_review)

    def quartermaster_dto(self) -> "QuartermasterDTO":
        """Populate B2's read-model DTO from real Quartermaster state (B3 §12.41).

        This is the only read-model adapter B3 owns; every other DTO belongs to B8.
        """
        from ..contracts.dtos import QuartermasterDTO

        snapshot = self.capacity()
        header = self.capacity_ledger.header_snapshot()
        connection = self.store._connect()
        try:
            child_counts: dict[str, int] = {
                str(row["state"]): int(row["total"])
                for row in connection.execute(
                    "SELECT state, COALESCE(sum(child_count),0) AS total FROM qm_reservations GROUP BY state"
                ).fetchall()
            }
            reservations = [
                {
                    "reservation_id": row["key"],
                    "idempotency_key": row["key"],
                    "request_digest": row["request_digest"],
                    "parent_count": int(row["parents"]),
                    "child_count": int(row["child_count"]),
                    "quota_cost": int(row["cost"]),
                    "state": row["state"],
                    "region": row["region"],
                    "universe": row["universe"],
                    "created_at": row["created_at"],
                    "progress_url": row["progress_url"] or "UNKNOWN",
                }
                for row in connection.execute(
                    "SELECT * FROM qm_reservations WHERE state NOT IN ('FAILED','RECONCILED','RELEASED') ORDER BY created_at"
                ).fetchall()
            ]
            buckets = [
                {"bucket": name, "limit": limit, "used": int(connection.execute(
                    "SELECT count(*) FROM qm_submission_ledger WHERE consumed_buckets LIKE ?",
                    (f'%"{name}"%',),
                ).fetchone()[0])}
                for name, limit in BUCKETS.items()
            ]
        finally:
            connection.close()
        reconciliation_items = [
            item for item in reservations
            if item["state"] in {"UNKNOWN_EXTERNAL_STATE", "QUARANTINED"}
        ]
        return QuartermasterDTO(
            platform_capacity={"max_parents": self.max_parents, "source": "FOUNDATION §2.1 [VERIFIED]"},
            project_capacity={"parent_ceiling": self.project_parent_ceiling, "source": "B3 PROJECT DEFAULT"},
            active_parents=snapshot.active_parents,
            reserved_parents=snapshot.reserved_parents,
            child_counts=child_counts,
            rate_limit_headers={
                "X-Ratelimit-Limit": snapshot.quota_limit if snapshot.quota_limit is not None else "UNKNOWN",
                "X-Ratelimit-Remaining": snapshot.quota_remaining if snapshot.quota_remaining is not None else "UNKNOWN",
                "X-Ratelimit-Reset": snapshot.reset_seconds if snapshot.reset_seconds is not None else "UNKNOWN",
                "captured_at": header.observed_at if header is not None else "UNKNOWN",
                "source": snapshot.source,
            },
            safety_floor=snapshot.safety_floor,
            reservations=reservations,
            reconciliation_items=reconciliation_items,
            universe_constraints=[
                {"universe": name, "concurrency_cap": cap if cap is not None else "UNKNOWN"}
                for name, cap in UNIVERSE_CONCURRENCY.items()
            ],
            simulation_quota={
                "limit": snapshot.quota_limit if snapshot.quota_limit is not None else "UNKNOWN",
                "remaining": snapshot.quota_remaining if snapshot.quota_remaining is not None else "UNKNOWN",
                "safety_floor": snapshot.safety_floor,
                "idle_parents": snapshot.idle_parents,
            },
            submission_quota={
                "pure_caps_apply": self.submission_buckets.pure_caps_apply,
                "distinct_days_all_time": self.distinct_submission_days(),
            },
            submission_buckets=buckets,
            mock_marker="",
        )
