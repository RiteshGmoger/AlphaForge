"""The composition root: what got bound, where the files are, and that the queue turns.

The decisive test in this module is
`test_a_job_enqueued_through_b4_is_drained_by_a_real_b6_handler`. Before this commit nothing
in the repository had ever taken a job from `JobStore.enqueue` to `COMPLETED` outside a test
that registered its own handler: `_HANDLERS` was empty at import and both registrars had no
caller. That test uses the real registry, a real `QueueWorker`, a real `ProvenanceAuditor`
and a real `FieldStore`, and asserts the stored row.

Everything else here is one of three claims: the paths are anchored, the registration is
honest about what it could not bind, or an attempt that cannot be attributed is visible
rather than dropped.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.queue import job_kinds
from core.runtime import (
    DB_NAMES,
    PACKAGE_ROOT,
    UNIMPLEMENTED_KINDS,
    RuntimePaths,
    StartupRefused,
    attempt_ledger_sink,
    attribution_from_sim_store,
    budget_reference,
    build_runtime,
    enqueue_sink,
    provenance_from_preregistrations,
    pump,
    start,
)


class _Gateway:
    """The four documented reads, present and inert.

    A `PlatformGateway` is what decides whether B7's six kinds register at all, so wiring
    tests need one — and they need it to reach nothing. Every method raises: a wiring test
    that accidentally performed a platform read would pass while proving the opposite of what
    it claims.
    """

    def read_progress(self, *, progress_url):  # pragma: no cover - must never be called
        raise AssertionError("a wiring test reached the platform")

    def read_simulation(self, *, simulation_id):  # pragma: no cover
        raise AssertionError("a wiring test reached the platform")

    def read_alpha(self, *, alpha_id):  # pragma: no cover
        raise AssertionError("a wiring test reached the platform")

    def read_record_sets(self, *, alpha_id, name):  # pragma: no cover
        raise AssertionError("a wiring test reached the platform")


@pytest.fixture(autouse=True)
def _clean_registry():
    """B4's registry is process-global. Clearing it around every test is what stops one
    test's bound collaborators from being the handler another test's worker dispatches to."""
    job_kinds.clear_handlers()
    yield
    job_kinds.clear_handlers()


# -- the queue turns -----------------------------------------------------------


def test_a_job_enqueued_through_b4_is_drained_by_a_real_b6_handler(tmp_path):
    """One job, end to end, through every real part: the thing that had never happened.

    `AUDIT_PROVENANCE` over an empty shortlist is the smallest honest choice — it is
    deterministic, local, reaches nothing, and still exercises the whole path: the payload is
    JSON-dumped by `enqueue` and parsed back by `run_once`, the kind is looked up in the
    process-global registry, and the handler that answers is a wrapper closed over a real
    `ProvenanceAuditor` writing to a real `FieldStore`.
    """
    runtime = build_runtime(root=tmp_path)
    job_id = runtime.queue.enqueue(
        kind="AUDIT_PROVENANCE",
        payload={"fields": [], "run_id": "R-1", "scope": "USA:TOP3000:EQUITY"},
        hypothesis_version_id="HV-1",
    )

    report = pump(runtime.worker(worker_id="w1"), max_steps=5)

    assert report.stopped_because == "IDLE"
    assert (report.steps, report.completed) == (1, 1)
    assert report.clean is True
    row = runtime.queue.get(job_id)
    assert row["state"] == "COMPLETED"
    assert row["last_error"] in (None, "")
    assert json.loads(row["result_json"]) == {
        "finding_count": 0, "verdicts": {}, "unknown_count": 0, "risk_count": 0,
    }


def test_the_nine_written_handlers_register_and_the_other_nine_stay_refused(tmp_path):
    """B4 declares eighteen kinds; nine have an implementation. The report says which.

    `UNIMPLEMENTED_KINDS` is written down in `wiring.py` so this is a comparison against a
    stated expectation. If someone implements `SCOUT_FIELDS`, this fails and the constant has
    to be edited in the same change — which is the point.
    """
    runtime = build_runtime(root=tmp_path, gateway=_Gateway())
    assert len(runtime.report.registered) == 9
    assert set(runtime.report.unhandled) == set(UNIMPLEMENTED_KINDS)
    assert runtime.report.complete is False
    assert len(job_kinds.SUPPORTED_JOB_KINDS) == 18


def test_an_unimplemented_kind_is_refused_by_enqueue_rather_than_stubbed(tmp_path):
    """The honest state for a kind with no implementation is that it cannot be enqueued.

    A stub handler would make the queue offer work no part of this system can do, and the job
    would die at `run_once` after being claimed, counted and leased. Refusing at `enqueue` is
    the same refusal, made where the caller can still act on it.
    """
    runtime = build_runtime(root=tmp_path, gateway=_Gateway())
    for kind in ("SCOUT_FIELDS", "RUN_COUNCIL_SEAT", "RUN_GATE", "SENTINEL_SWEEP"):
        with pytest.raises(ValueError, match="no registered handler"):
            runtime.queue.enqueue(kind=kind, payload={}, hypothesis_version_id="HV-1")


def test_the_two_quota_kinds_stay_quartermaster_only(tmp_path):
    """I2: B4 refuses either kind a handler that does not require the Quartermaster.

    Both registrars are used rather than bypassed, so this asserts a property of the wiring
    and not of a copy of it: `register_b6_handlers` passes `requires_quartermaster=True` for
    `REFRESH_CATALOGUE_SNAPSHOT` explicitly, and `register_all` refuses to register
    `SUBMIT_BATCH` any other way.
    """
    runtime = build_runtime(root=tmp_path, gateway=_Gateway())
    assert runtime.report.quartermaster_kinds == ("REFRESH_CATALOGUE_SNAPSHOT", "SUBMIT_BATCH")
    for kind in runtime.report.quartermaster_kinds:
        assert getattr(job_kinds.handler_for(kind, quartermaster=object()), "requires_quartermaster") is True
        with pytest.raises(ValueError, match="requires a Quartermaster"):
            runtime.queue.enqueue(kind=kind, payload={}, hypothesis_version_id="HV-1")


def test_a_worker_without_the_quartermaster_can_still_drain_every_local_kind(tmp_path):
    """The screening-only process: it refuses the two quota kinds and runs the rest.

    `Runtime.worker` passes its Quartermaster by default, and `quartermaster=None` overrides
    it. That distinction is the difference between a pool that may spend quota and one that
    may not, and it is enforced by `handler_for`, not by which handlers were registered.
    """
    runtime = build_runtime(root=tmp_path, gateway=_Gateway())
    job_id = runtime.queue.enqueue(
        kind="AUDIT_PROVENANCE", payload={"fields": []}, hypothesis_version_id="HV-1"
    )
    report = pump(runtime.worker(worker_id="local-only", quartermaster=None), max_steps=3)
    assert report.completed == 1
    assert runtime.queue.get(job_id)["state"] == "COMPLETED"
    with pytest.raises(ValueError, match="requires a Quartermaster"):
        job_kinds.handler_for("SUBMIT_BATCH", quartermaster=None)


# -- why binding happens at wiring and not in the payload ----------------------


def test_a_live_collaborator_cannot_travel_in_a_payload_which_is_why_binding_exists(tmp_path):
    """B6's handlers fall back to `payload.get("funnel")`; a real queue makes that unreachable.

    `enqueue` JSON-dumps the payload, so the fallback can only ever be exercised by a direct
    call. This test is the reason `bind_b6_handlers` closes over the collaborator instead of
    trusting the documented fallback: the fallback is not wrong, it is inapplicable, and the
    difference matters when choosing how to register.
    """
    runtime = build_runtime(root=tmp_path)
    with pytest.raises(TypeError):
        runtime.queue.enqueue(
            kind="RUN_FIELD_FUNNEL",
            payload={"funnel": runtime.funnel},
            hypothesis_version_id="HV-1",
        )


def test_each_bound_handler_is_a_plain_function_b4_can_annotate(tmp_path):
    """`register_handler` does `setattr(handler, "requires_quartermaster", …)`.

    A bound method has no writable attributes, so registering `auditor.audit_fields` directly
    would raise `AttributeError` at wiring time. B7's `handlers()` already documents this; B6
    needed the same wrapper and had none.
    """
    build_runtime(root=tmp_path, gateway=_Gateway())
    for kind in ("REFRESH_CATALOGUE_SNAPSHOT", "RUN_FIELD_FUNNEL", "AUDIT_PROVENANCE"):
        handler = job_kinds.handler_for(kind, quartermaster=object())
        assert handler.__name__ == f"b6_{kind.lower()}"
        assert hasattr(handler, "requires_quartermaster")
        assert handler.__doc__  # the raw handler's contract survives the wrapper


def test_a_bound_handler_needs_no_collaborator_in_the_payload_at_all(tmp_path):
    """The positive half of the previous two tests: the payload carries data only."""
    runtime = build_runtime(root=tmp_path)
    handler = job_kinds.handler_for("AUDIT_PROVENANCE")
    assert handler({"fields": []}, None, None)["finding_count"] == 0
    with pytest.raises(ValueError, match="requires a provenance auditor"):
        from core.fields.service import audit_provenance_handler

        audit_provenance_handler({"fields": []})


def test_rebinding_in_one_process_is_reported_rather_than_silent(tmp_path):
    """Two runtimes share one registry and the last writer wins. That has to be visible.

    Nothing here prevents it — B4's registry is module state and a second `build_runtime` is a
    legitimate thing for a test or a second worker pool to do. What is not legitimate is a
    process that cannot tell which collaborators its handlers hold.
    """
    first = build_runtime(root=tmp_path / "a")
    assert first.report.rebound == ()
    second = build_runtime(root=tmp_path / "b")
    assert set(second.report.rebound) == set(first.report.registered)
    assert job_kinds.handler_for("AUDIT_PROVENANCE") is not None


# -- where the files are -------------------------------------------------------


def test_every_path_is_anchored_at_the_package_directory_not_the_working_one():
    """The bug `gui/main_window.py:229` already fixed for two databases, fixed for all seven.

    A relative database name gives a process started from a different directory a second empty
    file: every read returns nothing and the run looks like a system with no history rather
    than one that cannot find its own.
    """
    paths = RuntimePaths.anchored()
    assert paths.root == PACKAGE_ROOT
    assert PACKAGE_ROOT.name == "generation_two"
    for name in DB_NAMES:
        anchored = getattr(paths, name)
        assert anchored.is_absolute()
        assert anchored.parent == PACKAGE_ROOT


def test_the_five_existing_databases_keep_the_names_their_callers_already_use():
    """Anchoring is worthless if the runtime anchors to a *different* file.

    These five names are read out of the running application: `gui/main_window.py` opens
    `entities`, `b8`, `simulations` and the Quartermaster's `backtests`, and
    `core/research_pipeline.py` opens `governance`. A rename here would give the runtime its
    own private history and leave the GUI reading the old one.
    """
    assert DB_NAMES["entities"] == "generation_two_entities.db"
    assert DB_NAMES["b8"] == "generation_two_b8.db"
    assert DB_NAMES["simulations"] == "generation_two_simulations.db"
    assert DB_NAMES["quartermaster"] == "generation_two_backtests.db"
    assert DB_NAMES["governance"] == "generation_two_governance.db"
    assert set(DB_NAMES) == {
        "entities", "b8", "simulations", "governance", "quartermaster", "queue", "fields",
    }


def test_the_budget_gate_reads_the_quartermasters_database_so_remote_attempts_count(tmp_path):
    """I3. `budget_tracker.py:96`: without it *"every family"* is understated.

    B5 counts trials; half of them were spent by B3. A `BudgetGate` built without
    `quartermaster_db_path` reports the locally recorded half and every multiple-comparison
    correction computed from it is too loose.
    """
    runtime = build_runtime(root=tmp_path)
    assert runtime.budget.quartermaster_db_path == str(runtime.paths.quartermaster)
    assert Path(runtime.budget.db_path) == runtime.paths.governance


def test_a_custom_root_moves_every_file_together(tmp_path):
    """One anchor, so a test or a second instance cannot half-relocate a system."""
    runtime = build_runtime(root=tmp_path / "elsewhere")
    for name in DB_NAMES:
        assert getattr(runtime.paths, name).parent == (tmp_path / "elsewhere").resolve()
    assert (tmp_path / "elsewhere" / DB_NAMES["queue"]).exists()


# -- startup -------------------------------------------------------------------


def test_startup_runs_both_sequences_and_reports_each_one_separately(tmp_path):
    """B8's read-model startup and B6's §24 reconciliation are two answers, not one boolean.

    They fail for unrelated reasons — a replay that does not reproduce is a determinism failure,
    a missing trigger is a schema failure — and an operator seeing only `healthy=False` cannot
    tell which happened or what to do about it.
    """
    runtime = build_runtime(root=tmp_path)
    outcome = start(runtime)
    assert outcome.healthy is True
    assert outcome.commands_enabled is True
    assert outcome.fields_healthy is True
    assert outcome.readmodels["events_applied"] == 0
    assert outcome.fields.foreign_keys_on is True
    assert outcome.fields.missing_tables == ()
    assert outcome.fields.missing_triggers == ()
    payload = outcome.to_dict()
    assert json.loads(json.dumps(payload, default=str))["healthy"] is True


def test_startup_refuses_when_a_manifested_cache_file_does_not_match(tmp_path):
    """§24 step 6 finds a poisoned file, and `require_healthy` turns that into a refusal.

    The refusal carries the outcome, so the caller that catches it can say *which* file — a
    bare exception would leave an operator with a process that will not start and no reason.
    """
    from core.fields.cache_integrity import CsvCache

    cache_root = tmp_path / "cache"
    cache_root.mkdir()
    (cache_root / "a.csv").write_text("bytes the manifest does not vouch for")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"files": {"a.csv": {"sha256": "00" * 32}}}))

    runtime = build_runtime(
        root=tmp_path, cache=CsvCache(cache_root, manifest_path=manifest)
    )
    with pytest.raises(StartupRefused) as caught:
        start(runtime)
    assert caught.value.reason == "FIELDS_UNRECONCILED"
    assert caught.value.outcome.fields.cache_mismatches == ("a.csv",)
    assert caught.value.outcome.healthy is False

    # The same run, inspected instead of refused: a status panel needs the finding, not a raise.
    outcome = start(runtime, require_healthy=False)
    assert outcome.fields_healthy is False
    assert outcome.commands_enabled is True


def test_the_usage_audit_is_skipped_without_a_configured_threshold_and_says_so(tmp_path):
    """No document in this repository fixes an `at_risk_threshold`, so nothing here picks one.

    `DISABLE_ABOVE = 0.30` is the platform's ceiling, not a warning level. Choosing a number
    would be a policy nobody set, so the monitor is opt-in and its absence is reported.
    """
    without = build_runtime(root=tmp_path / "a")
    assert without.monitor is None
    assert without.report.usage_monitor is False
    assert start(without).fields.usage_findings == ()

    with_monitor = build_runtime(root=tmp_path / "b", at_risk_threshold=0.20)
    assert with_monitor.monitor is not None
    assert with_monitor.report.usage_monitor is True
    assert with_monitor.funnel.usage_monitor is with_monitor.monitor


def test_boot_builds_then_starts_and_routes_each_keyword_to_the_right_half(tmp_path):
    from core.runtime import boot

    runtime, outcome = boot(root=tmp_path, gateway=_Gateway(), require_healthy=True)
    assert outcome.healthy is True
    assert len(runtime.report.registered) == 9
    assert runtime.paths.root == tmp_path.resolve()


def test_without_a_platform_boundary_b7s_kinds_stay_unregistered_and_nothing_pretends(tmp_path):
    """The ordinary CI shape, reported rather than simulated.

    No session means no `PlatformGateway`, which means no `SimulationJobs`, which means B7's
    six kinds cannot be enqueued. `attempt_ledger_wired` is false with them, because the ledger
    exists only inside the object that would have used it.
    """
    runtime = build_runtime(root=tmp_path)
    assert runtime.jobs is None
    assert runtime.report.platform_boundary is False
    assert runtime.report.submission_handle is False
    assert runtime.report.attempt_ledger_wired is False
    assert set(runtime.report.unhandled) == set(UNIMPLEMENTED_KINDS) | {
        "SUBMIT_BATCH", "POLL_PARENT", "FETCH_CHILD", "FETCH_RECORD_SETS",
        "LOCAL_SCREEN", "RECONCILE",
    }


# -- I3: every attempt counted, and every uncounted one visible ----------------


class _Gate:
    """`BudgetGate.record_attempt`'s shape, recorded rather than performed."""

    def __init__(self, *, raises: Exception | None = None) -> None:
        self.calls: list[dict] = []
        self._raises = raises

    def record_attempt(self, family_id, **kwargs):
        if self._raises is not None:
            raise self._raises
        self.calls.append({"family_id": family_id, **kwargs})
        return {"ok": True}


