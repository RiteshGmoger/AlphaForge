"""The optional BrainLabs local screening tier (§5.8, §10, I8).

Impure — it writes rows and calls an SDK — but it contains **no HTTP library** (S-1) and it
never constructs a URL (S-4). Whether the SDK reaches the network is the SDK's business; B7's
side of the boundary is that nothing here imports one.

Four rules, and every one of them is a rule because softening it produces research that
*looks* rigorous:

**The SDK is imported lazily, inside the call.** :mod:`core.simulation.sdk_gate` decides
whether it is there; this module only imports it once a screen is actually going to run
(§5.8). A module-level import would run third-party top-level code during
`core.simulation`'s own import, before any of B7's refusals exist.

**A local screen consumes statistical budget.** §10.3 and the free-compute trap: BrainLabs
costs no quota, so screening ten thousand candidates is cheap, and if those ten thousand are
not in B5's ledger then every Deflated Sharpe on the survivors is computed against a trial
count of ten. The ledger call happens **before** the screen row and is not skipped on replay
— B5 decides for itself whether it has seen a key.

**A re-run counts again.** `(config_hash, window, run_ordinal)` is unique and the ordinal
increments, so the same alpha screened twice is two trials (§30.6, test 130). This is the one
place in B7 where replay-safety is deliberately *not* idempotence: the second look at the
data happened whether or not we wanted it to.

**Local evidence is never promotable and its quota cost is never zero.** Both are
trigger-enforced on INSERT (`trg_ev_packet_local_not_promotable`,
`trg_sim_local_screen_append_only`), and `LocalScreenResult` has no field to set either way.
`quota_cost` is the word `"UNKNOWN"` rather than `0` because 0 requests on a warm cache is a
measurement of a warm cache, not a claim about the platform (`B7.md:352`, UNMEASURED).

Absence of the SDK is a normal state. :meth:`LocalScreener.screen` returns a
:class:`ScreenOutcome` whose ``recorded`` is `False` and emits `LOCAL_SDK_UNAVAILABLE`; it
does not raise, and it never touches the remote path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from . import sdk_gate
from .contracts import LocalScreenResult, SimulationConfig, SimulationPath
from .determinism import digest, fp6
from .errors import LedgerRequired, SimulationError
from .sim_store import SimStore

#: B6's event seam and B5's ledger seam, identical to `child_fanout`'s so the two impure
#: modules are wired the same way by the pipeline.
EventSink = Callable[[str, Mapping[str, Any]], None]
LedgerSink = Callable[[Mapping[str, Any]], None]

#: The screen itself, injectable. The default implementation imports the SDK; a test passes a
#: callable and never installs anything, which is what makes "every test runs without the SDK"
#: (§10.4) true rather than aspirational.
ScreenRunner = Callable[..., Mapping[str, Any]]

#: Reason codes for the arms that do not produce a screen row.
UNAVAILABLE = "LOCAL_SDK_UNAVAILABLE"
SCREEN_FAILED = "LOCAL_SCREEN_FAILED"
SCREEN_RECORDED = "LOCAL_SCREEN_RECORDED"
LEDGER_REQUIRED = "LOCAL_SCREEN_LEDGER_REQUIRED"

#: The metric keys a screen is expected to produce. Not enforced — the SDK's own vocabulary
#: is not ours to police — but recorded so `missing_evidence` on a local packet can name what
#: was not measured instead of leaving the gap unstated (§9.7).
EXPECTED_METRICS: tuple[str, ...] = ("sharpe", "fitness", "turnover", "returns", "drawdown")


@dataclass(frozen=True)
class ScreenOutcome:
    """What a screen attempt produced, whether or not it ran.

    ``recorded`` is the field to branch on. It is `False` for an absent SDK *and* for a
    failed run, and ``reason_code`` distinguishes them — the first is an environment, the
    second is news.

    ``result`` is `None` on both unavailable arms, so a caller cannot accidentally build a
    packet out of a screen that never happened.
    """

    recorded: bool
    reason_code: str
    result: LocalScreenResult | None = None
    run_ordinal: int | None = None
    replayed: bool = False
    detail: str = ""

    @property
    def available(self) -> bool:
        """The SDK was there. Says nothing about whether the run succeeded."""
        return self.reason_code != UNAVAILABLE

    def as_event(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"reason_code": self.reason_code}
        if self.result is not None:
            payload["screen_id"] = self.result.screen_id
            payload["config_hash"] = self.result.config_hash
            payload["quota_cost"] = self.result.quota_cost
            payload["promotion_eligible"] = self.result.promotion_eligible
        if self.run_ordinal is not None:
            payload["run_ordinal"] = self.run_ordinal
        if self.detail:
            payload["detail"] = self.detail
        return payload


def screen_id_for(*, config_hash: str, window: str, run_ordinal: int) -> str:
    """A deterministic id for one run of one config over one window.

    Derived rather than random for the same reason `child_fanout` derives its ledger key: a
    uuid would make a retried `LOCAL_SCREEN` job look like a new trial, and B5's correction
    would loosen every time a job retried. The ordinal is in the material because a *genuine*
    re-run is a new trial and must get a new id.
    """
    return digest(
        {
            "config_hash": str(config_hash),
            "window": str(window),
            "run_ordinal": int(run_ordinal),
        }
    )[:32]


class LocalScreener:
    """Runs a BrainLabs screen and records it as the statistical trial it is.

    Every collaborator is injected. `store` is B7's own database; `ledger` is B5's attempt
    ledger behind the same narrow adapter `child_fanout` uses; `runner` is the SDK call. None
    of them is imported at module load, and `runner=None` plus an absent SDK is the ordinary
    developer and CI configuration.
    """

    def __init__(
        self,
        store: SimStore,
        *,
        clock: Callable[[], str],
        settings: Mapping[str, Any] | None = None,
        on_event: EventSink | None = None,
        ledger: LedgerSink | None = None,
        runner: ScreenRunner | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._settings = settings
        self._on_event = on_event
        self._ledger = ledger
        self._runner = runner

    # -- reads ---------------------------------------------------------------

    @property
    def store(self) -> SimStore:
        return self._store

    def available(self) -> bool:
        """`sdk_gate.local_screening_available` with this screener's settings.

        A runner injected by a test counts as available: the point of the injection is to
        exercise the recording path, and refusing it would leave that path untested in the
        only environment the suite ever runs in.
        """
        if self._runner is not None:
            return True
        return sdk_gate.local_screening_available(self._settings)

    def verdict(self) -> sdk_gate.SdkVerdict:
        if self._runner is not None:
            return sdk_gate.SdkVerdict(
                available=True, reason_code=sdk_gate.SDK_PRESENT, module="injected"
            )
        return sdk_gate.verdict(self._settings)

    # -- the screen ----------------------------------------------------------

    def screen(
        self,
        *,
        config: SimulationConfig,
        hypothesis_version_id: str,
        window: str,
        attempt_key: str = "",
    ) -> ScreenOutcome:
        """Run one local screen and record it, or report why it did not run.

        Order of operations, and it matters: gate, ordinal, run, **ledger**, screen row,
        event. The ledger comes before the screen row because §23.1's unit is "the trial was
        counted and then recorded", and the failure that ordering prevents is a screen row
        whose trial nobody counted (I3). The reverse ordering would fail in the direction that
        invalidates the statistics.

        Nothing here raises for an absent SDK, a disabled setting, or an SDK that raised
        mid-run. All three come back as a `ScreenOutcome` with `recorded=False`, because a
        screening tier that can take the remote path down is not optional (§10.4).
        """
        found = self.verdict()
        if not found.available:
            self._emit("LOCAL_SDK_UNAVAILABLE", found.as_event())
            return ScreenOutcome(
                recorded=False, reason_code=UNAVAILABLE, detail=found.reason_code
            )

        ordinal = self._store.next_run_ordinal(
            config_hash=config.config_hash, window=str(window)
        )
        try:
            metrics = self._run(config=config, window=str(window))
        except SimulationError:
            raise
        except Exception as failure:  # noqa: BLE001 - a third-party SDK is not our stack
            # The type name only. An SDK traceback may carry a path or a payload, and §26
            # forbids both in a log line; the operator gets the class and the ordinal, which
            # is enough to find the run and nothing more.
            self._emit(
                "LOCAL_SDK_UNAVAILABLE",
                {"reason_code": SCREEN_FAILED, "detail": type(failure).__name__,
                 "config_hash": config.config_hash, "run_ordinal": ordinal},
            )
            return ScreenOutcome(
                recorded=False, reason_code=SCREEN_FAILED,
                run_ordinal=ordinal, detail=type(failure).__name__,
            )

        result = LocalScreenResult(
            screen_id=screen_id_for(
                config_hash=config.config_hash, window=str(window), run_ordinal=ordinal
            ),
            config_hash=config.config_hash,
            hypothesis_version_id=str(hypothesis_version_id),
            attempt_key=str(attempt_key or ""),
            metrics=dict(metrics),
            ran_at=str(self._clock()),
            simulation_path=SimulationPath.BRAINLABS_LOCAL,
            sdk_version=self._sdk_version(),
            reason_code=SCREEN_RECORDED,
        )
        return self._persist(result=result, window=str(window), run_ordinal=ordinal)

    def _persist(
        self, *, result: LocalScreenResult, window: str, run_ordinal: int
    ) -> ScreenOutcome:
        """Ledger, then row, then event — the free-compute trap closed in that order.

        `ledger_row_key` is the derived `screen_id`, not a uuid: a retried job re-presents the
        same key and B5 recognises the replay, while a genuine second look carries a new
        ordinal and therefore a new key. `record_local_screen` returning `False` is that
        replay, and the `LOCAL_SCREEN_RECORDED` event is skipped with it — the trial was
        already announced once and a second announcement would be double-counted by anything
        aggregating events.
        """
        if self._ledger is None:
            # A screen we cannot count is a screen we must not run the accounting for. This
            # is the one refusal in the module, and it raises rather than returning an
            # outcome because it is a wiring defect, not an environment. The identifier is
            # `fp6`, not the full hash: `SimulationError` scrubs every detail, and a 64-char
            # hex run is indistinguishable from an opaque credential, so the whole hash comes
            # out `[REDACTED]` and the operator learns nothing.
            raise LedgerRequired(
                "a local screen needs B5's attempt ledger; free quota is not free statistics",
                reason_code=LEDGER_REQUIRED,
                config_fp6=fp6(result.config_hash),
            )
        self._ledger(
            {
                "ledger_row_key": result.screen_id,
                "outcome": "LOCAL_SCREEN",
                "simulation_path": result.simulation_path.value,
                "config_hash": result.config_hash,
                "hypothesis_version_id": result.hypothesis_version_id,
                "quota_cost": result.quota_cost,
                "promotion_eligible": result.promotion_eligible,
                "window": window,
                "run_ordinal": int(run_ordinal),
                "reason_code": SCREEN_RECORDED,
            }
        )
        fresh = self._store.record_local_screen(
            result=result,
            window=window,
            run_ordinal=int(run_ordinal),
            ledger_row_key=result.screen_id,
        )
        outcome = ScreenOutcome(
            recorded=True, reason_code=SCREEN_RECORDED, result=result,
            run_ordinal=int(run_ordinal), replayed=not fresh,
        )
        if fresh:
            self._emit("LOCAL_SCREEN_RECORDED", outcome.as_event())
        return outcome

    # -- the SDK, imported here and nowhere else -----------------------------

    def _run(self, *, config: SimulationConfig, window: str) -> Mapping[str, Any]:
        """Call the screen. The injected runner wins; otherwise import the SDK now.

        The default arm is written out rather than left as a `NotImplementedError` because
        §10.6 records what the local path actually needs: `generate_alpha_matrix` takes a
        **decorated Python function**, not a FASTEXPR string, so a config carrying an
        expression cannot be screened locally without a translation step that does not exist
        yet. Raising a `SimulationError` there — rather than guessing at an SDK signature —
        keeps the honest answer in the code instead of in a comment.
        """
        if self._runner is not None:
            return self._runner(config=config, window=window)
        module = self._import_sdk()
        entry = None
        for name in sdk_gate.SDK_ENTRY_ATTRIBUTES:
            entry = getattr(module, name, None)
            if entry is not None:
                break
        if entry is None:
            raise SimulationError(
                "the SDK is importable but exposes no screening entry point",
                reason_code=SCREEN_FAILED,
                module=getattr(module, "__name__", "-"),
            )
        raise SimulationError(
            "local screening of a FASTEXPR expression needs a Python translation "
            "that B7 does not have (§10.6); inject a runner to screen a decorated function",
            reason_code=SCREEN_FAILED,
            config_fp6=fp6(config.config_hash),
        )

    def _import_sdk(self) -> Any:
        """The lazy import (§5.8). Called from inside :meth:`_run` and nowhere else."""
        import importlib

        found = sdk_gate.sdk_present()
        if not found.available or not found.module:
            raise SimulationError(
                "the SDK vanished between the gate and the call",
                reason_code=UNAVAILABLE,
            )
        return importlib.import_module(found.module)

    def _sdk_version(self) -> str | None:
        """The SDK build that produced this screen, or `None` for an injected runner."""
        if self._runner is not None:
            return None
        return sdk_gate.sdk_version()

    # -- seams ---------------------------------------------------------------

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))


def missing_metrics(metrics: Mapping[str, Any]) -> tuple[str, ...]:
    """Which of :data:`EXPECTED_METRICS` a screen did not report, sorted.

    For a local packet's `missing_evidence`. Named absence rather than a silent gap: §9.7's
    rule is that an empty tuple has to be an assertion, and this function is what makes it
    one for the local path.
    """
    return tuple(sorted(name for name in EXPECTED_METRICS if metrics.get(name) is None))
