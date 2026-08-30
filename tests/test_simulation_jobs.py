"""`core.simulation.jobs` — the six B4 handlers and the four adapters under them.

This is the only B7 test file that drives the module which knows B4 exists. Everything else
tests a collaborator in isolation; here the collaborators are real and only the two *outside*
seams are doubled: B3's narrow submission handle and the read-only platform gateway. The
store, the journal, the quarantine, the poller, the fan-out, the reconciler, the packer, the
shrink ladder and the classifier are all the production objects, because the questions this
file has to answer are about ordering across them.

Three things are deliberate about the doubles.

**B3's answers are B3's own dataclasses.** `Reservation`, `Refusal`, `CacheHit` and
`SubmissionResult` are imported, never re-implemented, so a change to B3's answer shape breaks
these tests instead of passing against last month's B3. `CacheHit` having no `child_count` is
not a convenience of the double — it is the real class, and it is what `_submit_one` branches
on.

**A resource error is built the way the platform produces one.** `platform_message` fences the
body at B3's boundary and `response_from_result` admits a detail as `message_wrapped` only when
it arrives fenced; a test that wrote the phrase into `error_code` would exercise a path the
platform cannot reach. The unmatched-message twin (`unmatched_answer`) is the other half of
P-5: the same 400, a message that is *not* on B1's phrase list, and therefore no shrink.

**The checkpoint double is B4-shaped, not B7-shaped.** B4's checkpoint is `step()` plus
`save(step, state)` plus `resume() -> (step, partial)`; `b7_support.Checkpoint` is the B7 shape
that `ParentPoller` and `ChildFanout` see *after* `_Checkpoint` has translated it. Using the
B7 one here would let a broken adapter pass, because `_Checkpoint.save` swallows the
`TypeError` a one-argument `save` raises.
"""

from __future__ import annotations

import ast
import json
import pathlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

import pytest

from core.evidence.record_sets import RECORD_SET_COUNT
from core.quartermaster.errors import CacheHit, Refusal, SubmissionResult
from core.quartermaster.quartermaster import Reservation, platform_message
from core.simulation import determinism, jobs as J, resource_shrink
from core.simulation.classify import RESOURCE_ERROR_PHRASES
from core.simulation.contracts import Batch, PlatformResponse, SimulationConfig
from core.simulation.errors import MalformedResponse, SimulationError
from core.simulation.sim_store import SimStore
from core.simulation.submission_journal import SubmissionJournal
from core.simulation.unknown_state import Quarantine
from tests.b7_support import (
    PROGRESS_URL, Clock, Events, ReadGateway, Sleeps, Token, at, config, progress,
)

JOBS_SOURCE = pathlib.Path(J.__file__)


# -- B3's answers, built the way B3 builds them -------------------------------


class Rejection:
    """The minimum a platform 4xx body is, for `platform_message`: something with `json()`.

    B3 wraps this at its own boundary. B7 never sees the dict — it sees the fenced string —
    and building the fence any other way would test a shape production cannot produce.
    """

    def __init__(self, body: Mapping[str, Any]) -> None:
        self._body = dict(body)

    def json(self) -> dict[str, Any]:
        return dict(self._body)


def fenced(message: str) -> str:
    return platform_message(Rejection({"message": message}))


def resource_answer(key: str = "res-1") -> SubmissionResult:
    """A 400 whose fenced message is on B1's phrase list, so `classify` says `RESOURCE`.

    `error_code` is deliberately empty. `response_from_result` prefers a code when it has one,
    and a code would make `is_resource_error` match on the code rather than on the message —
    which is the easier path and not the one the platform uses.
    """
    return SubmissionResult(
        key=key, state="FAILED", status_code=400,
        error_detail=fenced(RESOURCE_ERROR_PHRASES[0]),
    )


def unmatched_answer(key: str = "res-1") -> SubmissionResult:
    """P-5's other half: the same 400, a message B1 does not list, no shrink.

    "Simulation exceeded memory limit" reads like a resource problem to a human and is not one
    to `is_resource_error`. Guessing at it would put B7 down the ladder on any message with the
    word *memory* in it, and a shrink is a second POST.
    """
    return SubmissionResult(
        key=key, state="FAILED", status_code=400,
        error_detail=fenced("Simulation exceeded memory limit"),
    )


class Handle:
    """B3's four-member seam, with two independent scripts whose last entry repeats.

    Repeating rather than exhausting, for the same reason `ReadGateway` repeats its last poll
    answer: a shrink descends seventeen submissions deep and a script that ran out would end
    the descent for a reason the test did not choose.

    `reserved` is a list of *sizes*, and it is the assertion for §14 test 18 — a re-reservation
    at the new cost is visible as a smaller number, and nothing else in B7 records it. The
    payload shape is checked here rather than in a test of its own because this is where the
    platform would see it: three keys, and eleven settings inside them (§11, U-5).
    """

    def __init__(self, *, reserve: tuple[str, ...] = ("OK",), submit: tuple[str, ...] = ("SENT",)):
        self._reserve = list(reserve) or ["OK"]
        self._submit = list(submit) or ["SENT"]
        self.reserved: list[int] = []
        self.payloads: list[Any] = []
        self.submitted: list[str] = []
        self.released: list[tuple[str, str]] = []
        self.families: list[tuple[str, str]] = []

    @staticmethod
    def _next(script: list[str]) -> str:
        return script.pop(0) if len(script) > 1 else script[0]

    def reserve(
        self, batch: Any, *, hypothesis_version_id: str = "UNKNOWN", family_id: str = "UNKNOWN"
    ) -> Any:
        assert isinstance(batch, list) and batch, batch
        for item in batch:
            assert set(item) == {"type", "settings", "regular"}, item
            assert len(item["settings"]) == 11, item["settings"]
        self.reserved.append(len(batch))
        self.payloads.append(batch)
        self.families.append((hypothesis_version_id, family_id))
        word = self._next(self._reserve)
        if word == "REFUSE":
            return Refusal(reason="no capacity", code="NO_CAPACITY", requested_cost=len(batch))
        if word == "CACHE":
            return CacheHit(key="cached", alpha_ids=("aAAA111",))
        return Reservation(
            key=f"res-{len(self.reserved)}",
            cost=len(batch),
            parents=1,
            child_count=len(batch),
            slot_ids=tuple(range(len(batch))),
            request_digest="digest",
            payload=tuple(batch),
        )

    def submit(self, reservation: Any) -> SubmissionResult:
        self.submitted.append(reservation.key)
        word = self._next(self._submit)
        if word == "SENT":
            return SubmissionResult(
                key=reservation.key, state="SUBMITTED", progress_url=PROGRESS_URL,
                status_code=201, quota_cost=int(reservation.child_count),
            )
        if word == "REJECT":
            return SubmissionResult(
                key=reservation.key, state="FAILED", status_code=422,
                error_code="PRE_ACCEPTANCE_FAILURE",
            )
        if word == "429":
            return SubmissionResult(
                key=reservation.key, state="FAILED", status_code=429, error_code="RATE_LIMITED",
            )
        if word == "403":
            return SubmissionResult(
                key=reservation.key, state="FAILED", status_code=403, error_code="FORBIDDEN",
            )
        if word == "500":
            return SubmissionResult(
                key=reservation.key, state="UNKNOWN_EXTERNAL_STATE", status_code=500,
                error_code="HTTP_500",
            )
        if word == "RESOURCE":
            return resource_answer(reservation.key)
        if word == "UNMATCHED":
            return unmatched_answer(reservation.key)
        raise AssertionError(f"unscripted submit arm {word!r}")

    def release(self, key: str, *, reason: str) -> None:
        self.released.append((str(key), str(reason)))

    def capacity(self) -> dict[str, Any]:
        return {"parents_in_flight": len(self.submitted)}


class B4Checkpoint:
    """B4's checkpoint, not B7's: `step()`, `save(step, state)`, `resume() -> (step, partial)`.

    The distinction is the whole point of the double. `_Checkpoint` swallows a save that
    raises, so an adapter that called B7's one-argument `save(state)` would look like it worked
    against `b7_support.Checkpoint` and would silently write nothing here.
    """

    def __init__(self, state: Mapping[str, Any] | None = None, *, step: int = 0) -> None:
        self.state = dict(state or {})
        self._step = int(step)
        self.saves: list[tuple[int, dict[str, Any]]] = []
        self.resumes = 0

    def step(self) -> int:
        return self._step

    def resume(self) -> tuple[int, dict[str, Any]]:
        self.resumes += 1
        return (self._step, dict(self.state))

    def save(self, step: int, state: Mapping[str, Any]) -> None:
        self._step = int(step)
        # Snapshotted through JSON because that is what B4 does: `JobStore` serialises the
        # payload on the way in. A shallow `dict(state)` would alias the caller's own
        # `settled_keys` list and every recorded save would show the final value.
        self.state = json.loads(json.dumps(dict(state)))
        self.saves.append((int(step), json.loads(json.dumps(dict(state)))))


class Hostile:
    """A checkpoint and token that raise on every read. Both must degrade, neither may fail a job.

    D-2: the checkpoint is an optimisation and never the record, so an unreadable one means
    "start from the rows". An unreadable *token* is not a cancellation — treating it as one
    would abandon work whose rows are already committed.
    """

    def step(self) -> int:
        raise RuntimeError("checkpoint table is unreadable")

    def resume(self) -> Any:
        raise RuntimeError("checkpoint table is unreadable")

    def save(self, *args: Any) -> None:
        raise RuntimeError("checkpoint table is unreadable")

    def cancelled(self) -> bool:
        raise RuntimeError("cancellation table is unreadable")


