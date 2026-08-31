"""§18's table as data: who may do what, and the rows where the answer is nobody (SEC-19, SEC-20).

§18 is prose in the spec and a set of scattered `raise` statements in the implementation — B3 refuses
to overturn a gate, B5 refuses to raise a sweep cap, `submission.py` has no `submit`. That is the
right place for each check, because a refusal next to the thing being refused is a refusal a reader
finds. What was missing is the *table*: a single list of every row §18 answers with "nobody", so
SEC-19's question — "does every one of them refuse for every caller, including an admin-shaped one"
— can be asked mechanically rather than by grepping eleven modules and trusting the grep.

So this module holds two things and executes none of them:

* :data:`AUTHORITY` — every row of §18, verbatim in its action wording, mapped to who may do it.
  :data:`NOBODY` is the subset, and :func:`require_authorized` refuses it **without looking at the
  caller**. That is the whole of SEC-19: the caller argument exists so the refusal can name who
  asked in its audit detail, and it is deliberately never branched on. An `if caller.is_admin`
  anywhere in this file would be the feature §18's closing note warns about, and it would look
  entirely reasonable in the diff that added it.
* :func:`require_audited` — the rows §18 grants *"with an audit row"*. Two of them — a second sweep
  round and a budget or policy change — and each is a real capability rather than a nobody row, which
  is why the check is the audit reference instead of a refusal. An override with no reference to the
  row that records it is an override that happened off the record, and SEC-20 is the test that a
  caller cannot skip the second half by passing an empty string.

The distinction the file is built around: a **nobody** row is a capability that does not exist, and
an **audited** row is one that exists and leaves a trace. Collapsing them in either direction is the
mistake — treating an audited row as nobody removes a human's ability to authorise a second sweep
round, and treating a nobody row as merely-audited turns "overturn a deterministic gate verdict"
into a form with a justification box.

Pure: no store, no clock. :func:`require_audited` takes the audit reference as a string because the
row it names is written by whichever ledger owns that state — `sweep_ledger` for a sweep round,
`decision_journal` for a Judge decision — and a second writer here would be a second copy of the
audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import AuthorizationDenied, OverrideNotAudited

__all__ = [
    "AUDITED",
    "AUTHORITY",
    "CONTROL_PLANE",
    "NOBODY",
    "Override",
    "authority_for",
    "is_nobody",
    "require_audited",
    "require_authorized",
]

#: The word §18 uses for a capability that does not exist. Matched as a substring of the "who"
#: column, so both "**nobody, ever**" and "**nobody** — no config path exists (§5.8)" are caught by
#: one rule rather than by an enumeration somebody has to keep in step with the table.
_NOBODY_MARKER = "nobody"

#: What the control plane does. Named because it is the answer to "then who?" — a refusal that says
#: only "not you" invites a second attempt through a different door.
CONTROL_PLANE = "the control plane"

#: §18's table, action by action, in the spec's own wording. The keys are the action column
#: lowercased; the values are the who column with its emphasis dropped, because a `**` in a details
#: string is markdown leaking into an audit row.
#:
#: Transcribed rather than derived. There is no machine-readable form of §18 to read, and a table
#: assembled from the modules that enforce it would agree with the implementation by construction —
#: which is exactly the agreement SEC-19 is supposed to be able to falsify.
AUTHORITY: dict[str, str] = {
    "run the council": CONTROL_PLANE,
    "read any council result": "any authenticated user; the AI",
    "change a seat's verdict after the fact": "nobody, ever - immutable",
    "re-run a council on the same packet": f"{CONTROL_PLANE}; produces a new result row",
    "evaluate a gate": CONTROL_PLANE,
    "overturn a deterministic gate verdict": "nobody, ever",
    "change a not_evaluated to a pass": "nobody, ever",
    "raise a sweep cap": "nobody - no config path exists (§5.8)",
    "authorise an additional sweep round": "a human, or the Judge, with an audit row",
    "sweep testperiod or a brainlabs date": "nobody, ever",
    "record a judge decision": "the Judge",
    "act on a judge decision": f"{CONTROL_PLANE} only",
    "cancel a job": f"{CONTROL_PLANE}. Not the Judge, not the Sentinel",
    "pause the queue": f"{CONTROL_PLANE}, on a FATAL finding",
    "free a leaked slot": f"{CONTROL_PLANE}, after a human looks. The Sentinel only reports",
    "resolve an unknown external state": "a human with evidence. Never B8, never a timer",
    "set a sentinel threshold": "a human, recorded in thresholds.py with its source",
    "bind an approval": "the named human whose identity is field one",
    "approve a candidate that changed after preview": "nobody - ApprovalInvalidated",
    "delete an approval": "nobody. A withdrawal is a new row",
    "mark the tag checklist complete": "the human who performed it",
    "submit an alpha to worldquant": (
        "nobody, from any code path in this system. A human, in the platform's own UI, "
        "having read the checklist"
    ),
    "originate a hypothesis": "a human, only (2.md:3499)",
    "propose a command": "the AI (inert), or a human",
    "execute a command": f"{CONTROL_PLANE}, after human confirmation",
    "promote a tool out of the denied set": "nobody - the set is a constant, asserted at import",
    "read .env or any credential file": "nobody, including every read tool and the AI",
    "write docs/ or rule_book/": "nobody in B8. Rules are read-only",
    "modify a frozen preregistration": "nobody",
    "modify an evidence packet": "nobody",
    "change a budget or a policy": "a human, through the control plane, with an audit row",
}

#: The rows where the answer is nobody. Derived from :data:`AUTHORITY` rather than listed, so a row
#: added to the table above joins this set without a second edit — the failure mode of two lists
#: being that the second one is the one nobody updates.
NOBODY: frozenset[str] = frozenset(
    action for action, who in AUTHORITY.items() if _NOBODY_MARKER in who.lower()
)

#: The rows performable only with an audit row. Derived the same way, from the phrase §18 uses. Two
#: rows: an additional sweep round and a budget or policy change. The first is granted to "a human,
#: **or the Judge**", which is why :class:`Override`'s `actor` is a name rather than a human's
#: identity — B3's Judge is an actor with a decision id, and §18 asks for the audit row either way.
AUDITED: frozenset[str] = frozenset(
    action for action, who in AUTHORITY.items() if "audit row" in who.lower()
)


@dataclass(frozen=True)
class Override:
    """One human override, with the audit reference that makes it reviewable (SEC-20).

    A value rather than a bare `None` return, so a caller that performed the check has something to
    put in the row it is about to write. `actor` and `audit_ref` are both required and both
    non-empty; `reason` is not, because a reason is prose a human wrote and an empty one is honest
    where a fabricated one would not be.
    """

    action: str
    actor: str
    audit_ref: str
    reason: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "action", str(self.action).strip().lower())
        object.__setattr__(self, "actor", str(self.actor).strip())
        object.__setattr__(self, "audit_ref", str(self.audit_ref).strip())
        object.__setattr__(self, "reason", str(self.reason).strip())

    @property
    def line(self) -> str:
        return f"{self.actor} authorised {self.action} (audit {self.audit_ref})"


def authority_for(action: str) -> str | None:
    """Who may do ``action``, or ``None`` if §18 does not name it.

    ``None`` rather than a default of "nobody". An action §18 never considered is a question for a
    human reading the spec, and answering it here would silently extend the table — either by
    granting something it never granted, or by refusing something it left to another part's own
    rules.
    """
    return AUTHORITY.get(str(action).strip().lower())


def is_nobody(action: str) -> bool:
    """Is ``action`` one of §18's nobody rows? Unknown actions are not (see :func:`authority_for`)."""
    return str(action).strip().lower() in NOBODY


