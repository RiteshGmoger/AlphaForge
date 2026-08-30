"""Fetching the nineteen record sets, with per-set availability (§9.1, §9.7, F-21).

Impure — it calls the gateway — and contains no HTTP library (S-1) and no URL construction
(S-4). The gateway is handed a record-set *name*, and the name comes from
:data:`RECORD_SET_NAMES`, which is transcribed from `2.md:4962-5040`. B7 never builds
`/alphas/<id>/recordsets/<name>`.

**Availability has four states and the fourth is the point.** `AVAILABLE`, `MISSING`,
`NOT_FETCHED`, `UNKNOWN`. F-21's rule: a set is `MISSING` **only when the platform said so** —
a `404` on the set, or an index listing that does not name it. Everything else that is not a
successful fetch is `NOT_FETCHED` (we did not ask) or `UNKNOWN` (we asked and could not tell).
A catch-all `MISSING` is the failure this module exists to prevent, because `missing_evidence`
is inside the packet hash: recording "the platform has no coverage data" when the truth is
"the read timed out" writes a false fact into an immutable artefact that a council will cite.

**A set nobody asked for is `NOT_FETCHED`, and that is not the same as an empty packet.** §9.1
— "a packet with `NOT_FETCHED` sets is incomplete, not empty." Every name in
:data:`RECORD_SET_NAMES` gets a ref back from :func:`fetch`, so the packet's record-set list
is always nineteen entries long and the gaps are enumerated rather than absent.

**Refusals are refusals, never truncations.** Size bounds live in
`packet_schema.decode` (S-9) and a set that breaches one comes back `UNKNOWN` with its reason
code — not a partial table. A coverage ratio computed from the first five thousand rows of a
longer series is a plausible number from the wrong data.

The tables themselves are returned alongside the refs, because `coverage_check` and
`correlation_basis` both need the decoded rows and neither may call a gateway.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from ..contracts.dtos import RecordSetAvailability, RecordSetRef
from ..simulation.classify import AUTH_STATUSES
from ..simulation.contracts import PlatformGateway, PlatformResponse
from ..simulation.errors import AuthRequired, MalformedResponse, ResponseTooLarge
from ..worldquant.capability_profile import (
    POLL_INTERVAL_MIN_SECONDS,
    RECORD_SET_COUNT,
    RECORD_SET_FETCH_MAX_ATTEMPTS,
)
from .packet_schema import RecordSetTable, decode
from .redaction import wrap_platform_text

#: B6's event seam.
EventSink = Callable[[str, Mapping[str, Any]], None]

NOT_FOUND = 404
SERVER_ERROR = 500

#: The nineteen sets, `name` → platform `title`, transcribed from `2.md:4962-5040`.
#: Order is the platform's own listing order, which is also the order `B7.md:292` prints them
#: in. Held as a mapping rather than two tuples so a name and its title cannot drift apart.
#:
#: The titles are the platform's text and are therefore untrusted (S-5) — they are wrapped
#: before they reach a ref, even though these particular strings are ours from a document,
#: because the *live* index read supplies them too and one code path must handle both.
RECORD_SET_TITLES: dict[str, str] = {
    "pnl": "PnL",
    "sharpe": "Sharpe",
    "turnover": "Turnover",
    "daily-pnl": "Daily PnL",
    "yearly-stats": "Yearly Stats",
    "coverage": "Coverage of Universe",
    "coverage-by-industry": "Coverage by Industry",
    "coverage-by-sector": "Coverage by Sector",
    "average-size-by-industry": "Average Size by Industry",
    "average-size-by-sector": "Average Size by Sector",
    "average-size-by-capitalization": "Average Size by Capitalization",
    "pnl-by-industry": "PnL by Industry",
    "pnl-by-sector": "PnL by Sector",
    "pnl-by-capitalization": "PnL by Capitalization",
    "sharpe-by-industry": "Sharpe by Industry",
    "sharpe-by-sector": "Sharpe by Sector",
    "sharpe-by-capitalization": "Sharpe by Capitalization",
    "average-value-by-industry": "Abs Average Value by Industry",
    "average-value-by-sector": "Abs Average Value by Sector",
}

#: The names, in platform order.
RECORD_SET_NAMES: tuple[str, ...] = tuple(RECORD_SET_TITLES)

#: The four sets §9 singles out as changing how other parts work, plus `pnl`, which is here
#: only so `correlation_basis` can refuse it by name (`2.md:3077`).
DAILY_PNL = "daily-pnl"
CUMULATIVE_PNL = "pnl"
YEARLY_STATS = "yearly-stats"
COVERAGE = "coverage"
SHARPE_BY_CAP = "sharpe-by-capitalization"

#: The subset a packet cannot do without. Not "the required sets" — every set is optional as
#: far as the platform is concerned — but the ones whose absence changes a *verdict* rather
#: than a chart, so `missing_evidence` naming one of them means something downstream.
DECISION_SETS: tuple[str, ...] = (DAILY_PNL, YEARLY_STATS, COVERAGE, SHARPE_BY_CAP)

#: Reason codes. `INDEX_UNREAD` is why a whole fetch can come back `UNKNOWN` rather than
#: `MISSING`: without the index we do not know what the platform has.
SET_FETCHED = "RECORD_SET_FETCHED"
SET_ABSENT = "RECORD_SET_ABSENT_PER_PLATFORM"
SET_NOT_LISTED = "RECORD_SET_NOT_IN_INDEX"
SET_NOT_REQUESTED = "RECORD_SET_NOT_REQUESTED"
SET_READ_FAILED = "RECORD_SET_READ_FAILED"
SET_MALFORMED = "RECORD_SET_MALFORMED"
SET_TOO_LARGE = "RECORD_SET_TOO_LARGE"
INDEX_UNREAD = "RECORD_SET_INDEX_UNREAD"
INDEX_READ = "RECORD_SET_INDEX_READ"

#: The label a ref's `source` carries. The endpoint *name*, never a URL (§19 rule 6).
SOURCE_PLATFORM = "recordsets"


def known(name: str) -> bool:
    """Is this one of the nineteen? Used to refuse a fabricated set name (§3.2's forbidden act
    for this module is "fabricate a set")."""
    return str(name) in RECORD_SET_TITLES


def title_for(name: str) -> str:
    """The platform's human title for a known name, or the name itself for anything else.

    Falling back to the name rather than to an empty string keeps a UI row labelled: a blank
    title reads as a missing set rather than as an unfamiliar one.
    """
    return RECORD_SET_TITLES.get(str(name), str(name))


@dataclass(frozen=True)
class RecordSetOutcome:
    """One set's ref plus the table it decoded to, if it decoded to one.

    Two fields rather than one because the ref is what the *packet* carries — name and
    availability only, hashed — and the table is what the pure evaluators read. Keeping the
    table out of the ref is what stops twenty thousand rows of PnL from entering a hash.
    """

    ref: RecordSetRef
    table: RecordSetTable | None = None
    reason_code: str = SET_NOT_REQUESTED
    http_status: int | None = None

    @property
    def name(self) -> str:
        return self.ref.name

    @property
    def available(self) -> bool:
        return self.ref.availability is RecordSetAvailability.AVAILABLE


@dataclass(frozen=True)
class FetchReport:
    """Everything one `FETCH_RECORD_SETS` job learned, in a shape a packet builder can take.

    ``outcomes`` covers all nineteen names whether or not they were asked for, so a caller
    cannot produce a packet that is silently short a set.
    """

    alpha_id: str
    outcomes: tuple[RecordSetOutcome, ...]
    index_read: bool
    index_reason: str
    requested: tuple[str, ...] = ()
    listed: tuple[str, ...] = ()

    @property
    def refs(self) -> tuple[RecordSetRef, ...]:
        """The refs sorted by name — the order `SimStore.record_sets_for` reads them back in.

        This is not cosmetic. §24 step 11 rehashes a stored packet by reading its record-set
        rows back, and that read is `ORDER BY set_name`; a packet built in platform order and
        rehashed in alphabetical order would report a `DETERMINISM_VIOLATION` on every boot.
        """
        return tuple(sorted((item.ref for item in self.outcomes), key=lambda ref: ref.name))

    @property
    def tables(self) -> dict[str, RecordSetTable]:
        """The decoded sets by name, for the pure evaluators."""
        return {item.name: item.table for item in self.outcomes if item.table is not None}

    def outcome(self, name: str) -> RecordSetOutcome | None:
        for item in self.outcomes:
            if item.name == str(name):
                return item
        return None

    def table(self, name: str) -> RecordSetTable | None:
        found = self.outcome(name)
        return None if found is None else found.table

    def availability(self, name: str) -> RecordSetAvailability:
        found = self.outcome(name)
        return RecordSetAvailability.UNKNOWN if found is None else found.ref.availability

    @property
    def missing_evidence(self) -> tuple[str, ...]:
        """Every set that is not `AVAILABLE`, sorted, as the packet's `missing_evidence`.

        `UNKNOWN` and `NOT_FETCHED` are listed alongside `MISSING`: all three mean the packet
        does not carry that evidence, and the packet's job is to say what it lacks (§5.7). The
        four-state distinction survives in the refs, which is where it is needed — the ref
        says *why*, the list says *that*.
        """
        return tuple(sorted(item.name for item in self.outcomes if not item.available))

    @property
    def counts(self) -> dict[str, int]:
        """A tally by availability word, for a `RECORD_SET_FETCHED` event or a UI header."""
        tally: dict[str, int] = {state.value: 0 for state in RecordSetAvailability}
        for item in self.outcomes:
            tally[item.ref.availability.value] += 1
        return tally

    @property
    def complete(self) -> bool:
        """All nineteen `AVAILABLE`. Rare, and never assumed (U-14)."""
        return len(self.outcomes) == RECORD_SET_COUNT and not self.missing_evidence


def not_fetched(name: str, *, reason: str = SET_NOT_REQUESTED) -> RecordSetOutcome:
    """A ref for a set nobody asked about. `NOT_FETCHED`, never `MISSING`."""
    return RecordSetOutcome(
        ref=RecordSetRef(
            name=str(name),
            title=title_for(name),
            availability=RecordSetAvailability.NOT_FETCHED,
            source=SOURCE_PLATFORM,
            fetched_at=None,
        ),
        reason_code=reason,
    )


class RecordSetFetcher:
    """Reads the index, then each requested set, and reports four-state availability.

    `gateway` is the read-only :class:`PlatformGateway`; `clock` stamps `fetched_at`; `sleep`
    is optional and only used between retries. No credential reaches this class and none of
    its methods takes one (§19 rule 1).
    """

    def __init__(
        self,
        gateway: PlatformGateway,
        *,
        clock: Callable[[], str],
        sleep: Callable[[int], Any] | None = None,
        on_event: EventSink | None = None,
        max_attempts: int = RECORD_SET_FETCH_MAX_ATTEMPTS,
        fallback_seconds: int = POLL_INTERVAL_MIN_SECONDS,
    ) -> None:
        self._gateway = gateway
        self._clock = clock
        self._sleep = sleep
        self._on_event = on_event
        self._max_attempts = max(1, int(max_attempts))
        self._fallback_seconds = max(int(fallback_seconds), POLL_INTERVAL_MIN_SECONDS)

    # -- the entry point -----------------------------------------------------

    def fetch(
        self,
        *,
        alpha_id: str,
        sets: Sequence[str] | None = None,
        token: Any = None,
    ) -> FetchReport:
        """§9.7's `fetch(*, alpha_id, sets, token)`, returning all nineteen refs.

        ``sets=None`` means all nineteen. A name outside :data:`RECORD_SET_NAMES` is refused
        rather than passed through: the module's forbidden act is fabricating a set, and a
        gateway call for `covrage` would come back `404` and be recorded as the platform
        stating that a set it has never heard of is absent.

        The index is read first and its failure is *not* fatal. Without it we do not know what
        the platform has, so every unfetched set stays `UNKNOWN` instead of becoming `MISSING`
        — the whole four-state distinction turns on this one branch.

        ``token`` is B4's cancellation token. A cancelled fetch returns what it has, with the
        rest `NOT_FETCHED`; it never marks an unread set `MISSING`, because cancelling a read
        tells us nothing about the platform.
        """
        wanted = self._requested(sets)
        listed, index_ok, index_reason = self._read_index(alpha_id=alpha_id)
        outcomes: list[RecordSetOutcome] = []
        cancelled = False
        for name in RECORD_SET_NAMES:
            if name not in wanted:
                outcomes.append(not_fetched(name))
                continue
            if cancelled or _cancelled(token):
                cancelled = True
                outcomes.append(not_fetched(name, reason="RECORD_SET_FETCH_CANCELLED"))
                continue
            if index_ok and listed and name not in listed:
                # The platform listed its sets and did not list this one. That is the platform
                # saying so, which is the only thing that licenses `MISSING` (F-21).
                outcomes.append(self._absent(name, reason=SET_NOT_LISTED))
                continue
            outcomes.append(self._fetch_one(alpha_id=alpha_id, name=name))

        report = FetchReport(
            alpha_id=str(alpha_id),
            outcomes=tuple(outcomes),
            index_read=index_ok,
            index_reason=index_reason,
            requested=tuple(sorted(wanted)),
            listed=tuple(sorted(listed)),
        )
        self._emit(
            "RECORD_SET_FETCHED",
            {
                "alpha_id": str(alpha_id),
                "endpoint": SOURCE_PLATFORM,
                "requested": len(wanted),
                "index_read": index_ok,
                "index_reason": index_reason,
                **report.counts,
            },
        )
        return report

    # -- the index -----------------------------------------------------------

    def _read_index(self, *, alpha_id: str) -> tuple[frozenset[str], bool, str]:
        """`GET /alphas/<id>/recordsets` → the names the platform admits to having.

        A successful read with an unparseable body is treated as *unread*, not as an empty
        list. An empty list would mean "the platform has no record sets at all", which for a
        completed alpha is a claim strong enough that it must come from a body we understood.
        """
        response, reason = self._read(
            lambda: self._gateway.read_record_set_index(alpha_id=str(alpha_id)),
            endpoint=SOURCE_PLATFORM,
            subject=str(alpha_id),
        )
        if response is None:
            return frozenset(), False, reason
        body = response.body_shape or {}
        results = body.get("results")
        if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
            return frozenset(), False, SET_MALFORMED
        names: set[str] = set()
        for entry in results:
            if isinstance(entry, Mapping):
                label = str(entry.get("name", ""))
                if label:
                    names.add(label)
        if not names:
            return frozenset(), False, SET_MALFORMED
        return frozenset(names), True, INDEX_READ

    # -- one set -------------------------------------------------------------

    def _fetch_one(self, *, alpha_id: str, name: str) -> RecordSetOutcome:
        """One `GET /alphas/<id>/recordsets/<name>`, decoded or classified.

        The four arms, in the order they are decided:

        * a `404` — the platform stating it has no such set for this alpha → `MISSING`;
        * a decode refusal (`MalformedResponse`, `ResponseTooLarge`) → `UNKNOWN`, never a
          partial table (S-9);
        * a body we decoded → `AVAILABLE`;
        * anything else, including a read that never answered → `UNKNOWN`.

        A `401`/`403` propagates as :class:`AuthRequired` from :meth:`_read` and stops the
        whole job. §19 rule 7: B7 cannot re-authenticate, every remaining set would hit the
        same wall, and nineteen refs saying `UNKNOWN` would be recorded about an alpha whose
        evidence is in fact readable.
        """
        response, reason = self._read(
            lambda: self._gateway.read_record_set(alpha_id=str(alpha_id), name=str(name)),
            endpoint=SOURCE_PLATFORM,
            subject=str(name),
            not_found_stops=True,
        )
        if response is None:
            if reason == SET_ABSENT:
                return self._absent(name, reason=SET_ABSENT, http_status=NOT_FOUND)
            return self._unknown(name, reason=reason)
        try:
            table = decode(response.body_shape or {}, expected_name=str(name))
        except ResponseTooLarge as failure:
            return self._unknown(
                name, reason=SET_TOO_LARGE, http_status=response.http_status,
                detail=failure.reason_code,
            )
        except MalformedResponse as failure:
            return self._unknown(
                name, reason=SET_MALFORMED, http_status=response.http_status,
                detail=failure.reason_code,
            )
        return RecordSetOutcome(
            ref=RecordSetRef(
                name=str(name),
                title=self._title_from(response, name),
                availability=RecordSetAvailability.AVAILABLE,
                source=SOURCE_PLATFORM,
                fetched_at=str(self._clock()),
            ),
            table=table,
            reason_code=SET_FETCHED,
            http_status=response.http_status,
        )

    def _title_from(self, response: PlatformResponse, name: str) -> str:
        """The platform's title for the set, wrapped (S-5), falling back to ours.

        Platform text, even a column label, is untrusted: `wrap_platform_text` is the single
        boundary and a title that arrives with a fenced payload in it is neutralised here
        rather than at the UI.
        """
        body = response.body_shape or {}
        schema = body.get("schema")
        raw = schema.get("title") if isinstance(schema, Mapping) else None
        if not raw:
            return title_for(name)
        return wrap_platform_text(raw, source=SOURCE_PLATFORM, kind="record_set_title")

    # -- classification helpers ---------------------------------------------

    def _absent(
        self, name: str, *, reason: str, http_status: int | None = None
    ) -> RecordSetOutcome:
        """`MISSING`, and only ever reached from a platform statement."""
        return RecordSetOutcome(
            ref=RecordSetRef(
                name=str(name),
                title=title_for(name),
                availability=RecordSetAvailability.MISSING,
                source=SOURCE_PLATFORM,
                fetched_at=str(self._clock()),
            ),
            reason_code=reason,
            http_status=http_status,
        )

    def _unknown(
        self,
        name: str,
        *,
        reason: str,
        http_status: int | None = None,
        detail: str = "",
    ) -> RecordSetOutcome:
        """`UNKNOWN` — we asked and cannot tell. `fetched_at` is stamped because the *attempt*
        happened; the availability says what came of it."""
        self._emit(
            "RECORD_SET_FETCH_FAILED",
            {
                "endpoint": SOURCE_PLATFORM,
                "record_set": str(name),
                "reason_code": reason,
                "http_status": int(http_status) if http_status is not None else None,
                **({"detail": detail} if detail else {}),
            },
        )
        return RecordSetOutcome(
            ref=RecordSetRef(
                name=str(name),
                title=title_for(name),
                availability=RecordSetAvailability.UNKNOWN,
                source=SOURCE_PLATFORM,
                fetched_at=str(self._clock()),
            ),
            reason_code=reason,
            http_status=http_status,
        )

    # -- the read ------------------------------------------------------------

    def _read(
        self,
        call: Callable[[], PlatformResponse],
        *,
        endpoint: str,
        subject: str,
        not_found_stops: bool = False,
    ) -> tuple[PlatformResponse | None, str]:
        """Up to :data:`RECORD_SET_FETCH_MAX_ATTEMPTS` reads, then say what stopped it.

        Retried: a transport failure and a `5xx`. Not retried: a `404`, which on a record set
        is an *answer* — unlike a child `404`, which is the platform not yet agreeing with a
        `children[]` array it just handed us. Asking three times for a set the platform has
        already said it does not have spends three requests to learn nothing.

        Returns `(None, reason)` whenever the platform did not answer. `None` never means
        fine (§25).
        """
        reason = SET_READ_FAILED
        for attempt in range(1, self._max_attempts + 1):
            response = call()
            status = response.http_status
            if response.transport != "OK":
                reason = f"RECORD_SET_TRANSPORT_{response.transport}"
            elif status in AUTH_STATUSES:
                self._emit(
                    "AUTH_REQUIRED",
                    {"endpoint": endpoint, "http_status": int(status or 0)},
                )
                raise AuthRequired(
                    "the platform did not accept the session on a record-set read",
                    reason_code="AUTH_REQUIRED",
                    endpoint=endpoint,
                    http_status=int(status or 0),
                )
            elif status == NOT_FOUND:
                return None, SET_ABSENT if not_found_stops else INDEX_UNREAD
            elif status is not None and status >= SERVER_ERROR:
                reason = f"RECORD_SET_HTTP_{int(status)}"
            elif status is not None and status >= 400:
                return None, f"RECORD_SET_HTTP_{int(status)}"
            else:
                return response, SET_FETCHED
            if attempt < self._max_attempts:
                self._pause(response)
        return None, reason

    def _pause(self, response: PlatformResponse | None) -> None:
        """Wait between attempts, never faster than the platform asked (§21's floor)."""
        if self._sleep is None:
            return
        observed = None if response is None else response.retry_after_seconds
        seconds = self._fallback_seconds if observed is None else int(observed)
        self._sleep(max(seconds, POLL_INTERVAL_MIN_SECONDS))

    def _requested(self, sets: Sequence[str] | None) -> frozenset[str]:
        """The names to fetch, refusing anything the platform does not document."""
        if sets is None:
            return frozenset(RECORD_SET_NAMES)
        wanted = {str(name) for name in sets}
        unknown = sorted(name for name in wanted if not known(name))
        if unknown:
            raise MalformedResponse(
                "asked for a record set the platform does not document",
                reason_code="RECORD_SET_UNKNOWN_NAME",
                names=",".join(unknown),
            )
        return frozenset(wanted)

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))


