"""Fail-closed overnight research rehearsal.

Sleep Mode is intentionally a dry-run orchestration boundary. It can inspect
read-only research state, order already-created candidates, and prepare a
morning digest. It cannot submit simulations, mutate Trial Records, or approve
self-modification. Live unattended execution is blocked until an explicit,
external operational readiness decision exists.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional


class SleepModeStatus:
    READY_FOR_DRY_RUN = "READY_FOR_DRY_RUN"
    LIVE_BLOCKED = "LIVE_BLOCKED"
    COMPLETED_DRY_RUN = "COMPLETED_DRY_RUN"
    FAILED_DRY_RUN = "FAILED_DRY_RUN"


@dataclass(frozen=True)
class SleepModeConfig:
    max_candidates: int = 100
    digest_period_hours: int = 24
    report_directory: str = "sleep_mode_reports"
    require_battle_test_evidence: bool = True

    def __post_init__(self) -> None:
        if self.max_candidates <= 0:
            raise ValueError("max_candidates must be positive")
        if self.digest_period_hours <= 0:
            raise ValueError("digest_period_hours must be positive")


@dataclass(frozen=True)
class SleepModeReadiness:
    status: str
    live_allowed: bool
    reasons: tuple[str, ...]
    required_evidence: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SleepModeReport:
    run_id: str
    mode: str
    status: str
    started_at: str
    finished_at: str
    readiness: SleepModeReadiness
    scheduled_candidate_ids: tuple[str, ...]
    pending_candidate_ids: tuple[str, ...]
    rule_blocked_candidate_ids: tuple[str, ...]
    orchestration_previews: Mapping[str, Mapping[str, Any]]
    digest: Optional[Mapping[str, Any]]
    blocked_actions: tuple[str, ...]
    errors: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def write_json(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True, default=str), encoding="utf-8")
        return target


class SleepMode:
    """Prepare a bounded overnight dry-run from existing research components."""

    def __init__(self, *, rule_book: Any, query_api: Any, scheduler: Any = None,
                 digest_generator: Any = None, research_orchestrator: Any = None,
                 config: Optional[SleepModeConfig] = None,
                 now: Optional[datetime] = None) -> None:
        self.rule_book = rule_book
        self.query_api = query_api
        self.scheduler = scheduler
        self.digest_generator = digest_generator
        self.research_orchestrator = research_orchestrator
        self.config = config or SleepModeConfig()
        self.now = now

    def readiness(self) -> SleepModeReadiness:
        required = (
            "battle-tested 6.1 governance evidence",
            "battle-tested 6.2 lockdown evidence",
            "atomic slot and daily-counter reservation at submission",
            "human-approved production unattended-run policy",
        )
        reasons = (
            "Sleep Mode live execution is fail-closed by design.",
            "6.1/6.2 code presence is not operational battle-test evidence.",
            "3.3 currently previews capacity and does not atomically reserve it with submission.",
        )
        return SleepModeReadiness(SleepModeStatus.LIVE_BLOCKED, False, reasons, required)

    def run(self, candidates: Iterable[Any] = (), *, live: bool = False,
            write_report: bool = False, now: Optional[datetime] = None) -> SleepModeReport:
        if live:
            raise PermissionError("Sleep Mode live/unattended execution is blocked until readiness evidence is supplied")
        started = _iso(now or self.now or datetime.now(timezone.utc))
        readiness = self.readiness()
        errors: list[str] = []
        scheduled: tuple[Any, ...] = ()
        rule_blocked: list[Any] = []
        pending: tuple[Any, ...] = ()
        try:
            items = list(candidates)[: self.config.max_candidates]
            eligible = []
            for candidate in items:
                verdicts = tuple(self.rule_book.check_candidate(candidate))
                if any(getattr(v, "tier", None) == "hard" and getattr(v, "verdict", None) != "pass" for v in verdicts):
                    rule_blocked.append(candidate)
                else:
                    eligible.append(candidate)
            if self.scheduler is not None:
                active = getattr(self.scheduler, "_active_ids", None)
                saved = set(active) if isinstance(active, set) else None
                result = self.scheduler.schedule(eligible)
                scheduled, pending = tuple(result.scheduled), tuple(result.pending)
                if saved is not None:
                    active.clear(); active.update(saved)
            else:
                pending = tuple(eligible)
                errors.append("scheduler unavailable; all candidates remain pending")
        except Exception as exc:
            errors.append(f"dry-run scheduling failed: {type(exc).__name__}: {exc}")
            pending = tuple(candidates)[: self.config.max_candidates]

        digest: Optional[Mapping[str, Any]] = None
        if self.digest_generator is not None:
            try:
                end = now or self.now or datetime.now(timezone.utc)
                start = end.timestamp() - self.config.digest_period_hours * 3600
                begin = datetime.fromtimestamp(start, timezone.utc)
                value = self.digest_generator.generate("daily", _iso(begin), _iso(end))
                digest = value.to_dict() if hasattr(value, "to_dict") else dict(value)
            except Exception as exc:
                errors.append(f"morning digest failed: {type(exc).__name__}: {exc}")

        previews: dict[str, Mapping[str, Any]] = {}
        if self.research_orchestrator is not None:
            for candidate in scheduled + pending:
                candidate_id = _id(candidate)
                try:
                    if self.query_api.get_by_id(candidate_id) is not None:
                        previews[candidate_id] = self.research_orchestrator.preview_trial(candidate_id)
                except Exception as exc:
                    errors.append(
                        f"orchestration preview failed for {candidate_id}: "
                        f"{type(exc).__name__}: {exc}"
                    )

        finished = _iso(now or self.now or datetime.now(timezone.utc))
        status = SleepModeStatus.FAILED_DRY_RUN if errors else SleepModeStatus.COMPLETED_DRY_RUN
        report = SleepModeReport(
            rule_blocked_candidate_ids=tuple(_id(c) for c in rule_blocked),
            orchestration_previews=previews,
            run_id=hashlib.sha256((started + "|" + ",".join(_id(c) for c in scheduled + pending)).encode()).hexdigest()[:24],
            mode="dry_run",
            status=status,
            started_at=started,
            finished_at=finished,
            readiness=readiness,
            scheduled_candidate_ids=tuple(_id(c) for c in scheduled),
            pending_candidate_ids=tuple(_id(c) for c in pending),
            digest=digest,
            blocked_actions=("submit_simulation", "modify_source", "modify_rules", "modify_prompts", "send_external_alert"),
            errors=tuple(errors),
        )
        if write_report:
            report.write_json(Path(self.config.report_directory) / f"{report.run_id}.json")
        return report


def _id(candidate: Any) -> str:
    value = getattr(candidate, "candidate_id", None)
    return str(value if value is not None else getattr(candidate, "trial_id", candidate))


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Sleep Mode timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()
