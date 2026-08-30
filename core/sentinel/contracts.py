"""§6.4's `SentinelFinding`, §8.5's baseline, and the readings a watch is allowed to see.

Three ideas hold this file together, and each of them is a shape rather than a rule somebody
has to remember.

**A finding carries its own provenance.** §6.4 adds `threshold_source` to `B8.md` §8's seven
fields precisely because "most of B8's thresholds are guesses (§27). A finding fired by an
`UNMEASURED` threshold must say so, or the first week of operation is spent chasing thresholds
instead of problems." It is a required field here, not a defaulted one, and `sn_finding` has
the matching `CHECK`. §32 case 162 asserts it on every finding the sweep produces.

**A watch never receives a live object.** Everything the Sentinel measures arrives as a frozen
reading — `JobReading`, `SlotReading`, `UnknownStateReading`, `StorageReading`, `RateReading`
— built from the row dicts B4's queue, the slot manager and B7's quarantine table already
return. That is what makes §32 case 155 ("no writer reachable, transitively") and §40.2's
check C structural rather than a matter of discipline: `import core.sentinel.sweeper` pulls in
no queue module, no slot module and no store, so there is no writer to reach. A `from_row`
classmethod per reading is the seam, and it is a *reader* of dicts.

**`measured=None` is not a pass.** §6.4: "`measured=None` with a non-`None` `threshold` means
the watch could not measure — an `UNKNOWN` finding, not a passing one", and F-26 says a
`MEASUREMENT_FAILED` produces an `UNKNOWN` finding because "a watch that cannot measure is not
a watch that found nothing, and the difference is the entire value of the Sentinel". So
`SentinelFinding.measurement_failed` is a property, `CLEAR` with no measurement raises
`FindingMalformed`, and the store refuses it too (`CHECK(severity <> 'CLEAR' OR measured IS
NOT NULL)`).

Two smaller decisions worth stating, because both are load-bearing:

- **`finding_hash` is computed over the finding's *identity*, not its *measurement*.** Kind,
  target, threshold, threshold source and window length — never `measured` and never
  `detected_at`. E-41 requires that a finding firing on every sweep for a week is "one alert
  with a count and a first-seen", and a hash over the measured value would change each sweep
  and produce seven alerts. The window is the *other* half of `sn_finding`'s key, so the same
  leak is reportable again tomorrow (§6.4).
- **Severity comes from the kind, in one table.** `KIND_SEVERITY` reads `SEVERITY_RULES` for
  the kinds B8's severity model already names and adds only the ones it does not, with an
  import-time check that the two never disagree. A finding may not choose its own level: §4.2
  allows a new severity *entry point* and not a new *hierarchy*, and two tables mapping the
  same kind is how a `SLOT_LEAK` ends up `ELEVATED` in one screen and `FATAL` in another.

Pure: no clock, no store, no provider, no randomness, no environment. `datetime` appears for
window arithmetic, never for the current time — every timestamp arrives as an argument.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping

from ..b8_hash import digest
from ..judges.severity import (
    SEVERITY_RANK,
    SEVERITY_RULES,
    Severity,
    Signal,
    ThresholdSource,
)
from .errors import FindingMalformed, SentinelError

__all__ = [
    "BASELINE_CITATION",
    "FINDING_CITATION",
    "KIND_SEVERITY",
    "SENTINEL_CITATION",
    "SEVERITY_LEVELS",
    "THRESHOLD_SOURCES",
    "Baseline",
    "ControlPlaneRequest",
    "FindingGroup",
    "FindingKind",
    "JobReading",
    "RateReading",
    "RequestAction",
    "SentinelFinding",
    "SentinelReport",
    "SlotReading",
    "StorageReading",
    "SweepInput",
    "UnknownStateReading",
    "severity_of",
]

#: §8's watch table and the one sentence the whole package exists to keep true.
SENTINEL_CITATION = (
    "B8.md:§8 (a deterministic sweeper reporting to the Judge; 'The Sentinel detects; the "
    "control plane acts'); B8.md checklist 49 ('The Sentinel detects; it never acts "
    "directly'); B8_EXPANDED.md:§3.1 (four must-not rows), §9.7 (sweep is read-only), S-19"
)

#: §6.4's thirteen fields and the two lines that decide how the awkward ones read.
FINDING_CITATION = (
    "B8_EXPANDED.md:§6.4 (threshold_source is required because most of B8's thresholds are "
    "guesses; measured=None with a threshold present is an UNKNOWN finding, not a passing one; "
    "finding_hash dedupes so one slot leak is one alert); F-26; E-41"
)

#: §8.5's watch state machine, which starts at `BASELINE_ABSENT` and alarms on nothing there.
BASELINE_CITATION = (
    "B8_EXPANDED.md:§8.5 (BASELINE_ABSENT -> BASELINE_SET -> MEASURING -> FINDING | CLEAR, and "
    "MEASUREMENT_FAILED -> UNKNOWN finding; with no baseline the growth watches emit nothing "
    "rather than a bogus first-run alarm); E-39; §3.1 (unbounded growth is meaningless without "
    "a stored baseline and a window)"
)

#: The two closed vocabularies `sn_finding`'s `CHECK`s are generated from, derived from the
#: same enums rather than retyped, so a value this module accepts is never one the schema
#: refuses. B8's store derives its own copies the same way from the same source (U-16).
SEVERITY_LEVELS: tuple[str, ...] = tuple(member.value for member in Severity)
THRESHOLD_SOURCES: tuple[str, ...] = tuple(member.value for member in ThresholdSource)


class FindingKind(str, Enum):
    """Every kind of finding this package can raise. `sn_finding.kind` is open text; this is not.

    An enum rather than free strings because the kind is what `KIND_SEVERITY` maps to a level
    and what `finding_hash` dedupes on. A typo in a free-text kind produces a finding with an
    unrecognised kind, which `classify_severity` treats as `ELEVATED` — so a mistyped
    `SLOT_LEAK` would be a `FATAL` reported as a warning, quietly, forever.

    `BASELINE_ABSENT` and `BASELINE_SET` are findings and not errors: §8.5 makes the absence of
    a baseline a reported state ("one `ROUTINE` finding saying 'not watching yet'") rather than
    a silence, because a growth watch that emits nothing is indistinguishable from one that
    was never wired up. `MEASUREMENT_FAILED` is the same argument for F-26.
    """

    #: §30.6, D-1. Measured on progress timestamps, never on a job's queue state.
    PROGRESS_STALLED = "PROGRESS_STALLED"
    #: D-2. A `LEASED` row whose `heartbeat_at` is stale while its lease still looks live.
    STRANDED_CHECKPOINT = "STRANDED_CHECKPOINT"
    #: §20's own log line: `kind=SLOT_LEAK severity=FATAL measured=3 threshold=0`.
    SLOT_LEAK = "SLOT_LEAK"
    #: B8.md §8's 'attempts per minute above threshold'.
    RETRY_STORM = "RETRY_STORM"
    #: B8.md §8's 'expired leases | reclaim rate'.
    LEASE_CHURN = "LEASE_CHURN"
    #: D-5, B7's R-2 mitigation. Age, not a timer — nothing here expires one (N-52).
    UNKNOWN_STATE_AGED = "UNKNOWN_STATE_AGED"
    #: B8.md §8 watches unknown external states by 'count **and** age'; this is the count.
    UNKNOWN_STATE_BACKLOG = "UNKNOWN_STATE_BACKLOG"
    #: Growth past a baseline inside a window. Watched, not capped (§28).
    STORAGE_GROWTH = "STORAGE_GROWTH"
    #: E-40. The database shrinking is a real signal, not "growth is fine".
    STORAGE_SHRANK = "STORAGE_SHRANK"
    #: B8.md §8's unbounded-growth end state, against a bound nobody has quantified yet.
    STORAGE_EXHAUSTED = "STORAGE_EXHAUSTED"
    #: B8.md §8's 'projected exhaustion time'. A projection, reported as one.
    QUOTA_BURN = "QUOTA_BURN"
    #: B8.md §8's per-key cooldown frequency.
    KEY_COOLED_DOWN = "KEY_COOLED_DOWN"
    #: §8.5's first state. One `ROUTINE` finding, no alarm (E-39).
    BASELINE_ABSENT = "BASELINE_ABSENT"
    #: §8.5's second state, and `SEVERITY_RULES` already carries it as `ROUTINE`.
    BASELINE_SET = "BASELINE_SET"
    #: F-26. A watch that could not measure. `measured=None` with the threshold still shown.
    MEASUREMENT_FAILED = "MEASUREMENT_FAILED"
    #: A watch that looked and found nothing. `CLEAR`, and it must carry what it measured.
    WATCH_CLEAR = "WATCH_CLEAR"


#: The levels for the kinds `SEVERITY_RULES` does not already carry, with the reason for each.
#: Deliberately *only* the missing ones: a kind appearing in both tables raises at import,
#: because two mappings for one kind is how a `SLOT_LEAK` becomes `FATAL` on one screen and
#: `ELEVATED` on another and nobody can say which is the policy.
_LOCAL_SEVERITY: Mapping[str, Severity] = {
    # §26.2 prints this exact line: `sentinel.finding kind=SLOT_LEAK severity=FATAL
    # measured=3 threshold=0`. `B8.md` §8 names a slot leak as a FATAL that can pause the
    # queue, and the threshold is POLICY at zero, so the level is not a judgement call.
    FindingKind.SLOT_LEAK.value: Severity.FATAL,
    # D-2's stranded job is the same failure as PROGRESS_STALLED seen from the lease side, so
    # it takes the same level. Kept as its own kind because the remedy differs: one is a job
    # nobody is doing, the other is a job somebody is doing without a lease to prove it.
    FindingKind.STRANDED_CHECKPOINT.value: Severity.SEVERE,
    # E-40. A row disappearing from an append-only database is either a truncation or a bug in
    # something that believes it may delete; both are worse than growth.
    FindingKind.STORAGE_SHRANK.value: Severity.SEVERE,
    # Growth is watched, not capped (§28), and the threshold behind it is UNMEASURED — so
    # ELEVATED, which §6.5 created for exactly this case rather than collapsing it into SEVERE.
    FindingKind.STORAGE_GROWTH.value: Severity.ELEVATED,
    FindingKind.RETRY_STORM.value: Severity.ELEVATED,
    FindingKind.LEASE_CHURN.value: Severity.ELEVATED,
    FindingKind.QUOTA_BURN.value: Severity.ELEVATED,
    # A backlog of held quarantines is a cost, and the aged ones inside it are already SEVERE
    # on their own account; reporting the backlog at SEVERE too would double-count.
    FindingKind.UNKNOWN_STATE_BACKLOG.value: Severity.ELEVATED,
    # F-26: an UNKNOWN finding. Not CLEAR, because nothing was measured; not SEVERE, because a
    # watch failing to measure is not evidence about the thing it watches.
    FindingKind.MEASUREMENT_FAILED.value: Severity.ELEVATED,
    # E-39: the first-ever run says "not watching yet" and raises no alarm.
    FindingKind.BASELINE_ABSENT.value: Severity.ROUTINE,
    # A watch that looked and found nothing. §6.5: CLEAR is a level, not the absence of one —
    # an empty report is indistinguishable from a sweeper that never ran.
    FindingKind.WATCH_CLEAR.value: Severity.CLEAR,
}

_OVERLAP = tuple(sorted(set(_LOCAL_SEVERITY) & set(SEVERITY_RULES)))
if _OVERLAP:  # pragma: no cover - import-time drift guard
    raise SentinelError(
        "these finding kinds are mapped to a severity in both core.judges.severity's "
        f"SEVERITY_RULES and this module: {', '.join(_OVERLAP)}. §4.2 allows a new severity "
        "entry point and not a new hierarchy, so one kind has exactly one level and the "
        "duplicate has to go — SEVERITY_RULES is the one B8's Judge reads",
        reason_code="SENTINEL_ERROR",
        overlap=",".join(_OVERLAP),
    )

#: Every kind this package raises, mapped to its level, from the two tables above and nowhere
#: else. `SEVERITY_RULES` wins wherever it has an opinion, because it is what §9.2's
#: `classify_severity` reads when a caller hands it a bare kind string.
KIND_SEVERITY: Mapping[str, Severity] = {
    **{kind: SEVERITY_RULES[kind] for kind in SEVERITY_RULES if kind in set(
        member.value for member in FindingKind
    )},
    **_LOCAL_SEVERITY,
}

_UNMAPPED = tuple(
    sorted(member.value for member in FindingKind if member.value not in KIND_SEVERITY)
)
if _UNMAPPED:  # pragma: no cover - import-time drift guard
    raise SentinelError(
        f"these FindingKind members have no severity: {', '.join(_UNMAPPED)}. An unmapped kind "
        "reaches classify_severity as an unrecognised string and comes back ELEVATED, so a new "
        "FATAL kind would be reported as a warning silently and indefinitely",
        reason_code="SENTINEL_ERROR",
        unmapped=",".join(_UNMAPPED),
    )


def severity_of(kind: str | FindingKind) -> Severity:
    """This package's level for ``kind``, from `KIND_SEVERITY`.

    An unrecognised kind is `ELEVATED`, matching `classify_severity` rather than inventing a
    second convention: "something raised a signal this module does not recognise" and the safe
    reading of an unrecognised alarm is that it might matter.
    """
    name = kind.value if isinstance(kind, FindingKind) else str(kind).strip()
    return KIND_SEVERITY.get(name, Severity.ELEVATED)


@dataclass(frozen=True)
class SentinelFinding:
    """§6.4's thirteen fields. Validated at construction, so a dishonest one never exists.

    ``threshold_source`` is positional-required rather than defaulted, which is the whole of
    §32 case 162: a finding that could be built without one would eventually be, and a guessed
    bound would then be indistinguishable from a measured one on the screen an operator reads.

    ``severity`` defaults to `None` and is filled from `KIND_SEVERITY`. A caller *may* pass one
    — a watch that measured something worse than its kind implies has a legitimate reason — but
    it cannot pass one *instead* of a recognised kind, because the kind is what dedupes.

    ``measured=None`` alongside a non-`None` ``threshold`` is F-26's `UNKNOWN` finding: the
    watch ran and could not measure. That is allowed and it is not a pass. What is refused is a
    `CLEAR` with nothing measured — a watch claiming it looked and found nothing when it did
    not look — and `sn_finding` refuses it a second time in SQL (§7.2's deliberate duplication).
    """

    kind: str
    target: str
    detail: str
    detected_at: str
    threshold_source: ThresholdSource
    severity: Severity | None = None
    measured: float | None = None
    threshold: float | None = None
    baseline_id: str | None = None
    window_seconds: int | None = None
    window_start: str = ""
    reasons: tuple[str, ...] = ()
    finding_hash: str = ""
    citation: str = FINDING_CITATION

    def __post_init__(self) -> None:
        kind = self.kind.value if isinstance(self.kind, FindingKind) else str(self.kind).strip()
        if not kind:
            raise FindingMalformed(
                "a finding names what kind of thing was found; this one names none, and an "
                "unnamed kind reaches classify_severity as ELEVATED and dedupes against every "
                "other unnamed finding",
                reason_code="FINDING_MALFORMED",
                missing="kind",
            )
        object.__setattr__(self, "kind", kind)
        for field_name in ("target", "detail", "detected_at"):
            text = str(getattr(self, field_name) or "").strip()
            if not text:
                raise FindingMalformed(
                    f"§6.4 requires {field_name} on every finding and this one has none; "
                    "sn_finding refuses the row too, so a finding built without it is a write "
                    "that fails after the sweep has already been reported",
                    reason_code="FINDING_MALFORMED",
                    missing=field_name,
                    kind=kind,
                )
            object.__setattr__(self, field_name, text)
        self._settle_threshold_source()
        self._settle_severity()
        self._settle_window()
        self._settle_measurements()
        if not str(self.finding_hash or "").strip():
            object.__setattr__(self, "finding_hash", self._identity_hash())

    def _settle_threshold_source(self) -> None:
        """§6.4's required field, coerced to the enum `sn_finding`'s `CHECK` is generated from."""
        try:
            source = ThresholdSource(self.threshold_source)
        except (ValueError, TypeError):
            raise FindingMalformed(
                f"{self.threshold_source!r} is not one of §6.4's three threshold sources ("
                + ", ".join(THRESHOLD_SOURCES)
                + "). The field is required because most of B8's thresholds are guesses (§27) "
                "and a finding that hid which kind of bound fired it would spend an operator's "
                "first week on thresholds instead of problems",
                reason_code="FINDING_MALFORMED",
                kind=self.kind,
                threshold_source=str(self.threshold_source),
                allowed=",".join(THRESHOLD_SOURCES),
            ) from None
        object.__setattr__(self, "threshold_source", source)

    def _settle_severity(self) -> None:
        """From `KIND_SEVERITY` unless the caller named one, and never invented here."""
        if self.severity is None:
            object.__setattr__(self, "severity", severity_of(self.kind))
            return
        object.__setattr__(self, "severity", Severity(self.severity))

    def _settle_window(self) -> None:
        """``window_start`` defaults to ``detected_at``; ``window_seconds`` is `None` or positive.

        A zero-length window would divide by zero in every rate the watches compute, and
        `sn_finding`'s `CHECK(window_seconds IS NULL OR window_seconds > 0)` refuses it. `None`
        is the honest value for a finding that is not about a window at all — a slot leak is a
        state, not a rate.
        """
        start = str(self.window_start or "").strip() or self.detected_at
        object.__setattr__(self, "window_start", start)
        if self.window_seconds is None:
            return
        seconds = int(self.window_seconds)
        if seconds <= 0:
            raise FindingMalformed(
                f"window_seconds is {seconds}; a window has a positive length or it is None. "
                "Every rate in this package divides by it, and sn_finding refuses the row",
                reason_code="FINDING_MALFORMED",
                kind=self.kind,
                window_seconds=str(seconds),
            )
        object.__setattr__(self, "window_seconds", seconds)

    def _settle_measurements(self) -> None:
        """F-26's line: a `CLEAR` has to have looked. Everything else may be `None`."""
        measured = None if self.measured is None else float(self.measured)
        threshold = None if self.threshold is None else float(self.threshold)
        object.__setattr__(self, "measured", measured)
        object.__setattr__(self, "threshold", threshold)
        if self.severity is Severity.CLEAR and measured is None:
            raise FindingMalformed(
                f"a CLEAR {self.kind} finding for {self.target} measured nothing; §8.5 puts "
                "MEASUREMENT_FAILED on its own branch to an UNKNOWN finding precisely because a "
                "watch that could not measure is not a watch that found nothing, and F-26 calls "
                "that difference the entire value of the Sentinel",
                reason_code="FINDING_MALFORMED",
                kind=self.kind,
                target=self.target,
                severity=Severity.CLEAR.value,
            )

    def _identity_hash(self) -> str:
        """The dedupe key: what this finding *is*, not what it measured this time (E-41).

        Kind, target, threshold, threshold source and window length — and deliberately neither
        `measured` nor `detected_at`. E-41 wants "a finding [that] fires on every sweep for a
        week" to be "one alert with a count and a first-seen"; a hash over the measured value
        would differ on every sweep and produce seven alerts about one problem.

        ``window_start`` is excluded for the same reason and the opposite effect: it is the
        other half of `sn_finding`'s `UNIQUE(finding_hash, window_start)`, so a leak still
        present in tomorrow's window is reportable again tomorrow (§6.4).
        """
        return digest(
            {
                "kind": self.kind,
                "target": self.target,
                "threshold": self.threshold,
                "threshold_source": self.threshold_source.value,
                "window_seconds": self.window_seconds,
            }
        )

    @property
    def measurement_failed(self) -> bool:
        """§6.4's `UNKNOWN` finding: the watch ran, had a bound, and could not measure (F-26)."""
        return self.measured is None and self.threshold is not None

    @property
    def unknown(self) -> bool:
        """A synonym read from the state machine's side. §8.5's `MEASUREMENT_FAILED` branch."""
        return self.measurement_failed or self.kind == FindingKind.MEASUREMENT_FAILED.value

    @property
    def clear(self) -> bool:
        """Did a watch look and find nothing? Never true for a finding that could not measure."""
        return self.severity is Severity.CLEAR

    @property
    def fatal(self) -> bool:
        """`B8.md` §8: a `FATAL` finding "can pause the queue" — and the control plane does it."""
        return self.severity is Severity.FATAL

    @property
    def rank(self) -> int:
        """§6.9's explicit rank, so a sort of findings never depends on enum declaration order."""
        return SEVERITY_RANK[Severity(self.severity)]

    @property
    def exceeds(self) -> bool | None:
        """Is the measurement past the bound? `None` when either side is absent.

        `None` rather than `False` for the same reason `DecayComparison.worse_than_prior` is
        `None`: a caller reading the absence as good news is the failure this shape prevents.
        Direction is not encoded here — `STORAGE_SHRANK` is a finding about going *below* a
        bound — so each watch states its own comparison in `reasons` and sets this from it.
        """
        if self.measured is None or self.threshold is None:
            return None
        return self.measured > self.threshold

    @property
    def signal(self) -> Signal:
        """This finding as §9.2's `Signal`, for `classify_severity`.

        The severity travels with it rather than being re-derived from the kind: `severity.py`
        says "the classifier reduces; it does not re-derive, because a second derivation of the
        same level is a second place for the two to disagree".
        """
        return Signal(
            kind=self.kind,
            severity=Severity(self.severity),
            detail=self.detail,
            measured=self.measured,
            threshold=self.threshold,
            threshold_source=self.threshold_source,
            target=self.target,
            context={"finding_hash": self.finding_hash, "window_start": self.window_start},
        )

    @property
    def fields(self) -> dict[str, Any]:
        """The keyword arguments `B8Store.record_finding` takes, minus the id it assigns.

        ``reasons`` and ``citation`` are not in here: `sn_finding` has no column for either.
        They travel on the value for a board to render and for the Judge's journal entry, and
        inventing columns for them in passing would put a schema change in a contracts module.
        """
        return {
            "finding_hash": self.finding_hash,
            "kind": self.kind,
            "severity": Severity(self.severity).value,
            "target": self.target,
            "detail": self.detail,
            "measured": self.measured,
            "threshold": self.threshold,
            "threshold_source": self.threshold_source.value,
            "baseline_id": self.baseline_id,
            "window_seconds": self.window_seconds,
            "window_start": self.window_start,
            "detected_at": self.detected_at,
        }

    @property
    def log_line(self) -> str:
        """§26.2's shape, verbatim: `sentinel.finding kind=… severity=… measured=… threshold=…`.

        `measured=None` prints as `none` rather than being omitted, because a line with the
        field missing reads as a line from an older build and a line saying `measured=none` reads
        as F-26's `UNKNOWN` finding, which is what it is.
        """
        def _figure(value: float | None) -> str:
            return "none" if value is None else f"{value:g}"

        window = "none" if self.window_seconds is None else str(self.window_seconds)
        return (
            f"sentinel.finding    kind={self.kind} severity={Severity(self.severity).value} "
            f"measured={_figure(self.measured)} threshold={_figure(self.threshold)} "
            f"threshold_source={self.threshold_source.value} window={window} "
            f"target={self.target} hash={self.finding_hash[7:19]}"
        )


@dataclass(frozen=True)
class Baseline:
    """One target's measurement at the start of a window (§8.5, §3.1).

    §3.1's reason this type exists: "'Unbounded growth' is meaningless without a stored baseline
    and a window". So a growth watch has no route to a ratio that does not pass through one of
    these, and the alternative — comparing against the previous sweep — would make the alarm
    threshold depend on how often the sweep happens to run.

    ``measured`` may be `None`, and `sn_baseline`'s own comment says why: "§8.5's
    `BASELINE_ABSENT` is a real state and it is not zero. A growth watch with no baseline
    reports `UNKNOWN`; a watch with a baseline of zero reports growth from zero. Conflating them
    is how 'the database grew 400%' gets reported about an empty database."

    ``unit`` is required and it is compared, not decorative: bytes against rows divides cleanly
    and means nothing, so `baseline.py` raises `UnitMismatch` rather than producing that ratio.
    """

    target: str
    window_start: str
    unit: str
    set_at: str
    measured: float | None = None
    baseline_id: str = ""
    reasons: tuple[str, ...] = ()
    citation: str = BASELINE_CITATION

    def __post_init__(self) -> None:
        for field_name in ("target", "window_start", "unit", "set_at"):
            text = str(getattr(self, field_name) or "").strip()
            if not text:
                raise SentinelError(
                    f"a baseline needs {field_name}: sn_baseline requires it and a baseline "
                    "missing its window or its unit cannot be compared against anything later",
                    reason_code="SENTINEL_ERROR",
                    missing=field_name,
                    target=str(self.target),
                )
            object.__setattr__(self, field_name, text)
        object.__setattr__(
            self, "measured", None if self.measured is None else float(self.measured)
        )
        if not str(self.baseline_id or "").strip():
            object.__setattr__(
                self,
                "baseline_id",
                digest({"target": self.target, "window_start": self.window_start, "unit": self.unit}),
            )

    @property
    def absent(self) -> bool:
        """`True` when nothing was measured. Distinct from a measured zero, always."""
        return self.measured is None

    @property
    def fields(self) -> dict[str, Any]:
        """The keyword arguments `B8Store.set_baseline` takes, and nothing else."""
        return {
            "baseline_id": self.baseline_id,
            "target": self.target,
            "window_start": self.window_start,
            "measured": self.measured,
            "unit": self.unit,
            "set_at": self.set_at,
        }

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Baseline":
        """A stored `sn_baseline` row back as a value, keeping the id the store assigned."""
        return cls(
            target=str(row["target"]),
            window_start=str(row["window_start"]),
            unit=str(row["unit"]),
            set_at=str(row["set_at"]),
            measured=None if row.get("measured") is None else float(row["measured"]),
            baseline_id=str(row.get("baseline_id") or ""),
        )


def _moment(value: Any) -> datetime | None:
    """An ISO-8601 timestamp as an aware `datetime`, or `None` if it cannot be read.

    `None` rather than a raise, and never a zero: an unparseable `heartbeat_at` is a watch that
    could not measure, which §8.5 routes to `MEASUREMENT_FAILED` and an `UNKNOWN` finding. A
    zero age would read as "this job is healthy" and is the most dangerous possible default for
    a liveness watch. A naive timestamp is read as UTC, because every writer in this system
    stores UTC and guessing a local zone would shift ages by hours.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _seconds_between(earlier: Any, later: Any) -> float | None:
    """``later - earlier`` in seconds, or `None` if either side is unreadable.

    Signed: a `heartbeat_at` in the future returns a negative age rather than being clamped,
    because clock skew between a worker and the sweeper is itself worth seeing in a detail
    string, and silently clamping it to zero would present skew as freshness.
    """
    start, end = _moment(earlier), _moment(later)
    if start is None or end is None:
        return None
    return (end - start).total_seconds()


@dataclass(frozen=True)
class JobReading:
    """One queue row as the Sentinel is allowed to see it: values, with no methods behind them.

    Built by `from_row` out of the dict `JobStore.list_jobs` already returns. The reason it is a
    copy rather than the live object is §32 case 157 and §40.2's check C — a `JobStore` in hand
    is `requeue_expired_leases`, `claim`, `complete` and `set_paused` in hand, and no amount of
    care in `liveness.py` would make those unreachable. Nothing in `core/sentinel/` imports
    `core.queue`, so there is nothing to reach.

    ``progress_at`` is the field the stuck-job watch measures, and it is separate from
    ``heartbeat_at`` on purpose. D-1: `complete()` never checks `rowcount`, so a worker that lost
    its lease can mark a job `COMPLETED` that nobody is doing — which means ``state`` is not
    evidence and §8.5 says the watch reads timestamps instead. ``downstream_written`` is the
    corroborating fact from §30.6's example ("no downstream row was ever written").
    """

    job_id: str
    state: str = ""
    progress_at: str | None = None
    heartbeat_at: str | None = None
    lease_expires_at: str | None = None
    attempts: int = 0
    checkpoint_step: int = 0
    downstream_written: bool | None = None

    @property
    def leased(self) -> bool:
        """B4 spells the two in-flight states `LEASED` and `RUNNING`; both hold a lease."""
        return str(self.state).strip().upper() in ("LEASED", "RUNNING")

    @property
    def terminal(self) -> bool:
        return str(self.state).strip().upper() in (
            "COMPLETED", "FAILED", "DEAD_LETTER", "CANCELLED"
        )

    def progress_age(self, now: str) -> float | None:
        """Seconds since anything advanced, or `None` when there is nothing to measure.

        `None` covers both "no progress timestamp was ever written" and "the one that was
        written cannot be read". Both are `MEASUREMENT_FAILED`; neither is a fresh job.
        """
        return _seconds_between(self.progress_at, now)

    def heartbeat_age(self, now: str) -> float | None:
        return _seconds_between(self.heartbeat_at, now)

    def lease_remaining(self, now: str) -> float | None:
        """Seconds until the lease expires; negative once it has. `None` when unreadable.

        Read *alongside* `heartbeat_age` and never instead of it: D-2's stranded job has a lease
        that still looks live and a heartbeat that stopped, so either signal alone reads healthy.
        """
        return _seconds_between(now, self.lease_expires_at)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "JobReading":
        """A `jobs` row as a reading. ``progress_at`` falls back to ``heartbeat_at``'s column.

        B4's `jobs` table has no dedicated progress column — that is D-1's other half — so a
        caller with a real progress timestamp from elsewhere passes it explicitly and one that
        has only the queue row gets the heartbeat, which is the closest thing B4 records. The
        fallback is named here rather than inside the watch so it is visible in one place.
        """
        progress = row.get("progress_at", None)
        if progress is None:
            progress = row.get("heartbeat_at", None)
        return cls(
            job_id=str(row.get("job_id") or ""),
            state=str(row.get("state") or ""),
            progress_at=None if progress is None else str(progress),
            heartbeat_at=(
                None if row.get("heartbeat_at") is None else str(row["heartbeat_at"])
            ),
            lease_expires_at=(
                None if row.get("lease_expires_at") is None else str(row["lease_expires_at"])
            ),
            attempts=int(row.get("attempts") or 0),
            checkpoint_step=int(row.get("checkpoint_step") or 0),
            downstream_written=(
                None if row.get("downstream_written") is None
                else bool(row["downstream_written"])
            ),
        )


@dataclass(frozen=True)
class SlotReading:
    """One simulation slot, and whether a live reservation actually accounts for it.

    `B8.md` §8's slot-leak row is "slots `RESERVED` with no live reservation", so the leak is a
    *disagreement* between two sources and neither one alone can detect it. ``held`` is what the
    slot manager says; ``reservation_live`` is what the Quartermaster's reservation table says.
    `None` for the second is not `False` — it means nobody asked — and a watch that treated it as
    `False` would report every slot as leaked the first time the reservation read failed.
    """

    slot_id: str
    status: str = ""
    reservation_key: str | None = None
    reservation_live: bool | None = None
    held_since: str | None = None

    @property
    def held(self) -> bool:
        """Is this slot occupied at all? The slot manager's own four statuses, plus `RESERVED`.

        `core/slot_manager.py` spells its statuses `idle`/`running`/`completed`/`failed` while
        `B8.md` §8 and the Quartermaster's reservation table say `RESERVED`. Both vocabularies
        are accepted because both are real in this repo; recorded as a divergence rather than
        normalised, since §36 forbids B8 changing `core/slot_manager.py`.
        """
        return str(self.status).strip().upper() in ("RESERVED", "RUNNING", "LEASED", "SUBMITTING")

    @property
    def leaked(self) -> bool | None:
        """Held with no live reservation. `None` when the reservation side was not read.

        Three-valued on purpose: `True` is a leak, `False` is accounted for, and `None` is "this
        watch could not measure" — which becomes an `UNKNOWN` finding rather than a leak or a
        clear (F-26).
        """
        if not self.held:
            return False
        if self.reservation_live is None:
            return None
        return not self.reservation_live

    def held_age(self, now: str) -> float | None:
        return _seconds_between(self.held_since, now)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "SlotReading":
        """Accepts the slot manager's `slot_id`/`status` naming and a reservation column."""
        return cls(
            slot_id=str(row.get("slot_id", row.get("key", ""))),
            status=str(row.get("status") or row.get("state") or ""),
            reservation_key=(
                None if row.get("reservation_key") is None else str(row["reservation_key"])
            ),
            reservation_live=(
                None if row.get("reservation_live") is None else bool(row["reservation_live"])
            ),
            held_since=(
                None if row.get("held_since", row.get("created_at")) is None
                else str(row.get("held_since", row.get("created_at")))
            ),
        )


@dataclass(frozen=True)
class UnknownStateReading:
    """One of B7's open `UNKNOWN` external states, as a value (D-5, N-51).

    B7's `sim_unknown_state` has no expiry "and none in the schema", because "§20's rule is that
    an `UNKNOWN` is cleared by a definitive platform read or by a named human, and a time-based
    sweep would be a third clearer — the one that releases a reservation for a submission that
    did in fact land, producing a duplicate alpha that can never be deleted".

    So this reading exists to be *counted and aged* and there is no path from it back to B7's
    table. That is §32 cases 165 and 166 together: an aged unknown is a `SEVERE` finding, and the
    Sentinel never resolves one. N-52 adds that no timer exists to expire one, and there is
    none in this package.
    """

    idempotency_key: str
    opened_at: str = ""
    reason_code: str = ""
    resources_held: bool = True
    attempt_count: int = 0
    last_attempt_at: str | None = None

    def age(self, now: str) -> float | None:
        """Seconds this quarantine has been open, or `None` when `opened_at` cannot be read."""
        return _seconds_between(self.opened_at, now)

    def attempt_age(self, now: str) -> float | None:
        """Seconds since the last attempt to resolve it. `None` when nobody has tried.

        Distinct from `age`: "we looked four times and never got a definitive answer" is a
        different fact from "we never looked", which is the same distinction B7's
        `reconciliation_attempts` keeps rows for rather than a counter.
        """
        return _seconds_between(self.last_attempt_at, now)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "UnknownStateReading":
        """A `sim_unknown_state` row as a reading, with B7's own column names."""
        return cls(
            idempotency_key=str(row.get("idempotency_key") or ""),
            opened_at=str(row.get("opened_at") or ""),
            reason_code=str(row.get("reason_code") or ""),
            resources_held=bool(row.get("resources_held", 1)),
            attempt_count=int(row.get("attempt_count") or 0),
            last_attempt_at=(
                None if row.get("last_attempt_at") is None else str(row["last_attempt_at"])
            ),
        )


@dataclass(frozen=True)
class StorageReading:
    """One measured size: a table's row count, a file's bytes, a database's page total.

    ``measured`` is `None` when the measurement failed — the file was unreadable, the query
    raised — and that is F-26's case, carried rather than dropped. A watch handed a `None` emits
    a `MEASUREMENT_FAILED` finding naming the target, because a target silently missing from a
    growth report looks exactly like a target that is not growing.

    ``unit`` is compared against the baseline's, not just displayed. Bytes against rows divides
    cleanly and the resulting ratio would be a plausible-looking number with a threshold beside
    it, which is a finding somebody would act on.
    """

    target: str
    measured: float | None
    unit: str = "bytes"
    observed_at: str = ""
    detail: str = ""

    @property
    def measurable(self) -> bool:
        return self.measured is not None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "StorageReading":
        return cls(
            target=str(row.get("target") or ""),
            measured=None if row.get("measured") is None else float(row["measured"]),
            unit=str(row.get("unit") or "bytes"),
            observed_at=str(row.get("observed_at") or ""),
            detail=str(row.get("detail") or ""),
        )


@dataclass(frozen=True)
class RateReading:
    """A count over a window: retries per minute, lease reclaims, key cooldowns, quota burn.

    Two fields rather than a pre-divided rate, so the window is visible on the finding. §6.4
    carries `window_seconds` for exactly this: "30 attempts per minute" measured over four
    seconds and over an hour are different claims, and a caller handing over a finished rate
    would erase the difference.

    ``remaining`` is the extra field the quota watch needs — B8.md §8's "projected exhaustion
    time" is `remaining / rate`, and it is `None` when the remaining quota is unknown, which
    makes the projection `None` rather than infinite.
    """

    target: str
    count: float | None
    window_seconds: int
    kind: str = ""
    unit: str = "events"
    remaining: float | None = None

    def __post_init__(self) -> None:
        seconds = int(self.window_seconds)
        if seconds <= 0:
            raise SentinelError(
                f"a rate reading for {self.target} has a window of {seconds} seconds; every rate "
                "here divides by it, and a zero-length window would make any count infinite",
                reason_code="SENTINEL_ERROR",
                target=str(self.target),
                window_seconds=str(seconds),
            )
        object.__setattr__(self, "window_seconds", seconds)
        object.__setattr__(self, "count", None if self.count is None else float(self.count))

    @property
    def per_minute(self) -> float | None:
        """The count normalised to a minute, or `None` when nothing was counted."""
        if self.count is None:
            return None
        return float(self.count) * 60.0 / float(self.window_seconds)

    @property
    def per_hour(self) -> float | None:
        if self.count is None:
            return None
        return float(self.count) * 3600.0 / float(self.window_seconds)

    @property
    def seconds_to_exhaustion(self) -> float | None:
        """`remaining / rate`, or `None`. Never infinity and never zero standing in for unknown.

        `None` when the remaining quota is unknown, when nothing was counted, or when the rate is
        zero — a burn rate of zero exhausts nothing, and reporting that as "exhausted in 0s" or
        as a very large number are both worse than reporting no projection.
        """
        if self.remaining is None or self.count is None or self.count <= 0:
            return None
        return float(self.remaining) * float(self.window_seconds) / float(self.count)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "RateReading":
        return cls(
            target=str(row.get("target") or ""),
            count=None if row.get("count") is None else float(row["count"]),
            window_seconds=int(row.get("window_seconds") or 60),
            kind=str(row.get("kind") or ""),
            unit=str(row.get("unit") or "events"),
            remaining=None if row.get("remaining") is None else float(row["remaining"]),
        )


@dataclass(frozen=True)
class SweepInput:
    """Everything one sweep is allowed to see. Values only — no store, no manager, no client.

    This type *is* §32 case 155's mechanism. §9.7 says `sweep` "holds no write capability to the
    queue, the slot manager, or any entity table", and §40.2's check C imports
    `core.sentinel.sweeper` and expects no queue or slot writer module in `sys.modules`. Passing
    live objects would satisfy neither: a `JobStore` reference is a `requeue_expired_leases` call
    away from acting, however carefully the watch is written. So the caller reads, and the sweep
    measures what it is handed.

    ``queue_paused`` is here for E-42: a `FATAL` finding while the queue is already paused is
    "recorded; no second pause, and no 'already paused so ignore it'". The Sentinel needs to know
    the queue's state to say the request is redundant — and knowing it is not the same as
    changing it.

    ``window_start`` is passed rather than derived so one sweep's findings all share a window,
    which is what makes `sn_finding`'s `UNIQUE(finding_hash, window_start)` dedupe a sweep
    against itself. It is left **empty** when the caller does not name one, rather than defaulting
    to ``now``: an empty value means "floor it", and `baseline.window_start_for` is what floors it —
    in `sweeper` and in each watch, because this module cannot import `baseline` without a cycle.
    Defaulting to ``now`` here would look harmless and would silently give every sweep its own
    window, which is precisely the dedupe E-41 asks for turned off.
    """

    now: str
    window_seconds: int = 300
    window_start: str = ""
    jobs: tuple[JobReading, ...] = ()
    slots: tuple[SlotReading, ...] = ()
    unknown_states: tuple[UnknownStateReading, ...] = ()
    storage: tuple[StorageReading, ...] = ()
    rates: tuple[RateReading, ...] = ()
    baselines: tuple[Baseline, ...] = ()
    queue_paused: bool = False

    def __post_init__(self) -> None:
        now = str(self.now or "").strip()
        if not now:
            raise SentinelError(
                "a sweep is a measurement at a moment and this one names no moment; every "
                "timestamp in this package arrives as an argument because nothing here reads a "
                "clock (§9.7, and the pure-module test asserts it)",
                reason_code="SENTINEL_ERROR",
                missing="now",
            )
        object.__setattr__(self, "now", now)
        seconds = int(self.window_seconds)
        if seconds <= 0:
            raise SentinelError(
                f"a sweep window of {seconds} seconds; §28 gives the interval a floor and every "
                "rate in this package divides by the window length",
                reason_code="SENTINEL_ERROR",
                window_seconds=str(seconds),
            )
        object.__setattr__(self, "window_seconds", seconds)
        object.__setattr__(self, "window_start", str(self.window_start or "").strip())
        for field_name in ("jobs", "slots", "unknown_states", "storage", "rates", "baselines"):
            object.__setattr__(self, field_name, tuple(getattr(self, field_name) or ()))

    def baseline_for(self, target: str) -> Baseline | None:
        """The latest baseline for one target, by window, or `None`.

        `None` is E-39's first-ever run and it produces one `ROUTINE` finding, never an alarm.
        """
        name = str(target).strip()
        matching = [line for line in self.baselines if line.target == name]
        if not matching:
            return None
        return max(matching, key=lambda line: line.window_start)

    def rates_of(self, kind: str) -> tuple[RateReading, ...]:
        """The rate readings a particular watch is about, so one list can carry all of them."""
        wanted = str(kind).strip().upper()
        return tuple(line for line in self.rates if str(line.kind).strip().upper() == wanted)


@dataclass(frozen=True)
class FindingGroup:
    """One problem, however many sweeps saw it (E-41).

    E-41: "a finding fires on every sweep for a week" is "one alert with a count and a
    first-seen, via `finding_hash` dedupe". So a group carries the count and both ends of the
    range, and ``finding`` is the **latest** one — an operator wants the current measurement, and
    the first-seen timestamp is what tells them how long it has been current.

    ``measurements`` keeps every value seen rather than just the newest, because a leak at 3
    slots that becomes 5 and a leak steady at 3 are the same alert and different problems.
    """

    finding: SentinelFinding
    count: int = 1
    first_seen: str = ""
    last_seen: str = ""
    measurements: tuple[float | None, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "count", max(1, int(self.count)))
        object.__setattr__(self, "first_seen", str(self.first_seen or self.finding.detected_at))
        object.__setattr__(self, "last_seen", str(self.last_seen or self.finding.detected_at))
        object.__setattr__(
            self, "measurements", tuple(self.measurements) or (self.finding.measured,)
        )

    @property
    def finding_hash(self) -> str:
        return self.finding.finding_hash

    @property
    def repeated(self) -> bool:
        """Has this been seen more than once? The reason the count is on the alert at all."""
        return self.count > 1

    @property
    def severity(self) -> Severity:
        return Severity(self.finding.severity)

    @property
    def summary(self) -> str:
        """The one line an alert carries: what, how bad, how many times, since when."""
        window = "" if not self.repeated else f", {self.count} times since {self.first_seen}"
        return (
            f"{self.finding.kind} on {self.finding.target}: {self.severity.value}"
            f"{window} — {self.finding.detail}"
        )


class RequestAction(str, Enum):
    """What the Sentinel *asks* for. Every member is a request, and none of them is a call.

    `B8.md` §8: a `FATAL` finding "can pause the queue" — and the sentence immediately after is
    "**The Sentinel detects; the control plane acts.**" §32 case 158 wants "two actors, two
    records", so this enum is the first record: the Sentinel's request, with the finding hash
    that motivated it. The pause itself is the control plane's row, written by the control plane.

    `NONE` is a member because a report with nothing to ask for should still say so explicitly.
    """

    #: A `FATAL` finding. `B8.md` §8 names a slot leak and unbounded DB growth as the examples.
    PAUSE_QUEUE = "PAUSE_QUEUE"
    #: §30.6's own path: `report -> Judge -> ELEVATED -> escalate to human`.
    ESCALATE_TO_HUMAN = "ESCALATE_TO_HUMAN"
    #: Nothing to ask for. Recorded rather than left as an empty tuple with no explanation.
    NONE = "NONE"


@dataclass(frozen=True)
class ControlPlaneRequest:
    """A request the control plane may honour. Not a command, and not a callable.

    ``requested_by`` is fixed to `"sentinel"` and ``actor`` is left `None`, and that pair is §32
    case 158's "two actors, two records": this value is the Sentinel's record of what it asked
    for, and the control plane writes its own row naming itself when it acts. A single record
    carrying both would make "the Sentinel paused the queue" true, which is the one thing
    checklist item 49 forbids.

    ``redundant`` is E-42: a `FATAL` while the queue is already paused is "recorded; no second
    pause, and no 'already paused so ignore it'". So the request still exists, still names its
    finding, and says the state it is asking for is already the state — which is a fact about the
    queue, not permission to drop the finding.
    """

    action: RequestAction
    reason: str
    finding_hash: str = ""
    severity: Severity = Severity.ROUTINE
    target: str = ""
    requested_at: str = ""
    requested_by: str = "sentinel"
    redundant: bool = False
    actor: None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "action", RequestAction(self.action))
        object.__setattr__(self, "severity", Severity(self.severity))
        if not str(self.reason or "").strip():
            raise SentinelError(
                f"a {RequestAction(self.action).value} request with no reason; the control plane "
                "acts on these and an unexplained request is one an operator cannot review",
                reason_code="SENTINEL_ERROR",
                action=RequestAction(self.action).value,
            )
        object.__setattr__(self, "reason", str(self.reason).strip())

    @property
    def line(self) -> str:
        """One line for the journal: who asked, for what, about which finding, and whether moot."""
        tail = " (already in that state; recorded rather than dropped, E-42)" if self.redundant else ""
        return (
            f"{self.requested_by} requests {self.action.value} on {self.target or 'the system'}: "
            f"{self.reason}{tail}"
        )


