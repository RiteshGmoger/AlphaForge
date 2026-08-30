"""Builders shared by the B7 test files. Not a test module — nothing here asserts.

Three rules govern what goes in here, and they are the reason it exists rather than a
copy of the same twenty lines in eleven files:

**Nothing is written down that the code can compute.** `config_hash`, `batch_hash` and
`group_key` are read off the dataclasses that own them, never spelled as literals. A literal
`batch_hash` in a test passes until B1 changes what a batch hash covers, and then it fails
for a reason that has nothing to do with what the test was about.

**The real B3 types, not doubles of them.** `Reservation` and `SubmissionResult` are imported
from `core.quartermaster` so that a change to B3's answer shape breaks these tests instead of
passing against a fake that still matches last month's B3. The one thing that *is* a double is
the gateway itself: it returns a canned `SubmissionResult` and never opens a socket.

**No clock and no randomness.** Every timestamp is a literal argument, so a re-run of the
suite produces byte-identical rows and the packet hashes in `fixtures/packet_hashes.json` stay
meaningful.
"""

from __future__ import annotations

from typing import Any, Iterable

from core.quartermaster.errors import SubmissionResult
from core.quartermaster.quartermaster import Reservation
from core.simulation.contracts import (
    Batch, PlatformResponse, SimulationConfig, SubmissionIntent,
)
from core.simulation.sim_store import SimStore
from core.simulation.submission_journal import SubmissionJournal

#: One instant, spelled once. Tests that need an order use `at(n)`.
T0 = "2026-08-29T10:00:00Z"


def at(second: int) -> str:
    """A timestamp `second` seconds after :data:`T0`, for orderings that must be explicit."""
    return f"2026-08-29T10:{second // 60:02d}:{second % 60:02d}Z"


def config(expression: str, universe: str = "TOP3000", **overrides: Any) -> SimulationConfig:
    """A child config whose `config_hash` the dataclass computes.

    The universe varies by default because it is *not* one of the five shared settings (U-5):
    a TOP500/1000/2000/3000 sweep of one expression is a single parent, not four.
    """
    fields: dict[str, Any] = dict(
        type="REGULAR", instrumentType="EQUITY", region="USA", universe=universe, delay=1,
        language="FASTEXPR", expression=expression, neutralization="INDUSTRY", decay=6,
        truncation=0.08, pasteurization="ON", nanHandling="OFF", visualization=False,
    )
    fields.update(overrides)
    return SimulationConfig(**fields)


def batch_of(
    *expressions: str,
    batch_id: str = "b1",
    key: str = "k1",
    universes: Iterable[str] | None = None,
    path: str | None = None,
) -> Batch:
    """A batch whose `group_key` comes from its own first child.

    Writing the group key by hand is a trap worth naming: `SimulationConfig.group_key`
    stringifies every member, so a hand-written `delay=1` is `"1"` and the tuple silently
    fails `Batch`'s shared-settings check. Reading it from the child means the test can never
    disagree with B1 about the order or the types.
    """
    picked = tuple(universes) if universes is not None else tuple(
        "TOP3000" for _ in expressions
    )
    children = tuple(
        config(text, universe=universe) for text, universe in zip(expressions, picked)
    )
    return Batch(
        batch_id=batch_id,
        group_key=children[0].group_key,
        children=children,
        correlation_ids=tuple(f"corr-{key}-{i}" for i in range(len(children))),
        path=path or ("ARRAY" if len(children) > 1 else "SINGLE"),
    )


def intent_for(
    batch: Batch,
    *,
    key: str = "k1",
    ordinal: int = 1,
    hypothesis_version_id: str = "hv-1",
    family_id: str = "fam-1",
    reservation_id: str = "res-1",
    created_at: str = T0,
) -> SubmissionIntent:
    return SubmissionIntent(
        idempotency_key=key,
        attempt_ordinal=ordinal,
        batch_hash=batch.batch_hash,
        hypothesis_version_id=hypothesis_version_id,
        family_id=family_id,
        reservation_id=reservation_id,
        correlation_ids=batch.correlation_ids,
        created_at=created_at,
    )


def reservation_for(batch: Batch, *, key: str = "k1", cost: int | None = None) -> Reservation:
    """B3's own `Reservation`, sized to the batch.

    `child_count` matching `batch.size` is the precondition `multisim_client.submit` checks
    before it calls anything, so a helper that could disagree with the batch would make that
    check untestable.
    """
    return Reservation(
        key=key,
        cost=batch.size if cost is None else cost,
        parents=1,
        child_count=batch.size,
        slot_ids=tuple(range(batch.size)),
        request_digest=batch.batch_hash,
        payload=tuple({"regular": child.expression} for child in batch.children),
    )