LEDGER_ROW = {
    "ledger_row_key": "SIM-9",
    "outcome": "COMPLETE",
    "simulation_path": "REMOTE",
    "config_hash": "cfg-hash",
    "hypothesis_version_id": "HV-1",
    "correlation_id": "CORR-1",
    "child_index": 0,
    "alpha_id": "ALPHA-7",
    "quota_cost": 1,
    "reason_code": None,
}


def test_one_settled_child_becomes_one_trial_keyed_by_the_platforms_own_id():
    """`child_fanout.py:598` fixes the key and states the arithmetic.

    A fresh uuid would make every replay of a `FETCH_CHILD` a new trial and B5's correction
    would loosen on each retry. The reservation id is forwarded for the mirror-image reason:
    `record_attempt` reserves a fresh trial when given none, so omitting it would charge a
    second trial for a simulation whose budget was reserved before the POST.
    """
    gate = _Gate()
    sink = attempt_ledger_sink(gate, attribution=lambda row: ("FAM-1", "RES-2"))
    sink(LEDGER_ROW)
    assert gate.calls == [{
        "family_id": "FAM-1",
        "outcome": "COMPLETE",
        "simulation_path": "REMOTE",
        "config_hash": "cfg-hash",
        "reason": None,
        "reservation_id": "RES-2",
        "attempt_key": "SIM-9",
    }]