@dataclass
class Rig:
    """Everything a handler touched, so a test asserts on rows and events, not on mocks."""

    jobs: J.SimulationJobs
    store: SimStore
    journal: SubmissionJournal
    handle: Handle
    gateway: Any
    events: Events
    queue: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    ledger: list[dict[str, Any]] = field(default_factory=list)
    sleeps: Sleeps = field(default_factory=Sleeps)

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.queue]

    def queued(self, kind: str) -> list[dict[str, Any]]:
        return [dict(payload) for seen, payload in self.queue if seen == kind]

    def row(self, key: str, ordinal: int = 1) -> Any:
        return self.store.journal_row(key, ordinal)

    def key_for(self, *expressions: str, hypothesis: str = "hv-1", ordinal: int = 1) -> str:
        """The key `submit_batch` will derive for these expressions, derived the same way.

        Never a literal: `determinism.idempotency_key` covers the child config hashes, and a
        written-down key would pass until B1 changed what a config hash covers.
        """
        return self.keys_for(*expressions, hypothesis=hypothesis, ordinal=ordinal)[0]

    def keys_for(
        self, *expressions: str, hypothesis: str = "hv-1", ordinal: int = 1
    ) -> tuple[str, ...]:
        """One key per parent, in packing order.

        Needed as well as :meth:`key_for` because eleven candidates are two parents and the
        packer sorts children within a group by `config_hash` — so which ten land in the first
        batch is B1's decision, and a test that assumed "the first ten I passed" would be
        asserting against its own argument order rather than against the packer.
        """
        return tuple(
            determinism.idempotency_key(
                child_config_hashes=batch.config_hashes,
                hypothesis_version_id=hypothesis,
                attempt_ordinal=ordinal,
            )
            for batch in pack_all(*expressions, hypothesis=hypothesis)
        )


def settings_for(*expressions: str) -> list[dict[str, Any]]:
    """A `SUBMIT_BATCH` payload's `configs`: the eleven settings members, as JSON would carry them.

    Built from `SimulationConfig.settings` rather than written out, so `configs_from`'s hash
    check is exercised against B1's own idea of what a config is.
    """
    return [dict(config(text).settings) for text in expressions]


def pack_one(*expressions: str, hypothesis: str = "hv-1") -> Batch:
    """The single parent B1's packer makes of these expressions, for deriving keys and hashes."""
    batches = pack_all(*expressions, hypothesis=hypothesis)
    assert len(batches) == 1, "helper is for single-parent payloads only"
    return batches[0]


def pack_all(*expressions: str, hypothesis: str = "hv-1") -> tuple[Batch, ...]:
    """Every parent B1's packer makes of these expressions, in packing order."""
    from core.simulation import batch_packer

    return batch_packer.pack(
        tuple(config(text) for text in expressions),
        limits=None,
        hypothesis_version_id=hypothesis,
    ).batches


def build(
    *,
    reserve: tuple[str, ...] = ("OK",),
    submit: tuple[str, ...] = ("SENT",),
    gateway: Any = None,
    provenance: Callable[[str], Mapping[str, Any] | None] | None = None,
    handle: Any = "default",
    screener: Any = None,
    screen_settings: Mapping[str, Any] | None = None,
    screen_runner: Any = None,
    limits: Any = None,
    clock: Any = None,
    ledger: Any = "record",
    store: SimStore | None = None,
    **options: Any,
) -> Rig:
    """One `SimulationJobs` with real collaborators and doubled outside seams.

    `handle="default"` builds the scripted one; `handle=None` is the no-quartermaster wiring
    `NO_HANDLE` reports. The store is in-memory and per-rig by default: two rigs never share
    rows, which matters because several tests here re-run the same job and the *store* is what
    makes a re-run a replay.

    Passing `store=` is how two *workers* are built. §23.3 puts no threads in B7 and mediates
    every cross-worker interaction through a `UNIQUE` constraint, so "two workers racing one job"
    is two `SimulationJobs` over one database with their own journals, events and queues —
    which is exactly what I-14 and I-15 need, and what a second `SimStore(":memory:")` could
    never provide since each in-memory connection is its own empty database.

    `screen_runner` builds a real `LocalScreener` over this rig's store with the SDK call
    injected. It is a separate parameter from `screener` because the screener needs the store,
    and the store does not exist until this function makes it — a test cannot construct one
    ahead of time without reaching for `rig.jobs`' private attribute afterwards.
    """
    events = Events()
    store = SimStore(":memory:") if store is None else store
    journal = SubmissionJournal(store, on_event=events)
    quarantine = Quarantine(journal, on_event=events)
    read = gateway if gateway is not None else ReadGateway()
    ticker = clock or Clock()
    scripted = Handle(reserve=reserve, submit=submit) if handle == "default" else handle
    rig = Rig(
        jobs=None,  # type: ignore[arg-type]
        store=store,
        journal=journal,
        handle=scripted,  # type: ignore[arg-type]
        gateway=read,
        events=events,
    )
    ledger_sink = rig.ledger.append if ledger == "record" else ledger
    if screen_runner is not None:
        from core.simulation.brainlabs_screen import LocalScreener

        screener = LocalScreener(
            store,
            clock=ticker,
            settings=screen_settings,
            on_event=events,
            ledger=ledger_sink,
            runner=screen_runner,
        )
    rig.jobs = J.SimulationJobs(
        quarantine,
        read,
        clock=ticker,
        sleep=rig.sleeps,
        handle=scripted,
        on_event=events,
        enqueue=lambda kind, payload: rig.queue.append((str(kind), dict(payload))),
        release=(
            # B3's *release sink* is positional — `b7_boundary.release_sink` returns a
            # `(key, reason)` closure — while the handle's own `release` is keyword-only. The
            # two are different seams and the reconciler is given the sink.
            (lambda key, reason: scripted.release(key, reason=reason))
            if isinstance(scripted, Handle)
            else None
        ),
        ledger=ledger_sink,
        provenance=provenance,
        screener=screener,
        screen_settings=screen_settings,
        limits=limits,
        **options,
    )
    return rig


# =============================================================================
# SUBMIT_BATCH: pack, gate, reserve, POST, record (§11, §24, §32 cases 121-130)
# =============================================================================


def test_submit_batch_sends_one_parent_and_queues_the_poll():
    rig = build()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for("close", "open")}
    )
    assert out["kind"] == J.SUBMIT_BATCH
    assert out["sent"] == 1
    assert out["reason_code"] is None
    arm = out["batches"][0]
    assert arm["state"] == "SENT"
    assert arm["sent"] is True
    assert arm["size"] == 2
    assert arm["quota_cost"] == 2
    assert rig.kinds() == [J.POLL_PARENT]
    assert rig.queued(J.POLL_PARENT)[0]["parent_id"] == arm["parent_id"]


def test_submit_batch_commits_the_intent_before_the_post():
    """§23.2: the row exists before the POST, so the crash window is survivable.

    Read off the transition rows rather than off an ordering hook: `NONE→INTENT` is written by
    txn 1 and `INTENT→SENT` by txn 2, and a POST that happened first could not produce that
    order.
    """
    rig = build()
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    key = rig.key_for("close")
    states = [
        (str(row["from_state"]), str(row["to_state"]))
        for row in rig.store.transitions(key)
    ]
    assert states == [("NONE", "INTENT"), ("INTENT", "SENT")]


def test_submit_batch_packs_before_it_reserves():
    """The recorded deviation from §11's table order, asserted so it stays deliberate.

    Eleven candidates pack into ten and one. If the reservation came first it would have been
    made for eleven children — a size the platform refuses (U-1) and a cost no parent can hold.
    """
    rig = build(submit=("SENT",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for(*[f"rank(x{i})" for i in range(11)])}
    )
    assert [len(payload) for payload in rig.handle.payloads] == [10, 1]
    assert rig.handle.reserved == [10, 1]
    assert out["sent"] == 2
    assert rig.events.payload("BATCH_PACKED") == {
        "hypothesis_version_id": "hv-1", "batches": 2, "children": 11, "unpackable": 0,
    }


def test_submit_batch_carries_the_family_to_the_reservation():
    rig = build()
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-9", "family_id": "fam-9", "configs": settings_for("close")}
    )
    assert rig.handle.families == [("hv-9", "fam-9")]


def test_submit_batch_with_no_handle_refuses_without_touching_the_store():
    rig = build(handle=None)
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "configs": settings_for("close")}
    )
    assert out["reason_code"] == J.NO_HANDLE
    assert rig.store.counts()["sim_submission_journal"] == 0
    assert rig.events.names() == []


def test_submit_batch_with_no_configs_is_nothing_to_do():
    rig = build()
    out = rig.jobs.submit_batch({"hypothesis_version_id": "hv-1", "configs": []})
    assert out["reason_code"] == J.NOTHING_TO_DO
    assert rig.handle.reserved == []


def test_two_identical_configs_are_two_children_and_not_one():
    """E-7 / §32 case 71. A duplicate is a second trial, not a candidate to throw away.

    The packer used to refuse the second identical config with a `DUPLICATE_CONFIG` reason,
    which is the same loss as deduplicating it: the platform would have run both and charged
    for both, B3 answers the second as a cache hit, and B5 has to count both trials (I3).
    Refusing it makes the trial count smaller than the truth, which is the direction that
    flatters the results.
    """
    rig = build()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for("close", "close")}
    )
    assert out["unpackable"] == []
    assert rig.events.count("CANDIDATE_UNPACKABLE") == 0
    assert rig.events.payload("BATCH_PACKED")["unpackable"] == 0
    assert out["sent"] == 1
    # One parent of two children, on the array path, reserved for two units.
    assert rig.handle.reserved == [2]
    assert [arm["size"] for arm in out["batches"]] == [2]
    children = rig.store.batch_children(pack_one("close", "close").batch_id)
    assert [row["child_index"] for row in children] == [0, 1]
    assert len({row["correlation_id"] for row in children}) == 2
    assert len({row["config_hash"] for row in children}) == 1


def test_submit_batch_reports_an_unpackable_candidate_and_still_sends_the_rest():
    """A candidate the packer genuinely cannot place is reported, never dropped (§9.1).

    A blank shared setting is the real unpackable case: it cannot be grouped, because it
    would share a parent with every other blank and the platform's grouping rule would then
    be decided by our missing data. The event is the only place a researcher learns their
    candidate never ran.
    """
    rig = build()
    configs = settings_for("close", "open")
    configs[1]["region"] = ""
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": configs}
    )
    assert [item["reason_code"] for item in out["unpackable"]] == ["INCOMPLETE_SETTINGS"]
    assert rig.events.count("CANDIDATE_UNPACKABLE") == 1
    assert rig.events.payload("BATCH_PACKED")["unpackable"] == 1
    assert out["sent"] == 1
    assert rig.handle.reserved == [1]


# =============================================================================
# The reservation arms: refusal and cache hit (§32 cases 127-128)
# =============================================================================