def result(
    *,
    state: str = "SUBMITTED",
    progress_url: str | None = "https://api.worldquantbrain.com/simulations/PARENT-0001",
    status_code: int | None = 201,
    error_code: str | None = None,
    error_detail: str | None = None,
    key: str = "k1",
    alpha_ids: tuple[str, ...] = (),
) -> SubmissionResult:
    """B3's real answer dataclass, so B7 is read against B3's shape and not a guess at it."""
    return SubmissionResult(
        key=key,
        state=state,
        progress_url=progress_url,
        status_code=status_code,
        alpha_ids=alpha_ids,
        error_code=error_code,
        error_detail=error_detail,
    )


class Gateway:
    """The narrowest possible stand-in for B3: one `submit`, one canned answer, no session.

    Deliberately *not* a `Mock`. A `Mock` grows every attribute you ask it for, including a
    `.session`, which would make `refuse_session_shaped` pass or fail for reasons that have
    nothing to do with the code under test.
    """

    def __init__(self, answer: SubmissionResult | Exception | None = None) -> None:
        self.answer = answer if answer is not None else result()
        self.calls: list[Any] = []

    def submit(self, reservation: Any) -> SubmissionResult:
        self.calls.append(reservation)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class WideGateway(Gateway):
    """A gateway that satisfies `SubmissionHandle` structurally *and* holds a session.

    This is the object S-3 exists for. It is what passing the real `Quartermaster` into B7
    would look like, and a `Protocol` cannot tell it apart from :class:`Gateway`.
    """

    session = object()