def _cancelled(token: Any) -> bool:
    """B4's token, asked defensively. A token that raises is treated as not cancelled — the
    read is the safe direction, and a broken token must not silently stop evidence collection
    for an alpha whose simulation already cost quota."""
    if token is None:
        return False
    try:
        return bool(token.cancelled())
    except Exception:  # noqa: BLE001 - a foreign token's failure is not a cancellation
        return False


def all_not_fetched(*, alpha_id: str, reason: str = SET_NOT_REQUESTED) -> FetchReport:
    """A report for an alpha nobody read: nineteen `NOT_FETCHED` refs.

    For the `FETCH_RECORD_SETS` job's degraded arm — a child with no `alpha_id`, say — where a
    packet still has to be built (§9.7, E-21) and every set has to be named as absent from it.
    """
    return FetchReport(
        alpha_id=str(alpha_id),
        outcomes=tuple(not_fetched(name, reason=reason) for name in RECORD_SET_NAMES),
        index_read=False,
        index_reason=INDEX_UNREAD,
    )


def describe(report: FetchReport) -> dict[str, Any]:
    """A report as a plain mapping for an event or an operator dump. No table rows."""
    return {
        "alpha_id": report.alpha_id,
        "index_read": report.index_read,
        "index_reason": report.index_reason,
        "requested": list(report.requested),
        "missing_evidence": list(report.missing_evidence),
        "decision_sets_missing": [
            name for name in DECISION_SETS if name in report.missing_evidence
        ],
        **report.counts,
    }
