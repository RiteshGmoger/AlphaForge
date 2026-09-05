"""The structural guarantee that a seat cannot observe another seat's result.

`B8.md` §2.2 states independence as policy and `SeatWorker`'s two-argument signature is the whole of
its enforcement. That signature is necessary and nowhere near sufficient. Three ways round it, none
of which requires anybody to act in bad faith:

- **The object handed in grows an attribute.** A seat receives `packet`. If a future adapter passes
  a richer object — a context, a session, a run bundle — then `packet.outcomes` or `packet.council`
  is one attribute access away, and the seat that reads it produces a *better* answer, which is
  exactly why the reach would survive review.
- **Two workers close over one dictionary.** A shared memo, a shared client with a response cache, a
  shared `dict` accumulating "what we have seen so far". Nothing raises. The second seat to run
  agrees with the first, and nine independent opinions become one opinion and eight echoes. §31's
  E-2 says identical text from two seats is *signal*; a shared cache makes it noise that reads as
  signal.
- **A cache keyed on the candidate.** The most reasonable-looking optimisation in the package. It is
  also the exact mechanism that makes a council non-reproducible: the second run of the same
  candidate returns the first run's answers, so the disagreement between two councils over one
  packet — which §22 calls data about the models — disappears.

So this module holds three mechanisms, one per hole:

- `SeatView` — the object a seat is *allowed* to see. Forwards the packet's own attributes and
  refuses the council-shaped names, deny-list first. `isolated_plan` wraps a `CouncilPlan` so every
  worker gets one.
- `shared_mutable_state` / `assert_seat_isolation` — an inspection of the plan's closures and bound
  objects, returning the seats that share something mutable.
- `assert_no_candidate_keyed_cache` — an AST reading of a module, refusing `functools.lru_cache` and
  module-level mutable containers in the council package.

And one check on the barrier itself: `assert_barrier_held`, which says a council carries all nine
outcomes before anything reads a quorum. `CouncilResult.__post_init__` already refuses eight, so
this is the same fact stated where the *reason* for it lives — §5.1 rule 4 is about ordering, and an
ordering rule enforced only as a length check in a dataclass is an ordering rule nobody can find.

Pure: an AST walk, some `getattr`, and a set difference. No clock, no store, no provider, no import
of the model chain.
"""

from __future__ import annotations

import ast
import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .contracts import SEATS, CouncilResult, FrozenPacket, SeatOutcome
from .errors import SeatIsolationViolated, SeatObservationRefused

__all__ = [
    "FORBIDDEN_ATTRIBUTES",
    "IsolationReport",
    "SeatView",
    "assert_barrier_held",
    "assert_no_candidate_keyed_cache",
    "assert_seat_isolation",
    "barrier_held",
    "isolated_plan",
    "isolated_worker",
    "isolation_report",
    "shared_mutable_state",
]


#: The names a seat may not reach for, whatever it was handed. Deny-list and not allow-list, on
#: purpose and in the same direction as `core/sweep`'s dimension check: an allow-list of packet
#: attributes would have to be updated every time B7 adds a field to `EvidencePacket`, and the
#: update that gets forgotten fails *closed* on a legitimate read — which is the pressure that gets
#: the whole mechanism removed. A deny-list fails open on a new evidence field and closed on the
#: names that mean "another seat's work".
#:
#: The last three entries were missing, and `docs/REVIEW_PASSES.md` A-1 records the measurement:
#: `disagreement` is a `CouncilResult` **field**, `binding_outcomes` and `result_hash` are its
#: **properties**, and all three read straight through a `SeatView` over a richer object. That is the
#: cost a deny-list charges — it is only as complete as the last person to think about it — so
#: `test_every_council_shaped_name_is_denied_or_declared_readable` now makes a new name on
#: `CouncilResult` a decision instead of a silent hole. What that test does *not* do is deny by
#: default: `candidate_id`, `packet_hash`, `input_hash`, `hypothesis_version_id` and `metadata` are
#: `CouncilResult` fields a seat legitimately reads off its own packet, and denying them to keep the
#: list mechanical would break the reads this mechanism exists to permit.
FORBIDDEN_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "outcomes",
        "outcome",
        "council",
        "council_result",
        "result",
        "results",
        "verdicts",
        "quorum",
        "peers",
        "siblings",
        "seat_outcomes",
        "store",
        "disagreement",
        "binding_outcomes",
        "result_hash",
    }
)

#: Mutable types that make two closures one closure. A tuple or a frozenset shared between seats is
#: shared *input* and harmless; a dict, list, set or bytearray is a channel.
_MUTABLE = (dict, list, set, bytearray)


