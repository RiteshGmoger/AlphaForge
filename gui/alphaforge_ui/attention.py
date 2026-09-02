"""Provider-neutral aggregation of work that requires a human decision or intervention."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping


SEVERITY_ORDER = {"FATAL": 0, "SEVERE": 1, "ELEVATED": 2, "ROUTINE": 3}

#: The badge words attention rows actually arrive with, mapped onto the four words §2.4 ranks by.
#: The provider/failure branch below already made this choice for three of them -- `CRITICAL`,
#: `BLOCKED` and `FAILED` were read as the `SEVERE` tier and everything else as `ELEVATED` -- so
#: this table is that rule named once and applied to every branch. Without it the `attention_items`
#: branch passed `CRITICAL` straight through, `SEVERITY_ORDER.get` fell back to 3, and the most
#: severe row in the queue sorted *below* an `ELEVATED` one on the one screen whose whole job is
#: ranking. `UNKNOWN` maps to `ELEVATED` and not `ROUTINE`: an unread state is not a quiet one.
JUDGE_SEVERITY = {
    "FATAL": "FATAL", "SEVERE": "SEVERE", "ELEVATED": "ELEVATED", "ROUTINE": "ROUTINE",
    "BLOCKED": "SEVERE", "CRITICAL": "SEVERE", "FAILED": "SEVERE", "FAIL": "SEVERE",
    "DEGRADED": "ELEVATED", "WARNING": "ELEVATED", "UNKNOWN": "ELEVATED",
    "NOTICE": "ROUTINE", "INFO": "ROUTINE",
}

#: Where a finding's one-line description lives, by reader. `label` before `category` because the
#: fixture rows put the sentence in `label` and a heading in `category`, while the live
#: compatibility rows put the finding in `label` and a *source word* in `category` -- reading
#: `category` first would title half the queue "hypothesis". No credential field appears here or in
#: `_ENTITY_FIELDS`: provider rows carry a key fingerprint, and I7 keeps it off every surface.
_TITLE_FIELDS = ("title", "label", "summary", "current_error", "failure_type", "reason", "category", "gateway")

#: Where the thing to select lives. §6 row 6 is "jumps to the correct route *with the entity
#: selected*", and both providers name it `target`, `entity` or `failure_id` rather than
#: `entity_id` -- so reading `entity_id` alone left every row in the queue unselectable.
_ENTITY_FIELDS = ("entity_id", "hypothesis_id", "target", "entity", "failure_id", "gateway")


@dataclass(frozen=True)
class AttentionItem:
    severity: str
    source: str
    title: str
    route: str
    entity_id: str = ""
    state: str = "UNKNOWN"


def _rows(value: Any) -> Iterable[Mapping[str, Any]]:
    return value if isinstance(value, (list, tuple)) else ()


def _word(row: Mapping[str, Any], fields: tuple[str, ...], default: str = "") -> str:
    """The first field of `fields` this row fills, or `default`."""
    for field_name in fields:
        value = row.get(field_name)
        if value:
            return str(value)
    return default


def _judge(word: Any) -> str:
    return JUDGE_SEVERITY.get(str(word).upper(), "ELEVATED")


def _append(rows: list[AttentionItem], seen: set[Any], item: AttentionItem, row: Mapping[str, Any]) -> None:
    """Append unless this finding is already in the queue under some other reader's name.

    Two identities, because a duplicate arrives two ways. A row's own `deduplication_key` catches
    the *same list* read twice by two readers -- `control_tower().attention_items` and the
    compatibility `attention()` method are one list in both providers, and the two readers label its
    source differently, so an identity built from the source cannot see it. The source/entity/title
    identity catches an item that has already been through this function and come back as a
    compatibility row, which is what happens when the shell aggregates over a live adapter whose own
    `attention()` aggregated first; those rows carry no `deduplication_key` to match on.
    """
    identities: list[Any] = [("ROW", item.source, item.entity_id, item.title)]
    key = str(row.get("deduplication_key") or "")
    if key:
        identities.append(("KEY", key))
    if any(identity in seen for identity in identities):
        return
    seen.update(identities)
    rows.append(item)


def aggregate_attention(provider: Any) -> tuple[AttentionItem, ...]:
    """Collect attention from real DTO methods or the fixture compatibility method."""
    rows: list[AttentionItem] = []
    seen: set[Any] = set()
    try:
        tower = provider.control_tower()
        for item in _rows(getattr(tower, "attention_items", ())):
            _append(rows, seen, AttentionItem(
                severity=_judge(item.get("severity", "ELEVATED")),
                source="hypothesis",
                title=_word(item, _TITLE_FIELDS, str(item.get("state") or "Review required")),
                route=str(item.get("navigation_target") or "hypothesis_workspaces"),
                entity_id=_word(item, _ENTITY_FIELDS),
                state=str(item.get("state") or "UNKNOWN"),
            ), item)
    except Exception:
        pass

    compatibility = getattr(provider, "attention", None)
    if callable(compatibility):
        try:
            for item in _rows(compatibility()):
                _append(rows, seen, AttentionItem(
                    severity=_judge(item.get("severity", "ELEVATED")),
                    source=str(item.get("source") or "control-plane"),
                    title=_word(item, _TITLE_FIELDS, "Review required"),
                    route=str(item.get("navigation_target") or "control_tower"),
                    entity_id=_word(item, _ENTITY_FIELDS),
                    state=str(item.get("state") or "UNKNOWN"),
                ), item)
        except Exception:
            pass

    probes = (
        ("council", "model_council", "council"),
        ("submission_board", "submission_board", "submission"),
        ("provider_health", "provider_health", "provider"),
        ("failure_intelligence", "failure_intelligence", "failure"),
    )
    for method_name, route, source in probes:
        method = getattr(provider, method_name, None)
        if not callable(method):
            continue
        try:
            dto = method()
        except Exception:
            continue
        if method_name == "council" and getattr(dto, "human_review_required", False):
            _append(rows, seen, AttentionItem("ELEVATED", source, "Council review required", route, state="REVIEW"), {})
        if method_name == "submission_board" and not getattr(dto, "approval_binding", None):
            _append(rows, seen, AttentionItem("ROUTINE", source, "Submission candidate awaits human approval", route, state="PENDING"), {})
        for item in _rows(getattr(dto, "failures", ()) or getattr(dto, "providers", ())):
            state = str(item.get("state") or item.get("severity") or "UNKNOWN").upper()
            if state in {"HEALTHY", "LIVE", "PASS", "COMPLETE"}:
                continue
            _append(rows, seen, AttentionItem(
                _judge(state), source, _word(item, _TITLE_FIELDS, state), route,
                _word(item, _ENTITY_FIELDS), state,
            ), item)

    return tuple(sorted(rows, key=lambda item: (SEVERITY_ORDER.get(item.severity, 3), item.source, item.title)))


__all__ = ["JUDGE_SEVERITY", "AttentionItem", "SEVERITY_ORDER", "aggregate_attention"]
