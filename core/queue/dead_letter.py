"""B4 dead-letter helpers."""

from __future__ import annotations

from .job_store import JobStore


def sweep_dead_letters(store: JobStore) -> int:
    """Promote exhausted queued jobs to DEAD_LETTER and return count."""
    with store.transaction() as connection:
        cursor = connection.execute(
            """UPDATE jobs
            SET state='DEAD_LETTER', leased_by=NULL, lease_expires_at=NULL, heartbeat_at=NULL,
                last_error=COALESCE(last_error,'max attempts exhausted')
            WHERE state='QUEUED' AND attempts >= max_attempts"""
        )
        return int(cursor.rowcount)

