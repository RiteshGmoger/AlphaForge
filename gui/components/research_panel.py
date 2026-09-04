"""START RESEARCH: the GUI's one control that begins an automated run.

Deliberately a new tab rather than a screen inside `alphaforge_ui`. Starting research is
automation; approving a submission is not, and `APPROVE_FINAL_SUBMISSION` is inert by design
(B8.md §11.3). A start button placed among the approval screens would sit exactly where a human
expects the irreversible control to be, and the two must never be reachable by the same muscle
memory. Nothing in `alphaforge_ui/` is touched by this module, and there is no submit button in it.

The split in this file is the whole design: `ResearchRun` holds every decision and touches no
widget, `ResearchPanel` holds every widget and makes no decision. That is not tidiness — Tk is not
thread-safe, a run takes minutes, and the run therefore happens on a worker thread. Anything the
worker touches must be safe to touch off the main thread, so the worker touches only `ResearchRun`
and hands results back through a `schedule` callable the panel binds to `root.after`.

`ResearchRun` calls `core.runtime.run` — the same function `python3 -m core.runtime` and
`tests/test_runtime_integration` call. One orchestration path, three entry points.
"""

from __future__ import annotations

import threading
import tkinter as tk
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from tkinter import scrolledtext
from typing import Any, Callable, Mapping

from ..theme import COLORS, FONTS, STYLES

IDLE = "IDLE"
RUNNING = "RUNNING"
FINISHED = "FINISHED"
REFUSED = "REFUSED"
CANCELLING = "CANCELLING"

#: How many event names the panel keeps. A run emits one per stage per round and a human reads the
#: last few; an unbounded list would grow for as long as the window is open.
EVENT_LIMIT = 400

#: `STYLES["label"]` on this panel's background. Merged rather than passed alongside a `bg=`
#: keyword: `STYLES["label"]` already carries one, and `tk.Label(**STYLES["label"], bg=…)` is a
#: duplicate-keyword `TypeError` at construction time — which no import check catches.
PANEL_LABEL = {**STYLES["label"], "bg": COLORS["bg_panel"]}

__all__ = [
    "CANCELLING",
    "EVENT_LIMIT",
    "FINISHED",
    "IDLE",
    "REFUSED",
    "RUNNING",
    "ResearchPanel",
    "ResearchRun",
    "RunFields",
]


@dataclass(frozen=True)
class RunFields:
    """What the form collected, before anything has been validated.

    A plain record of typed strings, kept separate from `ResearchInput` so the panel can be tested
    without a runtime and so a refusal names the field a human typed rather than a constructor
    argument three frames down.
    """

    hypothesis: str = ""
    author: str = ""
    expression: str = ""
    region: str = ""
    universe: str = ""
    rationale: str = ""
    max_rounds: str = ""
    max_variants: str = ""
    trial_budget: str = ""
    #: An existing `ResearchProgram` to charge this run to. Blank writes a new one, which is what
    #: every run did before this field existed — and since the program trial ceiling is the only
    #: bound that spans families, a blank here means a re-test of one hypothesis starts again at a
    #: full ceiling. Not validated as an identifier: `admit` writes the program when the name is
    #: unknown, so a typo is a new pool rather than an error, and the run reports which it was.
    program_id: str = ""
    use_models: bool = False
    #: Load the empirical decay prior for `family_historian`, a **binding** seat. Off by default
    #: and the checkbox says why: it lowers every candidate's selection-adjusted Sharpe using a
    #: within-sample proxy, so it can cost a grade, and `core.runtime.calibration` argues that a
    #: choice like that belongs to the account owner rather than to a default.
    empirical_decay: bool = False

    def problems(self) -> tuple[str, ...]:
        """Every reason this form cannot start a run, in the order to fix them.

        All of them, not the first: a human who fixes one field and presses start again to find
        the next has been made to do the checking that this method exists to do once.

        **An expression is not one of them any more.** It used to be, on the grounds that B4 declares
        `WRITE_TEMPLATES` and nothing implemented it — true when written, false since
        `core/runtime/proposer.py` landed. `controller.run` pins the platform's field catalogue and
        composes an expression from names that catalogue lists, so a hypothesis, an author and a
        region are the whole form. What replaced it is the region check: `controller.region_defaults`
        derives a universe and a neutralization from a region because `core/region_config.py`
        publishes both, and derives a region from nothing — so that is the one field whose absence
        this method can still name before a run starts.
        """
        found: list[str] = []
        if not self.hypothesis.strip():
            found.append("a hypothesis is required; a run has to be a test of something")
        if not self.author.strip():
            found.append(
                "a named human author is required to freeze the preregistration (I4);"
                " an agent: or bot: prefix is refused"
            )
        if not self.region.strip():
            found.append(
                "a region is required: core/region_config.py publishes a default universe and"
                " neutralization for each of the six regions, so those two are derived, but a"
                " region is derivable from nothing and no default may be guessed for it"
            )
        for name, text in (
            ("max rounds", self.max_rounds),
            ("max variants", self.max_variants),
            ("trial budget", self.trial_budget),
        ):
            if text.strip() and not _positive_int(text):
                found.append(f"{name} must be a positive whole number, not {text.strip()!r}")
        return tuple(found)