def test_an_unattributable_attempt_is_reported_and_never_charged_to_a_guess():
    """A wrong family charges the trial to the wrong correction — worse than a visible gap."""
    gate = _Gate()
    seen: list[tuple[str, dict]] = []
    sink = attempt_ledger_sink(
        gate,
        attribution=lambda row: (None, None),
        on_skip=lambda reason, row: seen.append((reason, dict(row))),
    )
    sink(LEDGER_ROW)
    assert gate.calls == []
    assert [reason for reason, _ in seen] == ["ATTEMPT_FAMILY_UNRESOLVED"]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (KeyError("FAM-1"), "ATTEMPT_FAMILY_NOT_REGISTERED"),
        (RuntimeError("statistical budget refused attempt"), "ATTEMPT_REFUSED:RuntimeError"),
    ],
)
def test_a_refused_attempt_is_recorded_and_never_raised_into_the_job(error, reason):
    """The attempt already happened on the platform; a raise here would lose the answer.

    `record_attempt` emits its own `BudgetExhausted` event outside the transaction, so the
    refusal is in B5's audit trail whatever happens to the exception — and exhaustion still
    stops the run through `BudgetGate.state(family_id).exhausted`, the designed path.
    """
    seen: list[str] = []
    sink = attempt_ledger_sink(
        _Gate(raises=error),
        attribution=lambda row: ("FAM-1", "RES-2"),
        on_skip=lambda why, row: seen.append(why),
    )
    sink(LEDGER_ROW)  # must not raise
    assert seen == [reason]