class SeatView:
    """Everything a seat may see: the packet, its hash, and no route to the council.

    Not a dataclass wrapping selected fields, because a fixed field set would have to be edited
    every time B7 adds evidence and the edit would be made by whoever hit the `AttributeError` —
    which is the seat author, at the moment they most want the field. This forwards instead, and
    refuses the names in `FORBIDDEN_ATTRIBUTES`.

    It satisfies `FrozenPacket` (it has a `packet_hash`), so `run_seat` and `verify_packet_hash`
    accept it unchanged. That is what makes the wrapper adoptable: `isolated_plan` can be applied to
    an existing plan without touching a single seat implementation.
    """

    __slots__ = ("_packet", "packet_hash", "seat_name")

    def __init__(self, packet: FrozenPacket, packet_hash: str, *, seat_name: str = "") -> None:
        object.__setattr__(self, "_packet", packet)
        object.__setattr__(self, "packet_hash", str(packet_hash))
        object.__setattr__(self, "seat_name", str(seat_name))

    def __getattribute__(self, name: str) -> Any:
        """Refuse `_packet` itself, which is the one hole `__getattr__` cannot close.

        `__getattr__` runs only when normal lookup fails, and `_packet` is a slot, so normal lookup
        succeeds. That makes `view._packet.outcomes` a complete bypass of `FORBIDDEN_ATTRIBUTES` —
        one attribute longer than the reach the deny-list exists to stop, and the first thing
        anybody writes after seeing the refusal. Refused here rather than renamed, because a
        mangled slot name is an obstacle and this is a rule.
        """
        if name == "_packet":
            raise SeatObservationRefused(
                "a seat may not unwrap its view; the object behind it is not part of the contract",
                reason_code="SEAT_OBSERVATION_REFUSED",
                seat=object.__getattribute__(self, "seat_name") or "(unnamed)",
                attribute=name,
            )
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str) -> Any:
        """Forward to the packet, except for the names that mean somebody else's work.

        A private or dunder name raises `AttributeError` rather than the refusal. That is not
        leniency: `hasattr(view, "__deepcopy__")` and `isinstance(view, FrozenPacket)` are probes,
        and a probe answered with a `CouncilError` turns "this object does not implement copying"
        into "a seat tried to spy", which would make the one refusal that matters unreadable in a
        log full of the ones that do not.
        """
        if name in FORBIDDEN_ATTRIBUTES:
            raise SeatObservationRefused(
                "a seat may read its own packet and nothing else",
                reason_code="SEAT_OBSERVATION_REFUSED",
                seat=self.seat_name or "(unnamed)",
                attribute=name,
            )
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(object.__getattribute__(self, "_packet"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        """Refuse every write. A seat that can annotate the packet can signal the next seat."""
        raise SeatObservationRefused(
            "the packet a seat sees is read-only; a writable packet is a channel between seats",
            reason_code="SEAT_VIEW_IMMUTABLE",
            seat=self.seat_name or "(unnamed)",
            attribute=name,
        )

    def __delattr__(self, name: str) -> None:
        raise SeatObservationRefused(
            "the packet a seat sees is read-only",
            reason_code="SEAT_VIEW_IMMUTABLE",
            seat=self.seat_name or "(unnamed)",
            attribute=name,
        )

    def __repr__(self) -> str:
        """Names the hash and nothing else.

        A `repr` that printed the packet would put nineteen record sets and every platform message
        into any log line that formatted a seat's arguments — and I7 makes the cost of that a
        credential in a log, since the packet's `facts` carry provider text.
        """
        return f"SeatView(seat_name={self.seat_name!r}, packet_hash={self.packet_hash!r})"


def isolated_worker(
    worker: Callable[[Any, str], Any], *, seat_name: str = ""
) -> Callable[[FrozenPacket, str], Any]:
    """Wrap one worker so it receives a `SeatView` instead of the packet itself.

    The wrapper keeps `run_seat`'s contract exactly — two positional arguments, an opinion or
    `None` out — so an isolated worker is indistinguishable from a bare one to everything upstream.
    """

    def isolated(packet: FrozenPacket, packet_hash: str) -> Any:
        return worker(SeatView(packet, packet_hash, seat_name=seat_name), packet_hash)

    isolated.__name__ = f"isolated_{getattr(worker, '__name__', 'worker')}"
    isolated.__doc__ = f"{seat_name or 'seat'} worker, restricted to its own packet."
    return isolated


def isolated_plan(plan: Any) -> Any:
    """The same plan with every worker wrapped. Returns a new plan; `CouncilPlan` is frozen.

    Deliberately not applied inside `run_council`. Two reasons, and the second is the real one:
    wrapping there would make every existing seat test run through a view it was not written for,
    and — more importantly — a guarantee that is applied automatically is a guarantee nobody can
    see. `isolated_plan` in a caller's line is a statement about that council, and §16.2 checks B8
    by what its import lines say.
    """
    from dataclasses import replace

    workers = {
        name: isolated_worker(worker, seat_name=name) for name, worker in plan.workers.items()
    }
    return replace(plan, workers=workers)


def _mutable_cells(worker: Any) -> tuple[int, ...]:
    """The `id()`s of every mutable object this callable can reach without an argument.

    Closure cells, default arguments, keyword defaults, and — for a bound method or a callable
    object — the instance's `__dict__` values. Identity rather than equality: two empty dicts are
    equal and are not a channel; the *same* dict in two closures is.
    """
    found: list[int] = []
    target = worker
    holder = getattr(worker, "__self__", None)
    if holder is not None:
        found.extend(id(value) for value in vars(holder).values() if isinstance(value, _MUTABLE))
        found.append(id(holder))
        target = getattr(worker, "__func__", worker)
    elif not inspect.isfunction(target) and not inspect.ismethod(target):
        call = getattr(type(worker), "__call__", None)
        if call is not None and hasattr(worker, "__dict__"):
            found.extend(id(value) for value in vars(worker).values() if isinstance(value, _MUTABLE))
            found.append(id(worker))

    for cell in getattr(target, "__closure__", None) or ():
        try:
            value = cell.cell_contents
        except ValueError:  # an empty cell in a recursive closure
            continue
        if isinstance(value, _MUTABLE):
            found.append(id(value))
    for value in getattr(target, "__defaults__", None) or ():
        if isinstance(value, _MUTABLE):
            found.append(id(value))
    for value in (getattr(target, "__kwdefaults__", None) or {}).values():
        if isinstance(value, _MUTABLE):
            found.append(id(value))
    return tuple(found)


def shared_mutable_state(plan: Any) -> Mapping[str, tuple[str, ...]]:
    """Groups of seats that can reach the same mutable object, keyed by a stable label.

    An empty mapping is the passing state. Returning the groups rather than a boolean is what makes
    the failure legible: "critic, explainer and second_opinion share one object" points straight at
    the shared client, while `False` sends somebody to read nine worker definitions.

    The label is `"shared-<n>"` and not the object's `id()`, because an `id()` is a memory address
    that differs on every run and would make a test's failure message unstable.
    """
    by_object: dict[int, list[str]] = {}
    for name, worker in plan.workers.items():
        for handle in set(_mutable_cells(worker)):
            by_object.setdefault(handle, []).append(name)
    groups = [sorted(names) for names in by_object.values() if len(names) > 1]
    groups.sort()
    return {f"shared-{index}": tuple(names) for index, names in enumerate(groups, 1)}


def assert_seat_isolation(plan: Any) -> None:
    """Refuse a plan whose seats share mutable state.

    Called before dispatch, not after. A shared cache discovered from the outcomes is discovered by
    noticing that two seats said the same thing — which §31 E-2 explicitly tells us not to treat as
    suspicious — so the only place this is detectable is here, before anybody has an answer.
    """
    shared = shared_mutable_state(plan)
    if shared:
        raise SeatIsolationViolated(
            "two or more seats in this plan can reach the same mutable object",
            reason_code="SEATS_SHARE_MUTABLE_STATE",
            groups="; ".join(f"{key}={','.join(value)}" for key, value in sorted(shared.items())),
        )


def _module_source(module: Any) -> tuple[str, str]:
    """The source text and display path of a module or a path-like. Raises if unreadable."""
    if isinstance(module, (str, Path)):
        path = Path(module)
        return path.read_text(encoding="utf-8"), str(path)
    path = Path(inspect.getfile(module))
    return path.read_text(encoding="utf-8"), getattr(module, "__name__", str(path))


def assert_no_candidate_keyed_cache(module: Any) -> None:
    """Refuse a module that holds a cache a council run could be keyed into.

    Two shapes are refused, both read from the AST rather than by grepping — a grep for `lru_cache`
    matches the word in this docstring, and a test that can be defeated by a comment is not a test:

    - **`functools.lru_cache` / `cache` on anything.** There is no legitimate memo in this package:
      every function here is either a pure hash over its arguments (cheap, and the cache would key
      on a packet hash) or a dispatch that must actually run. §22's "running the council again is a
      new run" is the rule a memo silently reverses.
    - **A module-level mutable container.** A `dict`, `list` or `set` at module scope is process-wide
      and lives as long as the interpreter, so writing to it from a seat is a channel between every
      council in the process. Annotated constants of immutable type (`tuple`, `frozenset`, `Mapping`
      built once and never written) are untouched — the check is on the *literal being mutable*, and
      `SEAT_ORDINALS` in `contracts.py` is a dict comprehension, so it is named as an exemption
      below rather than pretended not to exist.

    `_EXEMPT_MODULE_LEVEL` names the exemptions explicitly. An exemption a reader can see is a
    different thing from a check that quietly does not apply.
    """
    source, label = _module_source(module)
    tree = ast.parse(source)
    offenders: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in node.decorator_list:
                text = ast.unparse(decorator)
                if "lru_cache" in text or text.endswith("cache") or ".cache" in text:
                    offenders.append(f"{node.name} is decorated with {text}")

    for node in tree.body:
        targets: Sequence[ast.expr]
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        value = node.value
        if value is None or not _is_mutable_literal(value):
            continue
        for target in targets:
            name = ast.unparse(target)
            if name in _EXEMPT_MODULE_LEVEL:
                continue
            offenders.append(f"{name} is a module-level mutable container")

    if offenders:
        raise SeatIsolationViolated(
            "this module holds state a council run could be keyed into",
            reason_code="CANDIDATE_KEYED_CACHE",
            module=label,
            found="; ".join(offenders),
        )


#: Module-level names in the council package that are mutable containers and are never written.
#: `__all__` is a `list` because that is the language's convention and `import *` reads it once;
#: the rest are lookup tables built at import from `SEATS` and read-only thereafter. Listed rather
#: than pattern-matched, so adding a new one is a visible decision instead of a widened rule.
_EXEMPT_MODULE_LEVEL: frozenset[str] = frozenset(
    {
        "__all__",
        "SEAT_ORDINALS",
        "POSITIONS",
        "PROSECUTOR_SMELLS",
        "DEVILS_ADVOCATE_FINDINGS",
    }
)


def _is_mutable_literal(node: ast.expr) -> bool:
    """Whether this expression evaluates to a fresh mutable container.

    A call to `dict`, `list`, `set` or `defaultdict` counts; a call to `tuple` or `frozenset` does
    not. Comprehensions count by type: a dict or list comprehension is mutable, a generator is not a
    container at all.
    """
    if isinstance(node, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)):
        return True
    if isinstance(node, ast.Call):
        name = ast.unparse(node.func).rsplit(".", 1)[-1]
        return name in {"dict", "list", "set", "defaultdict", "OrderedDict", "Counter"}
    return False


def barrier_held(result: CouncilResult | Sequence[SeatOutcome]) -> bool:
    """Whether all nine seats had settled before this result existed.

    "Settled" includes failed, timed out and disabled. §5.1 rule 4's barrier is about *waiting*, not
    about succeeding, and a council that waited for nine seats and got four failures obeyed it.
    """
    outcomes = result.outcomes if isinstance(result, CouncilResult) else tuple(result)
    names = {outcome.seat_name for outcome in outcomes}
    return len(outcomes) == len(SEATS) and names == {seat.name for seat in SEATS}


def assert_barrier_held(result: CouncilResult | Sequence[SeatOutcome]) -> None:
    """§5.1 rule 4, as a refusal that names the seats that are missing.

    `CouncilResult` already refuses a length other than nine at construction. This exists for the
    sequence form — the outcomes collected but not yet assembled, which is the one moment a partial
    set is representable — and so that the ordering rule has a name a reader can grep for.
    """
    outcomes = result.outcomes if isinstance(result, CouncilResult) else tuple(result)
    present = {outcome.seat_name for outcome in outcomes}
    missing = tuple(seat.name for seat in SEATS if seat.name not in present)
    if missing or len(outcomes) != len(SEATS):
        raise SeatIsolationViolated(
            "a quorum may not be read before every seat has settled (§5.1 rule 4)",
            reason_code="BARRIER_NOT_HELD",
            collected=str(len(outcomes)),
            missing=", ".join(missing) or "(none, but the count is wrong)",
        )


@dataclass(frozen=True)
class IsolationReport:
    """What one plan and one result look like against all four checks.

    A report rather than four separate calls at the call site, because the four failures have one
    meaning between them — "these nine opinions are not nine opinions" — and a caller that runs
    three of the four checks has learned almost nothing.
    """

    shared_state: Mapping[str, tuple[str, ...]]
    barrier: bool
    seats: int

    @property
    def isolated(self) -> bool:
        return not self.shared_state and self.barrier

    def reasons(self) -> tuple[str, ...]:
        """Plain sentences, in a fixed order, for a UI or a refusal's details."""
        found: list[str] = []
        for key, names in sorted(self.shared_state.items()):
            found.append(f"{key}: {', '.join(names)} share a mutable object")
        if not self.barrier:
            found.append("the collection barrier did not hold; fewer than nine seats settled")
        return tuple(found)


def isolation_report(plan: Any, result: CouncilResult | None = None) -> IsolationReport:
    """The four checks as one value. `result=None` reports on the plan alone, before dispatch."""
    return IsolationReport(
        shared_state=shared_mutable_state(plan),
        barrier=True if result is None else barrier_held(result),
        seats=len(plan.workers),
    )
