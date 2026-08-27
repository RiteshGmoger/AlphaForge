"""
memory_bank/research_notebook.py

Module 1.8 -- Research Notebook / Daily Journal Generator.

Responsibility: turn a session's worth of Trial Records into a
plain-language markdown journal entry -- what was tried, what was
found, what was decided -- readable without opening the database.

Must NOT do (per module spec):
  - Not a dashboard. 7.1 (Dashboard) and 7.3 (Daily/Weekly Digest) own
    aggregated/UI views across many sessions; this module only ever
    renders one session's worth of Trial Records to markdown text.
  - Doesn't answer follow-up questions -- that's Consultant Chat Mode
    (7.2)'s job. This module is write-only: records in, markdown out.

Inputs -> Outputs (per module spec): Trial Records for a session via
1.3 -> a markdown journal entry.

Schema note -- flagged for review: neither 1.1's real TrialRecord nor
1.3's real MemoryBankQueryAPI has a "session" concept anywhere (no
session_id field in Shared Contracts' Trial Record). "A session" is
therefore treated as *however the caller identifies it*, three ways:
  - a pre-fetched list of TrialRecord objects (render_journal_entry) --
    the caller already has them, however they got them;
  - a created_at time window via 1.3's query() (generate_session_journal)
    -- the closest thing 1.3 actually supports to a session concept;
  - an explicit list of trial_ids via 1.3's get_by_id()
    (generate_journal_for_trial_ids) -- for callers that track session
    membership some other way.
If the roadmap intends something more specific by "session" (e.g. a
dedicated session_id written by some other module), that's a decision
for a human, not something guessed here.

Package-integration note: this build was handed 1.3's real
query_api.py, fixtures.py, and test file, all self-consistent and
used as-is against the real interface below -- but the file uploaded
alongside them as 1.3's __init__.py is actually a different module's
package init (its own docstring says "This session built module 1.5
(Ingestion & Parsing)"). To stay safe against that mismatch, this
module imports directly from memory_bank.query_api rather than from
the memory_bank package root, and does not touch memory_bank/__init__.py
itself -- see the integration notes returned alongside this module.

Independent of 1.2 (write API) entirely -- this module only ever
reads, via 1.3.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Union

try:
    from memory_bank.query_api import MemoryBankQueryAPI
except ImportError:
    from .query_api import MemoryBankQueryAPI
try:
    from storage.trial_record_storage import TrialRecord
except ImportError:
    from ..storage.trial_record_storage import TrialRecord

_DateLike = Union[str, datetime]

_DECISION_LABELS = {
    "kept": "Kept",
    "rejected": "Rejected",
    "submitted": "Submitted",
    None: "Pending",
}
_DECISION_ORDER = ["Kept", "Rejected", "Submitted", "Pending"]


def render_journal_entry(
    records: Sequence[TrialRecord],
    *,
    session_label: Optional[str] = None,
) -> str:
    """Core renderer: an already-fetched batch of Trial Records -> one
    markdown journal entry. Pure and deterministic -- no I/O, no
    database, no LLM call. This is what the module's acceptance test
    (10 synthetic trials, every one appears once, no duplicates or
    omissions) exercises directly.

    Args:
        records: Trial Records belonging to one session, in any order
            (sorted by created_at internally for presentation).
        session_label: Heading label, e.g. "2026-01-15" or
            "Evening mining run". Defaults to the date portion of the
            earliest record's created_at, or is omitted entirely if
            there are no records and no label was given.

    Note on "every trial appears once": a trial's own section carries
    an `<!-- trial_id: ... -->` marker that appears exactly once per
    trial in `records`, regardless of session size. A trial_id can
    still show up a second time as plain text inside another trial's
    "Derived from" lineage line (parent_trial_ids) -- that's a
    deliberate cross-reference, not a duplicate entry, so completeness
    checks should key off the HTML-comment marker, not a raw substring
    count of the trial_id.
    """
    ordered = sorted(records, key=lambda r: r.created_at)
    label = session_label or (ordered[0].created_at[:10] if ordered else None)

    lines: List[str] = ["# Research Journal", ""]
    if label:
        lines.append(f"**Session:** {label}")

    if not ordered:
        lines.append("**Trials this session:** 0")
        lines.append("")
        lines.append("No trials recorded this session.")
        return "\n".join(lines).rstrip() + "\n"

    counts: dict = {}
    for r in ordered:
        key = _DECISION_LABELS.get(r.final_decision, r.final_decision or "Pending")
        counts[key] = counts.get(key, 0) + 1
    count_summary = ", ".join(
        f"{counts[lbl]} {lbl.lower()}" for lbl in _DECISION_ORDER if lbl in counts
    )

    lines.append(f"**Trials this session:** {len(ordered)} ({count_summary})")
    lines.append("")
    lines.append("---")
    lines.append("")

    for i, record in enumerate(ordered, start=1):
        lines.extend(_render_trial_section(i, record))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _render_trial_section(index: int, record: TrialRecord) -> List[str]:
    out: List[str] = []
    out.append(f"## {index}. `{record.expression_text}`")
    out.append(f"<!-- trial_id: {record.trial_id} -->")
    out.append(f"*ID: `{record.trial_id}`  \u00b7  Logged: {record.created_at}*")
    out.append("")

    if record.region or record.universe:
        out.append(f"- **Region / Universe:** {record.region or '—'} / {record.universe or '—'}")
    if record.hypothesis_text:
        out.append(f"- **Hypothesis:** {record.hypothesis_text}")
    if record.datasets_used or record.operators_used:
        ds = ", ".join(record.datasets_used) or "—"
        ops = ", ".join(record.operators_used) or "—"
        out.append(f"- **Datasets:** {ds} — **Operators:** {ops}")
    if record.metrics:
        metric_str = ", ".join(f"{k} {v}" for k, v in record.metrics.items())
        out.append(f"- **Metrics:** {metric_str}")
    if record.critic_verdict:
        verdict = record.critic_verdict.get("verdict", "—")
        reasoning = record.critic_verdict.get("reasoning", "")
        out.append(f"- **Critic:** {verdict}" + (f" — {reasoning}" if reasoning else ""))
    if record.defender_verdict:
        dv = record.defender_verdict
        parts = []
        if "probability_of_real" in dv:
            parts.append(f"probability-of-real {dv['probability_of_real']}")
        if "dsr" in dv:
            parts.append(f"DSR {dv['dsr']}")
        if "pbo" in dv:
            fold_note = f" ({dv['cscv_folds']} CSCV folds)" if "cscv_folds" in dv else ""
            parts.append(f"PBO {dv['pbo']}{fold_note}")
        reasoning = dv.get("reasoning", "")
        stat_str = ", ".join(parts) if parts else "recorded"
        out.append(f"- **Defender:** {stat_str}" + (f" — {reasoning}" if reasoning else ""))
    if record.parent_trial_ids:
        out.append(f"- **Derived from:** {', '.join(record.parent_trial_ids)}")

    outcome_label = _DECISION_LABELS.get(record.final_decision, record.final_decision or "Pending")
    out.append(f"- **Outcome:** {outcome_label}")
    out.append("")
    out.append(_narrative_sentence(record))
    return out


def _narrative_sentence(record: TrialRecord) -> str:
    """One plain-language sentence per trial, stitching together what
    was tried / found / decided -- the "no database required" part of
    the spec. Deliberately simple templating for V1; a future version
    could route this through the LLM router instead if richer prose is
    ever wanted, without changing this module's inputs/outputs."""
    where = f" in {record.region}/{record.universe}" if record.region and record.universe else ""
    tried = f"Tried `{record.expression_text}`{where}."

    if not record.critic_verdict and not record.defender_verdict:
        if record.final_decision == "rejected":
            found = "Rejected before reaching Critic or Defender — no verdicts recorded, consistent with a rule violation."
        else:
            found = "No Critic or Defender verdict recorded yet."
    else:
        bits = []
        if record.critic_verdict:
            bits.append(f"Critic returned {record.critic_verdict.get('verdict', 'a verdict')}")
        if record.defender_verdict:
            por = record.defender_verdict.get("probability_of_real")
            bits.append(
                f"Defender put probability-of-real at {por}" if por is not None else "Defender weighed in"
            )
        found = "; ".join(bits) + "."

    decision_label = _DECISION_LABELS.get(record.final_decision, record.final_decision or "pending")
    decided = f"Result: {decision_label.lower()}."

    return f"{tried} {found} {decided}"