def test_a_skip_notice_carries_no_config_hash_and_no_alpha_id():
    """A ledger row names an alpha and a configuration; a skip notice does not need either.

    The rule is I7's shape applied one level out: a surface that does not need a value should
    not be the place someone later finds it.
    """
    seen: list[dict] = []
    sink = attempt_ledger_sink(
        _Gate(),
        attribution=lambda row: (None, None),
        on_skip=lambda reason, row: seen.append(dict(row)),
    )
    sink(LEDGER_ROW)
    assert set(seen[0]) == {
        "ledger_row_key", "correlation_id", "outcome", "simulation_path",
    }
    assert "cfg-hash" not in json.dumps(seen)
    assert "ALPHA-7" not in json.dumps(seen)


def test_a_ledger_with_no_skip_sink_still_never_raises():
    """`on_skip=None` is the default and must not turn a refusal into a failed job."""
    attempt_ledger_sink(_Gate(), attribution=lambda row: (None, None))(LEDGER_ROW)


class _SimRows:
    """The three `SimStore` reads the attribution chain makes, over dicts."""

    def __init__(self, *, child=None, batch=None, journal=None) -> None:
        self._child, self._batch, self._journal = child, batch, journal

    def batch_child_for_correlation(self, correlation_id):
        return self._child

    def batch(self, batch_id):
        return self._batch

    def journal_row(self, idempotency_key, attempt_ordinal):
        return self._journal


