"""``python3 -m core.runtime`` — one research input, one terminal state, one exit code.

The repository's only entry point today is `gui/run_gui.py`, so this is additive: a terminal
that wants to start a run has had nowhere to type it. What it deliberately is *not* is a second
orchestration path. Everything below `main` is argument handling and rendering; the run itself is
`controller.run`, the same function the GUI's START control and `tests/test_runtime_integration`
call, so there is one place where a round is authorised and one place where a verdict is reached.

Three things this module refuses to do, each because the alternative would misreport.

It will not invent a field name. ``--expression`` is optional: given none, `controller.run` pins the
platform's field catalogue and `proposer.proposer_for` composes an expression from names that
catalogue actually lists, which is then frozen into the preregistration before a variant is
simulated. What it will not do is compose one without the catalogue — `REFRESH_CATALOGUE_SNAPSHOT`
is the one B6 kind that reaches ``/data-fields``, so an expression-less run without ``--connect``
stops at `NO_PLATFORM_BOUNDARY` and says so, rather than letting a model guess field names that fail
at the platform for a reason no gate here can explain. (This flag was *required* until the proposer
existed; the refusal cited `WRITE_TEMPLATES` having no implementation, which stopped being true at
`a595676`.)

It will not read a credential. ``--credentials`` sets ``ALPHAFORGE_ENV_FILE``, which is the
override `provider_config.load_project_env` already honours; the values are resolved inside the
model chain and this module never holds one. `--show-providers` prints
`providers.link_description` — a gateway, a model, and six hex characters of fingerprint.
``--check-providers`` goes one step further and actually asks each link a question, printing
`provider_probe.LinkProbe.line` — which names the account by its *environment-variable name* and
carries no key, no URL and no response body.

It will not reach the platform unless told to. ``--connect`` is what calls
`platform.resolve_session`, and without it a real run is offline: B7's six job kinds stay
unregistered, so the run stops at `NO_PLATFORM_BOUNDARY`. That is the default because a login is
a real request against a real account, and a command that authenticated because someone forgot a
flag is the wrong way round. ``--offline`` states the default out loud, ``--check-platform``
answers "do my credentials work" without starting anything, and every one of them prints
`platform.link_note` — a state and a scrubbed sentence, never the Persona inquiry location.

It will not silently choose how strict a binding seat is. `family_historian` can multiply every
candidate's Sharpe by an empirical decay prior, and until ``--empirical-decay`` says so it does
not: `core.runtime.calibration` argues why the available figure is a proxy and why applying a
proxy to a binding seat is the account owner's decision. Both ways round are printed —
`calibration_note` names the factor and its source on every run — and asking for the prior when
the corpus supports none is refused rather than quietly downgraded to no discount at all.

It will not write to the production databases on a ``--dry-run``. The dry run boots against a
temporary root and calls `admit(freeze=False)`, which `intake` documents as existing for exactly
this caller: it shows the declaration a real run *would* freeze and stops before the freeze and
before any POST. That is a deviation from the approved plan's wording — the plan said "a real
end-to-end pass with the external boundary stubbed", and a stubbed platform living inside `core/`
is a fake fixture in production code. The scripted-platform end-to-end proof lives in
`tests/test_runtime_integration.py`, where a double belongs.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from .calibration import calibration_note
from .controller import ControllerRefused, RunLimits, region_defaults, run
from .council_plan import SEAT_ROLES
from .intake import IntakeRefused, ResearchInput, admit
from .platform import PlatformLink, link_note, resolve_session
from .providers import chain_factory_for, link_description
from .result import RunResult
from .wiring import StartupRefused, boot

__all__ = [
    "EXIT_CODES",
    "LINK_EXIT_CODES",
    "REFUSED_EXIT",
    "USAGE_EXIT",
    "build_parser",
    "limits_from_args",
    "main",
    "render",
    "render_dry_run",
    "request_from_args",
    "research_text",
    "seat_model_map",
]

#: A shell reads the exit code, so the six terminal states have to survive the trip. `0` for the
#: two that produced something, distinct non-zero codes for the four that did not — one code for
#: all failures would make "the budget ran out" indistinguishable from "the process is blocked",
#: which is the difference between waiting and fixing something.
EXIT_CODES: Mapping[str, int] = {
    "QUALIFIED_RESULT": 0,
    "BEST_AVAILABLE_RESULT": 0,
    "INCONCLUSIVE": 2,
    "BUDGET_EXHAUSTED": 3,
    "HUMAN_DECISION_REQUIRED": 4,
    "SYSTEM_BLOCKED": 5,
}

#: `argparse`'s own convention for a bad command line, kept rather than replaced. It also covers an
#: input that is well-formed but refused by a contract — an empty hypothesis, an ``agent:`` author —
#: because `IntakeRefused` subclasses `ValueError` and `human_author` raises a bare one, so the two
#: are not distinguishable by type and both are fixed the same way: by editing the command.
USAGE_EXIT = 64
#: The process started and *then* refused: startup found itself unhealthy, or `admit`/`run` refused
#: after boot. Distinct from `SYSTEM_BLOCKED`, which is a run that started and reached a terminal
#: state, and from `USAGE_EXIT`, which is a command line that never got as far as booting.
REFUSED_EXIT = 70

#: What a link state means to a shell when the link is all that was asked for — `--check-platform`,
#: or a `--connect` that never got as far as a round.
#:
#: The three `HUMAN_STATES` map to the same `4` a run reaches through `HUMAN_DECISION_REQUIRED`, and
#: that is deliberate rather than a shortcut. A missing credential file, a refused password and a
#: Persona check are all "a person has to do something", and the next action does not change
#: depending on whether the system found out before the first round or during the third; a shell
#: made to tell those apart would be caring about a distinction with no consequence. What *does*
#: differ is `NETWORK_UNAVAILABLE`, which resolves itself on a retry and therefore must not be
#: reported as a human step — it is `REFUSED_EXIT`, the same as any other "started and then could
#: not continue".
LINK_EXIT_CODES: Mapping[str, int] = {
    "AUTHENTICATED": 0,
    "OFFLINE": 0,
    "NO_CREDENTIALS": EXIT_CODES["HUMAN_DECISION_REQUIRED"],
    "REJECTED": EXIT_CODES["HUMAN_DECISION_REQUIRED"],
    "HUMAN_VERIFICATION_REQUIRED": EXIT_CODES["HUMAN_DECISION_REQUIRED"],
    "NETWORK_UNAVAILABLE": REFUSED_EXIT,
}


def research_text(value: str) -> str:
    """The hypothesis, read from a file when the argument names one and taken literally otherwise.

    A path is tried first and a failure to *read* an existing path is raised rather than silently
    treated as prose: a typo'd filename that became the hypothesis text would be preregistered,
    frozen and simulated, and the frozen declaration is the one thing a run cannot go back and fix.
    """
    candidate = str(value)
    try:
        path = Path(candidate)
        is_file = path.is_file()
    except OSError:  # a value too long or malformed to be a path is prose
        return candidate
    if not is_file:
        return candidate
    return path.read_text(encoding="utf-8")


def seat_model_map(pairs: Sequence[str] | None) -> dict[str, str]:
    """``SEAT=MODEL`` arguments, refused unless the seat is one a model may sit in.

    The four binding seats — `defender`, `experiment_statistician`, `family_historian`,
    `skeptic` — are deterministic under I1 and `Seat.__post_init__` raises on a binding seat that
    is not. Refusing here as well means the refusal names the flag the human typed instead of
    surfacing as a `CouncilContractViolation` from three frames down, and `prosecutor` and
    `devils_advocate` are refused for the same reason: both are deterministic in this repository.
    """
    mapping: dict[str, str] = {}
    for raw in pairs or ():
        text = str(raw)
        if "=" not in text:
            raise ValueError(f"--seat-model wants SEAT=MODEL, got {text!r}")
        seat, model = text.split("=", 1)
        seat, model = seat.strip(), model.strip()
        if seat not in SEAT_ROLES:
            allowed = ", ".join(sorted(SEAT_ROLES))
            raise ValueError(
                f"{seat!r} is not a model-backed seat; a model may sit in one of: {allowed}"
            )
        if not model:
            raise ValueError(f"--seat-model {seat}= names no model")
        mapping[seat] = model
    return mapping


def build_parser() -> argparse.ArgumentParser:
    """The command line. Every default here is either the repository's or a visible non-value."""
    parser = argparse.ArgumentParser(
        prog="python3 -m core.runtime",
        description="Run one research hypothesis through AlphaForge to a terminal state.",
        epilog=(
            "Exit codes: 0 qualified or best-available, 2 inconclusive, 3 budget exhausted,"
            " 4 human decision required, 5 system blocked, 64 bad usage, 70 refused before"
            " starting. A qualified result is not an approved one: APPROVE_FINAL_SUBMISSION is"
            " inert by design and stays a human step."
        ),
    )
    parser.add_argument(
        "--research",
        default=None,
        metavar="FILE|TEXT",
        help="the hypothesis: a path to a file, or the text itself",
    )
    parser.add_argument(
        "--author",
        default=None,
        metavar="NAME",
        help="the named human who owns this preregistration; an agent: or bot: prefix is refused",
    )
    parser.add_argument(
        "--expression",
        default="",
        metavar="EXPR",
        help="the base alpha expression; omit it and one is composed from the platform's own"
        " field list, which needs --connect",
    )
    parser.add_argument("--region", default="", metavar="REGION")
    parser.add_argument("--universe", default="", metavar="UNIVERSE")
    parser.add_argument("--delay", type=int, default=1)
    parser.add_argument("--neutralization", default="SUBINDUSTRY")
    parser.add_argument("--truncation", type=float, default=0.08)
    parser.add_argument("--decay", type=int, default=0)
    parser.add_argument("--rationale", default="", metavar="TEXT", help="economic rationale")
    parser.add_argument(
        "--dataset", action="append", default=[], metavar="ID", help="repeatable"
    )
    parser.add_argument("--field", action="append", default=[], metavar="ID", help="repeatable")
    parser.add_argument(
        "--operator", action="append", default=[], metavar="NAME", help="repeatable"
    )
    parser.add_argument(
        "--sweep",
        action="append",
        default=[],
        metavar="DIM=V1,V2",
        help="one declared sweep dimension; repeatable. Variants come only from this grid.",
    )
    return _add_bounds(parser)