def test_budget_refusal_blocks_before_the_post():
    """Case 127. A refusal is not an error and not a retry — it is a stop, with the code.

    Nothing is submitted and nothing is journalled: an `INTENT` row for a batch that was never
    reserved would leave a phantom attempt for reconciliation to worry about.
    """
    rig = build(reserve=("REFUSE",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    assert arm["reason_code"] == J.RESERVATION_REFUSED
    assert arm["refusal_code"] == "NO_CAPACITY"
    assert arm["sent"] is False
    assert rig.handle.submitted == []
    assert rig.store.counts()["sim_submission_journal"] == 0
    assert rig.kinds() == []


def test_cache_hit_costs_no_quota_and_still_counts_the_trial():
    """Case 128 and N-39. `CacheHit` has no `child_count`, and that absence is the branch.

    B3 has seen this request digest before and will not pay for it twice, so there is no POST and
    nothing to journal — the alphas it names already have rows from the run that created them.
    The *statistical* attempt is a different currency and is written anyway: §30's table says
    "no HTTP, no quota; still record an attempt", and R-5 names the trap it closes. A family that
    probes the same config twice has looked at it twice, and a Deflated Sharpe computed against a
    trial count that ignores the second look is wrong in the flattering direction.

    The key is the child's `correlation_id`, not a uuid, which is what makes the *next* assertion
    possible: the same job run again records nothing new, because B5 replays on `attempt_key`.
    """
    rig = build(reserve=("CACHE",))
    payload = {
        "hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close"),
    }
    out = rig.jobs.submit_batch(payload)
    arm = out["batches"][0]
    assert arm["reason_code"] == J.CACHE_HIT
    assert arm["alpha_ids"] == ["aAAA111"]
    assert arm["sent"] is False
    assert rig.handle.submitted == []
    assert rig.store.counts()["sim_submission_journal"] == 0

    assert arm["attempts_recorded"] == 1
    assert [row["outcome"] for row in rig.ledger] == ["CACHE_HIT"]
    recorded = rig.ledger[0]
    assert recorded["reason_code"] == J.CACHE_HIT
    assert recorded["config_hash"] == pack_one("close").children[0].config_hash
    assert recorded["ledger_row_key"] == pack_one("close").correlation_ids[0]
    assert "simulation_path" not in recorded, (
        "a cache hit is a remote trial whose answer was on hand; naming a path here would let "
        "B7 invent one that `attempt_ledger.classify_path` reads as unclassified"
    )
    assert "quota_cost" not in recorded, "B5 prices a CACHE_HIT at zero consumption, not B7"
    assert rig.events.payload("SUBMISSION_CACHE_HIT")["attempts_recorded"] == 1


def test_a_replayed_cache_hit_derives_the_same_ledger_key():
    """N-39's other half: the row is keyed so a retried `SUBMIT_BATCH` is not a second trial.

    A fresh rig re-runs the same job, because the same store would make the attempt a settled
    key and skip the batch entirely — which proves nothing about the ledger. What matters is that
    the key is *derived*: two independent runs of the same batch produce byte-identical keys, so
    B5's `attempt_key` replay collapses them. A uuid here would inflate the trial count by one
    every time B4 retried the job.
    """
    keys = []
    for _ in range(2):
        rig = build(reserve=("CACHE",))
        rig.jobs.submit_batch(
            {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
             "configs": settings_for("close", "open")}
        )
        assert [row["outcome"] for row in rig.ledger] == ["CACHE_HIT", "CACHE_HIT"]
        assert [row["child_index"] for row in rig.ledger] == [0, 1]
        keys.append([row["ledger_row_key"] for row in rig.ledger])

    assert keys[0] == keys[1]
    assert len(set(keys[0])) == 2, "two children of one batch are two trials, not one"


def test_a_cache_hit_without_a_ledger_records_nothing_and_does_not_raise():
    """The `ledger=None` wiring, which is B7's own default and not a misconfiguration.

    `SimulationJobs` takes the sink as an optional argument, and the refusal for a governed run
    with no gate belongs to `research_pipeline.budget_ledger_sink` — the only object that knows
    whether governance is required. B7 raising here would break every test that drives the
    handlers without B5, and would put the governance decision in the wrong module.
    """
    rig = build(reserve=("CACHE",), ledger=None)
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    assert out["batches"][0]["reason_code"] == J.CACHE_HIT
    assert out["batches"][0]["attempts_recorded"] == 0
    assert rig.ledger == []
    assert rig.events.count("SUBMISSION_CACHE_HIT") == 0


# =============================================================================
# `_route_existing`: what a re-run of the same job means (§24 step 3)
# =============================================================================


def test_a_re_run_of_a_sent_attempt_polls_instead_of_posting_again():
    rig = build()
    payload = {
        "hypothesis_version_id": "hv-1", "family_id": "fam-1",
        "configs": settings_for("close", "open"),
    }
    first = rig.jobs.submit_batch(dict(payload))
    rig.queue.clear()
    again = rig.jobs.submit_batch(dict(payload))
    arm = again["batches"][0]
    assert arm["reason_code"] == "ALREADY_SENT"
    assert arm["existing_state"] == "SENT"
    assert arm["parent_id"] == first["batches"][0]["parent_id"]
    assert rig.kinds() == [J.POLL_PARENT]
    assert len(rig.handle.submitted) == 1


def test_a_re_run_of_an_unknown_attempt_awaits_reconciliation():
    rig = build(submit=("500",))
    payload = {
        "hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close"),
    }
    rig.jobs.submit_batch(dict(payload))
    rig.queue.clear()
    again = rig.jobs.submit_batch(dict(payload))
    arm = again["batches"][0]
    assert arm["reason_code"] == "AWAITING_RECONCILIATION"
    assert arm["existing_state"] == "UNKNOWN"
    assert rig.kinds() == [J.RECONCILE]
    assert len(rig.handle.submitted) == 1


def test_a_re_run_of_a_rejected_attempt_is_already_settled():
    rig = build(submit=("REJECT",))
    payload = {
        "hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close"),
    }
    rig.jobs.submit_batch(dict(payload))
    again = rig.jobs.submit_batch(dict(payload))
    assert again["batches"][0]["reason_code"] == J.ALREADY_SETTLED
    assert again["batches"][0]["existing_state"] == "REJECTED"
    assert len(rig.handle.submitted) == 1


def test_a_re_run_of_a_resolved_attempt_is_already_settled():
    rig = build()
    payload = {
        "hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close"),
    }
    rig.jobs.submit_batch(dict(payload))
    rig.journal.resolve(
        idempotency_key=rig.key_for("close"), attempt_ordinal=1,
        reason_code="CHILDREN_READ", occurred_at=at(50),
    )
    again = rig.jobs.submit_batch(dict(payload))
    assert again["batches"][0]["reason_code"] == J.ALREADY_SETTLED
    assert again["batches"][0]["existing_state"] == "RESOLVED"
    assert len(rig.handle.submitted) == 1


def test_an_intent_row_with_no_deferral_becomes_unknown_rather_than_being_re_posted():
    """§24 step 3's dangerous reading, refused.

    "There is no parent row, so the POST never landed, so send it" is wrong in exactly the case
    that matters — the crash between the POST and the response. The row here is what that crash
    leaves behind: an `INTENT` with no edge and no not-before. It becomes `UNKNOWN` with the
    reservation still held, and a human decides.
    """
    rig = build()
    batch = pack_one("close")
    key = rig.key_for("close")
    rig.journal.record_intent(
        intent=J.SubmissionIntent(
            idempotency_key=key, attempt_ordinal=1, batch_hash=batch.batch_hash,
            hypothesis_version_id="hv-1", family_id="fam-1", reservation_id="res-0",
            correlation_ids=batch.correlation_ids, created_at=at(1),
        ),
        batch=batch,
        reserved_units=batch.size,
    )
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    assert arm["reason_code"] == "INTENT_OF_UNKNOWN_FATE"
    assert arm["existing_state"] == "INTENT"
    assert rig.handle.submitted == []
    assert str(rig.row(key)["state"]) == "UNKNOWN"
    assert rig.kinds() == [J.RECONCILE]
    assert rig.store.counts()["sim_unknown_state"] == 1


# =============================================================================
# The `429` deferral and the backoff it writes (§21 rule 5, §32 case 164)
# =============================================================================