class _Reservations:
    """`BudgetGate.reservation_for_reference`, over one dict keyed by reference string."""

    def __init__(self, held=None, *, raises=False) -> None:
        self._held = dict(held or {})
        self._raises = raises
        self.asked: list[str] = []

    def reservation_for_reference(self, reference_id):
        self.asked.append(reference_id)
        if self._raises:
            raise RuntimeError("the governance database is unreachable")
        found = self._held.get(reference_id)
        return SimpleNamespace(reservation_id=found) if found else None


def test_attribution_walks_the_four_stored_hops_and_invents_nothing():
    """`correlation_id` → child → batch → journal, then B5 for the reservation that matches.

    Every hop is a row this repository already writes, which is why this resolver can exist at
    all: B7 cannot see a family, and B5 cannot be told a guessed one. The reservation is looked
    up rather than read out of the journal, because the journal's own ``reservation_id`` is the
    *Quartermaster's* slot key — `record_attempt` refuses one it did not issue.
    """
    store = _SimRows(
        child={"batch_id": "B-1"},
        batch={"idempotency_key": "IDEM-1", "attempt_ordinal": 1},
        journal={
            "family_id": "FAM-1",
            "reservation_id": "SLOT-2",
            "hypothesis_version_id": "HV-1",
            "attempt_ordinal": 1,
        },
    )
    reservations = _Reservations({budget_reference("HV-1", 1): "B5-RES-7"})
    resolver = attribution_from_sim_store(store, budget=reservations)
    assert resolver(LEDGER_ROW) == ("FAM-1", "B5-RES-7")
    assert reservations.asked == ["b5:HV-1:1"]