def _positive_int(text: str) -> int | None:
    try:
        value = int(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if value >= 1 else None


class ResearchRun:
    """One run, on one worker thread, reporting through one `schedule` callable.

    Holds no widget and imports no Tk. `schedule(fn)` is the only way anything reaches the main
    thread, and the panel binds it to ``root.after(0, fn)``; a test binds it to a list and gets the
    same sequence of updates without a display.

    Everything the run needs is built *inside* the thread, `boot` included. SQLite connections are
    thread-affine by default, so a runtime composed on the main thread and used on the worker is a
    `ProgrammingError` waiting for the first query — and it would surface as a failed run rather
    than as the wiring mistake it is.
    """

    def __init__(
        self,
        *,
        schedule: Callable[[Callable[[], None]], None],
        root_path: Path | None = None,
        session: Any = None,
        runner: Callable[..., Any] | None = None,
        booter: Callable[..., Any] | None = None,
    ) -> None:
        self.schedule = schedule
        self.root_path = root_path
        #: The window's own authenticated WorldQuant session, or `None`. Held rather than
        #: re-authenticated: `platform.resolve_session(session=…)` documents why — a second login
        #: spends a request against the same account for a session this process already has, and
        #: how many concurrent sessions WorldQuant tolerates is undocumented, so finding out would
        #: be platform-limit probing. Shared across threads deliberately and safely: the runtime
        #: only calls `get`/`post`/`request` on it (`Quartermaster` holds it and mutates nothing),
        #: `requests`' connection pool and cookie jar are both lock-protected, and the
        #: generation-one miner on the WORKFLOW tab already uses this same object from its own
        #: worker threads.
        self.session = session
        #: Injected so a test can drive the state machine without a database. Production leaves
        #: both `None` and the real `core.runtime` functions are imported at start time.
        self._runner = runner
        self._booter = booter
        self.state = IDLE
        self.problems: tuple[str, ...] = ()
        self.events: deque[str] = deque(maxlen=EVENT_LIMIT)
        self.event_count = 0
        self.result: Any = None
        self.error: str = ""
        self.link_note: str = ""
        #: `calibration_note` for the prior this run's family historian actually held. Recorded
        #: whichever way the checkbox went, because the seat is binding: a reviewer reading an
        #: adjusted Sharpe cannot tell a family-size penalty from that penalty times an empirical
        #: proxy, and the two produce different grades from the same candidate.
        self.calibration_note: str = ""
        #: Whether this run's expression was typed by the human or composed from the platform's own
        #: field list, in a sentence. Provenance rather than a detail: a reviewer reading a candidate
        #: has to know whether the thing being tested is the researcher's own formula or one the
        #: proposer assembled from what the catalogue happened to list.
        self.plan_note: str = ""
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # -- the state machine, as a caller sees it --------------------------------------------
    @property
    def live(self) -> bool:
        return self.state in (RUNNING, CANCELLING)

    def start(self, fields: RunFields, *, on_change: Callable[[], None] | None = None) -> bool:
        """Begin a run, or record why not. Returns whether a thread was actually started.

        Refuses while one is live. A second concurrent run would reserve against the same family
        budget from two threads, and B5's reservation is idempotent per key rather than per caller,
        so the second would either double-count or silently reuse the first's row.
        """
        with self._lock:
            if self.live:
                return False
            problems = fields.problems()
            if problems:
                self.state = REFUSED
                self.problems = problems
                self._notify(on_change)
                return False
            self.state = RUNNING
            self.problems = ()
            self.result = None
            self.error = ""
            self.link_note = ""
            self.calibration_note = ""
            self.plan_note = ""
            self.events.clear()
            self.event_count = 0
            self._cancel = threading.Event()
            thread = threading.Thread(
                target=self._work,
                args=(fields, on_change),
                name="alphaforge-research",
                daemon=True,
            )
            self._thread = thread
        thread.start()
        self._notify(on_change)
        return True

    def cancel(self, *, on_change: Callable[[], None] | None = None) -> None:
        """Ask the run to stop at its next checkpoint. Never kills the thread.

        `run` reads `cancelled()` between rounds, so a cancel is honoured at a boundary where the
        journal, the budget reservation and B7's write-ahead log are all consistent. Killing the
        thread mid-POST would leave a submitted parent with nothing recording that it was sent.
        """
        if not self.live:
            return
        self._cancel.set()
        self.state = CANCELLING
        self._notify(on_change)

    def _notify(self, on_change: Callable[[], None] | None) -> None:
        if on_change is not None:
            self.schedule(on_change)

    def _record(self, name: str, on_change: Callable[[], None] | None) -> None:
        """Called from the worker thread for every runtime event.

        Appends to a `deque` and an `int` only. Both are safe here under CPython's GIL for the
        single-writer, single-reader use this has, and neither is a widget — which is the property
        that matters, because the alternative is a Tk call from the wrong thread.
        """
        self.events.append(str(name))
        self.event_count += 1
        self._notify(on_change)

    def _work(self, fields: RunFields, on_change: Callable[[], None] | None) -> None:
        """The worker thread's whole body. Every exception ends as a state, never as a traceback."""
        try:
            result = self._drive(fields, on_change)
        except BaseException as failure:  # noqa: BLE001 - a dead thread with no message is worse
            self.error = f"{type(failure).__name__}: {failure}"
            self.state = REFUSED
        else:
            self.result = result
            self.state = FINISHED
        self._notify(on_change)

    def _drive(self, fields: RunFields, on_change: Callable[[], None] | None) -> Any:
        """Boot, then run. Imported here so importing this panel costs no database."""
        from ...core.runtime import ResearchInput, RunLimits, boot, chain_factory_for, run
        from ...core.runtime.calibration import calibration_note
        from ...core.runtime.platform import link_note, resolve_session

        booter = self._booter or boot
        runner = self._runner or run

        def on_event(name: str, payload: Mapping[str, Any]) -> None:
            self._record(name, on_change)

        # `sweeps=True` for the same reason the CLI sets it: this thread owns a queue pump, so it
        # is a process that can watch itself, and the Sentinel's findings are what the runtime
        # status view reads. A GUI that showed "no findings" without ever having swept could not
        # tell a healthy system from an unwatched one.
        options: dict[str, Any] = {"on_event": on_event, "sweeps": True}
        if self.root_path is not None:
            options["root"] = self.root_path
        if fields.empirical_decay:
            options["empirical_decay"] = True

        # The window authenticated a session before this tab existed, and until now nothing handed
        # it to the runtime — which is why every run started from here was offline and stopped at
        # `NO_PLATFORM_BOUNDARY` while the WORKFLOW tab beside it was submitting simulations.
        # `resolve_session(session=…)` classifies rather than re-authenticates, so the note below
        # is a state a human can read and not a boolean they have to interpret.
        link = resolve_session(session=self.session, offline=self.session is None)
        self.link_note = link_note(link)
        if link.connected:
            options["session"] = link.session

        # Set here rather than in `problems()` because it depends on the link, and it is a note
        # rather than a refusal because `run` handles both cases honestly: with a session it pins
        # the catalogue and composes from field names the platform listed; without one it stops at
        # `NO_PLATFORM_BOUNDARY` rather than letting a model invent a field.
        if not fields.expression.strip():
            self.plan_note = (
                "expression: none was typed, so one is composed from the platform's own field list"
                if link.connected
                else "expression: none was typed and this window has no session, so there is no"
                " field catalogue to compose one from — this run will stop at NO_PLATFORM_BOUNDARY"
            )
        else:
            self.plan_note = "expression: the one typed on this form, swept over the declared grid"
        runtime, startup = booter(**options)

        # Recorded either way, refused only when the checkbox asked for a discount that is not in
        # force. The CLI refuses the same combination for the same reason: an operator who asked
        # for a stricter binding seat and silently got the looser one would read a grade computed
        # under rules they did not choose, and the looser number is the flattering one.
        report = getattr(runtime, "calibration", None)
        if report is not None:
            self.calibration_note = calibration_note(report)
            if fields.empirical_decay and not report.applied:
                raise RuntimeError(
                    f"the empirical decay prior was requested and is not in force"
                    f" ({report.state}): {report.detail}"
                )

        limits = None
        supplied = {
            name: _positive_int(text)
            for name, text in (
                ("max_rounds", fields.max_rounds),
                ("max_variants", fields.max_variants),
            )
            if _positive_int(text) is not None
        }
        if supplied:
            limits = RunLimits(**supplied)

        budget = _positive_int(fields.trial_budget)
        program_id = fields.program_id.strip()
        request = ResearchInput(
            hypothesis_text=fields.hypothesis.strip(),
            author=fields.author.strip(),
            economic_rationale=fields.rationale.strip(),
            region=fields.region.strip(),
            universe=fields.universe.strip(),
            expression=fields.expression.strip(),
            **({"trial_budget": budget} if budget is not None else {}),
            # Absent rather than blank, for the reason the CLI has the same conditional: `admit`
            # reads `""` as "write a new program" and a name as "charge to that program if it
            # exists", so an untouched field must not arrive as the empty string.
            **({"program_id": program_id} if program_id else {}),
        )
        chain_factory = None
        if fields.use_models:
            # Only the three advisory seats can consume this, and no key value reaches this
            # module: `chain_factory_for` wraps B8's credential pool around each link and the
            # pool holds a six-character fingerprint.
            chain_factory = chain_factory_for(runtime.b8, worker="gui", on_event=on_event)
        return runner(
            request,
            runtime=runtime,
            startup=startup,
            limits=limits,
            chain_factory=chain_factory,
            attempts=runtime.attempts,
            on_event=on_event,
            cancelled=self._cancel.is_set,
        )

    # -- what the panel renders -------------------------------------------------------------
    def status_line(self) -> str:
        """One line naming the state and, when there is one, the result's own summary."""
        if self.state == IDLE:
            return "IDLE — no run started"
        if self.state == RUNNING:
            last = self.events[-1] if self.events else "starting"
            return f"RUNNING — {self.event_count} events, last: {last}"
        if self.state == CANCELLING:
            return f"CANCELLING — stopping at the next round boundary ({self.event_count} events)"
        if self.state == REFUSED:
            if self.error:
                return f"REFUSED — {self.error}"
            return f"REFUSED — {len(self.problems)} problem(s) with the form"
        if self.result is not None:
            return str(self.result.summary())
        return self.state

    def provenance(self) -> str:
        """The three facts that decide what this run's numbers mean, on every path including a crash.

        Kept out of :meth:`detail` and given its own line deliberately. A refusal's detail is the
        exception message and nothing else — a reader looking at ``RuntimeError: no platform
        gateway`` needs that sentence unpadded — but that is exactly the failure where "this window
        never had a session" is the explanation, so the link state cannot live only on the paths
        that reached a verdict. The decay prior is here for the same reason one step later: the same
        candidate clears a different rung depending on which multiplier the binding seat held. And
        the third is who wrote the expression, because "this formula was my idea" and "this formula
        was assembled from whatever fields the catalogue listed" are different claims about the same
        candidate.

        Empty before a run starts, because nothing has been resolved yet and a blank line is more
        honest than a guess at what the next run will find.
        """
        return "\n".join(
            note
            for note in (self.link_note, self.calibration_note, self.plan_note)
            if note
        )

    def detail(self) -> str:
        """The full report, rendered by the CLI's own renderer so both surfaces say one thing.

        Provenance is :meth:`provenance`'s job, not this one's: a refusal here reads as its own
        message with nothing wrapped around it.
        """
        if self.problems:
            return "\n".join(f"- {problem}" for problem in self.problems)
        if self.error:
            return self.error
        if self.result is None:
            return "\n".join(self.events)
        from ...core.runtime.__main__ import render

        return render(self.result)


class ResearchPanel:
    """The tab. Owns the widgets and nothing else.

    ``fixture_mode`` disables the control outright rather than hiding it. A hidden button leaves a
    reader wondering whether the feature exists; a disabled one with "fixture mode" written next to
    it says which of the two situations they are in — and the fixture provider's own
    ``MOCK DATA — NOT CONNECTED TO CONTROL PLANE`` marker means a run started from here would write
    real entities behind a display showing invented ones.
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        fixture_mode: bool = False,
        author: str = "",
        root_path: Path | None = None,
        session: Any = None,
        run: ResearchRun | None = None,
    ) -> None:
        self.parent = parent
        self.fixture_mode = bool(fixture_mode)
        self.frame = tk.Frame(parent, **STYLES["frame"])
        self.frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.run = run or ResearchRun(
            schedule=self._schedule, root_path=root_path, session=session
        )
        self._vars: dict[str, tk.Variable] = {}
        self._build(author)
        self._refresh()

    # -- the main-thread marshal ------------------------------------------------------------
    def _schedule(self, action: Callable[[], None]) -> None:
        """The only bridge from the worker thread to Tk, and it is one line for a reason.

        `after(0, ...)` puts the call on the main loop's queue; calling a widget method directly
        from the worker is undefined behaviour in Tk and shows up as an intermittent crash rather
        than an error. `TclError` is swallowed because a window closed mid-run is not a fault.
        """
        try:
            self.frame.after(0, action)
        except tk.TclError:  # pragma: no cover - the window went away while a run was live
            pass

    # -- widgets ----------------------------------------------------------------------------
    def _build(self, author: str) -> None:
        tk.Label(
            self.frame,
            text="START RESEARCH",
            font=FONTS["title"],
            fg=COLORS["accent_cyan"],
            bg=COLORS["bg_panel"],
        ).pack(pady=(8, 2))
        tk.Label(
            self.frame,
            text=(
                "One hypothesis, driven to one of six terminal states. This starts automation."
                "  Approving a submission is a separate, human-only step and is not on this tab."
            ),
            font=FONTS["small"],
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_panel"],
            wraplength=900,
            justify=tk.LEFT,
        ).pack(pady=(0, 8))

        form = tk.Frame(self.frame, bg=COLORS["bg_panel"])
        form.pack(fill=tk.X, padx=10)
        self.hypothesis = scrolledtext.ScrolledText(
            form, height=4, wrap=tk.WORD, **STYLES["entry"]
        )
        self._row(form, "Hypothesis", self.hypothesis, 0)
        self._entry(form, "author", "Author (named human)", 1, initial=author)
        self._entry(form, "expression", "Expression (optional — composed if blank)", 2)
        self._entry(form, "region", "Region (required)", 3)
        self._entry(form, "universe", "Universe (optional — the region's default)", 4)
        self._entry(form, "rationale", "Economic rationale", 5)
        self._entry(
            form,
            "program_id",
            "Research program (optional — blank starts a new trial ceiling)",
            6,
        )

        bounds = tk.Frame(self.frame, bg=COLORS["bg_panel"])
        bounds.pack(fill=tk.X, padx=10, pady=(6, 0))
        for column, (key, label) in enumerate(
            (("max_rounds", "Max rounds"), ("max_variants", "Max variants"), ("trial_budget", "Trial budget")),
        ):
            tk.Label(bounds, text=label, **PANEL_LABEL).grid(
                row=0, column=column * 2, sticky="e", padx=(8, 4)
            )
            var = tk.StringVar(value="")
            self._vars[key] = var
            tk.Entry(bounds, textvariable=var, width=8, **STYLES["entry"]).grid(
                row=0, column=column * 2 + 1, sticky="w"
            )
        self._build_controls()

    def _row(self, form: tk.Misc, label: str, widget: tk.Misc, row: int) -> None:
        tk.Label(form, text=label, **PANEL_LABEL).grid(
            row=row, column=0, sticky="ne", padx=(0, 6), pady=2
        )
        widget.grid(row=row, column=1, sticky="ew", pady=2)
        form.columnconfigure(1, weight=1)

    def _entry(self, form: tk.Misc, key: str, label: str, row: int, *, initial: str = "") -> None:
        var = tk.StringVar(value=initial)
        self._vars[key] = var
        self._row(form, label, tk.Entry(form, textvariable=var, **STYLES["entry"]), row)

    def _build_controls(self) -> None:
        controls = tk.Frame(self.frame, bg=COLORS["bg_panel"])
        controls.pack(fill=tk.X, padx=10, pady=8)
        self._vars["use_models"] = tk.BooleanVar(value=False)
        tk.Checkbutton(
            controls,
            text="advisory models (3 seats; the other 6 stay deterministic)",
            variable=self._vars["use_models"],
            bg=COLORS["bg_panel"],
            fg=COLORS["text_primary"],
            selectcolor=COLORS["bg_secondary"],
            activebackground=COLORS["bg_panel"],
            activeforeground=COLORS["accent_cyan"],
            font=FONTS["small"],
        ).pack(side=tk.LEFT)
        self._vars["empirical_decay"] = tk.BooleanVar(value=False)
        tk.Checkbutton(
            controls,
            text="empirical decay prior (binding seat; stricter grades)",
            variable=self._vars["empirical_decay"],
            bg=COLORS["bg_panel"],
            fg=COLORS["text_primary"],
            selectcolor=COLORS["bg_secondary"],
            activebackground=COLORS["bg_panel"],
            activeforeground=COLORS["accent_cyan"],
            font=FONTS["small"],
        ).pack(side=tk.LEFT, padx=(12, 0))
        self.stop_button = tk.Button(
            controls, text="STOP AT NEXT ROUND", command=self._on_stop, **STYLES["button"]
        )
        self.stop_button.pack(side=tk.RIGHT, padx=(6, 0))
        self.start_button = tk.Button(
            controls, text="▶ START RESEARCH", command=self._on_start, **STYLES["button"]
        )
        self.start_button.pack(side=tk.RIGHT)

        self.status = tk.Label(
            self.frame,
            text="",
            font=FONTS["default"],
            fg=COLORS["accent_green"],
            bg=COLORS["bg_panel"],
            anchor="w",
            wraplength=980,
            justify=tk.LEFT,
        )
        self.status.pack(fill=tk.X, padx=10)
        # `ResearchRun.provenance` — the platform link and the decay prior, on their own line
        # because they belong to every path including a crash. Secondary colour: they are context
        # for the numbers below rather than a state of their own.
        self.provenance = tk.Label(
            self.frame,
            text="",
            font=FONTS["small"],
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_panel"],
            anchor="w",
            wraplength=980,
            justify=tk.LEFT,
        )
        self.provenance.pack(fill=tk.X, padx=10)
        self.detail = scrolledtext.ScrolledText(
            self.frame, height=16, wrap=tk.WORD, state=tk.DISABLED, **STYLES["entry"]
        )
        self.detail.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 10))

    # -- behaviour ---------------------------------------------------------------------------
    def fields(self) -> RunFields:
        """What the form currently holds. Reads widgets, so main thread only."""
        return RunFields(
            hypothesis=self.hypothesis.get("1.0", tk.END).strip(),
            author=str(self._vars["author"].get()),
            expression=str(self._vars["expression"].get()),
            region=str(self._vars["region"].get()),
            universe=str(self._vars["universe"].get()),
            rationale=str(self._vars["rationale"].get()),
            max_rounds=str(self._vars["max_rounds"].get()),
            max_variants=str(self._vars["max_variants"].get()),
            trial_budget=str(self._vars["trial_budget"].get()),
            program_id=str(self._vars["program_id"].get()),
            use_models=bool(self._vars["use_models"].get()),
            empirical_decay=bool(self._vars["empirical_decay"].get()),
        )

    def _on_start(self) -> None:
        if self.fixture_mode:
            self._show(
                "REFUSED — fixture mode",
                "The AlphaForge board is showing fixture data, so a real run started from here"
                " would write real entities behind invented numbers. Launch without fixture mode.",
            )
            return
        self.run.start(self.fields(), on_change=self._refresh)
        self._refresh()

    def _on_stop(self) -> None:
        self.run.cancel(on_change=self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        """Redraw from `ResearchRun`'s state. Idempotent, and the only writer of these widgets."""
        live = self.run.live
        self.start_button.config(state=tk.DISABLED if (live or self.fixture_mode) else tk.NORMAL)
        self.stop_button.config(state=tk.NORMAL if live else tk.DISABLED)
        if self.fixture_mode:
            self._show("DISABLED — fixture mode; the board is not connected to the control plane", "")
            return
        colour = {
            IDLE: COLORS["text_secondary"],
            RUNNING: COLORS["accent_cyan"],
            CANCELLING: COLORS["warning"],
            REFUSED: COLORS["error"],
        }.get(self.run.state, COLORS["accent_green"])
        self.status.config(fg=colour)
        self._show(self.run.status_line(), self.run.detail(), self.run.provenance())

    def _show(self, status: str, detail: str, provenance: str = "") -> None:
        self.status.config(text=status)
        self.provenance.config(text=provenance)
        self.detail.config(state=tk.NORMAL)
        self.detail.delete("1.0", tk.END)
        self.detail.insert("1.0", detail)
        self.detail.config(state=tk.DISABLED)