def test_a_rate_limit_defers_the_attempt_without_moving_the_journal():
    rig = build(submit=("429",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    key = rig.key_for("close")
    assert arm["reason_code"] == J.GATED
    assert arm["seconds_owed"] == J.POLL_INTERVAL_FALLBACK_SECONDS
    assert arm["state"] == "INTENT"
    assert arm["classification"] == "RETRYABLE"
    assert str(rig.row(key)["state"]) == "INTENT"
    assert rig.row(key)["next_attempt_not_before"] == arm["not_before"]
    deferred = rig.events.payload("SUBMISSION_DEFERRED")
    assert deferred["idempotency_key"] == key
    assert deferred["seconds"] == J.POLL_INTERVAL_FALLBACK_SECONDS
    assert deferred["reason_code"] == "RATE_LIMITED"
    assert rig.queued(J.SUBMIT_BATCH)[0]["attempt_ordinal"] == 1


def test_a_deferred_attempt_is_re_armed_and_re_posted_once_the_clock_clears_it():
    """The one route back through `_route_existing` that ends in a POST.

    The reservation is a *new* one: B3 released the previous one before this job ran, so the
    row's `reservation_id` has to change or the attempt would be journalled against a hold
    nobody has. `rearmed` is that write, and the key does not move — the retry is the same
    submission, not a second one.
    """
    rig = build(submit=("429", "SENT"), clock=Clock(step=30))
    payload = {
        "hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close"),
    }
    rig.jobs.submit_batch(dict(payload))
    key = rig.key_for("close")
    first_reservation = str(rig.row(key)["reservation_id"])
    again = rig.jobs.submit_batch(dict(payload))
    arm = again["batches"][0]
    assert arm["rearmed"] is True
    assert arm["state"] == "SENT"
    assert arm["idempotency_key"] == key
    assert str(rig.row(key)["reservation_id"]) != first_reservation
    assert len(rig.handle.submitted) == 2


def test_the_backoff_wait_is_capped_at_a_quarter_of_b4s_lease():
    """A handler that sleeps past its lease gets its job re-claimed while it still holds it.

    So a wait longer than the cap sleeps the cap and reports what is left; the caller
    re-enqueues. The return value is re-read from the clock rather than subtracted, because a
    `sleep` double that returns instantly must not be credited with the time it skipped.
    """
    rig = build()
    batch = pack_one("close")
    key = rig.key_for("close")
    rig.journal.record_intent(
        intent=J.SubmissionIntent(
            idempotency_key=key, attempt_ordinal=1, batch_hash=batch.batch_hash,
            hypothesis_version_id="hv-1", family_id="fam-1", reservation_id="res-0",
            correlation_ids=batch.correlation_ids, created_at=at(1),
        ),
        batch=batch,
        reserved_units=batch.size,
    )
    rig.store.defer_attempt(idempotency_key=key, attempt_ordinal=1, not_before=at(600))
    owed = rig.jobs.await_backoff(idempotency_key=key, attempt_ordinal=1)
    assert rig.sleeps.seen == [J.MAX_BACKOFF_SLEEP_SECONDS]
    assert owed > J.MAX_BACKOFF_SLEEP_SECONDS


def test_the_backoff_gate_re_enqueues_instead_of_posting():
    rig = build()
    batch = pack_one("close")
    key = rig.key_for("close")
    rig.journal.record_intent(
        intent=J.SubmissionIntent(
            idempotency_key=key, attempt_ordinal=1, batch_hash=batch.batch_hash,
            hypothesis_version_id="hv-1", family_id="fam-1", reservation_id="res-0",
            correlation_ids=batch.correlation_ids, created_at=at(1),
        ),
        batch=batch,
        reserved_units=batch.size,
    )
    rig.store.defer_attempt(idempotency_key=key, attempt_ordinal=1, not_before=at(600))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    assert arm["reason_code"] == J.GATED
    assert arm["seconds_owed"] > 0
    assert rig.handle.reserved == []
    assert rig.handle.submitted == []
    assert rig.kinds() == [J.SUBMIT_BATCH]


@pytest.mark.parametrize("key,ordinal", [("", 1), ("no-such-key", 1)])
def test_a_kind_with_no_journal_row_owes_no_backoff(key, ordinal):
    """`LOCAL_SCREEN` has no journal row at all. Refusing to run it would deadlock the tier."""
    rig = build()
    assert rig.jobs.await_backoff(idempotency_key=key, attempt_ordinal=ordinal) == 0
    assert rig.sleeps.seen == []


# =============================================================================
# The POST arms `_post` reads back off the row (§9.2, §32 cases 121-126)
# =============================================================================


def test_a_validation_failure_rejects_the_attempt_and_queues_nothing():
    """`FAILED` plus `VALIDATION` is the only pair that marks `REJECTED`: nothing was created.

    Both halves are required. A `FAILED` with a `RESOURCE` or `RETRYABLE` classification takes
    no edge at all, because "the platform said no" and "nothing exists on the platform" are
    different claims and only the second releases quota.
    """
    rig = build(submit=("REJECT",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    assert arm["state"] == "REJECTED"
    assert arm["reason_code"] == "PRE_ACCEPTANCE_FAILURE"
    assert arm["sent"] is False
    assert rig.kinds() == []
    assert rig.store.counts()["sim_unknown_state"] == 0


def test_a_five_hundred_quarantines_the_attempt_and_queues_a_reconcile():
    """A 5xx may have landed. `classify` sends it to `UNKNOWN`, never to `RETRYABLE`.

    The reservation stays held and the row goes to the quarantine, because a retry under a new
    key would be a second submission of work that may already exist (§20.1 prices that in
    duplicate alphas).
    """
    rig = build(submit=("500",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    key = rig.key_for("close")
    assert arm["state"] == "UNKNOWN"
    assert arm["sent"] is False
    assert rig.kinds() == [J.RECONCILE]
    assert rig.queued(J.RECONCILE)[0] == {"idempotency_key": key, "attempt_ordinal": 1}
    assert rig.store.counts()["sim_unknown_state"] == 1
    assert int(rig.row(key)["resources_held"]) == 1


def test_a_forbidden_is_retryable_because_b3_released_before_raising_it():
    """403 with `RETRYABLE`, and it is a recorded deviation worth a test of its own.

    A 401/403 reaches B7 only after B3 has released the reservation, so nothing was created and
    the same key may be re-POSTed once someone has fixed the credential. Classifying it
    `UNKNOWN` would quarantine an attempt that provably never landed.
    """
    rig = build(submit=("403",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    assert arm["classification"] == "RETRYABLE"
    assert arm["reason_code"] == J.GATED
    assert arm["state"] == "INTENT"
    assert rig.kinds() == [J.SUBMIT_BATCH]
    assert rig.store.counts()["sim_unknown_state"] == 0


# =============================================================================
# The shrink ladder driven through `jobs` (§14 tests 17-18, §32 cases 92-97, I-07, P-5)
# =============================================================================

TEN = tuple(f"rank(x{index})" for index in range(10))


def test_a_resource_error_shrinks_one_rung_and_both_halves_are_sent():
    """Case 92. Ten children refuse, five and five land, and the ladder stops there."""
    rig = build(submit=("RESOURCE", "SENT"))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    arm = out["batches"][0]
    assert arm["reason_code"] == "RESOURCE_SHRINK"
    assert arm["classification"] == "RESOURCE"
    assert arm["shrunk_to"] == 5
    assert arm["sent"] is True
    assert [(part["size"], part["state"]) for part in arm["parts"]] == [(5, "SENT"), (5, "SENT")]
    assert rig.events.payload("RESOURCE_SHRINK") == {
        "batch_hash": pack_one(*TEN).batch_hash,
        "from_size": 10, "to_size": 5, "parts": 2, "ladder_index": 1,
    }


def test_the_shrink_re_reserves_at_the_new_cost():
    """§14 test 18. The reservation sizes are the only record that the cost came down.

    A ladder that re-reserved at the old cost would hold ten units for a five-child batch, and
    the arithmetic would only show up as a budget that never recovered.
    """
    rig = build(submit=("RESOURCE", "SENT"))
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    assert rig.handle.reserved == [10, 5, 5]
    assert [len(payload) for payload in rig.handle.payloads] == [10, 5, 5]


def test_every_shrink_is_recorded_with_the_phrase_match_it_was_made_on():
    """§14 test 17 and F-2. The row is the evidence a human reads, so it carries the match.

    `resource_phrase_matched` is recomputed from B1's phrase list rather than inferred from the
    classifier's verdict: "the classifier said so" is not evidence that the platform used the
    words the ladder is licensed by.
    """
    rig = build(submit=("RESOURCE", "SENT"))
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    rows = rig.store.shrink_events(pack_one(*TEN).batch_id)
    assert len(rows) == 1
    row = rows[0]
    assert (int(row["from_size"]), int(row["to_size"])) == (10, 5)
    assert int(row["ladder_index"]) == resource_shrink.ladder_index(5)
    assert str(row["classification"]) == "RESOURCE"
    assert int(row["resource_phrase_matched"]) == 1
    assert int(row["reclassified"]) == 0
    assert int(row["http_status"]) == 400


def test_the_original_attempt_is_closed_before_the_replacements_are_reserved():
    """§9.5's ordering, forced by the parent cap and readable in the event order.

    A ten-child batch holds one parent slot and its two replacements hold two, so a ladder that
    reserved before releasing would compete with itself for slots and refuse at the top rung.
    `SUBMISSION_REJECTED` therefore precedes `RESOURCE_SHRINK`, which precedes the first
    replacement's `SUBMISSION_INTENT_RECORDED`.
    """
    rig = build(submit=("RESOURCE", "SENT"))
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    names = rig.events.names()
    assert names.index("SUBMISSION_REJECTED") < names.index("RESOURCE_SHRINK")
    assert names.index("RESOURCE_SHRINK") < names.index("SUBMISSION_SENT")
    parent = rig.row(rig.key_for(*TEN))
    assert str(parent["state"]) == "REJECTED"
    assert str(parent["resolution_reason"]) == "SHRUNK_AND_RESUBMITTED"


def test_each_replacement_gets_a_new_key_a_new_hash_and_a_nested_batch_id():
    """Case 93. `(batch_id, ladder_index)` has to stay collision-free all the way down.

    The ids nest rather than being regenerated, so a rung's row can never be mistaken for a
    replay of its parent's, and `record_shrink` never falsely reports one.
    """
    rig = build(submit=("RESOURCE", "SENT"))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    arm = out["batches"][0]
    keys = {part["idempotency_key"] for part in arm["parts"]}
    hashes = {part["batch_hash"] for part in arm["parts"]}
    assert len(keys) == 2 and arm["idempotency_key"] not in keys
    assert len(hashes) == 2 and arm["batch_hash"] not in hashes
    parent_id = pack_one(*TEN).batch_id
    children = [
        str(row["batch_id"]) for row in rig.store.sampled_batches(limit=10)
        if str(row["batch_id"]) != parent_id
    ]
    assert sorted(children) == [
        f"{parent_id}{resource_shrink.LADDER_SEPARATOR}1.0",
        f"{parent_id}{resource_shrink.LADDER_SEPARATOR}1.1",
    ]


def test_a_resource_error_on_one_child_reclassifies_instead_of_dividing():
    """Case 95. There is nothing left to divide, so the finding is that the class was wrong.

    The attempt is quarantined rather than rejected: a resource refusal on a single child is a
    claim B7 cannot check, and `UNKNOWN` with the reservation held is the honest state.
    """
    rig = build(submit=("RESOURCE",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")}
    )
    arm = out["batches"][0]
    key = rig.key_for("close")
    assert arm["reason_code"] == "SHRINK_FLOOR_REACHED"
    assert arm["reclassified"] is True
    assert arm["sent"] is False
    assert rig.events.payload("SHRINK_RECLASSIFIED") == {
        "batch_hash": pack_one("close").batch_hash,
        "size": 1, "reason_code": "SHRINK_FLOOR_REACHED", "new_classification": "UNKNOWN",
    }
    row = rig.store.reclassified_shrinks()[0]
    assert int(row["reclassified"]) == 1
    assert str(row["new_classification"]) == "UNKNOWN"
    assert int(row["ladder_index"]) == resource_shrink.ladder_index(1)
    assert row["to_size"] is None
    assert str(rig.row(key)["state"]) == "UNKNOWN"
    assert rig.kinds() == [J.RECONCILE]


def test_an_unmatched_platform_message_is_a_validation_failure_and_never_a_shrink():
    """P-5's other half. A shrink is a second POST, so the licence to make one is B1's list.

    "Simulation exceeded memory limit" reads like a resource problem to a human. Guessing would
    put B7 down the ladder on any message with the word *memory* in it.
    """
    rig = build(submit=("UNMATCHED",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    arm = out["batches"][0]
    assert arm["state"] == "REJECTED"
    assert arm.get("shrunk_to") is None
    assert rig.store.counts()["sim_shrink_event"] == 0
    assert rig.handle.reserved == [10]
    assert "RESOURCE_SHRINK" not in rig.events.names()


def test_the_full_ladder_descends_to_one_child_and_records_every_rung():
    """I-07. Every rung refuses, so ten candidates walk 10 → 5 → 2 → 1 → reclassify.

    The arithmetic is the assertion. One 10 divides into two 5s; each 5 into 2+2+1; each 2 into
    1+1. That is 1 + 2 + 4 = seven divisions and 2 + 8 = ten floors, so seventeen
    `sim_shrink_event` rows and seventeen attempts — and `depth` reaches 3 against a bound of
    four, so `SHRINK_LADDER_EXHAUSTED` is never the reason a descent stops. The ladder stopping
    on its own geometry rather than on a guard is what makes the guard a safety net instead of
    the mechanism.
    """
    rig = build(submit=("RESOURCE",))
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    counts = rig.store.counts()
    assert rig.events.count("RESOURCE_SHRINK") == 7
    assert rig.events.count("SHRINK_RECLASSIFIED") == 10
    assert counts["sim_shrink_event"] == 17
    assert counts["sim_submission_journal"] == 17
    assert Counter(rig.handle.reserved) == {1: 10, 2: 4, 5: 2, 10: 1}
    assert out["sent"] == 0
    assert out["batches"][0]["sent"] is False


def test_the_full_ladder_quarantines_each_child_it_could_not_divide():
    """The ten floors are ten held reservations and ten `RECONCILE` jobs, not ten silent drops.

    Seven attempts closed `REJECTED` by the divisions, so `sim_journal_open` holds exactly the
    ten that are still someone's problem.
    """
    rig = build(submit=("RESOURCE",))
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    counts = rig.store.counts()
    assert counts["sim_unknown_state"] == 10
    assert counts["sim_journal_open"] == 10
    assert len(rig.store.reclassified_shrinks()) == 10
    assert rig.kinds() == [J.RECONCILE] * 10
    assert len({payload["idempotency_key"] for payload in rig.queued(J.RECONCILE)}) == 10


def test_the_ladder_never_moves_upward():
    """Case 96. Every recorded rung is strictly smaller than the one it replaced.

    Read off the rows rather than off the ladder constant, because the constant being ordered
    does not prove the descent used it in order.
    """
    rig = build(submit=("RESOURCE",))
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    divisions = [
        (int(row["from_size"]), int(row["to_size"]))
        for batch in rig.store.sampled_batches(limit=100)
        for row in rig.store.shrink_events(str(batch["batch_id"]))
        if row["to_size"] is not None
    ]
    assert divisions
    assert all(to < frm for frm, to in divisions)
    assert sorted({(frm, to) for frm, to in divisions}) == [(2, 1), (5, 2), (10, 5)]


def test_a_shrunk_child_keeps_its_correlation_id_across_the_descent():
    """`verify_partition` refuses a partition that re-pairs correlation ids, so they must persist.

    One child therefore appears in `sim_batch_child` once per batch it was submitted under, and
    the lookup that reconciliation runs has to answer with the deepest of those — the batch
    whose POST actually created it. A schema that made the id globally unique encoded the
    opposite invariant and stopped the ladder at its second rung.
    """
    rig = build(submit=("RESOURCE", "SENT"))
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for(*TEN)}
    )
    parent = pack_one(*TEN)
    first = parent.correlation_ids[0]
    row = rig.store.batch_child_for_correlation(first)
    assert row is not None
    assert str(row["batch_id"]) == f"{parent.batch_id}{resource_shrink.LADDER_SEPARATOR}1.0"
    assert str(row["config_hash"]) == parent.children[0].config_hash
    assert rig.store.counts()["sim_batch_child"] == 20


# =============================================================================
# Cancellation and the checkpoint (§32 cases 165-168, D-2)
# =============================================================================


def test_a_cancelled_job_stops_before_the_first_reservation():
    rig = build()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")},
        None,
        Token(after=0),
    )
    assert out["reason_code"] == J.CANCELLED
    assert out["sent"] == 0
    assert rig.handle.reserved == []
    assert rig.store.counts()["sim_submission_journal"] == 0


def test_cancellation_between_two_parents_keeps_the_first_one_s_rows():
    """A cancellation in B7 is a return with committed rows, never a raise.

    That is why `_Token` does not forward B4's `check()`: `check()` raises `Cancelled`, and an
    exception here would unwind past a parent that is already on the platform.

    `after=2` is the first parent's read budget, not a magic number: §9.3/E-28 make the token
    readable at two points per batch — once before the reservation and once between the committed
    `INTENT` and the POST — so a cancellation "between two parents" is the third read.
    """
    rig = build()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for(*TEN, "rank(x10)")},
        None,
        Token(after=2),
    )
    assert out["reason_code"] == J.CANCELLED
    assert out["sent"] == 1
    assert len(out["batches"]) == 1
    assert rig.handle.reserved == [10]
    assert rig.store.counts()["sim_submission_journal"] == 1


def test_an_unreadable_token_is_not_a_cancellation():
    """§26's reading: absence of an answer is not a cancellation.

    Treating a raising token as cancelled would abandon a batch whose `INTENT` row is already
    committed, and the abandonment would look like a crash to reconciliation.
    """
    rig = build()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")},
        Hostile(),
        Hostile(),
    )
    assert out["reason_code"] is None
    assert out["sent"] == 1


def test_the_checkpoint_carries_the_settled_keys_in_b4s_two_argument_shape():
    """§32 case 167. B4 stores `(step, payload)`; B7 stores whole states. `_Checkpoint` bridges.

    The step is derived from B4's own last step plus one, so a job's checkpoint history stays
    monotonic for anything reading B4's tables while B7 keeps writing the only thing it needs.
    """
    rig = build()
    checkpoint = B4Checkpoint()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for(*TEN, "rank(x10)")},
        checkpoint,
    )
    assert out["sent"] == 2
    assert [step for step, _ in checkpoint.saves] == [1, 2]
    assert [len(state["settled_keys"]) for _, state in checkpoint.saves] == [1, 2]
    assert all(state["kind"] == J.SUBMIT_BATCH for _, state in checkpoint.saves)
    assert checkpoint.resumes == 1


def test_a_resumed_job_does_not_re_offer_a_settled_parent():
    """The crash between two parents. The first key is already dealt with; it is not re-POSTed."""
    rig = build()
    resumed = B4Checkpoint(
        {"kind": J.SUBMIT_BATCH, "settled_keys": [rig.keys_for(*TEN, "rank(x10)")[0]]}
    )
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for(*TEN, "rank(x10)")},
        resumed,
    )
    assert out["sent"] == 1
    assert rig.handle.reserved == [1]
    assert [len(payload) for payload in rig.handle.payloads] == [1]


