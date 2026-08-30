"""Every threshold the Sentinel compares against, in one place, versioned, each one marked.

§3.1's reason for this file, verbatim: "every threshold in one place, versioned, with each one
marked measured or `[UNMEASURED]`. Thresholds scattered across watchers are thresholds nobody
can review." So no watch in this package carries a numeric literal of its own — `liveness.py`
and `storage_watch.py` both look their numbers up here by name, and a name that is not here
raises `ThresholdUnknown` rather than falling back.

**Almost every number in this table is a guess, and the table says so.** §27 opens with
"Everything in this section is `[UNMEASURED]`. No figure here has been measured on this
hardware, this database size, or these providers." U-2 adds that the per-gateway request rate
is unknown and must **never** be probed for. A `Threshold` therefore carries its
`ThresholdSource` — `MEASURED`, `UNMEASURED` or `POLICY` — and that value travels onto every
finding it fires (§6.4, §32 case 162), so an operator reading an alarm can tell "we measured
this and it is out of bounds" from "we picked 600 seconds because it sounded right".

Three sources, and the difference matters more than the numbers:

- `MEASURED` — somebody timed it, on this account, and wrote down what they saw. **There is
  not one of these yet**, and `measured_thresholds()` returns an empty tuple to prove it.
  §36.14 closes when a human measures them; deleting the marker is not doing that work.
- `UNMEASURED` — a plausible bound nobody has confirmed. Fires findings, at a severity that
  §6.5 keeps below `SEVERE` where it can, because an alarm from a guessed bound that reads as
  urgent trains an operator to ignore urgent alarms.
- `POLICY` — this system's own rule, not a measurement of anything. "Any leaked slot is a
  leak" is a policy and `leaked_slots = 0` is exactly true; calling it `MEASURED` would be a
  false citation and calling it `UNMEASURED` would invite somebody to "tune" it.

A threshold whose ``value`` is `None` is a fourth state and it is not zero: the bound exists
as a concept and nobody has a number for it. `storage_bytes_ceiling` is the case — B8 has no
measurement of this machine's free disk and §40's checks forbid reading the environment — and
a watch that finds `None` emits nothing and says why, rather than comparing against zero and
reporting every byte as exhaustion.

Pure: no clock, no store, no provider, no config file, no environment. `THRESHOLD_VERSION`
changes when a number does, so a finding recorded last month can be read against the table it
was fired by rather than against today's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..judges.severity import ThresholdSource
from .errors import ThresholdUnknown

__all__ = [
    "THRESHOLDS",
    "THRESHOLD_CITATION",
    "THRESHOLD_VERSION",
    "UNMEASURED_MARKER",
    "Threshold",
    "kind_of",
    "measured_thresholds",
    "threshold_for",
    "thresholds_note",
    "unmeasured_thresholds",
    "value_of",
]

#: Bumped whenever a number, unit or source in `THRESHOLDS` changes. Findings carry the
#: version through `Threshold.note`, so a finding from an older table stays readable against
#: the table it was actually fired by instead of silently re-interpreted against this one.
THRESHOLD_VERSION = "2026.08-b8-initial"

#: The marker §3.1 and §27 both use, kept as a constant so it is greppable across the repo.
UNMEASURED_MARKER = "[UNMEASURED]"

#: Where these numbers came from, and the fact that most of them came from nowhere.
THRESHOLD_CITATION = (
    "B8_EXPANDED.md:§3.1 (every threshold in one place, versioned, each marked measured or "
    "[UNMEASURED]); §27 (everything in that section is [UNMEASURED] on this hardware); §6.4 "
    "(threshold_source travels onto every finding); U-2 (the per-gateway rate is unknown and "
    f"must never be probed for); table version {THRESHOLD_VERSION}"
)


@dataclass(frozen=True)
class Threshold:
    """One bound, its unit, where the number came from, and which finding it fires.

    ``value`` is `None` when the bound is real but unquantified — see `storage_bytes_ceiling`.
    That is not the same as zero and a watch must not treat it as one, so `value_of` returns
    `None` and the watch reports that it could not compare rather than comparing against 0.

    ``kind`` binds the number to the finding it produces. Without it a watch could look up
    `stale_progress_seconds` and file the result as a `SLOT_LEAK`, and the severity attached
    to the kind would then be attached to the wrong measurement.
    """

    name: str
    value: float | None
    unit: str
    source: ThresholdSource
    kind: str
    rationale: str
    version: str = THRESHOLD_VERSION

    @property
    def measured(self) -> bool:
        """`True` only for `MEASURED`. A `POLICY` bound is exact but it is not a measurement."""
        return self.source is ThresholdSource.MEASURED

    @property
    def quantified(self) -> bool:
        """Is there a number at all? `False` for a bound nobody has put a figure on."""
        return self.value is not None

    @property
    def marker(self) -> str:
        """`"[UNMEASURED]"` where §27 would print it, and `""` otherwise."""
        return UNMEASURED_MARKER if self.source is ThresholdSource.UNMEASURED else ""

    @property
    def note(self) -> str:
        """One line for a finding's detail or a review of the table.

        Names the source and the version alongside the number, because "the threshold is 600
        seconds" and "the threshold is 600 seconds, [UNMEASURED], from table version
        2026.08-b8-initial" invite different amounts of confidence, and only the second is
        what this system actually has.
        """
        figure = "no figure" if self.value is None else f"{self.value:g} {self.unit}"
        marker = f" {self.marker}" if self.marker else ""
        return (
            f"{self.name} = {figure}{marker} (source={self.source.value}, "
            f"version={self.version}): {self.rationale}"
        )


def _threshold(
    name: str,
    value: float | None,
    unit: str,
    source: ThresholdSource,
    kind: str,
    rationale: str,
) -> Threshold:
    return Threshold(
        name=name, value=value, unit=unit, source=source, kind=kind, rationale=rationale
    )


_UNMEASURED = ThresholdSource.UNMEASURED
_POLICY = ThresholdSource.POLICY

#: The whole table. Fourteen bounds; twelve of them guesses, two of them policy, none of them
#: measured. Ordered by the watch that reads them so a review reads like the sweep runs.
THRESHOLDS: Mapping[str, Threshold] = {
    # -- liveness: progress and leases (D-1, D-2) -----------------------------------------
    "stale_progress_seconds": _threshold(
        "stale_progress_seconds", 600.0, "seconds", _UNMEASURED, "PROGRESS_STALLED",
        "§30.6's worked example uses 600s against a 2460s observation. Measured on progress "
        "timestamps, never on queue state: D-1 means complete() never checked rowcount, so a "
        "worker that lost its lease can mark a job COMPLETED that nobody is doing",
    ),
    "stale_heartbeat_seconds": _threshold(
        "stale_heartbeat_seconds", 300.0, "seconds", _UNMEASURED, "STRANDED_CHECKPOINT",
        "D-2: a checkpoint write does not extend the lease, so a long stage can lose its lease "
        "while looking healthy. Checked independently of lease_expires_at because both can look "
        "fine while nothing advances",
    ),
    "lease_reclaims_per_minute": _threshold(
        "lease_reclaims_per_minute", 5.0, "reclaims/minute", _UNMEASURED, "LEASE_CHURN",
        "B8.md §8's 'expired leases | reclaim rate'. A high reclaim rate is workers dying and "
        "retrying, which looks like throughput from the queue's side",
    ),
    "leaked_slots": _threshold(
        "leaked_slots", 0.0, "slots", _POLICY, "SLOT_LEAK",
        "POLICY and exact: one slot held with no live reservation is one leak. Not a "
        "measurement of anything, so it is not tunable — a leak budget above zero is a "
        "capacity loss nobody would ever notice",
    ),
    "retry_attempts_per_minute": _threshold(
        "retry_attempts_per_minute", 30.0, "attempts/minute", _UNMEASURED, "RETRY_STORM",
        "B8.md §8's 'attempts per minute above threshold'. Unmeasured, and deliberately not "
        "derived from the platform's rate limit: U-2 forbids probing for that number",
    ),
    # -- liveness: B7's unknown external states (D-5) --------------------------------------
    "unknown_state_age_seconds": _threshold(
        "unknown_state_age_seconds", 86400.0, "seconds", _UNMEASURED, "UNKNOWN_STATE_AGED",
        "D-5: B7 leaves UNKNOWN external states with no auto-expiry by design, which makes them "
        "a human queue. Age is the only signal separating 'still resolving' from 'stranded', and "
        "this watch reports it — N-52: nothing here expires one",
    ),
    "unknown_state_count": _threshold(
        "unknown_state_count", 3.0, "quarantines", _UNMEASURED, "UNKNOWN_STATE_BACKLOG",
        "B8.md §8 watches unknown external states by 'count and age'. A backlog holding quota is "
        "a cost even when every individual quarantine is young",
    ),
    # -- storage growth (§8.5, E-40) --------------------------------------------------------
    "growth_ratio_per_window": _threshold(
        "growth_ratio_per_window", 2.0, "ratio", _UNMEASURED, "STORAGE_GROWTH",
        "doubling inside one window. §28 says audit and event log growth is 'watched, not "
        "capped' and 'nothing in B8 deletes an audit row', so this fires a report and never a "
        "cleanup",
    ),
    "shrink_ratio_per_window": _threshold(
        "shrink_ratio_per_window", 1.0, "ratio", _POLICY, "STORAGE_SHRANK",
        "E-40: the database shrinking is a real signal — a table was truncated? — reported "
        "rather than ignored as 'growth is fine'. POLICY at exactly 1.0 because any decrease at "
        "all is the signal, and nothing in B8 legitimately deletes a row",
    ),
    "storage_bytes_ceiling": _threshold(
        "storage_bytes_ceiling", None, "bytes", _UNMEASURED, "STORAGE_EXHAUSTED",
        "the bound is real and there is no number for it: B8 makes no environment reads (§40 "
        "check 4 greps for os.environ) and nobody has measured this machine's free space. A "
        "watch that finds None reports that it could not compare, rather than comparing to zero",
    ),
    "row_growth_per_window": _threshold(
        "row_growth_per_window", 100000.0, "rows", _UNMEASURED, "STORAGE_GROWTH",
        "B8.md §8's row-count watch over the attempt ledger, audit log, mistakes and events. An "
        "absolute delta as well as a ratio, because a ratio hides growth from a large base",
    ),
    # -- providers and quota ----------------------------------------------------------------
    "quota_exhaustion_seconds": _threshold(
        "quota_exhaustion_seconds", 3600.0, "seconds", _UNMEASURED, "QUOTA_BURN",
        "B8.md §8's 'projected exhaustion time'. A projection, reported as one: the burn rate is "
        "measured locally and the platform's own quota is not something B8 reads",
    ),
    "key_cooldowns_per_hour": _threshold(
        "key_cooldowns_per_hour", 4.0, "cooldowns/hour", _UNMEASURED, "KEY_COOLED_DOWN",
        "B8.md §8's per-key cooldown frequency. U-2 records one observation of a 403 at four "
        "concurrent calls; that is an observation, not a limit, and it is not this number",
    ),
    # -- the sweep's own cost (§28) ---------------------------------------------------------
    "sweep_interval_floor_seconds": _threshold(
        "sweep_interval_floor_seconds", 60.0, "seconds", _POLICY, "SWEEP_INTERVAL",
        "§28: the sweep interval is 'configurable, with a floor' because 'a sweep that runs "
        "continuously is itself a load problem'. §27 marks a sweep [UNMEASURED] and 'the most "
        "likely source of surprise', which is the argument for a floor rather than a target",
    ),
}


def threshold_for(name: str) -> Threshold:
    """The named threshold, or `ThresholdUnknown` naming the table's contents.

    No fallback and no default. A watch that cannot find its number stops here, where the
    missing name is visible, rather than proceeding with a literal that §3.1 put this file
    here to prevent.
    """
    key = str(name).strip()
    try:
        return THRESHOLDS[key]
    except KeyError:
        raise ThresholdUnknown(
            f"no threshold named {key!r} in the table (version {THRESHOLD_VERSION}); §3.1 keeps "
            "every threshold in one reviewable place, so a watch that cannot find its number "
            "stops rather than falling back to a literal of its own. The table carries: "
            + ", ".join(sorted(THRESHOLDS)),
            reason_code="THRESHOLD_UNKNOWN",
            requested=key,
            version=THRESHOLD_VERSION,
        ) from None


def value_of(name: str) -> float | None:
    """The number, or `None` for a bound nobody has quantified. Never a zero standing in."""
    return threshold_for(name).value


def kind_of(name: str) -> str:
    """The finding kind this threshold fires, so a watch cannot file it under another."""
    return threshold_for(name).kind


def unmeasured_thresholds() -> tuple[str, ...]:
    """Every `UNMEASURED` bound, sorted. §36.14 closes when this is empty and nobody deleted it."""
    return tuple(
        sorted(
            name for name, bound in THRESHOLDS.items()
            if bound.source is ThresholdSource.UNMEASURED
        )
    )


def measured_thresholds() -> tuple[str, ...]:
    """Every bound somebody actually measured. Empty today, and the emptiness is the point."""
    return tuple(sorted(name for name, bound in THRESHOLDS.items() if bound.measured))


def thresholds_note() -> str:
    """One paragraph for a review screen: the version, the counts, and the honest ratio."""
    unmeasured = unmeasured_thresholds()
    measured = measured_thresholds()
    policy = tuple(
        sorted(
            name for name, bound in THRESHOLDS.items()
            if bound.source is ThresholdSource.POLICY
        )
    )
    unquantified = tuple(sorted(name for name, bound in THRESHOLDS.items() if not bound.quantified))
    return (
        f"threshold table {THRESHOLD_VERSION}: {len(THRESHOLDS)} bounds, of which "
        f"{len(measured)} measured, {len(unmeasured)} {UNMEASURED_MARKER} and {len(policy)} "
        f"POLICY. Unmeasured: {', '.join(unmeasured) or 'none'}. Policy: "
        f"{', '.join(policy) or 'none'}. Carrying no figure at all: "
        f"{', '.join(unquantified) or 'none'}. " + THRESHOLD_CITATION
    )
