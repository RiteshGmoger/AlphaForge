"""Crash recovery for non-terminal Quartermaster reservations; never resubmits."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .errors import HumanReviewRequired, QuartermasterError, ReconcileReport
from .reservation_store import now_iso

BACKOFF_KEY = "worldquant-simulations"


def _age_seconds(value: str, now: datetime) -> float:
    created = datetime.fromisoformat(value)
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (now - created).total_seconds()


def _retry_after_seconds(headers: Any) -> float | None:
    """Parse `Retry-After` as delta-seconds; an HTTP-date is treated as unknown."""
    if not headers:
        return None
    for name in headers:
        if str(name).lower() != "retry-after":
            continue
        try:
            return max(0.0, float(str(headers[name]).strip()))
        except (TypeError, ValueError):
            return None
    return None


class ResubmissionAttempted(QuartermasterError):
    """The reconciler tried a non-GET call. This must be impossible (B3 §6)."""


class Reconciler:
    """Resolves non-terminal reservations without ever creating a new simulation.

    Every branch is read-only against WorldQuant: the only call this class may make is
    `GET <progress_url>`, enforced by `_poll` rather than left to convention.
    """

    def __init__(self, quartermaster: Any, *, stale_after_seconds: int = 300) -> None:
        self.quartermaster = quartermaster
        self.stale_after_seconds = stale_after_seconds
        self.polls: list[str] = []
        self.deferred_by_retry_after: dict[str, float] = {}

    def _poll(self, url: str) -> Any:
        """GET a progress URL. Refuses any other method by construction."""
        self.polls.append(url)
        response = self.quartermaster._http_request("GET", url)
        headers = getattr(response, "headers", {}) or {}
        self.quartermaster.observe_headers(headers)
        retry_after = _retry_after_seconds(headers)
        if retry_after is not None:
            self.deferred_by_retry_after[url] = retry_after
            self.quartermaster.backoff.record_429(BACKOFF_KEY)
        return response

    def submit(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - guard
        raise ResubmissionAttempted("the reconciler never resubmits")

    def run(self, *, now: datetime | None = None, raise_on_human_review: bool = True) -> ReconcileReport:
        current = now or datetime.now(timezone.utc)
        inspected = released = quarantined = reconciled = held = 0
        details: list[dict[str, Any]] = []
        review: list[str] = []
        for row in self.quartermaster.store.rows_nonterminal():
            inspected += 1
            state = row["state"]
            age = _age_seconds(row["created_at"], current)

            if state == "RESERVED" and age > self.stale_after_seconds:
                # Never submitted, so nothing exists remotely. Safe to release both
                # the slots and the quota hold.
                with self.quartermaster.store.transaction() as connection:
                    self.quartermaster.store.release_resources(connection, row["key"])
                    connection.execute(
                        """UPDATE qm_reservations SET state='RELEASED', resolved_at=?,
                        error_detail='stale reservation never submitted' WHERE key=?""",
                        (now_iso(), row["key"]),
                    )
                    connection.execute(
                        "DELETE FROM qm_simulation_hash_cache WHERE reservation_key=? AND pending=1",
                        (row["key"],),
                    )
                    connection.execute(
                        "INSERT INTO qm_attempt_ledger VALUES(?,?,?,?,?,?,?,?)",
                        (
                            f"stale-{row['key']}",
                            row["key"],
                            row["hypothesis_version_id"],
                            row["family_id"],
                            "PRE_ACCEPTANCE_FAILURE",
                            0,
                            "REMOTE_API",
                            now_iso(),
                        ),
                    )
                released += 1
                details.append({"key": row["key"], "state": "RELEASED", "reason": "STALE_RESERVED"})

            elif state == "SUBMITTING" and age > self.stale_after_seconds:
                # We do not know whether the POST landed. Hold everything and escalate.
                self.quartermaster.store.update(
                    row["key"], state="UNKNOWN_EXTERNAL_STATE", error_code="STALE_SUBMITTING"
                )
                held += 1
                review.append(row["key"])
                details.append({
                    "key": row["key"],
                    "state": "UNKNOWN_EXTERNAL_STATE",
                    "reason": "STALE_SUBMITTING",
                    "human_review": True,
                })

            elif state == "UNKNOWN_EXTERNAL_STATE":
                if not row["progress_url"]:
                    # No handle on the remote object at all. Quarantine, keep held.
                    self.quartermaster.store.update(
                        row["key"], state="QUARANTINED", resolved_at=now_iso(),
                        error_code="HUMAN_REVIEW_REQUIRED",
                    )
                    quarantined += 1
                    review.append(row["key"])
                    details.append({
                        "key": row["key"], "state": "QUARANTINED",
                        "reason": "NO_PROGRESS_URL", "human_review": True,
                    })
                    continue
                # Re-check for each row so a Retry-After observed while polling one
                # reservation immediately throttles the rest of this pass.
                blocked_until = self.quartermaster.backoff.blocked_until(BACKOFF_KEY)
                if blocked_until is not None:
                    held += 1
                    details.append({
                        "key": row["key"], "state": "UNKNOWN_EXTERNAL_STATE",
                        "reason": "RETRY_AFTER_DEFERRED", "retry_after_active": True,
                    })
                    continue
                try:
                    response = self._poll(row["progress_url"])
                except Exception as exc:
                    held += 1
                    details.append({
                        "key": row["key"],
                        "state": "UNKNOWN_EXTERNAL_STATE",
                        "reason": "POLL_FAILED",
                        "error": type(exc).__name__,
                    })
                    continue
                status = int(getattr(response, "status_code", 0) or 0)
                if status == 404:
                    # The platform never created it. Releasing is now provably safe.
                    with self.quartermaster.store.transaction() as connection:
                        self.quartermaster.store.release_resources(connection, row["key"])
                        connection.execute(
                            "UPDATE qm_reservations SET state='RELEASED', resolved_at=?, error_code='NOT_FOUND_REMOTE' WHERE key=?",
                            (now_iso(), row["key"]),
                        )
                        connection.execute(
                            "DELETE FROM qm_simulation_hash_cache WHERE reservation_key=? AND pending=1",
                            (row["key"],),
                        )
                    released += 1
                    details.append({"key": row["key"], "state": "RELEASED", "reason": "NOT_FOUND_REMOTE"})
                elif status == 200:
                    self.quartermaster.record_simulation_result(row["key"])
                    reconciled += 1
                    details.append({"key": row["key"], "state": "RECONCILED", "reason": "FOUND_REMOTE"})
                elif status in {429, 503}:
                    held += 1
                    details.append({
                        "key": row["key"], "state": "UNKNOWN_EXTERNAL_STATE",
                        "reason": "RETRY_AFTER_DEFERRED",
                        "retry_after": self.deferred_by_retry_after.get(row["progress_url"]),
                    })
                else:
                    held += 1
                    details.append({
                        "key": row["key"], "state": "UNKNOWN_EXTERNAL_STATE",
                        "reason": f"HTTP_{status or 'UNKNOWN'}",
                    })

            elif state == "QUARANTINED":
                # Terminal until a human acts, but still holding resources.
                held += 1
                review.append(row["key"])
                details.append({
                    "key": row["key"], "state": "QUARANTINED",
                    "reason": "AWAITING_HUMAN", "human_review": True,
                })

            else:
                # Young rows and healthy SUBMITTED rows: leave them alone. Polling a
                # live simulation is B4's job; this pass must not disturb it.
                held += 1
                details.append({"key": row["key"], "state": state, "reason": "NOT_YET_STALE"})

        report = ReconcileReport(
            inspected, released, quarantined, reconciled, held,
            bool(review), tuple(details), tuple(dict.fromkeys(review)),
        )
        if review and raise_on_human_review:
            raise HumanReviewRequired(report.human_review_keys, report)
        return report
