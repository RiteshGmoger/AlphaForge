from datetime import datetime, timedelta, timezone

import pytest

from core.quartermaster import HumanReviewRequired, Quartermaster, Reconciler

from tests.test_quartermaster_integration import Response, Session
from tests.test_quartermaster_reservation import config


def _stale(qm, key, state, *, progress_url=None):
    qm.store.update(
        key,
        state=state,
        progress_url=progress_url,
        created_at=(datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(),
    )


def test_reconciler_releases_reserved_and_holds_submitting(tmp_path):
    qm = Quartermaster(tmp_path / "qm.db", quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reserved = qm.reserve([config(1)])
    _stale(qm, reserved.key, "RESERVED")
    submitting = qm.reserve([config(2)])
    _stale(qm, submitting.key, "SUBMITTING")
    with pytest.raises(HumanReviewRequired) as raised:
        Reconciler(qm).run()
    report = raised.value.report
    assert report.released == 1 and report.held == 1
    assert raised.value.keys == (submitting.key,)
    assert qm.store.row(reserved.key)["state"] == "RELEASED"
    assert qm.store.row(submitting.key)["state"] == "UNKNOWN_EXTERNAL_STATE"


def test_unknown_without_progress_is_quarantined_and_never_submitted(tmp_path):
    session = Session(Response(200))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = qm.reserve([config()])
    qm.store.update(reservation.key, state="UNKNOWN_EXTERNAL_STATE")
    report = Reconciler(qm).run(raise_on_human_review=False)
    assert report.quarantined == 1 and report.human_review_required
    assert report.human_review_keys == (reservation.key,)
    assert session.calls == []


def test_known_progress_is_polled_never_resubmitted(tmp_path):
    session = Session(Response(404))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = qm.reserve([config()])
    qm.store.update(reservation.key, state="UNKNOWN_EXTERNAL_STATE", progress_url="https://progress/missing")
    report = Reconciler(qm).run()
    assert report.released == 1
    assert [call[0] for call in session.calls] == ["GET"]


def test_submitted_reservations_are_never_resubmitted(tmp_path):
    session = Session(Response(200))
    qm = Quartermaster(tmp_path / "qm.db", session=session, quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"})
    reservation = qm.reserve([config()])
    qm.store.update(reservation.key, state="SUBMITTED", progress_url="https://progress/known")
    report = Reconciler(qm).run()
    assert report.held == 1
    assert session.calls == []


def test_unknown_progress_200_releases_slot_and_pending_cache(tmp_path):
    """UNKNOWN->200 must reconcile without permanently holding capacity or pending hash rows."""
    session = Session(Response(200))
    qm = Quartermaster(
        tmp_path / "qm.db",
        session=session,
        quota_headers={"X-Ratelimit-Limit": "100", "X-Ratelimit-Remaining": "100"},
    )
    reservation = qm.reserve([config()])
    qm.store.update(
        reservation.key,
        state="UNKNOWN_EXTERNAL_STATE",
        progress_url="https://progress/known",
    )

    report = Reconciler(qm).run(raise_on_human_review=False)
    assert report.reconciled == 1
    assert [call[0] for call in session.calls] == ["GET"]
    row = qm.store.row(reservation.key)
    assert row is not None and row["state"] == "RECONCILED"
    assert qm.capacity().reserved_parents == 0

    connection = qm.store._connect()
    try:
        pending = connection.execute(
            "SELECT count(*) FROM qm_simulation_hash_cache WHERE reservation_key=? AND pending=1",
            (reservation.key,),
        ).fetchone()[0]
    finally:
        connection.close()
    assert pending == 0