def generate_session_journal(
    query_api: MemoryBankQueryAPI,
    session_start: _DateLike,
    session_end: _DateLike,
    *,
    session_label: Optional[str] = None,
) -> str:
    """The literal "via 1.3" path from the module spec: fetch a
    session's Trial Records through 1.3's real query surface (the
    closest thing it has to a session concept is a created_at window
    -- see the schema note at the top of this file) and render them.
    """
    records = query_api.query(created_after=session_start, created_before=session_end)
    return render_journal_entry(records, session_label=session_label)


def generate_journal_for_trial_ids(
    query_api: MemoryBankQueryAPI,
    trial_ids: Iterable[str],
    *,
    session_label: Optional[str] = None,
) -> str:
    """Alternative "via 1.3" path for callers that already know exactly
    which trial_ids belong to the session (e.g. a session tracker
    living outside this module's scope) rather than inferring it from
    a time window. Unknown ids are skipped, not errored on, since one
    stale id shouldn't take down the whole journal -- see integration
    notes for whether that's the right call.
    """
    records = [r for r in (query_api.get_by_id(tid) for tid in trial_ids) if r is not None]
    return render_journal_entry(records, session_label=session_label)


def save_journal_entry(content: str, path: Union[str, Path]) -> Path:
    """Small convenience: write a rendered journal entry to disk as a
    .md file, creating parent directories if needed. Optional --
    callers are equally free to use the returned string directly (e.g.
    handing it straight to 7.2/7.3) without ever touching disk."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p