def test_an_unreadable_checkpoint_starts_from_the_rows_instead_of_failing():
    """D-2: the checkpoint is an optimisation for resuming and never the record of what happened."""
    rig = build()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")},
        Hostile(),
    )
    assert out["sent"] == 1
    assert out["reason_code"] is None


# =============================================================================
# The read path: POLL_PARENT, FETCH_CHILD, FETCH_RECORD_SETS (§9.3, §9.4, §9.7)
# =============================================================================

PREREG = {"fam-1": {"preregistration_id": "prereg-1", "rule_bundle_hash": "rb-1"}}


def simulation(alpha: str | None, status: str = "COMPLETE") -> PlatformResponse:
    """One child's simulation read, in the shape `ChildFanout` parses."""
    body: dict[str, Any] = {"status": status}
    if alpha is not None:
        body["alpha"] = alpha
    return PlatformResponse(http_status=200, platform_status=status, body_shape=body)


def read_rig(
    *,
    children: Any = ("c1", "c2"),
    status: str = "COMPLETE",
    alphas: Mapping[str, str | None] = {"c1": "aAAA111", "c2": "aBBB222"},
    statuses: Mapping[str, str] = {},
    polls: tuple[PlatformResponse, ...] = (),
    provenance: Any = "prereg",
    expressions: tuple[str, ...] = ("close", "open"),
) -> tuple[Rig, str]:
    """A rig with one `SENT` parent already on the platform, and that parent's id.

    The parent is created by running `submit_batch` rather than by writing rows, because the
    parent id is *derived* from `(idempotency_key, attempt_ordinal)` and a test that invented
    one would pass while the real path, which can only recompute it, found nothing.
    """
    gateway = ReadGateway(
        *(polls or (progress(status, children=children),)),
        simulations={
            child: simulation(alphas.get(child), statuses.get(child, status))
            for child in (children or ())
        },
        alphas={
            str(alpha): PlatformResponse(http_status=200, body_shape={"id": str(alpha)})
            for alpha in alphas.values() if alpha
        },
    )
    rig = build(
        gateway=gateway,
        submit=("SENT",),
        provenance=(PREREG.get if provenance == "prereg" else provenance),
    )
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for(*expressions)}
    )
    from core.simulation.multisim_client import parent_handle

    parent_id = parent_handle(
        idempotency_key=rig.key_for(*expressions), attempt_ordinal=1
    )
    rig.queue.clear()
    return rig, parent_id


def test_poll_parent_walks_to_terminal_and_queues_exactly_one_fetch_child():
    """One `FETCH_CHILD` at the first unfetched index, not one per child.

    `ChildFanout.fetch_all` walks the rest sequentially because the platform serves them that
    way, so ten jobs would be ten workers contending for one sequence.
    """
    rig, parent_id = read_rig(
        polls=(progress("WAITING"), progress("COMPLETE", children=["c1", "c2"])),
    )
    out = rig.jobs.poll_parent({"parent_id": parent_id})
    assert (out["status"], out["terminal"]) == ("COMPLETE", True)
    assert out["poll_count"] == 2
    assert out["child_count"] == 2
    assert out["next_child_index"] == 0
    assert rig.kinds() == [J.FETCH_CHILD]
    queued = rig.queued(J.FETCH_CHILD)[0]
    assert queued["child_index"] == 0
    assert queued["idempotency_key"] == rig.key_for("close", "open")
    assert queued["attempt_ordinal"] == 1
    assert rig.sleeps.seen == [15]


def test_poll_parent_with_no_parent_id_is_nothing_to_do():
    rig, _ = read_rig()
    out = rig.jobs.poll_parent({})
    assert out["reason_code"] == J.NOTHING_TO_DO
    assert rig.gateway.progress_reads == []