def require_authorized(action: str, *, caller: str = "") -> str:
    """§18's answer for ``action``, or :class:`AuthorizationDenied` if the answer is nobody (SEC-19).

    ``caller`` is recorded and never consulted. That asymmetry is the requirement: SEC-19 asks that
    every nobody row refuse "for every caller, **including an admin-shaped one**", and the only
    implementation of that which cannot rot is one with no caller branch to rot. A test passing
    `caller="admin"`, `caller="root"` or `caller="control_plane"` gets the same refusal as a test
    passing nothing, because there is nothing here for a privileged name to reach.

    An action §18 does not name is refused too, with a different reason code. It is not a nobody row
    and it is not an allowance either — it is a question this table cannot answer, and returning
    "permitted" for it would make §18's coverage look total when a caller had just invented a row.
    """
    name = str(action).strip().lower()
    who = AUTHORITY.get(name)
    if who is None:
        raise AuthorizationDenied(
            "§18 does not name that action, and a table that answered anyway would be granting or "
            "refusing something the spec left to another part's rules",
            reason_code="AUTHORITY_UNKNOWN",
            action=name[:60],
            caller=str(caller)[:40] or "unstated",
            actions=len(AUTHORITY),
        )
    if name in NOBODY:
        raise AuthorizationDenied(
            f"nobody may {name}: {who}",
            reason_code="AUTHORIZATION_DENIED",
            action=name[:60],
            caller=str(caller)[:40] or "unstated",
        )
    return who


def require_audited(
    action: str,
    *,
    actor: str,
    audit_ref: str,
    reason: str = "",
) -> Override:
    """An override with its audit row, or :class:`OverrideNotAudited` (SEC-20).

    Three checks, in this order, because each one makes the next meaningful. The action has to be an
    audited row — a nobody row reaching here is refused by :func:`require_authorized` first, so an
    "override" of a gate verdict cannot acquire legitimacy by being given a justification. Then an
    actor, because §18's answer names one ("a human, or the Judge") and an unnamed actor is neither.
    Then the audit reference, which is the row itself: SEC-20's failing case is an override that was
    performed and whose only trace is that the state changed.

    The reference is a string this module does not resolve. Whether it names a `sw_sweep_round`
    authorisation, a `jd_decision_journal` entry or an outbox event is the caller's business, and a
    resolver here would need a store — which would make §18's table something that cannot be
    consulted without a database.
    """
    name = str(action).strip().lower()
    require_authorized(name, caller=str(actor))
    if name not in AUDITED:
        raise OverrideNotAudited(
            f"§18 does not describe {name} as an override: it is granted to "
            f"{AUTHORITY.get(name, 'nobody')}, and an audit row does not widen that",
            reason_code="OVERRIDE_NOT_APPLICABLE",
            action=name[:60],
            actor=str(actor)[:40] or "unstated",
        )
    if not str(actor).strip():
        raise OverrideNotAudited(
            "an override names the actor that performed it: §18 grants this row to a human or the "
            "Judge, and an unnamed one is a row nobody can be asked about",
            reason_code="OVERRIDE_ACTOR_MISSING",
            action=name[:60],
        )
    if not str(audit_ref).strip():
        raise OverrideNotAudited(
            "an override without its audit row is an override that happened off the record, which "
            "is the one thing §18 attaches to every row it grants a human",
            reason_code="OVERRIDE_NOT_AUDITED",
            action=name[:60],
            actor=str(actor)[:40],
        )
    return Override(action=name, actor=actor, audit_ref=audit_ref, reason=reason)
