"""One sweep's findings, deduped, classified, and turned into requests nobody here dispatches.

§3.1's row. Must: "dedupe by hash, worst-wins severity." Must not: "**route around the Judge to
the control plane**." So this module ends at a value. `report()` returns a `SentinelReport`;
`SentinelReport.signals` is exactly what §9.2's `classify_severity` takes; `SentinelReport.requests`
is a tuple of things to ask for. Nothing in this file calls the control plane, the alert system, the
queue, or the Judge — the caller passes the report on, and §30.6's own trace is
`report -> Judge -> ELEVATED -> escalate to human`, with the arrows belonging to the caller.

**Dedupe, and why the hash is what it is.** E-41: a finding that "fires on every sweep for a week"
should be "one alert with a count and a first-seen". `SentinelFinding.finding_hash` covers kind,
target, threshold, threshold source and window *length* — not the measured value and not
`detected_at`, so a leak measured on forty sweeps collapses to one group of forty. `window_start`
is excluded, which is the other half: the same leak is reportable again in tomorrow's window,
because `sn_finding`'s uniqueness is `(finding_hash, window_start)` and not `finding_hash` alone.

**Worst-wins, once.** `worst_severity` reduces the levels already on the findings rather than
re-deriving them from kinds. `severity.py`'s own sentence: "the classifier reduces; it does not
re-derive, because a second derivation of the same level is a second place for the two to
disagree."

**E-42, spelled out.** A `FATAL` finding while the queue is already paused is "recorded; no second
pause, and no 'already paused so ignore it'". Both halves are wrong on their own: a second pause
request treats the control plane as idempotent when nobody promised that, and dropping the finding
loses the fact that the condition is still true. So the request is built, marked `redundant`, and
kept.

**The `NEVER_RATE_LIMITED` gap, and it is a real one.** §4.2 forbids rate-limiting a `FATAL` away,
and `severity.py`'s `NEVER_RATE_LIMITED` derives from `SEVERITY_RULES` alone — which does not carry
`SLOT_LEAK`, a kind this package classifies `FATAL` in `contracts._LOCAL_SEVERITY`. Deriving the
set from one of the two tables would leave the other's `FATAL`s suppressible. `never_suppress()`
returns the union, and `suppressible()` is the question an alert layer should actually ask.

Pure: no clock, no store, no alert system, no Judge. `now` is an argument.
"""

from __future__ import annotations

from ..judges.severity import (
    NEVER_RATE_LIMITED,
    SEVERITY_RANK,
    Severity,
    Signal,
    worst,
)
from .contracts import (
    KIND_SEVERITY,
    SENTINEL_CITATION,
    ControlPlaneRequest,
    FindingGroup,
    RequestAction,
    SentinelFinding,
    SentinelReport,
)
from .errors import SentinelWouldAct

__all__ = [
    "ESCALATION_LEVELS",
    "SENTINEL_CITATION",
    "dedupe",
    "log_lines",
    "never_suppress",
    "refuse_to_escalate",
    "refuse_to_pause_the_queue",
    "refuse_to_route_around_the_judge",
    "report",
    "requests_for",
    "suppressible",
    "to_signals",
    "worst_severity",
]

#: The levels §30.6 routes to a human. `SEVERE` is included and `ELEVATED` is the example in the
#: spec's own trace; `ROUTINE` and `CLEAR` are not escalations, they are the board's contents.
ESCALATION_LEVELS: frozenset[Severity] = frozenset({Severity.FATAL, Severity.SEVERE, Severity.ELEVATED})