@dataclass(frozen=True)
class SentinelReport:
    """What one sweep found, deduped, with its worst level and what it is asking for.

    §3.1's must-not row for `report.py` is "route around the Judge to the control plane", so this
    value is what goes *to the Judge* — `signals` is exactly what §9.2's `classify_severity`
    takes — and `requests` is a list of things to ask, carried alongside rather than dispatched.
    Nothing in this type or in `report.py` calls anything.

    ``worst`` is `CLEAR` for an empty sweep, and §6.5 says why that is safe here specifically:
    `CLEAR` is a level meaning "we looked and found nothing", and an empty report with no level
    would be indistinguishable from a sweeper that never ran. Which is also why a clean sweep
    emits `WATCH_CLEAR` findings rather than nothing at all.
    """

    swept_at: str
    window_start: str
    window_seconds: int
    groups: tuple[FindingGroup, ...] = ()
    requests: tuple[ControlPlaneRequest, ...] = ()
    worst: Severity = Severity.CLEAR
    reasons: tuple[str, ...] = ()
    citation: str = SENTINEL_CITATION

    @property
    def findings(self) -> tuple[SentinelFinding, ...]:
        """One finding per group — the latest of each — worst first, then by kind and target."""
        return tuple(
            group.finding
            for group in sorted(
                self.groups,
                key=lambda item: (-item.finding.rank, item.finding.kind, item.finding.target),
            )
        )

    @property
    def signals(self) -> tuple[Signal, ...]:
        """The report as §9.2's input. This is the only shape the Judge is handed."""
        return tuple(finding.signal for finding in self.findings)

    @property
    def fatal(self) -> tuple[SentinelFinding, ...]:
        return tuple(finding for finding in self.findings if finding.fatal)

    @property
    def unknown(self) -> tuple[SentinelFinding, ...]:
        """The watches that could not measure. Not clear, not failing (F-26)."""
        return tuple(finding for finding in self.findings if finding.unknown)

    @property
    def clear(self) -> tuple[SentinelFinding, ...]:
        return tuple(finding for finding in self.findings if finding.clear)

    @property
    def actionable(self) -> tuple[SentinelFinding, ...]:
        """Everything that is not a `CLEAR`, worst first — what `open_findings` will return."""
        return tuple(finding for finding in self.findings if not finding.clear)

    @property
    def looked(self) -> bool:
        """Did this sweep measure anything at all? An empty report is not a healthy one."""
        return bool(self.groups)

    def group_for(self, finding_hash: str) -> FindingGroup | None:
        wanted = str(finding_hash).strip()
        for group in self.groups:
            if group.finding_hash == wanted:
                return group
        return None