def test_the_platform_slot_key_in_the_journal_is_never_handed_to_b5():
    """The defect this lookup exists to close: `SLOT-2` is B3's, and B5 raises on it.

    `budget_reservation.py` refuses an attempt whose ``reservation_id`` names no live
    `gov_budget_reservation` row — "attempt requires a live matching reservation". Returning the
    journal's column would make *every* trial record raise, which the ledger sink records as a
    skip, so the visible symptom is a multiple-comparison denominator that stays at zero.
    """
    store = _SimRows(
        child={"batch_id": "B-1"},
        batch={"idempotency_key": "IDEM-1", "attempt_ordinal": 1},
        journal={
            "family_id": "FAM-1",
            "reservation_id": "SLOT-2",
            "hypothesis_version_id": "HV-1",
            "attempt_ordinal": 1,
        },
    )
    family, reservation = attribution_from_sim_store(store, budget=_Reservations())(LEDGER_ROW)
    assert (family, reservation) == ("FAM-1", None)
    assert reservation != "SLOT-2"


@pytest.mark.parametrize("budget", [None, _Reservations(raises=True)])
def test_no_reachable_budget_leaves_the_reservation_unstated(budget):
    """`None` charges the trial late; a wrong id would not charge it at all.

    `record_attempt` reserves one fresh trial when it is given no reservation, so a settled child
    is still counted. A `reservation_id` it refuses loses the row entirely, and a lost row
    understates the search I3 exists to count.
    """
    store = _SimRows(
        child={"batch_id": "B-1"},
        batch={"idempotency_key": "IDEM-1", "attempt_ordinal": 1},
        journal={
            "family_id": "FAM-1",
            "reservation_id": "SLOT-2",
            "hypothesis_version_id": "HV-1",
            "attempt_ordinal": 1,
        },
    )
    assert attribution_from_sim_store(store, budget=budget)(LEDGER_ROW) == ("FAM-1", None)