def never_suppress() -> frozenset[str]:
    """Every kind §4.2 forbids suppressing: `severity.py`'s set **union** this package's `FATAL`s.

    `NEVER_RATE_LIMITED` is derived from `SEVERITY_RULES`, and `SEVERITY_RULES` has no `SLOT_LEAK`
    row — `contracts._LOCAL_SEVERITY` is where that kind becomes `FATAL`, because adding it to
    `severity.py` would have changed a frozenset other packages already read. The consequence is
    that either table alone under-reports what may never be rate-limited, so the union is computed
    here and the divergence is recorded rather than papered over.
    """
    local = {kind for kind, level in KIND_SEVERITY.items() if level is Severity.FATAL}
    return frozenset(NEVER_RATE_LIMITED) | frozenset(local)


def suppressible(finding: SentinelFinding) -> bool:
    """May an alert layer rate-limit this one? `False` for anything in `never_suppress`.

    Asked as a question about the finding rather than about its kind so that a caller cannot get
    the answer right for the kind and wrong for the level: a `FATAL` is never suppressible even if
    its kind is in neither table, which is the case a new watch will create first.
    """
    if Severity(finding.severity) is Severity.FATAL:
        return False
    return finding.kind not in never_suppress()


def dedupe(findings: tuple[SentinelFinding, ...]) -> tuple[FindingGroup, ...]:
    """E-41: one group per `finding_hash`, carrying the count, the range and every measurement.

    The group's `finding` is the **latest** by `detected_at`, because an operator wants the current
    number; `first_seen` is what tells them how long it has been current. Order is stable — first
    appearance wins — so two sweeps over the same findings produce the same report, which is what
    lets a caller compare one report to the next without sorting.

    Findings with an identical hash but different `window_start` are still one group here. That is
    deliberate: the store's `UNIQUE(finding_hash, window_start)` is what re-opens a finding in a
    new window, and a report is about one sweep, which is inside one window.
    """
    order: list[str] = []
    seen: dict[str, list[SentinelFinding]] = {}
    for finding in findings:
        key = finding.finding_hash
        if key not in seen:
            seen[key] = []
            order.append(key)
        seen[key].append(finding)

    groups: list[FindingGroup] = []
    for key in order:
        batch = seen[key]
        stamps = sorted(str(item.detected_at) for item in batch)
        latest = max(batch, key=lambda item: str(item.detected_at))
        groups.append(
            FindingGroup(
                finding=latest,
                count=len(batch),
                first_seen=stamps[0],
                last_seen=stamps[-1],
                measurements=tuple(item.measured for item in batch),
            )
        )
    return tuple(groups)


def to_signals(findings: tuple[SentinelFinding, ...]) -> tuple[Signal, ...]:
    """The findings as §9.2's input, severity included so the Judge reduces rather than re-derives."""
    return tuple(finding.signal for finding in findings)


def worst_severity(findings: tuple[SentinelFinding, ...]) -> Severity:
    """Worst-wins over the levels already on the findings. `CLEAR` for an empty sweep.

    `CLEAR` is safe for empty input here and §6.5 says why: it means "we looked and found nothing",
    and it is exactly why a clean watch emits `WATCH_CLEAR` findings instead of emitting nothing —
    so an empty report is visibly a sweeper that never ran rather than a healthy system.
    """
    return worst(Severity(finding.severity) for finding in findings)