def _add_bounds(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """The bounds, the provider flags and the output flags, kept out of `build_parser`'s body."""
    bounds = parser.add_argument_group(
        "bounds",
        "Every one of these is a ceiling. There is no unbounded mode and no 'perfect alpha'"
        " criterion — the repository defines none, so none is offered here.",
    )
    bounds.add_argument("--max-rounds", type=int, default=None, metavar="N")
    bounds.add_argument("--max-variants", type=int, default=None, metavar="N")
    bounds.add_argument("--max-steps-per-round", type=int, default=None, metavar="N")
    bounds.add_argument("--trial-budget", type=int, default=None, metavar="N")
    bounds.add_argument("--round-deadline", type=float, default=None, metavar="SECONDS")
    bounds.add_argument("--run-deadline", type=float, default=None, metavar="SECONDS")
    bounds.add_argument(
        "--coverage-min", type=float, default=None, metavar="FRACTION",
        help="preregistered minimum field coverage",
    )
    bounds.add_argument("--shortlist-target", type=int, default=None, metavar="N")
    bounds.add_argument(
        "--no-sweeps",
        action="store_true",
        help="skip the per-round Sentinel sweep (findings will not be recorded)",
    )

    governance = parser.add_argument_group(
        "governance",
        "Choices that change what a binding seat reports. Off by default, printed either way.",
    )
    governance.add_argument(
        "--empirical-decay",
        action="store_true",
        help=(
            "load the empirical decay prior for the family historian, a BINDING seat. The figure"
            " available is a within-sample later/earlier Sharpe proxy, not the platform's OS/IS"
            " ratio, and applying it lowers every candidate's selection-adjusted Sharpe — which"
            " can cost a grade. Off unless asked for; the prior's own limitations are printed"
        ),
    )
    governance.add_argument(
        "--calibration-source",
        default=None,
        metavar="PATH",
        help="a decay corpus other than the packaged one (implies nothing on its own)",
    )
    governance.add_argument(
        "--program-id",
        default=None,
        metavar="ID",
        help=(
            "charge this run to an existing research program instead of writing a new one."
            " The program trial ceiling is the only bound in the repository that spans families,"
            " and every run without this flag gets its own program and therefore its own full"
            " ceiling — so re-running one hypothesis is unbounded unless the runs share a program."
            " A repeated declaration is reported either way"
        ),
    )

    models = parser.add_argument_group(
        "advisory models",
        "Three of the nine council seats may be model-backed (critic, explainer,"
        " second_opinion). The other six are deterministic and no flag can put a model in one.",
    )
    models.add_argument(
        "--models",
        action="store_true",
        help="enable the model-backed advisory seats through the configured chain",
    )
    models.add_argument(
        "--credentials",
        default=None,
        metavar="PATH",
        help="an env file to read instead of generation_two/.env (sets ALPHAFORGE_ENV_FILE)",
    )
    models.add_argument(
        "--seat-model",
        action="append",
        default=[],
        metavar="SEAT=MODEL",
        help="pin one advisory seat to one configured model; repeatable",
    )
    models.add_argument(
        "--disable-seat",
        action="append",
        default=[],
        metavar="SEAT=REASON",
        help="disable a seat with a recorded reason; repeatable",
    )
    models.add_argument(
        "--show-providers",
        action="store_true",
        help=(
            "print each configured link as gateway/model/fingerprint and exit;"
            " needs neither --research nor --author"
        ),
    )
    models.add_argument(
        "--check-providers",
        action="store_true",
        help=(
            "ask each configured link one bounded question and classify the answer, then exit."
            " Makes one real request per link and reports what happened at whose layer; it never"
            " says 'working' without a reply. Needs neither --research nor --author."
        ),
    )
    models.add_argument(
        "--probe-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="per-link ceiling for --check-providers (default 30s)",
    )

    return _add_platform(parser)


def _add_platform(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """The three flags that decide whether this process reaches WorldQuant, and the output flags.

    ``--connect`` and ``--offline`` are mutually exclusive because they are answers to one
    question, and argparse saying so is better than this module picking a winner. Neither one is
    the same as ``--check-platform``, which asks the question and then stops: a human who wants to
    know whether their credential file still works should not have to invent a hypothesis, an
    author and an expression for a command that will run no research.
    """
    link = parser.add_argument_group(
        "platform link",
        "A real run needs an authenticated WorldQuant session for B7's six job kinds to be"
        " registered at all. None of these flags reads, writes or prints a credential; the"
        " mechanism is core/credential_manager.py, unchanged.",
    )
    exclusive = link.add_mutually_exclusive_group()
    exclusive.add_argument(
        "--connect",
        action="store_true",
        help=(
            "authenticate against the platform and give the run a live session. Makes one real"
            " login request. Without it a run is offline and stops at NO_PLATFORM_BOUNDARY."
        ),
    )
    exclusive.add_argument(
        "--offline",
        action="store_true",
        help="state the default out loud: attempt no login, register no submission handler",
    )
    link.add_argument(
        "--check-platform",
        action="store_true",
        help=(
            "attempt one login, print the classified result and exit. Exits 4 when a person has"
            " to do something (no credential file, refused password, identity check) and 70 when"
            " the request itself did not complete. Needs neither --research nor --author."
        ),
    )

    out = parser.add_argument_group("output")
    out.add_argument("--root", default=None, metavar="DIR", help="database root; default in-repo")
    out.add_argument("--dry-run", action="store_true", help="show the declaration, freeze nothing")
    out.add_argument("--json", action="store_true", help="print the full result as JSON")
    out.add_argument("--verbose", action="store_true", help="stream runtime event names to stderr")
    return parser


def _sweep_grid(pairs: Sequence[str]) -> dict[str, list[str]]:
    """``DIM=V1,V2`` arguments as a declared grid. Values stay strings; nothing is coerced.

    `core.sweep.declared_values` raises rather than inventing a vocabulary for a dimension the
    grid omits, so guessing a type here — 5 the integer versus "5" the universe name — would put
    a value in the frozen declaration that the researcher never typed.
    """
    grid: dict[str, list[str]] = {}
    for raw in pairs or ():
        text = str(raw)
        if "=" not in text:
            raise ValueError(f"--sweep wants DIM=V1,V2, got {text!r}")
        dimension, values = text.split("=", 1)
        dimension = dimension.strip()
        items = [item.strip() for item in values.split(",") if item.strip()]
        if not dimension or not items:
            raise ValueError(f"--sweep {text!r} declares no dimension or no values")
        grid[dimension] = items
    return grid


def _disabled_seats(pairs: Sequence[str]) -> dict[str, str]:
    """``SEAT=REASON``. The reason is mandatory: `SeatOutcome` refuses a silent non-completion."""
    disabled: dict[str, str] = {}
    for raw in pairs or ():
        text = str(raw)
        if "=" not in text:
            raise ValueError(f"--disable-seat wants SEAT=REASON, got {text!r}")
        seat, reason = text.split("=", 1)
        if not seat.strip() or not reason.strip():
            raise ValueError(f"--disable-seat {text!r} needs both a seat and a stated reason")
        disabled[seat.strip()] = reason.strip()
    return disabled


def request_from_args(args: argparse.Namespace) -> ResearchInput:
    """One `ResearchInput`. Unsupplied bounds keep `ResearchInput`'s own repository-stated values."""
    optional: dict[str, Any] = {}
    for flag, field_name in (
        ("max_variants", "max_variants"),
        ("max_rounds", "max_rounds"),
        ("trial_budget", "trial_budget"),
        ("coverage_min", "coverage_min"),
        ("shortlist_target", "shortlist_target"),
    ):
        value = getattr(args, flag, None)
        if value is not None:
            optional[field_name] = value
    # Empty is not the same as absent for this one: `admit` reads a blank `program_id` as "write a
    # new program" and a named one as "charge to that program if it exists", so a flag left off must
    # not arrive as the empty string by way of `str(None or "")`.
    program_id = str(getattr(args, "program_id", "") or "").strip()
    if program_id:
        optional["program_id"] = program_id
    return ResearchInput(
        hypothesis_text=research_text(args.research),
        author=str(args.author),
        economic_rationale=str(args.rationale or ""),
        region=str(args.region or ""),
        universe=str(args.universe or ""),
        delay=int(args.delay),
        neutralization=str(args.neutralization),
        truncation=float(args.truncation),
        decay=int(args.decay),
        expression=str(args.expression or ""),
        datasets=tuple(args.dataset or ()),
        allowed_fields=tuple(args.field or ()),
        allowed_operators=tuple(args.operator or ()),
        sweep_grid=_sweep_grid(args.sweep),
        **optional,
    )


def limits_from_args(args: argparse.Namespace) -> RunLimits | None:
    """A `RunLimits` only when a bound was actually typed, and `None` otherwise.

    `None` matters: `run` clamps `max_rounds` down to the preregistration's own figure and never
    up, so passing a constructed default here would silently assert a bound the human did not
    state and hide the declaration's.
    """
    supplied: dict[str, Any] = {}
    for flag, field_name in (
        ("max_rounds", "max_rounds"),
        ("max_variants", "max_variants"),
        ("max_steps_per_round", "max_steps_per_round"),
        ("round_deadline", "round_deadline_seconds"),
        ("run_deadline", "run_deadline_seconds"),
    ):
        value = getattr(args, flag, None)
        if value is not None:
            supplied[field_name] = value
    return RunLimits(**supplied) if supplied else None


def render(result: RunResult, *, as_json: bool = False) -> str:
    """The result, for a terminal. The state is the first word and the human step is never dropped."""
    if as_json:
        return json.dumps(result.to_dict(), indent=2, sort_keys=True, default=str)
    lines = [result.summary(), ""]
    if result.stop_reasons:
        lines.append(f"stopped because: {', '.join(result.stop_reasons)}")
    lines.append(
        f"rounds: {result.rounds_run}"
        + (f" of at most {result.max_rounds}" if result.max_rounds is not None else "")
    )
    if result.hypothesis_id:
        lines.append(f"hypothesis: {result.hypothesis_id}  family: {result.family_id}")
    lines.extend(_candidate_lines(result))
    if result.unhandled_job_kinds:
        lines.append("")
        lines.append(
            f"job kinds with no handler in this process ({len(result.unhandled_job_kinds)}):"
            f" {', '.join(result.unhandled_job_kinds)}"
        )
    for warning in result.warnings:
        lines.append(f"warning: {warning}")
    if result.open_human_items:
        lines.append("")
        lines.append("open human-only items (a green run closes none of them):")
        lines.extend(f"  - {item}" for item in result.open_human_items)
    return "\n".join(lines)


def _candidate_lines(result: RunResult) -> list[str]:
    """Each candidate, its gates, and — when a gate was not evaluated — which column was missing.

    `NOT_EVALUATED` is printed as itself and never as a failure or a blank. A reader who cannot
    tell "this gate said no" from "this gate never ran" has been given a number to trust rather
    than a measurement to check, which is the one thing the third verdict exists to prevent.
    """
    if not result.candidates:
        return ["", "candidates: none reached a gate"]
    lines = ["", f"candidates ({len(result.candidates)}):"]
    for item in result.candidates:
        mark = "PASS" if item.qualified else (item.blocked_at or "not cleared")
        lines.append(f"  {item.candidate_id}  [{mark}]  path={item.simulation_path or '?'}")
        if item.expression:
            lines.append(f"    expression: {item.expression}")
        if item.packet_hash:
            lines.append(f"    packet: {item.packet_hash[:16]}…")
        for gate in item.gates:
            detail = gate.reason_code or (gate.reasons[0] if gate.reasons else "")
            lines.append(
                f"    {gate.gate:<4} {gate.verdict:<14}"
                + (f" {detail}" if detail else "")
                + (f"  [{gate.citation}]" if gate.citation else "")
            )
        if item.unmapped_metrics:
            lines.append(
                f"    platform columns no alias claims: {', '.join(item.unmapped_metrics)}"
            )
        for name, why in sorted(dict(item.not_evaluated_metrics).items()):
            lines.append(f"    {name}: NOT_EVALUATED — {why}")
        if item.council_disagreement:
            lines.append(f"    council disagreement: {', '.join(item.council_disagreement)}")
        if item.seats:
            for seat in item.seats:
                lines.append(
                    f"    seat {seat.seat:<24} {seat.status:<16} {seat.verdict or ''}"
                    # The answering link, next to the answer. Two advisory rows carrying the same
                    # `provider:model` is what "two model opinions agreed" looks like when one model
                    # agreed with itself, and a reader cannot see it from the verdicts alone. The
                    # value is `provider:model` — `council_plan._model_link` leaves `base_url` out —
                    # so no credential and no endpoint reaches this line (I7).
                    + (f"  via {seat.model}" if seat.model else "")
                    + (f"  ({seat.reason})" if seat.reason else "")
                )
        if item.awaiting:
            lines.append(f"    awaiting: {item.awaiting}")
        for note in item.notes:
            lines.append(f"    note: {note}")
        if item.submission_gaps:
            lines.append(f"    submission board — {len(item.submission_gaps)} gap(s) to close:")
            lines.extend(f"      - {gap}" for gap in item.submission_gaps)
        if item.os_prechecks:
            # The heading says pre-checks and names the platform as the decider, because the six
            # lines under it look exactly like OS test results and are not (I8, §3.1). `would_fail`
            # is printed first when non-empty: a person about to submit an alpha whose local Weight
            # already breaches B1's OS limit should read that before the procedure.
            if item.os_would_fail:
                lines.append(
                    "    B1's mandatory OS tests — pre-checks on local evidence, the platform"
                    f" decides: {len(item.os_would_fail)} would fail"
                    f" ({', '.join(item.os_would_fail)})"
                )
            else:
                lines.append(
                    "    B1's mandatory OS tests — pre-checks on local evidence, the platform"
                    " decides; none of the measured ones would fail"
                )
            lines.extend(f"      - {line}" for line in item.os_prechecks)
        if item.human_steps:
            lines.append("    your steps, in the platform's own UI (§18; nothing here is ticked):")
            lines.extend(f"      {index}. {step}" for index, step in enumerate(item.human_steps, 1))
    return lines


def render_dry_run(
    intake: Any, *, wiring: Any, startup: Any, request: ResearchInput, as_json: bool = False
) -> str:
    """The declaration a real run would freeze, plus what this process can and cannot do.

    Nothing here is a prediction. Every line is read off an object that already exists: the
    entities `admit` wrote, `WiringReport`'s registry, and the two startup sequences' findings.
    """
    payload = {
        "dry_run": True,
        "frozen": bool(intake.frozen),
        "program_id": intake.program_id,
        "hypothesis_id": intake.hypothesis_id,
        "hypothesis_version_id": intake.hypothesis_version_id,
        "preregistration_id": intake.preregistration_id,
        "family_id": intake.family_id,
        "author": intake.author,
        "config_hash": intake.config_hash,
        "rule_bundle_hash": intake.rule_bundle_hash,
        "settings": dict(intake.base_config.settings),
        "undeclared": list(request.undeclared),
        "wiring": wiring.to_dict(),
        "startup": startup.to_dict(),
        "intake_warnings": list(intake.warnings),
        "program_reused": bool(getattr(intake, "program_reused", False)),
        "repeated_declarations": list(getattr(intake, "repeated", ()) or ()),
    }
    if as_json:
        return json.dumps(payload, indent=2, sort_keys=True, default=str)
    report = wiring.to_dict()
    lines = [
        "DRY RUN — nothing was frozen, nothing was posted, no production database was written.",
        "",
        f"author: {intake.author}",
        f"config_hash: {intake.config_hash}",
        f"rule_bundle_hash: {intake.rule_bundle_hash}",
        f"family: {intake.family_id}",
        "",
        "the configuration this would preregister:",
    ]
    lines.extend(
        f"  {name}: {value}" for name, value in sorted(intake.base_config.settings.items())
    )
    lines.extend(
        [
            "",
            f"startup healthy: {startup.healthy}"
            f"  (commands_enabled={startup.commands_enabled},"
            f" fields_healthy={startup.fields_healthy})",
            f"capability wall: {startup.capabilities or 'not validated'}",
            f"platform boundary: {report['platform_boundary']}"
            f"  submission handle: {report['submission_handle']}"
            f"  attempt ledger: {report['attempt_ledger_wired']}",
            f"handlers registered ({len(report['registered'])}):"
            f" {', '.join(report['registered']) or 'none'}",
            f"job kinds with no handler ({len(report['unhandled'])}):"
            f" {', '.join(report['unhandled']) or 'none'}",
        ]
    )
    if request.undeclared:
        lines.append("")
        lines.append(
            "left at NOT_DECLARED, in the order to fix them: "
            + ", ".join(request.undeclared)
        )
    for warning in intake.warnings:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)


def _show_providers(stream: Any) -> int:
    """Print each configured link as gateway/model/fingerprint. Never a key, never a URL.

    No store and no pool: this describes the configuration, it does not claim a credential, so
    there is nothing to register or cool. `build_chain` is called for its endpoint resolution
    only — the links it builds are never asked anything.
    """
    from ..model_chain import build_chain
    from ..provider_config import load_project_env

    load_project_env()
    try:
        chain = build_chain()
    except Exception as failure:  # noqa: BLE001 - a missing configuration is an answer, not a crash
        print(f"no model chain resolved: {type(failure).__name__}: {failure}", file=stream)
        return REFUSED_EXIT
    print(f"{len(chain.endpoints)} configured link(s), in escalation order:", file=stream)
    for index, endpoint in enumerate(chain.endpoints, start=1):
        described = link_description(endpoint)
        print(
            f"  {index}. {described['gateway']}/{described['model']}"
            f"  configured={described['configured']}"
            f"  fingerprint={described['fingerprint'] or '(none)'}",
            file=stream,
        )
    print(f"chain available: {chain.available}", file=stream)
    return 0


def _check_providers(stream: Any, *, timeout: float | None = None) -> int:
    """Ask every configured link one question and print what came back, classified.

    The difference from `_show_providers` is the whole point: that function reads a file and says
    which links resolved, which is a claim about configuration. This one makes one bounded request
    per link, so the report is evidence. It is not a health *verdict* — `provider_probe` refuses to
    print the word "working" for anything but a link that actually returned text, and a `401` is
    printed as a client rejection at the account rather than as a failure of the five models
    behind it.

    Exit code is `0` when at least one link answered and :data:`REFUSED_EXIT` when none did. Not
    "the number that failed": a chain exists so that one live link is enough, and a non-zero exit
    for a resting spare would make a healthy configuration look broken in CI.

    One footer exists so a reader does not over-read a row: a `NETWORK_TIMEOUT` here was measured
    against this report's shorter ceiling, not the one a run allows, and saying so is the difference
    between "slow" and "dead". A per-link configuration note stays on its own row, where
    `LinkProbe.line` already puts it, rather than being repeated in an aggregate nobody asked for.
    """
    from ..model_chain import DEFAULT_LINK_TIMEOUT_SECONDS, build_chain
    from ..provider_config import load_project_env
    from .provider_probe import PROBE_TIMEOUT_SECONDS, probe_chain, probe_summary

    load_project_env()
    try:
        chain = build_chain()
    except Exception as failure:  # noqa: BLE001 - a missing configuration is an answer, not a crash
        print(f"no model chain resolved: {type(failure).__name__}: {failure}", file=stream)
        return REFUSED_EXIT
    seconds = PROBE_TIMEOUT_SECONDS if timeout is None else float(timeout)
    print(
        f"asking {len(chain.endpoints)} configured link(s) one question each,"
        f" {seconds:.0f}s ceiling per link, one at a time:",
        file=stream,
    )
    probes = probe_chain(chain.endpoints, timeout=seconds)
    for index, probe in enumerate(probes, start=1):
        print(f"  {index}. {probe.line()}", file=stream)
    summary = probe_summary(probes)
    print("", file=stream)
    print(
        f"{summary['answered']} of {summary['links']} link(s) returned a model reply."
        " A link that did not answer is not necessarily a broken model — see its class.",
        file=stream,
    )
    for outcome, count in summary["by_outcome"].items():
        print(f"  {outcome}: {count}", file=stream)
    for line in summary["substituted"]:
        print(
            f"  substitution: {line} — the requested model is NOT the one that answered",
            file=stream,
        )
    for account in summary["accounts_rejected"]:
        print(
            f"  account-level refusal: {account} — this is a fact about the credential,"
            " not about the models behind it",
            file=stream,
        )
    timed_out = sum(1 for probe in probes if probe.outcome == "NETWORK_TIMEOUT")
    if timed_out:
        print(
            f"  {timed_out} link(s) hit this report's {seconds:.0f}s ceiling. A real run allows"
            f" {DEFAULT_LINK_TIMEOUT_SECONDS:.0f}s per link, so that is a ceiling reached here and"
            " not a model that cannot answer at all.",
            file=stream,
        )
    return 0 if summary["answered"] else REFUSED_EXIT


def _check_platform(stream: Any, *, root: Any = None) -> int:
    """One login attempt, classified, printed, and nothing else. No run, no database, no store.

    The platform's counterpart to ``--check-providers``, and it exists for the same reason: "is my
    configuration right" and "does the thing actually answer" are different questions, and only the
    second one is evidence. The distinction that matters most here is the one
    `CredentialManager.validate_credentials` collapses — it catches `RequestException` and returns
    ``False``, which makes a down network indistinguishable from a wrong password.
    `platform.resolve_session` is called instead precisely because it keeps them apart, and this
    command is where a human sees which of the two they have.

    What is printed is `platform.link_note`: a state and a scrubbed sentence. Never the Persona
    inquiry location — that URL authorises whoever holds it to complete somebody's identity check,
    so it is withheld from a terminal for the same reason a key is.
    """
    link = resolve_session(root=root)
    print(link_note(link), file=stream)
    if link.username:
        print(f"account: {link.username}", file=stream)
    if link.credential_file:
        print(f"credential file: {link.credential_file}", file=stream)
    if link.human_required:
        print(
            "this is a human step. Nothing here retries it, and no flag skips it.",
            file=stream,
        )
    return LINK_EXIT_CODES.get(link.state, REFUSED_EXIT)


def main(argv: Sequence[str] | None = None) -> int:
    """Parse, boot, run, render, return an exit code. The only function a shell reaches."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.credentials:
        # The existing override, not a new mechanism: `load_project_env` reads this variable and
        # uses `setdefault`, so a real shell environment still wins over any file.
        os.environ["ALPHAFORGE_ENV_FILE"] = str(Path(args.credentials).expanduser())

    # Before the run flags are validated, because these flags exist to answer "did my gateways
    # resolve", "does each one answer" and "does my platform credential still work", and all three
    # questions come *before* there is a hypothesis to ask them about. Argparse requiring
    # --research here meant the only way to check a credential file was to invent a research string
    # and an author for a command that runs nothing.
    if args.show_providers:
        return _show_providers(sys.stdout)

    if args.check_providers:
        return _check_providers(sys.stdout, timeout=args.probe_timeout)

    if args.check_platform:
        return _check_platform(sys.stdout, root=args.root)

    if args.research is None or args.author is None:
        print(
            "refused: --research and --author are both required for a run."
            " --show-providers, --check-providers and --check-platform need neither.",
            file=sys.stderr,
        )
        return USAGE_EXIT

    if args.connect and args.dry_run:
        # Not "ignored": a flag that silently does nothing is how a human comes to believe a dry
        # run proved their credentials. A dry run posts nothing and turns no pump, so the session it
        # authenticated would be used for exactly nothing — `--check-platform` is the command that
        # answers the question `--connect --dry-run` looks like it is asking.
        print(
            "refused: --dry-run makes no platform request, so --connect has nothing to do."
            " Use --check-platform to test the credential, or drop --dry-run for a real run.",
            file=sys.stderr,
        )
        return USAGE_EXIT

    if args.calibration_source is not None and not args.empirical_decay:
        # Same rule as above. `build_runtime` reads no corpus without the request flag, so this
        # path would name a file nobody opened and report `decay_source="none"` beside it.
        print(
            "refused: --calibration-source names a decay corpus and --empirical-decay is what"
            " loads one. Without the flag no corpus is read at all, so this would name a file"
            " that was never opened.",
            file=sys.stderr,
        )
        return USAGE_EXIT

    try:
        seat_models = seat_model_map(args.seat_model)
        disable_seats = _disabled_seats(args.disable_seat)
        request = request_from_args(args)
    except ValueError as refusal:  # IntakeRefused is one of these, deliberately
        print(f"refused: {refusal}", file=sys.stderr)
        return USAGE_EXIT

    if not str(args.expression).strip():
        # Not a refusal any more, and the note says which of the two things will happen rather than
        # implying the run is fine. `controller.run` takes an expression-less request through
        # `pin_catalogue` and `proposer_for`, so the expression is composed from field names the
        # platform listed — and `REFRESH_CATALOGUE_SNAPSHOT` is the one B6 kind that reaches
        # /data-fields, so without a session there is no catalogue and the run stops at
        # NO_PLATFORM_BOUNDARY instead of guessing a field name.
        if args.connect:
            print(
                "note: no --expression was given, so one will be composed from the fields the"
                " platform lists for this scope; the composed expression is frozen into the"
                " preregistration before any variant is simulated.",
                file=sys.stderr,
            )
        else:
            print(
                "note: no --expression was given, so one would be composed from the fields the"
                " platform lists — and listing them is the one read that needs a session. Without"
                " --connect there is no catalogue to compose from and this run will stop at"
                " NO_PLATFORM_BOUNDARY rather than invent a field name.",
                file=sys.stderr,
            )

    with _root_for(args) as root:
        return _execute(
            args,
            request=request,
            root=root,
            seat_models=seat_models,
            disable_seats=disable_seats,
        )


@contextlib.contextmanager
def _root_for(args: argparse.Namespace) -> Any:
    """The database root: what ``--root`` names, a temporary directory on a dry run, or the repo's.

    A dry run gets a temporary root and deletes it, because `admit` writes four real entities
    before there is anything to show and writing them into the production databases would leave a
    `ResearchProgram` behind for every ``--dry-run`` anyone ever typed.
    """
    if args.root:
        yield Path(args.root).expanduser()
    elif args.dry_run:
        with tempfile.TemporaryDirectory(prefix="alphaforge-dry-run-") as tmp:
            yield Path(tmp)
    else:
        yield None


def _platform_link(args: argparse.Namespace) -> PlatformLink:
    """The link this invocation asked for: a real login only under ``--connect``.

    A dry run never attempts one — it posts nothing, so a login would be a request made for an
    operation that will not happen — and `main` has already refused ``--connect --dry-run`` by name
    rather than letting this function quietly drop the flag.
    """
    if args.dry_run or not args.connect:
        return resolve_session(offline=True)
    return resolve_session(root=args.root)


def _execute(
    args: argparse.Namespace,
    *,
    request: ResearchInput,
    root: Path | None,
    seat_models: Mapping[str, str],
    disable_seats: Mapping[str, str],
) -> int:
    """Boot, then either show the declaration or drive the run. One `boot` either way."""
    events: list[str] = []

    def on_event(name: str, payload: Mapping[str, Any]) -> None:
        events.append(str(name))
        if args.verbose:
            print(f"[{name}]", file=sys.stderr)

    # Resolved before `boot`, because `session=` is what builds the Quartermaster and therefore
    # what decides which job kinds exist. Reported on stderr rather than stdout so `--json` stays a
    # parseable document, and reported *always*: "this run is offline" is the single fact that most
    # changes what the result below can mean, and leaving it to be inferred from a
    # `NO_PLATFORM_BOUNDARY` four stages later is how the missing session stayed invisible for the
    # whole of B0–B8.
    link = _platform_link(args)
    print(link_note(link), file=sys.stderr)
    if args.connect and not link.connected:
        print(
            "refused: --connect was asked for and no session was established, so this run would be"
            " offline while looking connected. Nothing here falls back — a silent degradation is"
            f" the defect, not the recovery. Next step: {'a person' if link.human_required else 'a retry'}.",
            file=sys.stderr,
        )
        return LINK_EXIT_CODES.get(link.state, REFUSED_EXIT)

    # A CLI run owns a queue pump, so it is a process that can monitor itself: `sweeps=True`
    # registers `SENTINEL_SWEEP` and the controller enqueues one per round for that pump to run.
    #
    # Not on a dry run, and that is the same rule rather than an exception to it. `--dry-run` prints
    # the declaration and stops; it turns no pump, so a sweep registered there could never run, and
    # a registered handler nothing calls is the exact defect this whole seam exists to remove.
    # `--no-sweeps` is for a real run that wants nothing in the round but the research.
    sweeping = not args.no_sweeps and not args.dry_run
    options: dict[str, Any] = {"on_event": on_event, "sweeps": sweeping}
    if link.connected:
        options["session"] = link.session
    if args.empirical_decay:
        options["empirical_decay"] = True
    if args.calibration_source is not None:
        options["calibration_source"] = args.calibration_source
    if root is not None:
        options["root"] = root
    if args.dry_run:
        # A dry run must survive an unhealthy startup: reporting *that* is one of the things it
        # is for. A real run must not, which is `require_healthy`'s default.
        options["require_healthy"] = False
    try:
        runtime, startup = boot(**options)
    except StartupRefused as refusal:
        print(f"startup refused: {refusal}", file=sys.stderr)
        return REFUSED_EXIT

    # Always printed, exactly like the link note and for the same reason: the family historian is
    # binding, so which multiplier it holds changes the grade this run reports, and a reviewer
    # reading a rung has to be told whether an empirical proxy was in it.
    #
    # Read with `getattr` because `boot` is a seam a test substitutes, and a renderer that raised
    # `AttributeError` on a stub runtime would make this line a requirement of every caller rather
    # than a report about the one that exists.
    report = getattr(runtime, "calibration", None)
    if report is not None:
        print(calibration_note(report), file=sys.stderr)
        for limitation in report.limitations:
            print(f"  limitation: {limitation}", file=sys.stderr)
    if args.empirical_decay and not (report is not None and report.applied):
        # The same refusal as `--connect` with no session, for the same reason. An operator who
        # asked for a stricter discount and silently got none would read a grade computed under
        # rules they did not choose — and the looser number is the one that flatters a candidate.
        state = report.state if report is not None else "NO REPORT"
        detail = report.detail if report is not None else "this runtime carries no calibration"
        print(
            f"refused: --empirical-decay was asked for and no discount is in force ({state})."
            f" {detail}."
            " Nothing substitutes a median here; drop the flag to run with the family-size"
            " penalty alone, which is what every previous run used.",
            file=sys.stderr,
        )
        return REFUSED_EXIT

    if args.dry_run:
        # The same derivation `run` performs, so the preview and the real command accept the same
        # input. Without this the dry run refused a blank ``--universe`` that a real run would have
        # filled from `region_config.REGION_DEFAULT_UNIVERSE` — the one failure mode a preview must
        # not have, because the operator's conclusion is "my input is wrong" when it is not.
        request, derived = region_defaults(request)
        for note in derived:
            print(f"derived: {note}", file=sys.stderr)
        try:
            intake = admit(runtime, request, freeze=False, on_event=on_event)
        except IntakeRefused as refusal:
            print(f"refused: {refusal}", file=sys.stderr)
            return REFUSED_EXIT
        print(
            render_dry_run(
                intake,
                wiring=runtime.report,
                startup=startup,
                request=request,
                as_json=args.json,
            )
        )
        return 0
    return _drive(
        args,
        request=request,
        runtime=runtime,
        startup=startup,
        seat_models=seat_models,
        disable_seats=disable_seats,
        on_event=on_event,
    )


def _drive(
    args: argparse.Namespace,
    *,
    request: ResearchInput,
    runtime: Any,
    startup: Any,
    seat_models: Mapping[str, str],
    disable_seats: Mapping[str, str],
    on_event: Any,
) -> int:
    """`controller.run`, and the exit code its terminal state maps to.

    The advisory chain is built only when ``--models`` is passed. Without it `chain_factory` stays
    `None` and the three model-backed seats are `disabled` with a stated reason — which is a fact
    about the invocation, not about the candidate, and is why it is recorded rather than silent.
    """
    chain_factory = None
    if args.models:
        chain_factory = chain_factory_for(
            runtime.b8, worker="cli", on_event=on_event
        )
    try:
        result = run(
            request,
            runtime=runtime,
            startup=startup,
            limits=limits_from_args(args),
            chain_factory=chain_factory,
            seat_models=seat_models or None,
            disable_seats=disable_seats or None,
            attempts=runtime.attempts,
            on_event=on_event,
        )
    except (IntakeRefused, ControllerRefused) as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return REFUSED_EXIT
    print(render(result, as_json=args.json))
    return EXIT_CODES.get(result.state, REFUSED_EXIT)


if __name__ == "__main__":  # pragma: no cover - exercised as a subprocess, not imported
    raise SystemExit(main())