def test_the_budget_reference_is_the_one_string_both_sides_compute():
    """The controller builds it before the POST; the attribution rebuilds it from stored rows.

    It has to be derivable on both sides or the join cannot exist: B5's reservation id is minted
    inside `reserve`, and B7 never sees it. ``(version, ordinal)`` is stored by `sim_batch` and
    by the submission journal, so both callers can compute the same key without being told.
    """
    assert budget_reference("HV-1", 1) == "b5:HV-1:1"
    assert budget_reference("HV-1", "2") == "b5:HV-1:2"
    assert budget_reference("HV-1", 1) != budget_reference("HV-1", 2)
    assert budget_reference("HV-2", 1) != budget_reference("HV-1", 1)


# -- the provenance a packet cites ---------------------------------------------


class _Preregs:
    """`PreregistrationStore.for_family`, over one record, with its two failure modes."""

    def __init__(self, record=None, *, missing=False, raises=False) -> None:
        self._record, self._missing, self._raises = record, missing, raises

    def for_family(self, family_id):
        if self._raises:
            raise RuntimeError("the governance database is unreachable")
        if self._missing:
            raise KeyError(family_id)
        return self._record


def _record(state="FROZEN"):
    return SimpleNamespace(
        preregistration_id="PREREG-1", rule_bundle_hash="sha256:bundle", state=state
    )


def test_a_frozen_preregistration_is_what_a_packet_may_cite():
    """The two fields `PacketBuilder` needs, and nothing else from the record.

    B7 stores neither a prereg id nor a rule-bundle hash, so without this lookup
    `FETCH_RECORD_SETS` returns `PROVENANCE_UNAVAILABLE` and no packet is ever built — which is
    exactly what happened before this seam existed: the pipeline ran every job and produced no
    evidence.
    """
    skips: list[tuple[str, dict]] = []
    lookup = provenance_from_preregistrations(
        _Preregs(_record()), on_skip=lambda reason, row: skips.append((reason, dict(row)))
    )
    assert lookup("FAM-1") == {
        "preregistration_id": "PREREG-1",
        "rule_bundle_hash": "sha256:bundle",
    }
    assert skips == []


@pytest.mark.parametrize(
    ("store", "reason"),
    [
        (_Preregs(_record("DRAFT")), "PROVENANCE_NOT_FROZEN"),
        (_Preregs(_record("SUPERSEDED")), "PROVENANCE_NOT_FROZEN"),
        (_Preregs(missing=True), "PROVENANCE_NO_PREREGISTRATION"),
        (_Preregs(raises=True), "PROVENANCE_LOOKUP_FAILED"),
    ],
)
def test_an_uncitable_preregistration_is_refused_with_a_distinguishable_reason(store, reason):
    """A `DRAFT` can still be edited, so a packet citing one is a claim the store cannot back.

    All four refusals reach B7 as the same `PROVENANCE_UNAVAILABLE` reason code, which cannot
    tell "no preregistration" from "not frozen yet" — and those call for opposite responses. So
    the distinction is reported here, where it is still known.
    """
    skips: list[tuple[str, dict]] = []
    lookup = provenance_from_preregistrations(
        store, on_skip=lambda code, row: skips.append((code, dict(row)))
    )
    assert lookup("FAM-1") is None
    assert [code for code, _ in skips] == [reason]
    assert skips[0][1]["family_id"] == "FAM-1"