def requests_for(
    groups: tuple[FindingGroup, ...], *, now: str, queue_paused: bool = False
) -> tuple[ControlPlaneRequest, ...]:
    """What the Sentinel asks for, per group. Requests, not calls (§32 case 158).

    One `PAUSE_QUEUE` per `FATAL` group — `B8.md` §8: a slot leak or unbounded growth "can pause
    the queue", and the sentence after it is "the Sentinel detects; the control plane acts". When
    ``queue_paused`` is already true the request is still built and marked `redundant`, which is
    E-42: "recorded; no second pause, and no 'already paused so ignore it'".

    One `ESCALATE_TO_HUMAN` per `SEVERE` or `ELEVATED` group, which is §30.6's own trace. A `FATAL`
    gets both, because pausing the queue stops the damage and does not tell anybody.

    ``requested_by`` is always `"sentinel"` and ``actor`` stays `None`: the actor field belongs to
    whoever performs the action, and one record naming both would make "the Sentinel paused the
    queue" a true sentence.
    """
    asked: list[ControlPlaneRequest] = []
    for group in sorted(groups, key=lambda item: (-SEVERITY_RANK[item.severity], item.finding.kind)):
        finding = group.finding
        level = group.severity
        if level is Severity.FATAL:
            asked.append(
                ControlPlaneRequest(
                    action=RequestAction.PAUSE_QUEUE,
                    reason=(
                        f"{finding.kind} on {finding.target}: {finding.detail}. B8.md §8 lets a "
                        "FATAL finding pause the queue; this is the request, and the control "
                        "plane is what pauses"
                        + (
                            ". The queue is already paused, so this changes nothing and is "
                            "recorded rather than dropped (E-42)"
                            if queue_paused
                            else ""
                        )
                    ),
                    finding_hash=group.finding_hash,
                    severity=level,
                    target=finding.target,
                    requested_at=now,
                    redundant=bool(queue_paused),
                )
            )
        if level in ESCALATION_LEVELS:
            asked.append(
                ControlPlaneRequest(
                    action=RequestAction.ESCALATE_TO_HUMAN,
                    reason=(
                        f"{group.summary} — §30.6 routes this to a human: report -> Judge -> "
                        f"{level.value} -> escalate. The Sentinel asks; it does not page anybody"
                    ),
                    finding_hash=group.finding_hash,
                    severity=level,
                    target=finding.target,
                    requested_at=now,
                )
            )

    if not asked:
        asked.append(
            ControlPlaneRequest(
                action=RequestAction.NONE,
                reason=(
                    "nothing to ask for: no FATAL, SEVERE or ELEVATED group in this sweep. "
                    "Recorded explicitly rather than left as an empty tuple, because 'asked for "
                    "nothing' and 'never got as far as asking' are different sweeps"
                ),
                severity=Severity.CLEAR,
                requested_at=now,
            )
        )
    return tuple(asked)


def report(
    findings: tuple[SentinelFinding, ...],
    *,
    now: str,
    window_start: str = "",
    window_seconds: int | None = None,
    queue_paused: bool = False,
) -> SentinelReport:
    """§9.7's report: dedupe, worst-wins, requests. Returns a value and dispatches nothing.

    The window is taken from the findings when the caller does not name one, because every finding
    in a sweep already carries the window it was measured in and re-deriving it here from a clock
    this module does not have would be a second source for one fact. An explicit
    ``window_seconds`` wins over the findings, so a caller sweeping a five-minute window whose only
    finding is a rate over a sixty-second one still reports the window it swept.
    """
    groups = dedupe(findings)
    level = worst_severity(findings)
    window = str(window_start or "").strip()
    if not window:
        window = next((f.window_start for f in findings if f.window_start), now)
    if window_seconds is not None:
        seconds = int(window_seconds)
    else:
        seconds = next((int(f.window_seconds) for f in findings if f.window_seconds), 300)

    reasons = [
        f"{len(findings)} findings from one sweep collapsed to {len(groups)} groups by "
        "finding_hash (E-41): one alert with a count and a first-seen, not one per sweep",
        f"worst-wins over the levels already on the findings: {level.value}. The classifier "
        "reduces, it does not re-derive",
    ]
    if queue_paused:
        reasons.append(
            "the queue was already paused when this sweep ran, so any FATAL's pause request is "
            "marked redundant and kept (E-42) rather than suppressed"
        )
    unknown = [group for group in groups if group.finding.unknown]
    if unknown:
        reasons.append(
            f"{len(unknown)} watches could not measure. F-26: that is not a clean result, and it "
            "is not a failure either — it is the third answer this system reports"
        )
    if not groups:
        reasons.append(
            "no findings at all, which is not the same as a healthy system: a clean watch emits "
            "WATCH_CLEAR (§6.5), so an empty report means the watches did not run"
        )
    protected = sorted(
        {group.finding.kind for group in groups if not suppressible(group.finding)}
    )
    if protected:
        reasons.append(
            "§4.2 forbids rate-limiting these away: " + ", ".join(protected)
        )

    return SentinelReport(
        swept_at=str(now),
        window_start=window,
        window_seconds=seconds,
        groups=groups,
        requests=requests_for(groups, now=now, queue_paused=queue_paused),
        worst=level,
        reasons=tuple(reasons),
    )


