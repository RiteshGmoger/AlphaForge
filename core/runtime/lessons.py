"""The lessons ledger's caller: an advisory seat that broke its own contract, on the record.

`core/lessons/` is a finished package — a WAL-mode SQLite ledger with append-only triggers, a
seven-member category enum, a `CHECK` constraint tying rows to those categories, and a recall path
that fences what it returns as untrusted text. Until this module it had **no production caller**: the
only thing importing it from outside itself was `tests/test_b4_hardening.py`. So the system had a
place to write down what a model got wrong and had never written anything down.

This module is that caller, and it is deliberately narrow.

**One category, because one is provable.** `LessonsLedger.record` refuses any row that does not
arrive with ``deterministic_evidence=True`` and ``disagreement_source='deterministic'`` — it returns
``None`` rather than raising, which is a design that expects most candidate lessons to be
unprovable. Of the seven categories, exactly one can be established here without interpreting
anything: ``SCHEMA``. `council_plan._opinion_from_model` already decides, by parsing, whether an
advisory seat answered in the declared shape; that parser is the deterministic witness, and its two
failure paths are the only faults this module records.

**What it will not record, and why that is the point.** An advisory seat that says ``SUPPORT`` about
a candidate a gate later fails has not made a mistake — it disagreed, and B8 §8's rule is to
preserve disagreement rather than average it into false certainty. Recording that as a mistake would
manufacture negative knowledge out of a legitimate difference of opinion, and would do it at scale,
because every `FAIL` would indict every seat that did not predict it. `OVERCONFIDENT`,
`UNGROUNDED`, `WRONG_VALUE`, `MISSED_CONSTRAINT` and `PLATFORM_RULE_VIOLATION` all need a reader to
judge a claim's content, and `NONDETERMINISM` needs the same input answered twice. None of those is
observable from one council run, so none of them is written here.

**Recording only, not recall.** `core.lessons.recall_untrusted` exists and would fence prior lessons
correctly, but what it returns is stored *model prose*, and putting it in a later seat's prompt
grows the injection surface and changes what every advisory seat sees. That is a research-affecting
change, not a wiring gap, so this module does not make it. The rows are here for a human and for a
later decision about model selection.

No credential, endpoint or key reaches a row. ``model_identity`` is `SeatOutcome.model_link`, which
`council_plan._model_link` already builds as ``provider:model`` with `base_url` deliberately left
out, and the excerpt of the model's own answer that lands in ``what_it_claimed`` comes from a
`SeatOutcome` that B8's scrubber has already been over.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "AGENT_VERSION",
    "NO_POSITION_PREFIX",
    "OFF_TABLE_INFIX",
    "SCHEMA_FINDING",
    "SEVERITY",
    "AdvisoryFault",
    "lessons_ledger",
    "prompt_config_version",
    "record_advisory_faults",
    "schema_fault",
]

#: The exact finding `council_plan._opinion_from_model` attaches when `json.loads` could not read
#: the answer at all. Matched as a value rather than by substring search over the reason, because
#: this string is a constant that module emits and a reason is prose a model contributed to.
SCHEMA_FINDING = "model answer was not parseable as JSON"

#: The prefix that module uses when the answer *was* a JSON object but named a verdict outside
#: `MODEL_VERDICTS` — the second and last shape failure. Both are ``UNDECIDED`` outcomes, so the
#: verdict alone cannot tell them from a seat that read the evidence and found it unsettled.
#:
#: This prefix alone is **not** sufficient, and that is the whole reason :func:`schema_fault` also
#: requires a named model. `council_plan.missing_input_worker` emits ``f"no position: {what}"`` for a
#: *deterministic* seat whose input was never computed — a novelty-less `devils_advocate` gets one —
#: and matching on the prefix by itself would file that as a model breaking its contract, with
#: ``model_identity`` empty because no model was ever asked.
NO_POSITION_PREFIX = "no position: "

#: The middle of `_opinion_from_model`'s off-table sentence, built from `MODEL_VERDICTS` at call
#: time rather than copied, so a fifth accepted verdict changes both places at once.
OFF_TABLE_INFIX = " is not one of "

#: Recorded as the offending agent's version. The seat's behaviour is a product of this repository's
#: prompt and adapter rather than of a release, so the honest value names the module that built the
#: seat instead of inventing a semantic version nothing increments.
AGENT_VERSION = "core.runtime.council_plan"

#: One severity, because the fault is one thing: the seat's answer could not be used. It is not a
#: scale, and a graded one here would be a judgement about how bad an unparseable answer is.
SEVERITY = "CONTRACT"

#: How much of the model's answer is quoted into ``what_it_claimed``. Long enough to recognise the
#: failure mode — a fenced block, prose, a truncated object — short enough that a ledger row stays a
#: row.
EXCERPT_CHARS = 300


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class AdvisoryFault:
    """One advisory seat's shape failure, with the witness that proved it.

    Separate from the ledger row so the decision "is this a fault" is testable without a database,
    and so a caller that has no ledger still gets the finding.
    """

    seat_name: str
    model_identity: str | None
    claimed: str
    truth: str
    witness: str

    def as_row(self, *, packet_hash: str | None, prompt_version: str | None) -> dict[str, Any]:
        """The keyword arguments `LessonsLedger.record` takes, and nothing else.

        ``provider`` is split off the front of ``provider:model`` rather than read from a chain: the
        chain is gone by the time a council result is being folded, and `model_link` is the one
        credential-free identity B8 publishes for the link that answered.
        """
        identity = self.model_identity or ""
        provider = identity.split(":", 1)[0] if ":" in identity else None
        return {
            "agent_name": self.seat_name,
            "agent_version": AGENT_VERSION,
            "model_identity": self.model_identity,
            "provider": provider or None,
            "evidence_packet_hash": packet_hash or None,
            "what_it_claimed": self.claimed,
            "what_was_true": self.truth,
            "who_caught_it": self.witness,
            "category": "SCHEMA",
            "severity": SEVERITY,
            "prompt_config_version": prompt_version,
        }


def prompt_config_version(seat_name: str, prompts: Mapping[str, str] | None = None) -> str | None:
    """A short digest of the system prompt this seat was given, or ``None`` if it has none.

    Recorded so a row read next month says which prompt produced the fault. A digest rather than the
    text because the ledger is not a prompt archive, and twelve hex characters because the value
    exists to group rows, not to be reversed. This hashes a prompt this repository wrote — there is
    no secret in it, and none is admitted anywhere near this function.

    Falls back to `_SHARED_RULES` exactly as `advisory_worker` does. Three of the seats have their
    own prompt and any other advisory seat is given the shared rules, so reporting ``None`` for one
    of those would say "no prompt" about a seat that had one.
    """
    from .council_plan import _SHARED_RULES, SEAT_SYSTEM_PROMPTS

    table = SEAT_SYSTEM_PROMPTS if prompts is None else prompts
    text = table.get(seat_name) or (_SHARED_RULES if prompts is None else None)
    if not text:
        return None
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:12]


def _off_table(reason: str) -> bool:
    """Whether this reason is `_opinion_from_model`'s "that verdict is not in the table" sentence.

    Reconstructed from `MODEL_VERDICTS` rather than pattern-matched loosely, so the check fails
    closed if that sentence is ever reworded: a missed row is a missed note, and a loose match files
    a deterministic seat's honest ``UNDECIDED`` as a model's contract breach.
    """
    if not reason.startswith(NO_POSITION_PREFIX):
        return False
    from .council_plan import MODEL_VERDICTS

    return f"{OFF_TABLE_INFIX}{', '.join(MODEL_VERDICTS)}" in reason


def schema_fault(outcome: Any) -> AdvisoryFault | None:
    """The fault this outcome proves, or ``None`` — which is the answer for almost every seat.

    Five conditions, all of them checks on this repository's own constants rather than on model
    prose:

    1. The seat is **advisory**. A binding seat holds no model (I1, enforced by
       `Seat.__post_init__`), so a schema fault there would be this repository's own bug and does not
       belong in a ledger of what a model got wrong.
    2. The status is ``COMPLETED``. A `FAILED` or `TIMEOUT` seat produced no answer to be
       ill-shaped, and `SeatOutcome.__post_init__` already required it to say why.
    3. The verdict is ``UNDECIDED``. Every shape failure lands there; nothing else does.
    4. **A model is named.** `model_link` is set by `_opinion_from_model` alone — every deterministic
       worker in `council_plan` leaves it ``None``, and `SeatOutcome.__post_init__` refuses a binding
       seat that sets it. This is the condition that separates a model that answered badly from a
       deterministic seat that had nothing to answer with, and without it
       `missing_input_worker`'s ``"no position: no novelty facts were assembled"`` would be filed as
       `devils_advocate`'s schema breach against a model that was never called.
    5. The witness is one of the parser's two, exactly. Without this an honest ``UNDECIDED`` — a seat
       that read the evidence and found it unsettled, which is the member's whole purpose — would be
       recorded as a contract breach.
    """
    if bool(getattr(outcome, "binding", False)):
        return None
    status = getattr(getattr(outcome, "status", None), "value", None)
    if status != "COMPLETED":
        return None
    verdict = getattr(getattr(outcome, "verdict", None), "value", None)
    if verdict != "UNDECIDED":
        return None
    model = str(getattr(outcome, "model_link", "") or "").strip()
    if not model:
        return None
    reason = str(getattr(outcome, "reason", "") or "")
    findings = tuple(str(item) for item in getattr(outcome, "findings", ()) or ())
    if SCHEMA_FINDING in findings:
        truth = "the seat's answer was not a JSON object; a verdict was never read from it"
    elif _off_table(reason):
        truth = "the seat named a verdict outside the declared table; nothing was coerced to it"
    else:
        return None
    return AdvisoryFault(
        seat_name=str(getattr(outcome, "seat_name", "") or "UNKNOWN"),
        model_identity=model,
        claimed=reason[:EXCERPT_CHARS] or "(no reason recorded)",
        truth=truth,
        witness="core.runtime.council_plan._opinion_from_model",
    )


def record_advisory_faults(
    ledger: Any,
    outcomes: Iterable[Any],
    *,
    packet_hash: str | None = None,
    prompts: Mapping[str, str] | None = None,
    clock: Callable[[], str] = _utc_now,
) -> tuple[AdvisoryFault, ...]:
    """Write one row per advisory seat that broke the shape contract; return what was written.

    A ``None`` ledger means the process was composed without one, and then this returns the faults
    it found and writes nothing — the caller is a council fold, and a run must not fail because a
    ledger of past mistakes was unavailable. A raised exception from `record` is also swallowed, for
    the same reason and no other: this function is a bystander to the research, and the one thing it
    must never do is turn a completed council into a lost one.

    ``deterministic_evidence=True`` is passed as a literal because it is true as a matter of code
    path — the witness is a parser in this repository — and `LessonsLedger.record` silently drops
    any row that arrives without it.
    """
    faults = tuple(fault for fault in (schema_fault(outcome) for outcome in outcomes) if fault)
    if not faults or ledger is None:
        return faults
    detected_at = clock()
    for fault in faults:
        row = fault.as_row(
            packet_hash=packet_hash,
            prompt_version=prompt_config_version(fault.seat_name, prompts),
        )
        try:
            ledger.record(
                deterministic_evidence=True,
                disagreement_source="deterministic",
                detected_at=detected_at,
                **row,
            )
        except Exception:  # noqa: BLE001 - a bystander never fails the run it is observing
            continue
    return faults


def lessons_ledger(path: Any) -> Any:
    """A `LessonsLedger` on an existing database file, or ``None`` if the package cannot be used.

    The governance database rather than an eighth file: these rows are governance — a mistake proved
    by deterministic evidence — and `LessonsLedger._migrate` is `CREATE TABLE IF NOT EXISTS` plus two
    triggers, so it composes into a file B5 already owns without touching a row of it. `RuntimePaths`
    is a written contract with seven names in it and a caller reading `governance` today would not
    find an eighth.

    Returns ``None`` on any failure to open. A composition root that could not build a ledger of past
    mistakes still has a system that can do research.
    """
    try:
        from ..lessons import LessonsLedger

        return LessonsLedger(path)
    except Exception:  # noqa: BLE001 - reported by absence, never by refusing to boot
        return None