def test_the_provenance_lookup_never_fails_the_job_that_reads_it():
    """An observer that raises must not turn a packet build into a dead-lettered job."""

    def explode(reason, row):
        raise RuntimeError("the observer is broken")

    lookup = provenance_from_preregistrations(_Preregs(missing=True), on_skip=explode)
    assert lookup("FAM-1") is None
    assert lookup("") is None


@pytest.mark.parametrize(
    "store",
    [
        _SimRows(child=None),
        _SimRows(child={"batch_id": "B-1"}, batch=None),
        _SimRows(child={"batch_id": "B-1"}, batch={"idempotency_key": None, "attempt_ordinal": 1}),
        _SimRows(
            child={"batch_id": "B-1"},
            batch={"idempotency_key": "IDEM-1", "attempt_ordinal": 1},
            journal={"family_id": "", "reservation_id": ""},
        ),
    ],
)
def test_a_broken_hop_yields_no_attribution_rather_than_a_partial_one(store):
    assert attribution_from_sim_store(store)(LEDGER_ROW) == (None, None)


def test_a_reservation_is_never_carried_over_from_a_different_attempt():
    """The family may come from the row when the chain is short; the reservation may not.

    A `reservation_id` identifies one reserved trial. Reusing one across attempts would let two
    children settle against a single reservation, and B5's remaining count would stop matching
    the number of simulations that ran.
    """
    resolver = attribution_from_sim_store(_SimRows(child=None))
    assert resolver({**LEDGER_ROW, "correlation_id": "", "family_id": "FAM-9"}) == ("FAM-9", None)
    assert resolver({**LEDGER_ROW, "family_id": "FAM-9"}) == ("FAM-9", None)


# -- the enqueue seam ----------------------------------------------------------


def test_the_enqueue_sink_is_how_b7_reaches_b4_without_holding_a_job_store(tmp_path):
    """`reconciler.py:98`: a `JobStore` handed to B7 would bring `quartermaster=` with it.

    So B7 emits `(kind, payload)` and this adapter supplies everything else B4 needs. The
    lineage columns are read from the payload when present because B7's chained payloads are
    id-only by design — the lineage lives in the `SimStore` rows those ids point at, and
    copying a guess into the queue row would put a second, divergent answer beside the real one.
    """
    runtime = build_runtime(root=tmp_path, gateway=_Gateway())
    sink = enqueue_sink(runtime.queue, quartermaster=object())

    sink("POLL_PARENT", {"parent_id": "P-1"})
    sink("FETCH_CHILD", {"child_id": "C-1", "hypothesis_version_id": "HV-1",
                         "program_id": "PROG-1", "family_id": "FAM-1"})

    rows = {row["kind"]: row for row in runtime.queue.list_jobs(state="QUEUED")}
    assert set(rows) == {"POLL_PARENT", "FETCH_CHILD"}
    assert json.loads(rows["POLL_PARENT"]["payload_json"]) == {"parent_id": "P-1"}
    assert rows["POLL_PARENT"]["hypothesis_version_id"] in (None, "")
    assert rows["FETCH_CHILD"]["hypothesis_version_id"] == "HV-1"
    assert rows["FETCH_CHILD"]["program_id"] == "PROG-1"
    assert rows["FETCH_CHILD"]["family_id"] == "FAM-1"


def test_the_enqueue_sink_carries_the_quartermaster_so_a_quota_kind_is_not_refused(tmp_path):
    """`enqueue` calls `ensure_enqueuable`, which refuses `SUBMIT_BATCH` without one.

    B7 chaining a submission is a real path, and a sink that dropped the Quartermaster would
    turn it into a `ValueError` inside a handler rather than a job.
    """
    runtime = build_runtime(root=tmp_path, gateway=_Gateway())
    with_qm = enqueue_sink(runtime.queue, quartermaster=object())
    with_qm("SUBMIT_BATCH", {"batch_hash": "H-1"})
    assert len(runtime.queue.list_jobs(state="QUEUED")) == 1

    without = enqueue_sink(runtime.queue, quartermaster=None)
    with pytest.raises(ValueError, match="requires a Quartermaster"):
        without("SUBMIT_BATCH", {"batch_hash": "H-2"})