def test_poll_parent_for_a_parent_b7_never_recorded_reports_the_reason_not_a_traceback():
    rig, _ = read_rig()
    out = rig.jobs.poll_parent({"parent_id": "b7p-nosuchparent"})
    assert out["reason_code"]
    assert out.get("status") is None


def test_a_terminal_parent_with_no_children_array_is_a_state_and_not_an_error():
    """U-13: `children[]` is only trustworthy on a terminal parent, and may still be absent.

    `reason_code` is `None` — the parent is finished — and nothing is queued, because there is
    nothing to fan out and inventing child ids is not available to B7.
    """
    rig, parent_id = read_rig(children=None, alphas={})
    out = rig.jobs.poll_parent({"parent_id": parent_id})
    assert out["terminal"] is True
    assert out["reason_code"] is None
    assert out["child_count"] is None
    assert rig.kinds() == []


def test_fetch_child_fans_out_one_row_per_child_and_queues_the_evidence():
    rig, parent_id = read_rig()
    out = rig.jobs.fetch_child({"parent_id": parent_id})
    assert out["children"] == 2
    assert out["tally"] == {"COMPLETE": 2}
    assert out["record_set_jobs"] == ["c1", "c2"]
    assert rig.kinds() == [J.FETCH_RECORD_SETS, J.FETCH_RECORD_SETS]
    assert rig.store.counts()["sim_child"] == 2
    assert [row["ledger_row_key"] for row in rig.ledger] == ["c1", "c2"]
    assert {row["outcome"] for row in rig.ledger} == {"COMPLETE"}


def test_fetch_child_for_an_unrecorded_parent_refuses_before_reading_anything():
    rig, _ = read_rig()
    out = rig.jobs.fetch_child({"parent_id": "b7p-nosuchparent"})
    assert out["reason_code"] == J.PARENT_MISSING
    assert rig.gateway.progress_reads == []


def test_fetch_child_re_queues_a_poll_when_the_children_are_not_trustworthy_yet():
    rig, parent_id = read_rig(children=None, alphas={}, status="WAITING")
    out = rig.jobs.fetch_child({"parent_id": parent_id})
    assert out["reason_code"] == J.CHILDREN_PENDING
    assert rig.kinds() == [J.POLL_PARENT]
    assert rig.store.counts()["sim_child"] == 0


def test_a_failed_child_queues_no_evidence_job():
    """F-17's other side: a child that carries no alpha is recorded and then left alone.

    The status matters. `carries_alpha` is `is_success`, so a `FAIL` child legitimately has no
    `alpha_id` and `fetch_child` simply has nothing to fetch for it; a `COMPLETE` child with no
    alpha is the case F-17 raises `MalformedResponse` for, and the test below pins that too so
    this one cannot be read as "an alpha is optional".
    """
    rig, parent_id = read_rig(
        children=("c1", "c2"),
        alphas={"c1": "aAAA111", "c2": None},
        statuses={"c2": "FAIL"},
    )
    out = rig.jobs.fetch_child({"parent_id": parent_id})
    assert out["children"] == 2
    assert out["tally"] == {"COMPLETE": 1, "FAIL": 1}
    assert rig.kinds() == [J.FETCH_RECORD_SETS]
    assert out["record_set_jobs"] == ["c1"]


def test_a_successful_child_without_an_alpha_is_malformed():
    """F-17 itself. `COMPLETE` is a claim that an alpha exists; no alpha makes it a lie."""
    rig, parent_id = read_rig(children=("c1",), alphas={"c1": None})
    with pytest.raises(MalformedResponse):
        rig.jobs.fetch_child({"parent_id": parent_id})


# -- FETCH_RECORD_SETS: nineteen reads, then one packet (§9.7, §9.8) ----------


def fanned(**options: Any) -> tuple[Rig, str]:
    """A rig whose parent has already been fanned out, so `sim_child` rows exist."""
    rig, parent_id = read_rig(**options)
    rig.jobs.fetch_child({"parent_id": parent_id})
    rig.queue.clear()
    rig.events.seen.clear()
    return rig, parent_id


def test_fetch_record_sets_reads_nineteen_names_and_stores_one_packet():
    """§9.7: the whole documented list is asked for, and the gaps are named, not skipped.

    Nineteen `MISSING` and a stored packet is the honest outcome for an alpha the platform has no
    record sets for. `complete` is `False` and `missing_evidence` lists all nineteen — §9.7's rule
    is that an empty `missing_evidence` has to be an assertion, so a packet built from nothing
    must say so rather than arriving with an empty list and an implied completeness.
    """
    rig, _ = fanned()
    out = rig.jobs.fetch_record_sets({"child_id": "c1"})
    assert out["availability"] == {"AVAILABLE": 0, "MISSING": 19, "NOT_FETCHED": 0, "UNKNOWN": 0}
    assert len(out["missing_evidence"]) == RECORD_SET_COUNT == 19
    assert out["stored"] is True and out["complete"] is False
    assert len(out["packet_id"]) == 32
    counts = rig.store.counts()
    assert (counts["ev_packet"], counts["ev_record_set"]) == (1, 19)
    assert "PACKET_BUILT" in rig.events.names()
    assert rig.gateway.record_set_reads and len(rig.gateway.record_set_reads) == 19


def test_an_available_record_set_is_fetched_and_counted():
    """One name answered `200` moves out of `MISSING`; the other eighteen stay named."""
    rig, _ = fanned()
    rig.gateway.record_sets[("aAAA111", "pnl")] = PlatformResponse(
        http_status=200,
        body_shape={
            "schema": {
                "name": "pnl",
                "properties": [
                    {"name": "date", "type": "date"},
                    {"name": "pnl", "type": "double"},
                ],
            },
            "records": [["2020-01-02", 1.5]],
        },
    )
    out = rig.jobs.fetch_record_sets({"child_id": "c1"})
    assert out["availability"]["AVAILABLE"] == 1
    assert out["availability"]["MISSING"] == 18
    assert "pnl" not in out["missing_evidence"]
    assert rig.store.counts()["ev_record_set"] == 19


def test_a_stored_packet_short_circuits_before_the_nineteen_reads():
    """The quota argument, and it is the reason the check is before the fetch and not after.

    `store_packet` refuses a second packet for the same `(child_id, schema_version)` regardless,
    so a handler that fetched first would spend nineteen reads to be told what one row lookup
    already knew. The assertion is on the read count, not on the reason code, because the reason
    code is right in both orderings and only the count distinguishes them.
    """
    rig, _ = fanned()
    rig.jobs.fetch_record_sets({"child_id": "c1"})
    spent = len(rig.gateway.record_set_reads)
    again = rig.jobs.fetch_record_sets({"child_id": "c1"})
    assert again["reason_code"] == J.PACKET_EXISTS
    assert "packet_id" not in again
    assert len(rig.gateway.record_set_reads) == spent


def test_no_provenance_sink_refuses_rather_than_citing_a_prereg_nobody_made():
    """S-14 and §9.8: an uncitable packet is an inconvenience, a fabricated citation is fraud."""
    rig, _ = fanned(provenance=None)
    out = rig.jobs.fetch_record_sets({"child_id": "c1"})
    assert out["reason_code"] == J.PROVENANCE_MISSING
    assert rig.store.counts()["ev_packet"] == 0
    assert rig.gateway.record_set_reads == []


def test_a_family_with_no_preregistration_refuses_the_same_way():
    """The sink is wired but answers `None`. Same refusal — the lookup, not the wiring, decides."""
    rig, _ = fanned(provenance=lambda family_id: None)
    out = rig.jobs.fetch_record_sets({"child_id": "c1"})
    assert out["reason_code"] == J.PROVENANCE_MISSING
    assert rig.store.counts()["ev_packet"] == 0


def test_a_preregistration_missing_its_bundle_hash_refuses():
    """A packet cites both halves. Half a citation is not a citation."""
    rig, _ = fanned(
        provenance=lambda family_id: {"preregistration_id": "prereg-1", "rule_bundle_hash": ""}
    )
    assert rig.jobs.fetch_record_sets({"child_id": "c1"})["reason_code"] == J.PROVENANCE_MISSING


def test_an_unknown_config_hash_refuses_before_the_reads(monkeypatch):
    """The config hash comes off `sim_batch_child`, and a packet without it cannot be joined.

    The row is made absent by stubbing the reader rather than by deleting rows, because there is
    no public writer that removes one — and the question here is what the handler does when the
    lookup answers nothing, not how the row came to be missing.
    """
    rig, _ = fanned()
    monkeypatch.setattr(rig.store, "batch_child_for_correlation", lambda correlation_id: None)
    out = rig.jobs.fetch_record_sets({"child_id": "c1"})
    assert out["reason_code"] == "CONFIG_HASH_UNKNOWN"
    assert rig.gateway.record_set_reads == []


def test_an_unrecorded_child_refuses_before_reading_anything():
    """`CHILD_MISSING`, not a traceback: the fan-out has not run, or ran for another parent."""
    rig, _ = fanned()
    out = rig.jobs.fetch_record_sets({"child_id": "no-such-child"})
    assert out["reason_code"] == J.CHILD_MISSING
    assert rig.gateway.record_set_reads == []


def test_fetch_record_sets_with_no_child_id_does_nothing():
    rig, _ = fanned()
    assert rig.jobs.fetch_record_sets({})["reason_code"] == J.NOTHING_TO_DO


def test_a_child_with_no_alpha_id_has_no_record_sets_to_read():
    """`ALPHA_ID_UNKNOWN`. Record sets are addressed by alpha id; there is nothing to ask for."""
    rig, _ = fanned(alphas={"c1": "aAAA111", "c2": None}, statuses={"c2": "FAIL"})
    out = rig.jobs.fetch_record_sets({"child_id": "c2"})
    assert out["reason_code"] == J.NO_ALPHA
    assert rig.gateway.record_set_reads == []


# =============================================================================
# LOCAL_SCREEN: free compute, charged statistics (§10.4, U-7, I3)
# =============================================================================


def metrics(*, config: SimulationConfig, window: str) -> dict[str, Any]:
    """An injected SDK call. Takes B7's keywords and returns numbers; imports nothing."""
    return {"sharpe": 1.2, "fitness": 0.9, "turnover": 0.3, "returns": 0.11, "drawdown": -0.04}


