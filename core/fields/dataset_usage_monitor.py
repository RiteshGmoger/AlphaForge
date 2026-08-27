"""Fundamental-category usage caps and their asymmetric hysteresis (B6.md §5.5).

The platform disables a category above 30% of your submitted alphas and re-enables it
below 15% (``7.md:779-806``). That gap is the whole design: a single 30% threshold would
flap a category on and off around the boundary, so the state machine is deliberately
asymmetric and **stateful** — the current state decides which threshold applies.

    AVAILABLE ─(share > 30%)→ OVERUSED_DISABLED ─(share < 15%)→ AVAILABLE
        └─(share > at_risk)→ AT_RISK ─(share <= at_risk)→ AVAILABLE

``at_risk_threshold`` is configured, must sit below 0.30, and exists so a human is warned
before the platform acts rather than after.

Two boundaries are exact (E-9): **0.30 does not disable** and **0.15 does not re-enable**.
Both comparisons are strict, because the documentation says "above" and "below".

§3.1: this module owns ``fld_category_usage_state`` and **may not model non-Fundamental
caps**. For any other category the answer is ``UNKNOWN`` — not ``AVAILABLE``, which would
be a claim about a limit nobody documented.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable

from .contracts import RecoveryAdvice, Share, UsageState
from .field_store import FieldStore

#: ``7.md:779-806``. Quotations, not tunables.
DISABLE_ABOVE = 0.30
REENABLE_BELOW = 0.15

CITATION = "7.md:779-806"

STATE_AVAILABLE = "AVAILABLE"
STATE_AT_RISK = "AT_RISK"
STATE_DISABLED = "OVERUSED_DISABLED"
STATE_UNKNOWN = "UNKNOWN"

#: The only category whose cap is documented (§5.5).
CAPPED_CATEGORY = "fundamental"

#: How the denominator was obtained. Stored on the row because a share computed against
#: "alphas submitted this quarter" is not comparable with one against "all alphas ever",
#: and a bare 0.28 with no denominator is not a measurement anyone can check.
DENOMINATOR_UNKNOWN = "UNKNOWN"

_RECOVERY_STEPS: tuple[str, ...] = (
    "stop submitting alphas in this category",
    "submit alphas in other categories to grow the denominator",
    "re-observe the share after the next submission batch",
)


def is_capped(category: str) -> bool:
    """True only for Fundamental. §3.1 forbids modelling any other cap."""
    return str(category).strip().lower() == CAPPED_CATEGORY


def share_of(numerator: int, denominator: int, *, region: str, category: str,
             denominator_kind: str, computed_at: str) -> Share:
    """A share with its numerator and denominator kind attached.

    A denominator of 0 gives a share of 0.0 rather than a ``ZeroDivisionError``: no alphas
    submitted means no category is over-represented, which is the honest reading.
    """
    total = int(denominator)
    value = 0.0 if total <= 0 else float(numerator) / float(total)
    return Share(
        value=value, numerator=int(numerator), denominator_kind=str(denominator_kind),
        region=str(region), category=str(category), computed_at=str(computed_at),
    )


def next_state(current: str, share_value: float, *, at_risk_threshold: float | None) -> str:
    """§5.5's machine, pure, so the hysteresis can be tested without a database.

    Note the asymmetry: from ``OVERUSED_DISABLED`` the *only* exit is ``share < 0.15``.
    A disabled category at 0.20 stays disabled — that is the point of the gap, and a
    re-enable at 0.20 would be this module inventing a threshold the platform does not use.
    """
    value = float(share_value)
    if current == STATE_DISABLED:
        return STATE_AVAILABLE if value < REENABLE_BELOW else STATE_DISABLED
    if value > DISABLE_ABOVE:
        return STATE_DISABLED
    if at_risk_threshold is not None and value > float(at_risk_threshold):
        return STATE_AT_RISK
    return STATE_AVAILABLE


def observation_key(*, region: str, category: str, day: str, share_value: float) -> str:
    """§22's ``(region, category, day, share_bucket)`` idempotency key.

    The share is bucketed to four decimals rather than compared exactly: re-observing the
    same day's share must be a no-op, and float noise in the last bits of a division is
    not a new observation.
    """
    bucket = f"{float(share_value):.4f}"
    return f"{str(region)}|{str(category)}|{str(day)[:10]}|{bucket}"


class DatasetUsageMonitor:
    """Observes category shares, transitions state, and keeps the history honest.

    Every write goes through ``FieldStore.apply_usage_state``, which is the one place that
    holds the state row and its transition row in a single ``BEGIN IMMEDIATE``. Writing
    them separately — as an earlier draft of this module did — allows a crash between the
    two, leaving a history that disagrees with the present.
    """

    def __init__(
        self,
        store: FieldStore,
        *,
        at_risk_threshold: float,
        clock: Callable[[], str] | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        if not 0 <= float(at_risk_threshold) < DISABLE_ABOVE:
            raise ValueError(
                f"at_risk_threshold must be in [0, {DISABLE_ABOVE}) so the warning"
                " arrives before the platform acts"
            )
        self.store = store
        self.at_risk_threshold = float(at_risk_threshold)
        self._clock = clock
        self._on_event = on_event

    def _now(self) -> str:
        if self._clock is not None:
            return str(self._clock())
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    def _emit(self, name: str, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, payload)

    # -- reads --------------------------------------------------------------

    def state(self, *, region: str, category: str) -> UsageState:
        """The stored state, or ``UNKNOWN`` when nothing has been observed.

        An unobserved category is ``UNKNOWN`` and not ``AVAILABLE``: the funnel has not
        measured it, and stage 1 must not read silence as permission.
        """
        row = self.store.usage_state_row(region=region, category=category)
        if row is None:
            return UsageState(str(region), str(category), STATE_UNKNOWN, None,
                              self.at_risk_threshold, "")
        return UsageState(
            region=str(row["region"]), category=str(row["category"]), state=str(row["state"]),
            share=_share_from_json(row.get("share_json")),
            at_risk_threshold=row.get("at_risk_threshold"),
            updated_at=str(row.get("updated_at") or ""),
        )

    def disabled_categories(self, *, region: str) -> frozenset[str]:
        """What stage 1 removes. Only ``OVERUSED_DISABLED``; ``AT_RISK`` still trades."""
        return frozenset(
            str(row["category"]) for row in self.store.usage_state_rows(region=region)
            if str(row["state"]) == STATE_DISABLED
        )

    def states(self, *, region: str | None = None) -> tuple[UsageState, ...]:
        return tuple(
            UsageState(
                region=str(row["region"]), category=str(row["category"]),
                state=str(row["state"]), share=_share_from_json(row.get("share_json")),
                at_risk_threshold=row.get("at_risk_threshold"),
                updated_at=str(row.get("updated_at") or ""),
            )
            for row in self.store.usage_state_rows(region=region)
        )

    def transitions(self, *, region: str | None = None, category: str | None = None
                    ) -> tuple[dict[str, Any], ...]:
        return tuple(self.store.usage_transition_rows(region=region, category=category))

    # -- the observation ----------------------------------------------------

    def observe(
        self, *, region: str, category: str, share: Share, now: str | None = None,
    ) -> UsageState:
        """Record one share and move the state machine at most one step.

        Re-observing the same ``(region, category, day, share)`` writes nothing at all —
        §22's idempotency key, enforced inside the store's transaction rather than by a
        read-then-write here, which two concurrent observers could both pass.
        """
        timestamp = str(now or self._now())
        previous = self.state(region=region, category=category).state
        if not is_capped(category):
            new_state = STATE_UNKNOWN
        else:
            prior = STATE_AVAILABLE if previous == STATE_UNKNOWN else previous
            new_state = next_state(prior, share.value,
                                   at_risk_threshold=self.at_risk_threshold)
        key = observation_key(region=region, category=category, day=timestamp,
                              share_value=share.value)
        prior_state, transitioned = self.store.apply_usage_state(
            region=region, category=category, new_state=new_state, share=share,
            at_risk_threshold=self.at_risk_threshold,
            denominator_kind=share.denominator_kind or DENOMINATOR_UNKNOWN,
            occurred_at=timestamp, observation_key=key,
        )
        if transitioned:
            self._emit("CATEGORY_USAGE_STATE_CHANGED", {
                "region": str(region), "category": str(category),
                "prior_state": prior_state, "new_state": new_state,
                "share": float(share.value), "at_risk_threshold": self.at_risk_threshold,
                "citation": CITATION,
            })
            self._announce_transition(
                region=region, category=category, prior_state=prior_state,
                new_state=new_state, share=share,
            )
        return UsageState(str(region), str(category), new_state, share,
                          self.at_risk_threshold, timestamp)

    def _announce_transition(
        self, *, region: str, category: str, prior_state: str, new_state: str, share: Share,
    ) -> None:
        """B6_EXPANDED §10's three named category events, one per edge of §9.5's machine.

        They are emitted in addition to ``CATEGORY_USAGE_STATE_CHANGED`` rather than instead
        of it: the generic event is what an audit reader folds, and these three are what a
        human subscribes to. Only a *transition* announces — re-observing a share that leaves
        the state where it was is not news, and `§20.1`'s direction says a throttle should
        never be announced twice as if it had tightened twice.
        """
        edge = {
            STATE_AT_RISK: "CATEGORY_AT_RISK",
            STATE_DISABLED: "CATEGORY_DISABLED",
        }.get(new_state)
        if new_state == STATE_AVAILABLE and prior_state == STATE_DISABLED:
            edge = "CATEGORY_REENABLED"
        if edge is None:
            return
        payload: dict[str, Any] = {
            "region": str(region), "category": str(category), "share": float(share.value),
            "denominator_kind": str(share.denominator_kind or DENOMINATOR_UNKNOWN),
            "citation": CITATION,
        }
        if edge == "CATEGORY_REENABLED":
            # §9.5 documents the thresholds but not the latency, so the number of days a
            # category spent disabled is not something this module may invent.
            payload["days_disabled"] = None
        self._emit(edge, payload)

    def observe_counts(
        self, *, region: str, category: str, numerator: int, denominator: int,
        denominator_kind: str = DENOMINATOR_UNKNOWN, now: str | None = None,
    ) -> UsageState:
        """:meth:`observe` for callers holding counts rather than a computed share."""
        timestamp = str(now or self._now())
        return self.observe(
            region=region, category=category, now=timestamp,
            share=share_of(numerator, denominator, region=region, category=category,
                           denominator_kind=denominator_kind, computed_at=timestamp),
        )

    def category_share(self, *, region: str, category: str) -> Share | None:
        """The last share observed, or ``None``. Never a recomputation from thin air."""
        return self.state(region=region, category=category).share

    # -- recovery and the startup audit -------------------------------------

    def recovery_path(self, *, region: str, category: str) -> RecoveryAdvice:
        """§9.5: what it takes to get a disabled category back.

        ``recovery_days`` stays ``None``. The platform documents the thresholds but not
        the latency, and a number here would be read as a schedule by the human deciding
        whether to wait.
        """
        current = self.state(region=region, category=category)
        share = current.share
        steps = _RECOVERY_STEPS if current.state == STATE_DISABLED else ()
        return RecoveryAdvice(
            region=str(region), category=str(category), state=current.state,
            current_share=None if share is None else float(share.value),
            disable_above=DISABLE_ABOVE, reenable_below=REENABLE_BELOW,
            at_risk_threshold=self.at_risk_threshold, steps=steps, citation=CITATION,
            recovery_days=None,
        )

    def audit(self) -> tuple[dict[str, Any], ...]:
        """§24 step 7: does every stored state still follow from its stored share?

        Reports rather than repairs. A state that no longer matches its share means either
        a threshold changed or a row was edited outside this module; both are facts a human
        needs, and silently rewriting the row would erase the evidence.
        """
        findings: list[dict[str, Any]] = []
        for state in self.states():
            share = state.share
            if not is_capped(state.category):
                if state.state != STATE_UNKNOWN:
                    findings.append(_finding(state, "NON_FUNDAMENTAL_CAP_MODELLED",
                                             STATE_UNKNOWN))
                continue
            if share is None:
                if state.state != STATE_UNKNOWN:
                    findings.append(_finding(state, "STATE_WITHOUT_SHARE", STATE_UNKNOWN))
                continue
            threshold = state.at_risk_threshold
            implied_from_available = next_state(STATE_AVAILABLE, share.value,
                                                at_risk_threshold=threshold)
            implied_from_disabled = next_state(STATE_DISABLED, share.value,
                                               at_risk_threshold=threshold)
            if state.state not in {implied_from_available, implied_from_disabled}:
                findings.append(_finding(state, "STATE_INCONSISTENT_WITH_SHARE",
                                         implied_from_available))
        return tuple(findings)

    def disabled_everywhere(self) -> tuple[tuple[str, str], ...]:
        """``(region, category)`` pairs currently disabled, for the run header."""
        return tuple(
            (str(row["region"]), str(row["category"]))
            for row in self.store.usage_state_rows()
            if str(row["state"]) == STATE_DISABLED
        )


def _finding(state: UsageState, check: str, expected: str) -> dict[str, Any]:
    return {
        "region": state.region, "category": state.category, "check": check,
        "stored_state": state.state, "implied_state": expected,
        "share": None if state.share is None else float(state.share.value),
        "citation": CITATION,
    }


def _share_from_json(payload: Any) -> Share | None:
    """Rebuild a ``Share`` from the stored JSON, tolerating a row written elsewhere.

    Unknown keys are dropped rather than raising: this is a read path used by the startup
    audit, and refusing to start because a row has an extra key would make the audit the
    outage.
    """
    if payload in (None, "", "null"):
        return None
    import json

    data = payload if isinstance(payload, dict) else json.loads(str(payload))
    if not isinstance(data, dict) or "value" not in data:
        return None
    return Share(
        value=float(data.get("value") or 0.0),
        numerator=int(data.get("numerator") or 0),
        denominator_kind=str(data.get("denominator_kind") or DENOMINATOR_UNKNOWN),
        region=str(data.get("region") or ""),
        category=str(data.get("category") or ""),
        computed_at=str(data.get("computed_at") or ""),
    )


def disabled_from_states(states: Iterable[UsageState], *, region: str) -> frozenset[str]:
    """Stage 1's input, derived without a store, for pure tests."""
    return frozenset(
        state.category for state in states
        if state.region == region and state.state == STATE_DISABLED
    )


__all__ = [
    "CAPPED_CATEGORY", "CITATION", "DENOMINATOR_UNKNOWN", "DISABLE_ABOVE",
    "REENABLE_BELOW", "STATE_AT_RISK", "STATE_AVAILABLE", "STATE_DISABLED",
    "STATE_UNKNOWN", "DatasetUsageMonitor", "disabled_from_states", "is_capped",
    "next_state", "observation_key", "share_of",
]