class Events:
    """A recording event sink. `names()` for the order, `payload()` for one event's fields."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, name: str, payload: Any) -> None:
        self.seen.append((name, dict(payload)))

    def names(self) -> list[str]:
        return [name for name, _ in self.seen]

    def payload(self, name: str) -> dict[str, Any]:
        for seen, payload in self.seen:
            if seen == name:
                return payload
        raise AssertionError(f"no {name} event in {self.names()}")

    def count(self, name: str) -> int:
        return sum(1 for seen, _ in self.seen if seen == name)


def opened(
    *expressions: str,
    key: str = "k1",
    ordinal: int = 1,
    batch_id: str = "b1",
    events: Events | None = None,
) -> tuple[SimStore, SubmissionJournal, Batch, SubmissionIntent]:
    """A store with one committed `INTENT` row — txn 1 of §23.2's three steps, and no more.

    Returned as a tuple rather than assembled inside each test because the *order* is the
    thing being reused: the intent is committed before anything resembling a POST happens, and
    a helper that did both would hide the boundary the tests are about.
    """
    store = SimStore()
    journal = SubmissionJournal(store, on_event=events)
    batch = batch_of(*expressions, batch_id=batch_id, key=key)
    intent = intent_for(batch, key=key, ordinal=ordinal)
    journal.record_intent(intent=intent, batch=batch, reserved_units=batch.size)
    return store, journal, batch, intent


# -- the read side: what a poll, a fan-out and a reconciliation need ----------

PROGRESS_URL = "https://api.worldquantbrain.com/simulations/PARENT-0001"


def sent(
    *expressions: str,
    key: str = "k1",
    ordinal: int = 1,
    batch_id: str = "b1",
    progress_url: str | None = PROGRESS_URL,
    status: str = "WAITING",
    events: Events | None = None,
) -> tuple[SimStore, SubmissionJournal, Batch, SubmissionIntent, str]:
    """`opened`, then the `SENT` edge — a parent row that is ready to be polled.

    The parent id comes from `multisim_client.parent_handle` rather than from a literal, for the
    same reason the poller recomputes it: a test that invented its own id would pass while the
    real reconciliation path, which can only recompute, found nothing.
    """
    from core.simulation.multisim_client import parent_handle

    store, journal, batch, intent = opened(
        *expressions, key=key, ordinal=ordinal, batch_id=batch_id, events=events
    )
    parent_id = parent_handle(idempotency_key=key, attempt_ordinal=ordinal)
    journal.mark_sent(
        intent=intent,
        parent_id=parent_id,
        progress_url=progress_url,
        status=status,
        batch_id=batch.batch_id,
        observed_at=T0,
        child_count=batch.size,
        http_status=201,
    )
    return store, journal, batch, intent, parent_id


def progress(
    status: str | None = None,
    *,
    http_status: int | None = 200,
    retry_after: int | None = 15,
    progress_value: float | None = None,
    children: Any = None,
    platform_id: str | None = None,
    transport: str = "OK",
    body: dict[str, Any] | None = None,
) -> PlatformResponse:
    """One progress read, in the shape `2.md:4884` documents.

    `status` goes in the *body* rather than into `platform_status`, because that is where a
    progress read carries it — `platform_status` is the field B3's submission answer fills, and
    a helper that set both would let a poller test pass against a poller that read the wrong one.
    """
    shape: dict[str, Any] = dict(body or {})
    if status is not None:
        shape.setdefault("status", status)
    if progress_value is not None:
        shape.setdefault("progress", progress_value)
    if children is not None:
        shape.setdefault("children", children)
    if platform_id is not None:
        shape.setdefault("id", platform_id)
    return PlatformResponse(
        http_status=http_status,
        transport=transport,  # type: ignore[arg-type]
        retry_after_seconds=retry_after,
        body_shape=shape,
    )


class ReadGateway:
    """A `PlatformGateway` that answers from a script and records what it was asked.

    Two properties are the point. It has **no** `session`, `headers` or `auth` attribute, so a
    B7 module that reached for one fails here rather than in production (SEC-03). And it refuses
    a `progress_url` it was never given: S-4 says B7 stores the platform's string and hands it
    back, so a module that built a url would ask for one this object has never heard of.
    """

    def __init__(
        self,
        *responses: PlatformResponse,
        record_sets: dict[tuple[str, str], PlatformResponse] | None = None,
        index: dict[str, PlatformResponse] | None = None,
        simulations: dict[str, PlatformResponse] | None = None,
        alphas: dict[str, PlatformResponse] | None = None,
        known_urls: Iterable[str] = (PROGRESS_URL,),
    ) -> None:
        self.responses = list(responses)
        self.record_sets = dict(record_sets or {})
        self.index = dict(index or {})
        self.simulations = dict(simulations or {})
        self.alphas = dict(alphas or {})
        self.known_urls = set(known_urls)
        self.progress_reads: list[str] = []
        self.simulation_reads: list[str] = []
        self.alpha_reads: list[str] = []
        self.record_set_reads: list[tuple[str, str]] = []
        self.index_reads: list[str] = []

    def read_progress(self, *, progress_url: str) -> PlatformResponse:
        if progress_url not in self.known_urls:
            raise AssertionError(
                f"S-4: a url B7 was never given was read back: {progress_url!r}"
            )
        self.progress_reads.append(progress_url)
        if not self.responses:
            raise AssertionError("read_progress was called with no scripted answer at all")
        # The last answer repeats. A poll loop is a steady state, and a script that ran out
        # would end the loop for a reason the test did not choose.
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]

    def read_simulation(self, *, simulation_id: str) -> PlatformResponse:
        self.simulation_reads.append(simulation_id)
        return self.simulations.get(simulation_id, PlatformResponse(http_status=404))

    def read_alpha(self, *, alpha_id: str) -> PlatformResponse:
        self.alpha_reads.append(alpha_id)
        return self.alphas.get(alpha_id, PlatformResponse(http_status=404))

    def read_record_set(self, *, alpha_id: str, name: str) -> PlatformResponse:
        self.record_set_reads.append((alpha_id, name))
        return self.record_sets.get((alpha_id, name), PlatformResponse(http_status=404))

    def read_record_set_index(self, *, alpha_id: str) -> PlatformResponse:
        self.index_reads.append(alpha_id)
        return self.index.get(alpha_id, PlatformResponse(http_status=404))


class Clock:
    """A clock that advances only when read, one second at a time.

    Deterministic on purpose: `observed_at` ends up in poll rows and journal rows, and a real
    clock would make the ordering assertions in these tests flake rather than fail.
    """

    def __init__(self, start: int = 0, step: int = 1) -> None:
        self.now = start
        self.step = step

    def __call__(self) -> str:
        moment = at(self.now)
        self.now += self.step
        return moment


class Sleeps:
    """A sleep that records instead of waiting. The list *is* the assertion in §21's tests."""

    def __init__(self) -> None:
        self.seen: list[int] = []

    def __call__(self, seconds: int) -> None:
        self.seen.append(int(seconds))


class Token:
    """A `CancellationToken` that turns true after `after` reads, and counts them.

    Note what it does not have: a `cancel()`. B7 reads a token and never sets one, and a double
    with a setter would let a test pass that had B7 cancelling its own work.
    """

    def __init__(self, after: int | None = None) -> None:
        self.after = after
        self.checks = 0

    def cancelled(self) -> bool:
        self.checks += 1
        return self.after is not None and self.checks > self.after


class Checkpoint:
    """A `JobCheckpoint` that keeps every save, so ordering is checkable.

    `saves` rather than a single `state`, because §9.3's requirement is that a checkpoint is
    written after every poll and *before* the sleep — a double that kept only the last one could
    not tell a compliant poller from one that saved once at the end.
    """

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.state = dict(state or {})
        self.saves: list[dict[str, Any]] = []

    def resume(self) -> dict[str, Any]:
        return dict(self.state)

    def save(self, state: Any) -> None:
        self.state = dict(state)
        self.saves.append(dict(state))
