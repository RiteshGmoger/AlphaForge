"""§9.6's `bind_approval` and `validate_approval`: seven fields, one hash, and no signature.

An approval is the only object in B8 that carries a human's authority, and §18's authorisation
table says who may create one in a single line: "the named human whose identity is field one".
Everything in this module follows from that plus §10.3's rule that "approving a candidate must
not approve future mutations of it".

- **Seven fields or nothing** (F-24). `bind_approval` resolves all seven from what it is given
  and raises `ApprovalIncomplete` naming the blanks — construction of `Approval` does it too, so
  a half-bound approval never exists to be passed anywhere. Six fields is not an approval
  awaiting a seventh.
- **A machine may not sign** (I4, §18). `refuse_a_machine_approving` matches `user_identity`
  against B7's `SYSTEM_ACTORS`, the same tuple `sb_approval`'s `CHECK` is built from, imported
  rather than retyped. An approval this layer accepts is therefore never one the database will
  reject — and the reverse, which matters more: `claude` cannot approve a submission.
- **Revalidation names the field that moved** (§10.3, E-35, F-23). `validate_approval` raises
  `ApprovalInvalidated` carrying the field, its approved value and its current one, because
  "this approval is invalid" is unactionable while "rule_version changed from 2026.08.1 to
  2026.08.2" tells a human exactly what to re-read. `revalidate` is the same comparison
  returning a `BindingCheck` for a board to render; the raising form is for a caller about to
  act.
- **An unreadable current value is not a match.** A `None` for the current `configuration_hash`
  makes the check invalid and lands in `BindingCheck.unreadable`. Revalidation that treated
  "could not compute" as "unchanged" would pass hardest exactly when the system knows least.
- **A withdrawal is a new row** (§7.2, §18: "delete an approval — nobody"). `withdraw_approval`
  produces a second `Approval` with `kind="WITHDRAWAL"` and `supersedes_hash` set to the hash it
  withdraws, and it requires a distinct `approved_at`: seven identical values hash to the same
  primary key, so the store would refuse the collision and the refusal would look like a bug.

There is no `submit`, no `approve_and_submit`, and no function here that takes a network client.
§9.6: "There is no `submit()` in B8. Not disabled, not gated, not behind a flag. Absent."

Nothing is named `signature`. §6.5 is explicit that the hash **binds; it does not authenticate**,
and calling it a signature in a UI would be a security lie — anyone who can write the row can
write the hash.

Pure: no clock, no store, no provider, no randomness. `approved_at` and every current value
arrive as arguments; `submission_ledger` is the module that writes.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..b8_hash import stored_hash
from .contracts import APPROVAL_FIELD_ORDER, Approval, BindingCheck
from .errors import ApprovalIncomplete, ApprovalInvalidated, ApprovalNotHuman

__all__ = [
    "APPROVAL_CITATION",
    "INVALIDATING_FIELDS",
    "bind_approval",
    "current_fields",
    "refuse_a_machine_approving",
    "revalidate",
    "validate_approval",
    "withdraw_approval",
]

#: §6.5 is the seven fields and the hash; §10.3 is the revalidation rule; §18 row 1 is who may.
APPROVAL_CITATION = "B8.md:§6.5 (seven fields, binds not authenticates); §10.3; §18"

#: The three fields §10.3 names as invalidating a prior binding when they move. The other four
#: are checked too — a changed `evidence_packet_hash` means the packet was rebuilt — but these
#: three are the ones E-35 and F-23 quote, so a message about them says which rule applied.
INVALIDATING_FIELDS: tuple[str, ...] = (
    "expression_hash",
    "configuration_hash",
    "rule_version",
)


def refuse_a_machine_approving(user_identity: str) -> None:
    """I4's most consequential instance: a machine may not approve a submission.

    Matched against B7's `SYSTEM_ACTORS`, imported lazily and from the store module the
    `sb_approval` `CHECK` is generated from. Read rather than retyped (U-5), because a second
    copy of that tuple would drift and the drift would show up as an approval the application
    accepted and the database rejected — or worse, the other way round.
    """
    from ..simulation.sim_store import SYSTEM_ACTORS

    name = str(user_identity or "").strip()
    if not name:
        raise ApprovalIncomplete(
            "an approval's first field is the identity of the human making it; this one is blank",
            reason_code="APPROVAL_INCOMPLETE",
            missing="user_identity",
        )
    if name.lower() in set(SYSTEM_ACTORS):
        raise ApprovalNotHuman(
            f"{name!r} is one of B7's SYSTEM_ACTORS, so it names a machine; §18 says an approval "
            "is made by the named human whose identity is field one, and sb_approval's CHECK "
            "refuses this row too (I4)",
            reason_code="APPROVAL_NOT_HUMAN",
            user_identity=name,
        )


def bind_approval(
    user_identity: str,
    candidate_id: str,
    *,
    expression_hash: str | None = None,
    configuration_hash: str | None = None,
    rule_version: str | None = None,
    evidence_packet_hash: str | None = None,
    approved_at: str | None = None,
    source: Mapping[str, Any] | Any = None,
    reasons: tuple[str, ...] = (),
) -> Approval:
    """§9.6's `bind_approval(user_identity, candidate_id) -> Approval`. All seven or nothing.

    The five fields beyond the two positionals may be passed directly or read off ``source`` —
    a `BoardView`, a stored row, or anything carrying the names. Reading them from the board a
    human just looked at is the point: an approval assembled from different values than the ones
    on screen would bind to something nobody reviewed.

    ``approved_at`` is required in substance even though its keyword has a `None` default: it is
    the human's clock, this module has none, and a timestamp invented here would be the system
    recording when it *thinks* someone approved. Its absence raises `ApprovalIncomplete` naming
    it, like any other missing field.
    """
    refuse_a_machine_approving(user_identity)
    resolved = {
        "user_identity": str(user_identity or "").strip(),
        "candidate_id": str(candidate_id or "").strip(),
        "expression_hash": _pick(expression_hash, source, "expression_hash"),
        "configuration_hash": _pick(configuration_hash, source, "configuration_hash"),
        "rule_version": _pick(rule_version, source, "rule_version"),
        "evidence_packet_hash": _pick(evidence_packet_hash, source, "evidence_packet_hash"),
        "approved_at": _pick(approved_at, source, "approved_at"),
    }
    for name in ("expression_hash", "configuration_hash", "evidence_packet_hash"):
        if resolved[name]:
            resolved[name] = stored_hash(resolved[name])
    missing = tuple(name for name in APPROVAL_FIELD_ORDER if not resolved[name])
    if missing:
        raise ApprovalIncomplete(
            "there is no partial approval; §6.5's seven fields are all required and "
            f"{', '.join(missing)} " + ("is" if len(missing) == 1 else "are")
            + " missing from what bind_approval was given",
            reason_code="APPROVAL_INCOMPLETE",
            missing=",".join(missing),
            candidate_id=resolved["candidate_id"] or "(blank)",
        )
    return Approval(
        **resolved,
        reasons=reasons + (
            f"bound by {resolved['user_identity']} at {resolved['approved_at']} over §6.5's "
            "seven fields; the hash binds the approval to this expression, configuration, rule "
            "version and evidence packet — it does not authenticate anyone",
        ),
    )


def current_fields(source: Mapping[str, Any] | Any) -> dict[str, str | None]:
    """The four revalidatable fields as they are *now*, `None` where unreadable.

    `user_identity`, `candidate_id` and `approved_at` are facts about the act of approving and
    cannot change without the approval being a different approval, so they are not read here.
    A field this cannot read comes back `None` rather than as an empty string, because "" would
    compare unequal and be reported as a change when what happened was a failure to look.
    """
    names = ("expression_hash", "configuration_hash", "rule_version", "evidence_packet_hash")
    current: dict[str, str | None] = {}
    for name in names:
        value = _read(source, name)
        current[name] = None if value is None or not str(value).strip() else str(value).strip()
    return current


def revalidate(
    approval: Approval,
    current: Mapping[str, Any] | Any = None,
    *,
    withdrawn: bool = False,
) -> BindingCheck:
    """§10.3's check as a value: what moved, what could not be read, and whether it still binds.

    ``current`` is a mapping or an object carrying the current values; `current_fields` reads it.
    A field absent from it is *unreadable*, not unchanged — the distinction is the whole reason
    `BindingCheck` has two tuples.

    ``withdrawn`` is passed by the caller that read `sb_approval` and found a `WITHDRAWAL` row
    superseding this one. It is not derived here because it is a fact about stored rows and this
    module does not read a store.
    """
    now = current_fields(current)
    approved = approval.fields
    changed: list[tuple[str, str | None, str | None]] = []
    unreadable: list[str] = []
    for name in APPROVAL_FIELD_ORDER:
        if name not in now:
            continue
        value = now[name]
        if value is None:
            unreadable.append(name)
            continue
        if value != approved[name]:
            changed.append((name, approved[name], value))

    reasons: list[str] = []
    if withdrawn:
        reasons.append(
            "a WITHDRAWAL row supersedes this approval (§7.2); the withdrawal is a new row and "
            "the approval it withdraws is still there"
        )
    for name, was, now_value in changed:
        rule = " (§10.3: approving a candidate must not approve future mutations of it)" \
            if name in INVALIDATING_FIELDS else ""
        reasons.append(f"{name} changed from {was} to {now_value}{rule}")
    for name in unreadable:
        reasons.append(
            f"{name} could not be read now, so this check cannot say it is unchanged; an "
            "unreadable value is not a match"
        )
    if not changed and not unreadable and not withdrawn:
        reasons.append(
            "all four revalidatable fields match the values approved; the binding holds"
        )
    return BindingCheck(
        approval_hash=approval.approval_hash,
        valid=not changed and not unreadable and not withdrawn,
        changed=tuple(changed),
        unreadable=tuple(unreadable),
        reasons=tuple(reasons),
        withdrawn=bool(withdrawn),
    )


def validate_approval(
    approval: Approval,
    current: Mapping[str, Any] | Any = None,
    *,
    withdrawn: bool = False,
) -> None:
    """§9.6's `validate_approval(approval) -> None`. Raises, or returns nothing at all.

    `None` on success is the signature §9.6 publishes, and it is right: there is no degree of
    validity to report to a caller about to act on one. A caller that wants the detail for a
    screen calls `revalidate` and renders the `BindingCheck`.

    The raise names the first changed field in `APPROVAL_FIELD_ORDER` (F-23) and carries the rest
    in `details`, so a log line is actionable without the caller unpacking anything.
    """
    check = revalidate(approval, current, withdrawn=withdrawn)
    if check.valid:
        return
    if check.withdrawn:
        raise ApprovalInvalidated(
            "this approval was withdrawn; §7.2 records a withdrawal as a new row rather than an "
            "erasure, and the withdrawn approval does not bind",
            reason_code="APPROVAL_INVALIDATED",
            approval_hash=check.approval_hash,
            candidate_id=str(approval.candidate_id),
            withdrawn="true",
        )
    if check.unreadable:
        raise ApprovalInvalidated(
            "an approval cannot be revalidated against values that could not be read; "
            + ", ".join(check.unreadable)
            + (" is" if len(check.unreadable) == 1 else " are")
            + " unreadable now, and an unreadable value is not a match",
            reason_code="APPROVAL_INVALIDATED",
            approval_hash=check.approval_hash,
            candidate_id=str(approval.candidate_id),
            unreadable=",".join(check.unreadable),
        )
    first = check.first_changed or check.changed_fields[0]
    was, now_value = next(
        (was, now_value) for name, was, now_value in check.changed if name == first
    )
    raise ApprovalInvalidated(
        f"{first} changed from {was} to {now_value} after this candidate was approved; §10.3 "
        "says approving a candidate must not approve future mutations of it, so the prior "
        "binding is invalid and a human has to look again",
        reason_code="APPROVAL_INVALIDATED",
        approval_hash=check.approval_hash,
        candidate_id=str(approval.candidate_id),
        field=first,
        approved_value=str(was),
        current_value=str(now_value),
        changed=",".join(check.changed_fields),
    )


def withdraw_approval(
    approval: Approval, *, user_identity: str | None = None, withdrawn_at: str
) -> Approval:
    """§7.2's withdrawal: a new row that supersedes, never a deletion.

    §18 says who may delete an approval — nobody. So this returns a second `Approval` with
    `kind="WITHDRAWAL"` and `supersedes_hash` set to the original's hash, and the original stays
    exactly where it was.

    ``withdrawn_at`` must differ from the approval's `approved_at`. Seven identical values hash
    to the same primary key, so an identical-timestamp withdrawal would collide with the row it
    withdraws; the store refuses it, and refusing here names the reason instead.

    ``user_identity`` defaults to the approval's own — the usual case is a person withdrawing
    their own approval — and is checked against `SYSTEM_ACTORS` either way, because a machine
    unbinding a human's authority is the same violation as a machine binding it.
    """
    who = str(user_identity or approval.user_identity).strip()
    refuse_a_machine_approving(who)
    when = str(withdrawn_at or "").strip()
    if not when:
        raise ApprovalIncomplete(
            "a withdrawal is a row of §6.5's seven fields like any other, and approved_at is "
            "blank",
            reason_code="APPROVAL_INCOMPLETE",
            missing="approved_at",
            candidate_id=str(approval.candidate_id),
        )
    if when == str(approval.approved_at):
        raise ApprovalIncomplete(
            "a withdrawal must differ from the approval it withdraws in at least approved_at; "
            f"both say {when}, and seven identical values hash to the same primary key",
            reason_code="APPROVAL_INCOMPLETE",
            missing="approved_at",
            candidate_id=str(approval.candidate_id),
            approval_hash=approval.approval_hash,
        )
    return Approval(
        user_identity=who,
        candidate_id=approval.candidate_id,
        expression_hash=approval.expression_hash,
        configuration_hash=approval.configuration_hash,
        rule_version=approval.rule_version,
        evidence_packet_hash=approval.evidence_packet_hash,
        approved_at=when,
        kind="WITHDRAWAL",
        supersedes_hash=approval.approval_hash,
        reasons=(
            f"withdrawn by {who} at {when}, superseding {approval.approval_hash}; §7.2 records "
            "this as a new row because §18 says nobody may delete an approval",
        ),
    )


def _read(source: Any, name: str) -> Any:
    """One value off a mapping or an object. `None` when absent, which means unreadable."""
    if source is None:
        return None
    if isinstance(source, Mapping):
        return source.get(name)
    return getattr(source, name, None)


def _pick(explicit: Any, source: Any, name: str) -> str:
    """An explicit argument, else the same name off ``source``, else `""`.

    `""` rather than `None` so the missing-field check has one shape to test, and so a
    whitespace-only value and an absent one produce the same refusal — both are a field nobody
    filled in.
    """
    value = explicit if explicit is not None else _read(source, name)
    return "" if value is None else str(value).strip()
