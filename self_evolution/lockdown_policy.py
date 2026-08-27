"""Non-configurable protected-path policy for self-modification (Module 6.2)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


# These are code constants by design. No config, environment, model output, or caller
# argument can remove a protected component from the policy.
PROTECTED_COMPONENTS: tuple[tuple[str, str], ...] = (
    ("self_evolution", "self-evolution implementation and governance boundary"),
    ("rule_book", "Rule Engine and rule ingestion implementation"),
    ("memory_bank", "Memory Bank read/write and knowledge-layer implementation"),
    ("core/defender", "Defender validation and orchestration implementation"),
    ("storage/trial_record_storage.py", "Memory Bank Trial Record storage engine"),
)


@dataclass(frozen=True)
class ProtectedTarget:
    requested_path: str
    normalized_path: str
    protected_component: str
    explanation: str


@dataclass(frozen=True)
class LockdownResult:
    inspected_paths: tuple[str, ...]
    protected_targets: tuple[ProtectedTarget, ...]

    @property
    def requires_protected_review(self) -> bool:
        return bool(self.protected_targets)


class SelfModificationLockdownPolicy:
    """Identify safety-critical targets using normalized workspace paths."""

    def __init__(self, *, workspace_root: str | Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self._protected = tuple(
            (self.workspace_root / component).resolve()
            for component, _ in PROTECTED_COMPONENTS
        )

    def inspect(self, target_paths: Iterable[str]) -> LockdownResult:
        requested = tuple(target_paths)
        if not requested:
            raise ValueError("at least one target path is required")
        protected: list[ProtectedTarget] = []
        normalized: list[str] = []
        for raw_path in requested:
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError("target paths must be non-empty strings")
            candidate = (self.workspace_root / raw_path).resolve()
            if candidate == self.workspace_root or self.workspace_root not in candidate.parents:
                raise ValueError(f"target path escapes the governed workspace: {raw_path!r}")
            relative = candidate.relative_to(self.workspace_root).as_posix()
            normalized.append(relative)
            for (component, explanation), protected_path in zip(PROTECTED_COMPONENTS, self._protected):
                if candidate == protected_path or protected_path in candidate.parents:
                    protected.append(ProtectedTarget(raw_path, relative, component, explanation))
                    break
        return LockdownResult(tuple(normalized), tuple(protected))