def test_an_absent_sdk_is_a_state_and_not_a_failure():
    """§10.4: the whole suite runs with no SDK installed, and this is what that looks like.

    No exception, no screen row, and a reason code that names the environment rather than
    blaming the job. If this returned an error the local tier would be able to fail a worker
    that never asked for it.
    """
    rig = build()
    out = rig.jobs.local_screen(
        {"configs": settings_for("close"), "hypothesis_version_id": "hv-1", "window": "w1"}
    )
    assert out["recorded"] == 0
    assert out["reason_code"] is None
    assert [item["reason_code"] for item in out["screens"]] == ["LOCAL_SDK_UNAVAILABLE"]
    assert rig.events.names() == ["LOCAL_SDK_UNAVAILABLE"]
    assert rig.store.counts()["sim_local_screen"] == 0


def test_a_screen_is_recorded_and_counted_as_a_trial():
    """The ledger call is the point: a local look costs no quota and still costs a trial."""
    rig = build(screen_runner=metrics)
    out = rig.jobs.local_screen(
        {"configs": settings_for("close"), "hypothesis_version_id": "hv-1", "window": "w1"}
    )
    assert out["recorded"] == 1
    screen = out["screens"][0]
    assert screen["reason_code"] == "LOCAL_SCREEN_RECORDED"
    assert screen["run_ordinal"] == 1
    assert screen["promotion_eligible"] is False
    assert screen["quota_cost"] == "UNKNOWN"
    assert rig.store.counts()["sim_local_screen"] == 1
    assert [row["outcome"] for row in rig.ledger] == ["LOCAL_SCREEN"]
    assert rig.ledger[0]["ledger_row_key"] == screen["screen_id"]


def test_two_runs_of_one_config_are_two_trials():
    """The one handler that is deliberately not idempotent (U-7).

    A second look at the same data is a second look, whatever it cost. The ordinal increments,
    the derived `screen_id` changes with it, and B5 is presented a new ledger key — so the trial
    count that Deflated Sharpe divides by grows, which is the whole reason the ordinal is in the
    id material at all.
    """
    rig = build(screen_runner=metrics)
    payload = {"configs": settings_for("close"), "hypothesis_version_id": "hv-1", "window": "w1"}
    first = rig.jobs.local_screen(dict(payload))
    second = rig.jobs.local_screen(dict(payload))
    assert [item["screens"][0]["run_ordinal"] for item in (first, second)] == [1, 2]
    assert first["screens"][0]["screen_id"] != second["screens"][0]["screen_id"]
    assert first["screens"][0]["config_hash"] == second["screens"][0]["config_hash"]
    assert rig.store.counts()["sim_local_screen"] == 2
    assert len(rig.ledger) == 2
    assert rig.events.count("LOCAL_SCREEN_RECORDED") == 2


def test_a_screen_row_is_never_promotable():
    """Local evidence never promotes (§10.3). Read off the row, not off the object that wrote it."""
    rig = build(screen_runner=metrics)
    rig.jobs.local_screen(
        {"configs": settings_for("close"), "hypothesis_version_id": "hv-1", "window": "w1"}
    )
    rows = rig.store.local_screens(
        config_hash=pack_one("close").children[0].config_hash, window="w1"
    )
    assert len(rows) == 1
    assert rows[0]["promotion_eligible"] == 0
    assert rows[0]["quota_cost"] == "UNKNOWN"
    assert rows[0]["simulation_path"] == "BRAINLABS_LOCAL"


def test_an_sdk_that_raises_mid_run_is_reported_by_type_and_records_nothing():
    """§26: the class name and the ordinal, never a traceback and never the SDK's own message."""

    def explode(*, config: SimulationConfig, window: str) -> dict[str, Any]:
        raise RuntimeError("/home/someone/secret/path failed with token=abc123")

    rig = build(screen_runner=explode)
    out = rig.jobs.local_screen(
        {"configs": settings_for("close"), "hypothesis_version_id": "hv-1", "window": "w1"}
    )
    assert out["recorded"] == 0
    screen = out["screens"][0]
    assert screen["reason_code"] == "LOCAL_SCREEN_FAILED"
    assert screen["detail"] == "RuntimeError"
    assert rig.store.counts()["sim_local_screen"] == 0
    assert rig.ledger == []
    assert "secret" not in json.dumps(rig.events.seen)


def test_a_screen_with_no_configs_does_nothing():
    rig = build(screen_runner=metrics)
    assert rig.jobs.local_screen({})["reason_code"] == J.NOTHING_TO_DO
    assert rig.store.counts()["sim_local_screen"] == 0


def test_a_single_config_payload_is_accepted():
    """`config` as well as `configs`, because B4's payloads are written by hand as often as not."""
    rig = build(screen_runner=metrics)
    out = rig.jobs.local_screen({"config": settings_for("close")[0], "window": "w1"})
    assert out["recorded"] == 1


def test_cancellation_between_two_screens_keeps_the_first_one_counted():
    """A cancelled screening run is a shorter run, not an undone one — the look happened."""
    rig = build(screen_runner=metrics)
    out = rig.jobs.local_screen(
        {"configs": settings_for("close", "open"), "hypothesis_version_id": "hv-1",
         "window": "w1"},
        None,
        Token(after=1),
    )
    assert out["reason_code"] == J.CANCELLED
    assert out["recorded"] == 1
    assert len(out["screens"]) == 1
    assert rig.store.counts()["sim_local_screen"] == 1
    assert len(rig.ledger) == 1


def test_a_screen_without_a_ledger_refuses_rather_than_screening_uncounted():
    """The one refusal in the local tier, and it is a wiring defect, so it raises.

    A worker with no ledger sink can screen ten thousand candidates for free and hand B5 a trial
    count of zero. That is not a degraded mode to fall back to — every Deflated Sharpe computed
    afterwards would be wrong in the direction that manufactures discoveries.
    """
    rig = build(screen_runner=metrics, ledger=None)
    with pytest.raises(SimulationError) as raised:
        rig.jobs.local_screen(
            {"configs": settings_for("close"), "hypothesis_version_id": "hv-1", "window": "w1"}
        )
    assert raised.value.reason_code == "LOCAL_SCREEN_LEDGER_REQUIRED"
    assert rig.store.counts()["sim_local_screen"] == 0
    # §26: the config hash travels as `fp6`, because the scrubber destroys a 64-char opaque run
    # and the operator would be handed `[REDACTED]` instead of something to grep for.
    assert raised.value.details.get("config_fp6")


def test_a_config_hash_that_does_not_describe_its_config_is_refused():
    """`configs_from`'s one hard check: a hash edited in flight would rewrite §5.4's identity."""
    rig = build(screen_runner=metrics)
    payload = dict(settings_for("close")[0])
    payload["config_hash"] = "0" * 64
    with pytest.raises(SimulationError) as raised:
        rig.jobs.local_screen({"config": payload, "window": "w1"})
    assert raised.value.reason_code == "CONFIG_HASH_MISMATCH"


def test_a_config_that_is_not_a_mapping_is_refused():
    rig = build(screen_runner=metrics)
    with pytest.raises(SimulationError) as raised:
        rig.jobs.local_screen({"configs": ["close"], "window": "w1"})
    assert raised.value.reason_code == "CONFIG_MALFORMED"


# =============================================================================
# RECONCILE: one attempt, or the startup sweep (§9.10, §25)
# =============================================================================


def quarantined() -> tuple[Rig, dict[str, Any]]:
    """A rig with one `UNKNOWN` attempt and the `RECONCILE` payload the handler queued for it."""
    rig = build(submit=("500",))
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for("close", "open")}
    )
    jobs = rig.queued(J.RECONCILE)
    assert len(jobs) == 1
    return rig, jobs[0]


def test_reconciling_one_attempt_without_evidence_records_the_attempt_and_holds():
    """§25: an inconclusive attempt is recorded as inconclusive and the units stay held.

    There is nothing to read — a 500 carries no `progress_url` — so all three evidence rungs come
    up empty and the outcome says so. The failure mode this forbids is the tempting one: no
    evidence looks like no simulation, and releasing on that assumption is how a duplicate alpha
    gets submitted against a preregistration that already has one.
    """
    rig, job = quarantined()
    out = rig.jobs.reconcile(job)
    assert out["kind"] == J.RECONCILE
    assert out["conclusive"] is False
    assert out["evidence_kind"] == "NONE"
    assert out["resolved_state"] is None
    assert out["reason_code"] == "NO_DEFINITIVE_READ_AVAILABLE"
    assert rig.store.counts()["sim_reconciliation_attempt"] == 1
    assert rig.store.counts()["sim_journal_open"] == 1
    assert rig.row(job["idempotency_key"])["resources_held"] == 1
    assert rig.handle.released == []
    assert "RECONCILIATION_ATTEMPTED" in rig.events.names()


def test_a_reconcile_with_no_key_runs_the_startup_sweep():
    """The same operation at the other scale: no key means every open quarantine.

    One kind rather than two because the body is one `if`, and a second registry entry for that
    would be a queue kind whose only difference is which argument the payload omits.
    """
    rig, _ = quarantined()
    out = rig.jobs.reconcile({})
    assert out["idempotency_key"] is None
    assert out["enqueued"] == 1
    assert out["intents_quarantined"] == 0
    assert out["refusals"] == []
    assert out["reason_code"] is None
    assert out["clean"] is True


def test_reconciling_a_key_with_no_journal_row_is_a_reason_code():
    """A `SimulationError` from the reconciler becomes a returned code, not a raised exception.

    A B4 worker that raises marks the job failed and retries it; a queue full of retries against
    a row that does not exist is a worker spinning. The reason code lets the job finish.
    """
    rig, _ = quarantined()
    out = rig.jobs.reconcile({"idempotency_key": "no-such-key"})
    assert out["reason_code"] == "JOURNAL_ROW_MISSING"
    assert "conclusive" not in out


def test_a_second_reconcile_of_one_attempt_records_a_second_attempt():
    """Reconciliation attempts accumulate. Each one is a look, and §25 wants the history."""
    rig, job = quarantined()
    rig.jobs.reconcile(job)
    rig.jobs.reconcile(job)
    assert rig.store.counts()["sim_reconciliation_attempt"] == 2
    assert rig.row(job["idempotency_key"])["state"] == "UNKNOWN"


def test_a_clean_startup_sweep_finds_nothing_to_do():
    rig = build()
    out = rig.jobs.reconcile({})
    assert (out["clean"], out["enqueued"], out["intents_quarantined"]) == (True, 0, 0)


