"""Pure Part 7 contract helpers for deterministic UI validation."""

from __future__ import annotations

from typing import Any, Iterable, Mapping


def submission_ladder(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return an ordered ladder with downstream checks muted after failure."""
    result: list[dict[str, Any]] = []
    failed = False
    for index, source in enumerate(sorted(rows, key=lambda row: int(row.get("order", 0))), 1):
        row = dict(source)
        row["order"] = index
        if failed:
            row["result"] = "NOT_EVALUATED"
        elif str(row.get("result", "UNKNOWN")).upper() in {"FAILED", "FAIL"}:
            row["result"] = "FAILED"
            failed = True
        elif str(row.get("result", "UNKNOWN")).upper() in {"PASSED", "PASS"}:
            row["result"] = "PASSED"
        else:
            row["result"] = "NOT_EVALUATED"
        result.append(row)
    return result


def adaptive_shrink(*, remaining: int | str, reserve: int | str, safety_floor: int | str = "UNKNOWN") -> dict[str, Any]:
    """Describe conservative shrink behavior without claiming quota truth."""
    if not isinstance(remaining, int) or not isinstance(reserve, int):
        return {"state": "UNKNOWN", "action": "SHRINK TO ZERO NEW WORK", "reason": "Quota headers unavailable"}
    floor = safety_floor if isinstance(safety_floor, int) else 0
    available = max(0, remaining - floor)
    return {"state": "SHRINK" if reserve > available else "OK", "allowed": min(reserve, available), "available": available}


def tag_checklist_validation(tags: Iterable[str], rationale: str, *, minimum: int = 100) -> dict[str, Any]:
    required = {"dataset category selected", "universe selected", "delay selected", "human rationale entered"}
    present = {str(tag).strip() for tag in tags}
    missing = sorted(required - present)
    return {"valid": not missing and len(rationale.strip()) >= minimum, "missing": missing, "characters": len(rationale.strip()), "minimum": minimum}


def auth_controls(state: str) -> dict[str, Any]:
    required = str(state).upper() == "AUTH INTERACTION REQUIRED"
    return {"new_work_enabled": not required, "monitoring_enabled": True, "state": "AUTH INTERACTION REQUIRED" if required else str(state)}


def dataset_path_status(path: str | None, exists: bool) -> dict[str, Any]:
    if not path or not exists:
        return {"available": False, "message": "CATALOGUE NOT AVAILABLE — path not configured"}
    return {"available": True, "message": "CATALOGUE INDEX LOADED — fields load lazily", "path": path}