def log_lines(sentinel_report: SentinelReport) -> tuple[str, ...]:
    """§26.2's lines for one report: every finding, then every request, in a stable order."""
    lines = [finding.log_line for finding in sentinel_report.findings]
    lines.extend(f"sentinel.request   {request.line}" for request in sentinel_report.requests)
    lines.append(
        f"sentinel.sweep      swept_at={sentinel_report.swept_at} "
        f"window={sentinel_report.window_seconds} "
        f"window_start={sentinel_report.window_start} "
        f"worst={Severity(sentinel_report.worst).value} "
        f"groups={len(sentinel_report.groups)} "
        f"requests={len(sentinel_report.requests)}"
    )
    return tuple(lines)


def refuse_to_route_around_the_judge(
    action: str, *, target: str = "", reason: str = ""
) -> None:
    """§3.1's must-not row for this file. The shortcut is one function call and it is the whole bug.

    §30.6's trace is `report -> Judge -> ELEVATED -> escalate to human`, and the Judge is in the
    middle for a reason that outlives any one finding: I1 says no model holds a binding veto and
    §9.2 makes the classification one reduction in one place. A Sentinel that could reach the
    control plane directly would be a second classifier with its own thresholds, and the first
    disagreement between the two would be invisible.
    """
    raise SentinelWouldAct(
        f"the Sentinel will not {action} directly"
        + (f" on {target}" if target else "")
        + ": §3.1's must-not row for report.py is 'route around the Judge to the control plane', "
        "and §30.6's path is report -> Judge -> escalate. The report is a value; hand it to the "
        "Judge. A monitor with a direct line to the control plane is a second classifier whose "
        "disagreements with the first one nobody would ever see"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action=str(action),
        target=str(target),
    )


def refuse_to_pause_the_queue(*, reason: str = "") -> None:
    """The specific shortcut §32 case 158 describes: two actors, two records — never one.

    A `FATAL` finding may pause the queue, and this function is the reason that sentence has a
    "may" in it. `requests_for` builds a `PAUSE_QUEUE` request naming the finding that motivated
    it; the control plane writes its own row naming itself. One record for both would make "the
    Sentinel paused the queue" true, and checklist item 49 says it never does.
    """
    raise SentinelWouldAct(
        "the Sentinel will not pause the queue: B8.md §8 says a FATAL finding *can* pause it and "
        "the next sentence says the control plane is what acts. §32 case 158 wants two actors and "
        "two records — the Sentinel's request, and the control plane's action. requests_for builds "
        "the request; something else honours it"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action="pause_queue",
        target="queue",
    )


def refuse_to_escalate(*, reason: str = "") -> None:
    """No paging, no email, no webhook. `ESCALATE_TO_HUMAN` is a request and this is why.

    §4.2's alert rules — what may be rate-limited, what may never be — live in the alert layer, and
    a Sentinel that sent its own notifications would be outside them. `never_suppress()` exists so
    that layer can ask the Sentinel what it must not suppress; that is the whole of the Sentinel's
    involvement in alerting.
    """
    raise SentinelWouldAct(
        "the Sentinel will not notify anybody: an ESCALATE_TO_HUMAN request goes to the Judge and "
        "then to §4.2's alert rules, which decide what may be rate-limited and what may never be. "
        "A watch that paged directly would sit outside those rules and could not be governed by "
        "them. Ask never_suppress() for the kinds §4.2 protects"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action="escalate",
        target="human",
    )