# =============================================================================
# The B4 seam: bound(), handlers(), register_all (§12 row 5, D-3)
# =============================================================================


@pytest.fixture
def registry():
    """`core.queue.job_kinds` is module-global; a test that registers must put it back.

    Registering B7's handlers for real is the only way to test `register_all`, and B4's registry
    is process-wide state — so the fixture snapshots the six entries and restores them, which
    keeps this file runnable in any order and alongside B4's own tests.
    """
    from core.queue import job_kinds

    saved = {kind: job_kinds._HANDLERS.get(kind) for kind in J.JOB_KINDS}
    try:
        yield job_kinds
    finally:
        for kind, handler in saved.items():
            if handler is None:
                job_kinds.unregister_handler(kind)
            else:
                job_kinds._HANDLERS[kind] = handler


def test_bound_returns_the_six_kinds():
    """Data, not registration: a worker pool can take a subset and hold no submission handle."""
    rig = build()
    bound = rig.jobs.bound()
    assert sorted(bound) == sorted(J.JOB_KINDS)
    assert len(J.JOB_KINDS) == 6
    assert all(callable(handler) for handler in bound.values())


def test_handlers_are_plain_functions_and_not_bound_methods():
    """The reason `handlers()` exists at all.

    `register_handler` does `setattr(handler, "requires_quartermaster", ...)`, and a bound method
    has no writable attributes — so registering `jobs.submit_batch` directly raises
    `AttributeError` at wiring time. The wrapper is also where B4's positional
    `(payload, checkpoint, token)` becomes B7's keyword shape.
    """
    rig = build()
    built = J.handlers(rig.jobs)
    assert sorted(built) == sorted(J.JOB_KINDS)
    for kind, handler in built.items():
        assert type(handler).__name__ == "function"
        assert handler.__name__ == f"b7_{kind.lower()}"
        handler.requires_quartermaster = False  # the setattr `register_handler` performs
    assert built[J.LOCAL_SCREEN]()["reason_code"] == J.NOTHING_TO_DO


def test_a_handler_accepts_b4s_three_positional_arguments():
    """B4 calls `handler(payload, checkpoint, token)`. All three, positionally, and no payload."""
    rig = build(screen_runner=metrics)
    built = J.handlers(rig.jobs)
    out = built[J.LOCAL_SCREEN](
        {"configs": settings_for("close"), "window": "w1"}, B4Checkpoint(), Token()
    )
    assert out["recorded"] == 1
    assert built[J.RECONCILE](None, None, None)["clean"] is True


def test_register_all_marks_only_submit_batch_as_requiring_the_quartermaster(registry):
    """§12 row 5: the one path that spends quota cannot be wired around B3, even deliberately.

    `SUBMIT_BATCH` is already in B4's `_REQUIRES_QUARTERMASTER`, and `register_handler` refuses to
    register it with `requires_quartermaster=False` — so passing `True` here is not belt-and-braces,
    it is the assertion that B7 does not try to opt out.
    """
    rig = build()
    registered = J.register_all(rig.jobs)
    assert sorted(registered) == sorted(J.JOB_KINDS)
    assert registered[J.SUBMIT_BATCH].requires_quartermaster is True
    assert registered[J.POLL_PARENT].requires_quartermaster is False
    assert registry.requires_quartermaster(J.SUBMIT_BATCH) is True
    for kind in J.JOB_KINDS:
        assert registry.has_handler(kind)
    assert registry.handler_for(J.POLL_PARENT).__name__ == "b7_poll_parent"


def test_register_all_adds_no_kind_to_b4s_registry(registry):
    """All six kinds were already declared and unimplemented. This fills them in, nothing else."""
    before = tuple(registry.SUPPORTED_JOB_KINDS)
    J.register_all(build().jobs)
    assert tuple(registry.SUPPORTED_JOB_KINDS) == before
    assert set(J.JOB_KINDS) <= set(before)


def test_register_all_can_narrow_to_one_kind(registry):
    """A worker with no submission handle should not be offered work it can only refuse."""
    registered = J.register_all(build().jobs, kinds=[J.LOCAL_SCREEN, J.RECONCILE])
    assert sorted(registered) == sorted([J.LOCAL_SCREEN, J.RECONCILE])
    assert registry.has_handler(J.LOCAL_SCREEN)


def test_registering_a_kind_that_is_not_b7s_is_refused(registry):
    with pytest.raises(SimulationError) as raised:
        J.register_all(build().jobs, kinds=["SCOUT_FIELDS"])
    assert raised.value.reason_code == "UNKNOWN_JOB_KIND"


def test_configs_from_passes_a_simulation_config_through_untouched():
    """The B4 payload is JSON and holds no objects, but a direct caller may hand over the real one."""
    built = config("close")
    assert J.configs_from((built,)) == (built,)
    assert J.configs_from(()) == ()


def test_configs_from_recomputes_the_hash_it_is_given():
    """§5.4: the identity is recomputed from the thirteen fields, never trusted off the wire."""
    payload = dict(settings_for("close")[0])
    payload["config_hash"] = config("close").config_hash
    assert J.configs_from((payload,))[0].config_hash == config("close").config_hash


# =============================================================================
# Structural: what `jobs.py` may not contain (S-1, S-2, S-4, S-6, §19)
# =============================================================================

TREE = ast.parse(JOBS_SOURCE.read_text(encoding="utf-8"))

#: Identifiers the module uses, and its non-docstring string constants. Built from the AST
#: because every rule below is also a *topic* this module argues about in prose — its docstrings
#: mention urls, credentials and re-authentication by name — and a text search cannot tell an
#: argument about a hazard from the hazard.
CODE_NAMES: set[str] = set()
CODE_LITERALS: set[str] = set()
#: What the module *calls*, by final name. Separate from `CODE_NAMES` because two banned words
#: are legitimate identifiers here: `token` is B4's cancellation-token parameter, and `now` is a
#: keyword argument that takes an already-injected timestamp string. Neither may be *called*.
CODE_CALLS: set[str] = set()


def _collect() -> None:
    docstrings = {
        id(node.value)
        for node in ast.walk(TREE)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    for node in ast.walk(TREE):
        if isinstance(node, ast.Call):
            called = node.func
            CODE_CALLS.add(
                called.attr if isinstance(called, ast.Attribute)
                else called.id if isinstance(called, ast.Name)
                else ""
            )
        if isinstance(node, ast.Name):
            CODE_NAMES.add(node.id)
        elif isinstance(node, ast.Attribute):
            CODE_NAMES.add(node.attr)
        elif isinstance(node, ast.arg):
            CODE_NAMES.add(node.arg)
        elif isinstance(node, ast.keyword) and node.arg:
            CODE_NAMES.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            CODE_NAMES.add(node.name)
        elif isinstance(node, ast.alias):
            CODE_NAMES.update(node.name.split("."))
            if node.asname:
                CODE_NAMES.add(node.asname)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            CODE_LITERALS.add(node.value)


_collect()


def test_the_job_module_imports_no_http_library():
    """S-1. The handlers are the closest B7 gets to the network and they still go through B3."""
    for banned in ("requests", "httpx", "urllib", "urllib3", "http", "aiohttp", "socket"):
        assert banned not in CODE_NAMES, banned


def test_the_job_module_names_no_credential():
    """S-2 and §19 rule 3: no secret, no env var that could hold one, no re-authentication.

    `token` is exempt as a *name* — it is B4's cancellation token, the third positional argument
    of every handler — and checked as a call instead, because a credential is something a module
    reads or sends, never a parameter it is handed.
    """
    for banned in (
        "password", "passwd", "secret", "api_key", "apikey", "cookie", "jwt",
        "credential", "credentials", "authenticate", "login", "environ", "getenv", "dotenv",
    ):
        assert banned not in CODE_NAMES, banned
    for banned in ("getenv", "authenticate", "login", "refresh_token"):
        assert banned not in CODE_CALLS, banned
    assert not [text for text in CODE_LITERALS if "BRAIN_" in text or ".env" in text]


def test_the_job_module_builds_no_url():
    """S-4. A `progress_url` is stored verbatim and handed back; it is never assembled.

    The literal check is the sharp one: a module that formats a url has the scheme or the host in
    a string constant somewhere, and B7 has neither.
    """
    for banned in ("urljoin", "urlparse", "quote", "urlencode", "format_map"):
        assert banned not in CODE_NAMES, banned
    for text in CODE_LITERALS:
        assert "http://" not in text and "https://" not in text, text
        assert "api.worldquantbrain.com" not in text, text


def test_the_job_module_evaluates_nothing():
    """S-6. No `eval`, no `exec`, no pickle, no yaml loader — the platform's text is data."""
    for banned in ("eval", "exec", "compile", "pickle", "loads_pickle", "yaml", "marshal"):
        assert banned not in CODE_NAMES, banned


def test_the_job_module_writes_no_sql_and_opens_no_database():
    """§12: the store owns every statement. A handler that wrote SQL would bypass its triggers."""
    assert "sqlite3" not in CODE_NAMES
    assert "connect" not in CODE_NAMES
    assert not [text for text in CODE_LITERALS if text.upper().startswith(("INSERT", "UPDATE",
                                                                          "DELETE", "SELECT"))]


def test_the_job_module_uses_no_randomness_and_no_wall_clock():
    """D-1: every id is derived and every timestamp is the injected clock (§30.6).

    A `uuid4` or a `datetime.now()` in a handler makes a retried job look like a new attempt,
    which is the exact failure the derived keys exist to prevent. `datetime` itself is imported —
    the backoff arithmetic parses stored timestamps — and `now` is a keyword argument carrying an
    already-injected timestamp, so the assertion is on what is *called*: nothing here reads the
    machine's clock or a random source.
    """
    for banned in ("random", "uuid", "uuid4", "time_ns", "monotonic"):
        assert banned not in CODE_NAMES, banned
    for banned in ("now", "today", "utcnow", "uuid4", "random", "randint", "choice", "time"):
        assert banned not in CODE_CALLS, banned


def test_every_job_handler_has_a_docstring_naming_its_spec_section():
    """§32's citations are load-bearing: a handler nobody can trace to a rule is a handler nobody
    can review. Each of the six says which section it implements."""
    rig = build()
    for kind, method in rig.jobs.bound().items():
        assert method.__doc__, kind
        assert "§" in method.__doc__, kind












