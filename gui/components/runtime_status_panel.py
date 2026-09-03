"""Runtime Status Panel

What the live installation says about itself: counts, waiting work, credential health and the
open items nobody has closed. Read-only by construction — there is no button here that acts,
because every action this data suggests is either a human command (`REAUTHORISE_FAMILY_BUDGET`,
`APPROVE_FINAL_SUBMISSION`) or something the controller does on its own.

Two absences are deliberate:

* **No key values, ever.** The rows come from `core.runtime.status`, which projects a named
  allow-list of columns; `sec_key_usage` holds a six-character fingerprint and no credential.
* **No fixture fallback.** A store with nothing in it renders zeros with a "no run yet" line.
  A *failed* composition renders the failure. Those are different sentences, and telling them
  apart is the reason this panel exists.
"""

import tkinter as tk
from tkinter import scrolledtext
from typing import Any, Callable, Optional

from ..theme import COLORS, FONTS, STYLES


class RuntimeStatusPanel:
    """One screen over a :class:`core.runtime.status.RuntimeStatus`."""

    def __init__(self, parent, status_provider: Optional[Callable[[], Any]] = None):
        """
        Args:
            parent: Parent widget
            status_provider: Returns a `RuntimeStatus`. Called on demand and on refresh, never
                on a timer: it opens three sqlite reads, and a panel that polls a database the
                controller is writing is a lock contention nobody asked for.
        """
        self.parent = parent
        self.status_provider = status_provider
        self.status: Any = None

        self.frame = tk.Frame(parent, **STYLES['frame'])
        self.frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self._create_widgets()
        self.refresh()

    def _create_widgets(self):
        header = tk.Frame(self.frame, bg=COLORS['bg_primary'])
        header.pack(fill=tk.X, padx=10, pady=(10, 4))

        tk.Label(
            header,
            text="⚙️ RUNTIME STATUS",
            font=FONTS['heading'],
            fg=COLORS['accent_cyan'],
            bg=COLORS['bg_primary'],
        ).pack(side=tk.LEFT)

        tk.Button(header, text="REFRESH", command=self.refresh, **STYLES['button']).pack(
            side=tk.RIGHT
        )

        self.headline = tk.Label(
            self.frame,
            text="reading…",
            font=FONTS['default'],
            fg=COLORS['text_primary'],
            bg=COLORS['bg_primary'],
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=1100,
        )
        self.headline.pack(fill=tk.X, padx=10, pady=(0, 6))

        self.report = scrolledtext.ScrolledText(
            self.frame,
            bg=COLORS['bg_secondary'],
            fg=COLORS['text_primary'],
            insertbackground=COLORS['accent_cyan'],
            font=FONTS['mono'],
            relief=tk.FLAT,
            wrap=tk.WORD,
            height=28,
        )
        self.report.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        self.report.configure(state=tk.DISABLED)

    def refresh(self):
        """Re-read the status, or say why it could not be read.

        A provider that raises is reported in the panel rather than to the log alone. This screen's
        one job is to distinguish "nothing has happened" from "something is broken", and an
        exception swallowed here would put it back in the first category.
        """
        if self.status_provider is None:
            self._render_lines(
                "NO PROVIDER — this panel was built without a runtime; nothing was read.",
                ["Start the app with live credentials to see runtime status."],
            )
            return
        try:
            self.status = self.status_provider()
        except Exception as failure:  # noqa: BLE001 - shown on screen, not hidden
            self.status = None
            self._render_lines(
                f"STATUS READ FAILED — {type(failure).__name__}: {failure}",
                ["The runtime status could not be read. Nothing above is a measurement."],
            )
            return
        self._render_lines(self.status.headline, self._lines(self.status))

    def _render_lines(self, headline: str, lines):
        self.headline.configure(
            text=headline,
            fg=COLORS['error'] if self._is_bad(headline) else COLORS['text_primary'],
        )
        self.report.configure(state=tk.NORMAL)
        self.report.delete('1.0', tk.END)
        self.report.insert(tk.END, "\n".join(lines) + "\n")
        self.report.configure(state=tk.DISABLED)

    @staticmethod
    def _is_bad(headline: str) -> bool:
        """Red for a fault only. `NO RUNTIME` is a mode, not a failure, and stays neutral."""
        return any(word in headline for word in ("FAILED", "NO PROVIDER"))

    @staticmethod
    def _lines(status: Any) -> list:
        """The status as text. Every section names its absence rather than omitting itself."""
        lines: list = [f"observed at {status.observed_at}", ""]

        lines.append("── ENTITIES ─────────────────────────────────────────────")
        lines.append(f"  programs            {status.programs}")
        lines.append(f"  active hypotheses   {status.active_hypotheses}")
        for word, count in sorted(status.hypothesis_states.items()):
            lines.append(f"      {word:<20} {count}")
        lines.append("")

        lines.append("── CANDIDATES ───────────────────────────────────────────")
        if not status.candidates:
            lines.append("  none — no run has produced an evidence packet in this store yet")
        for candidate_id, when in status.candidates[:20]:
            mark = "→" if candidate_id == status.candidate_id else " "
            lines.append(f"  {mark} {candidate_id:<40} last event {when or 'UNKNOWN'}")
        if len(status.candidates) > 20:
            lines.append(f"    … and {len(status.candidates) - 20} more")
        lines.append("")

        lines.append("── CREDENTIAL POOL (fingerprints only) ──────────────────")
        if not status.keys:
            lines.append("  no key has been observed; the pool is empty, not unhealthy")
        for row in status.keys:
            rest = row.get('cooldown_until') or ''
            why = row.get('cooldown_reason') or ''
            tail = f"  cooling until {rest} ({why})" if rest else ""
            lines.append(
                f"  {row.get('gateway', 'UNKNOWN')}/{row.get('model', 'UNKNOWN')}"
                f"  {row.get('fingerprint', '??????')}  {row.get('health', 'UNKNOWN')}"
                f"  in flight {row.get('in_flight', 'UNKNOWN')}"
                f"  rpm {row.get('rpm_used', 'UNKNOWN')}/{row.get('rpm_limit') or 'UNMEASURED'}"
                f"{tail}"
            )
        lines.append("")

        lines.append("── GATEWAY BACKOFF ─────────────────────────────────────")
        if not status.backoffs:
            lines.append("  none standing")
        for row in status.backoffs:
            lines.append(
                f"  {row.get('scope', 'UNKNOWN')}  attempt {row.get('attempt', '?')}"
                f"  retry after {row.get('retry_after', 'UNKNOWN')}"
                f"  ({row.get('reason') or 'no reason recorded'})"
            )
        lines.append("")

        lines.append("── WAITING FOR A HUMAN OR A RESTART ────────────────────")
        if not status.pending_actions:
            lines.append("  no decision is decided-and-unacted")
        for row in status.pending_actions:
            lines.append(
                f"  {row.get('journal_id', 'UNKNOWN')}  {row.get('decision', 'UNKNOWN')}"
                f"  on {row.get('target_kind', '?')} {row.get('target_id', '?')}"
                f"  decided {row.get('decided_at', 'UNKNOWN')}"
            )
        lines.append("")

        lines.append("── SENTINEL FINDINGS (worst first) ─────────────────────")
        if not status.open_findings:
            lines.append("  none open")
        for row in status.open_findings[:20]:
            lines.append(
                f"  {row.get('severity', 'UNKNOWN'):<9} {row.get('kind', 'UNKNOWN')}"
                f"  {row.get('target', 'UNKNOWN')}  {row.get('detail', '')}"
            )
        lines.append("")

        lines.append("── READ MODELS ─────────────────────────────────────────")
        if not status.stale_projections and not status.not_fresh:
            lines.append("  every projection is FRESH")
        for row in status.stale_projections:
            lines.append(
                f"  {row.get('aggregate_kind', '?')}/{row.get('aggregate_id', '?')}"
                f"  {row.get('state', 'UNKNOWN')}  {row.get('gap_detail') or ''}"
            )
        for key in status.not_fresh[:20]:
            lines.append(f"  fold reports not-fresh: {key}")
        lines.append("")

        if status.unhandled_job_kinds:
            lines.append("── JOB KINDS WITH NO HANDLER ───────────────────────────")
            lines.append("  declared by B4, implemented by nobody. Enqueueing one is refused,")
            lines.append("  which is the honest state — a stub would be a fabricated capability.")
            for kind in status.unhandled_job_kinds:
                lines.append(f"    {kind}")
            lines.append("")

        if status.open_human_items:
            lines.append("── OPEN, HUMAN-ONLY, NOT CLOSED BY A GREEN SUITE ───────")
            for item in status.open_human_items:
                lines.append(f"  • {item}")
            lines.append("")

        if status.read_errors:
            lines.append("── READS THAT FAILED ───────────────────────────────────")
            for problem in status.read_errors:
                lines.append(f"  ✗ {problem}")
            lines.append("")

        if status.not_composed:
            lines.append("── NO RUNTIME WAS COMPOSED ─────────────────────────────")
            lines.append(f"  {status.not_composed}")
            lines.append("  Nothing above was read from a live store, and nothing is broken —")
            lines.append("  there is simply no runtime behind this window.")
            lines.append("")

        if status.composition_error:
            lines.append("── PROVIDER COMPOSITION FAILED ─────────────────────────")
            lines.append(f"  {status.composition_error}")
            lines.append("  The board above is empty because composition failed, not because")
            lines.append("  the store is empty. Those are different states.")
            lines.append("")

        return lines
