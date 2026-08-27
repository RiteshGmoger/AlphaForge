#!/usr/bin/env python3
"""Multi-agent coordination for this repo: sessions, file leases, journal, board.

Design contract
---------------
1. Every mutation of ``docs/agent_state.json`` happens inside an exclusive
   ``flock`` on ``docs/.agent_state.lock`` and lands via ``os.replace``, so
   concurrent agents can never lose an update or read a torn file.
2. Lock keys are repo-relative POSIX paths, so ``core/x.py``, ``./core/x.py``
   and an absolute path are the *same* key. Directory locks cover descendants.
3. A file lease outlives a lapsed heartbeat. Going quiet for a long build must
   never hand your file to someone else; only lease expiry or an explicit
   release/steal does that.
4. ``docs/agent_sync.md`` machine sections are *generated*. Nobody hand-edits
   them, so two writers cannot clobber each other. Prose lives between the
   HUMAN markers and is never rewritten by this tool.
5. Nothing is destroyed. Compaction moves event bodies to an archive journal;
   unparseable state is quarantined, not silently reset.

Exit codes: 0 ok / 1 usage / 2 conflict or denied / 3 state problem.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

try:  # POSIX only; guarded so --help and status still work elsewhere.
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
STATE_PATH = DOCS / "agent_state.json"
STATE_BAK = DOCS / "agent_state.json.bak"
MUTEX_PATH = DOCS / ".agent_state.lock"
EVENTS_PATH = DOCS / "agent_events.ndjson"
EVENTS_ARCHIVE = DOCS / "agent_events.archive.ndjson"
SYNC_PATH = DOCS / "agent_sync.md"
DECISIONS_PATH = DOCS / "agent_decisions.md"
ARCHIVE_MD = DOCS / "agent_log_archive.md"
SCHEMA_VERSION = 2

#: A session is "live" for this long after its last heartbeat. Sized for an
#: agent that may spend a while inside one tool call, not for a busy daemon.
SESSION_TTL_SECONDS = 900
#: A file lease survives this long without a renew, independent of heartbeats.
LEASE_SECONDS = 3600
#: How long to wait for the state mutex before giving up.
MUTEX_TIMEOUT_SECONDS = 15.0
#: Machine-rendered activity rows kept on the board.
BOARD_EVENTS = 12

HUMAN_BEGIN = "<!-- AGENT-COORD:HUMAN:BEGIN -->"
HUMAN_END = "<!-- AGENT-COORD:HUMAN:END -->"
GEN_BEGIN = "<!-- AGENT-COORD:GENERATED:BEGIN -->"
GEN_END = "<!-- AGENT-COORD:GENERATED:END -->"

EXIT_OK = 0
EXIT_USAGE = 1
EXIT_CONFLICT = 2
EXIT_STATE = 3

AGENT_KINDS = ("codex", "claude", "other")

#: Depth of nested state_mutex() acquisitions in this process.
_MUTEX_DEPTH = 0


class CoordError(Exception):
    """Fatal, user-facing failure carrying a process exit code."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------
# time
# --------------------------------------------------------------------------


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(moment: datetime | None = None) -> str:
    return (moment or utc_now()).isoformat().replace("+00:00", "Z")


def parse_ts(value: Any) -> datetime | None:
    """Parse a timestamp defensively. Naive input is read as UTC, never raises."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)
def age_seconds(value: Any, now: datetime | None = None) -> float | None:
    moment = parse_ts(value)
    if moment is None:
        return None
    return ((now or utc_now()) - moment).total_seconds()


def human_age(value: Any) -> str:
    seconds = age_seconds(value)
    if seconds is None:
        return "unknown"
    seconds = int(seconds)
    if seconds < 0:
        return "in the future"
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h {seconds % 3600 // 60}m ago"
    return f"{seconds // 86400}d ago"


# --------------------------------------------------------------------------
# atomic storage
# --------------------------------------------------------------------------


def ensure_dirs() -> None:
    DOCS.mkdir(parents=True, exist_ok=True)


@contextmanager
def state_mutex(timeout: float = MUTEX_TIMEOUT_SECONDS) -> Iterator[None]:
    """Hold an exclusive advisory lock for one read-modify-write cycle.

    Every writer takes this. Without it, two agents read the same state, each
    applies its own change to that stale copy, and the second write erases the
    first -- which for a lock table means two agents both believe they own a
    file.
    """
    global _MUTEX_DEPTH
    ensure_dirs()
    if fcntl is None or _MUTEX_DEPTH > 0:
        # Re-entrant call: flock is per open-file-description, so a second
        # acquire in this process would deadlock against the first.
        _MUTEX_DEPTH += 1
        try:
            yield
        finally:
            _MUTEX_DEPTH -= 1
        return
    handle = MUTEX_PATH.open("a+", encoding="utf-8")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    raise CoordError(
                        EXIT_STATE,
                        f"timed out after {timeout:.0f}s waiting for the state mutex "
                        f"({MUTEX_PATH}). Another agent_coord process is stuck; "
                        "check for it, then delete the lock file if nothing holds it.",
                    )
                time.sleep(0.02)
        _MUTEX_DEPTH += 1
        yield
    finally:
        _MUTEX_DEPTH = max(0, _MUTEX_DEPTH - 1)
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
def atomic_write(path: Path, text: str) -> None:
    """Replace ``path`` in one step: a reader sees the old or new file, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    dir_fd = os.open(str(path.parent), os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    except OSError:  # pragma: no cover - some filesystems refuse dir fsync
        pass
    finally:
        os.close(dir_fd)


def atomic_append(path: Path, line: str) -> None:
    """Append one journal line. O_APPEND keeps concurrent writers from interleaving."""
    ensure_dirs()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line.rstrip(chr(10)) + chr(10))
        handle.flush()
        os.fsync(handle.fileno())


def empty_state() -> dict[str, Any]:
    return {"version": SCHEMA_VERSION, "updated_utc": iso(), "sessions": {}, "locks": {}}


def _quarantine(path: Path, reason: str) -> Path:
    dest = path.with_name(f"{path.name}.corrupt.{utc_now().strftime('%Y%m%dT%H%M%SZ')}")
    try:
        shutil.copy2(path, dest)
    except OSError:  # pragma: no cover
        pass
    warn(f"{path.name} is unusable ({reason}). Kept a copy at {dest.name}.")
    return dest


def _coerce_state(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    sessions = data.get("sessions")
    locks = data.get("locks")
    if not isinstance(sessions, dict) or not isinstance(locks, dict):
        return None
    state = empty_state()
    state["version"] = SCHEMA_VERSION
    state["sessions"] = {str(k): v for k, v in sessions.items() if isinstance(v, dict)}
    state["locks"] = {str(k): v for k, v in locks.items() if isinstance(v, dict)}
    return state
def warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def load_state() -> dict[str, Any]:
    """Read state. On damage, recover from the backup and never silently blank out."""
    ensure_dirs()
    if not STATE_PATH.exists():
        return empty_state()

    raw: str | None = None
    try:
        raw = STATE_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        raise CoordError(EXIT_STATE, f"cannot read {STATE_PATH}: {exc}") from exc

    parsed: Any = None
    reason = ""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        reason = f"invalid JSON at line {exc.lineno}"

    state = _coerce_state(parsed) if not reason else None
    if state is not None:
        return _migrate(state)

    _quarantine(STATE_PATH, reason or "unexpected shape")
    if STATE_BAK.exists():
        try:
            backup = _coerce_state(json.loads(STATE_BAK.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            backup = None
        if backup is not None:
            warn(f"recovered sessions and locks from {STATE_BAK.name}.")
            return _migrate(backup)
    warn("starting from empty state: all sessions and leases are gone. Re-run boot, "
         "and re-take any lease you still need.")
    return empty_state()


def _migrate(state: dict[str, Any]) -> dict[str, Any]:
    """Fill in fields added after v1 so old state files keep working."""
    for path, lock in state.get("locks", {}).items():
        lock.setdefault("path", path)
        lock.setdefault("locked_by", "")
        lock.setdefault("purpose", "")
        lock.setdefault("locked_utc", iso())
        lock.setdefault("renewed_utc", lock["locked_utc"])
        if not lock.get("expires_utc"):
            base = parse_ts(lock["renewed_utc"]) or utc_now()
            lock["expires_utc"] = iso(base + timedelta(seconds=LEASE_SECONDS))
    for agent_id, session in state.get("sessions", {}).items():
        session.setdefault("agent_id", agent_id)
        session.setdefault("agent_kind", "other")
        session.setdefault("terminal", "unknown")
        session.setdefault("role", "")
        session.setdefault("started_utc", iso())
        session.setdefault("last_heartbeat_utc", session["started_utc"])
    return state
def save_state(state: dict[str, Any]) -> None:
    """Persist state, keeping the previous good copy as a one-deep backup."""
    if STATE_PATH.exists():
        try:
            shutil.copy2(STATE_PATH, STATE_BAK)
        except OSError:  # pragma: no cover
            pass
    state["version"] = SCHEMA_VERSION
    state["updated_utc"] = iso()
    atomic_write(STATE_PATH, json.dumps(state, indent=2, sort_keys=True) + chr(10))


def append_event(kind: str, payload: dict[str, Any]) -> None:
    row = {"time_utc": iso(), "kind": kind, "payload": payload}
    # Under the mutex so a concurrent `compact` rewrite cannot drop this line.
    with state_mutex():
        atomic_append(EVENTS_PATH, json.dumps(row, sort_keys=True))


def read_events(path: Path = EVENTS_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# --------------------------------------------------------------------------
# paths and leases
# --------------------------------------------------------------------------


def norm_path(raw: str) -> str:
    """Collapse every spelling of a path to one repo-relative POSIX key.

    Without this, ``core/x.py``, ``./core/x.py`` and ``/abs/core/x.py`` are three
    dictionary keys, so two agents can each hold "the lock" on one real file.
    """
    text = (raw or "").strip()
    if not text:
        raise CoordError(EXIT_USAGE, "--path must not be empty")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    resolved = Path(os.path.normpath(str(candidate)))
    try:
        relative = resolved.relative_to(ROOT)
    except ValueError:
        raise CoordError(
            EXIT_USAGE,
            f"{raw!r} resolves to {resolved}, outside the repo root {ROOT}. "
            "Leases only cover files in this repo.",
        ) from None
    key = relative.as_posix()
    if key in ("", "."):
        raise CoordError(EXIT_USAGE, "refusing to lease the whole repo root")
    return key
def paths_overlap(a: str, b: str) -> bool:
    """True when two lease keys cover any of the same files."""
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def lease_expired(lock: dict[str, Any], now: datetime | None = None) -> bool:
    expires = parse_ts(lock.get("expires_utc"))
    if expires is None:
        return True
    return (now or utc_now()) >= expires


def prune_leases(state: dict[str, Any]) -> list[str]:
    """Drop expired leases only. A quiet owner keeps its files until the lease ends."""
    now = utc_now()
    dropped = [p for p, lock in state.get("locks", {}).items() if lease_expired(lock, now)]
    for path in dropped:
        state["locks"].pop(path, None)
    return dropped


def live_sessions(state: dict[str, Any], ttl: int = SESSION_TTL_SECONDS) -> list[dict[str, Any]]:
    now = utc_now()
    rows = []
    for session in state.get("sessions", {}).values():
        seen = age_seconds(session.get("last_heartbeat_utc"), now)
        if seen is not None and seen <= ttl:
            rows.append(session)
    rows.sort(key=lambda row: (str(row.get("agent_kind")), str(row.get("agent_id"))))
    return rows


def prune_sessions(state: dict[str, Any], ttl: int = SESSION_TTL_SECONDS) -> list[str]:
    """Forget dead sessions. Their leases stay until expiry, then prune_leases takes them."""
    now = utc_now()
    gone = []
    for agent_id, session in list(state.get("sessions", {}).items()):
        seen = age_seconds(session.get("last_heartbeat_utc"), now)
        if seen is None or seen > ttl:
            gone.append(agent_id)
    for agent_id in gone:
        state["sessions"].pop(agent_id, None)
    return gone


def mode_of(state: dict[str, Any], ttl: int = SESSION_TTL_SECONDS) -> str:
    return "COLLAB" if len(live_sessions(state, ttl)) >= 2 else "SOLO"


def blocking_lease(state: dict[str, Any], path_key: str, agent_id: str) -> dict[str, Any] | None:
    """The lease that stops ``agent_id`` writing ``path_key``, if any."""
    for other_key, lock in state.get("locks", {}).items():
        if lease_expired(lock):
            continue
        if str(lock.get("locked_by")) == agent_id:
            continue
        if paths_overlap(path_key, other_key):
            return lock
    return None
def resolve_agent_id(args: argparse.Namespace, required: bool = True) -> str:
    agent_id = (getattr(args, "agent_id", None) or os.environ.get("AGENT_ID") or "").strip()
    if not agent_id and required:
        raise CoordError(
            EXIT_USAGE,
            "no agent id. Pass --agent-id, or export AGENT_ID=<your-id> once per shell.",
        )
    return agent_id


def resolve_agent_kind(args: argparse.Namespace) -> str:
    kind = (getattr(args, "agent_kind", None) or os.environ.get("AGENT_KIND") or "other").strip()
    return kind if kind in AGENT_KINDS else "other"


def print_roster(state: dict[str, Any], ttl: int) -> None:
    rows = live_sessions(state, ttl)
    print(f"mode={mode_of(state, ttl)}")
    print(f"active_agents={len(rows)}")
    for row in rows:
        print(
            f"- {row.get('agent_id')} ({row.get('agent_kind')})"
            f" role={row.get('role') or '-'}"
            f" terminal={row.get('terminal')}"
            f" seen={human_age(row.get('last_heartbeat_utc'))}"
        )
    held = {p: l for p, l in state.get("locks", {}).items() if not lease_expired(l)}
    print(f"active_leases={len(held)}")
    for path, lock in sorted(held.items()):
        print(f"- {path} <- {lock.get('locked_by')} ({lock.get('purpose') or 'no purpose given'})")


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


def cmd_boot(args: argparse.Namespace) -> int:
    agent_id = resolve_agent_id(args)
    with state_mutex():
        state = load_state()
        prune_sessions(state, args.ttl_seconds)
        prune_leases(state)
        previous = state["sessions"].get(agent_id, {})
        now = iso()
        state["sessions"][agent_id] = {
            "agent_id": agent_id,
            "agent_kind": resolve_agent_kind(args),
            "role": args.role or previous.get("role", ""),
            "terminal": args.terminal,
            "repo_root": str(ROOT),
            "pid": os.getpid(),
            "started_utc": str(previous.get("started_utc", now)),
            "last_heartbeat_utc": now,
        }
        save_state(state)
        mode = mode_of(state, args.ttl_seconds)
        mine = [p for p, l in state["locks"].items()
                if str(l.get("locked_by")) == agent_id and not lease_expired(l)]
        print_roster(state, args.ttl_seconds)
    append_event("boot", {"agent_id": agent_id, "mode": mode, "terminal": args.terminal})
    if mine:
        print(f"resumed_leases={len(mine)} (you already hold: {', '.join(sorted(mine))})")
    if mode == "COLLAB":
        print("next=take a lease before every edit: agent_coord.py lock add --path <file>")
    else:
        print("next=you are alone; normal workflow, still leasing anything long-running")
    render_board()
    return EXIT_OK


def cmd_heartbeat(args: argparse.Namespace) -> int:
    agent_id = resolve_agent_id(args)
    with state_mutex():
        state = load_state()
        session = state["sessions"].get(agent_id)
        if session is None:
            if args.strict:
                raise CoordError(
                    EXIT_USAGE,
                    f"{agent_id!r} was never booted. Run boot first, or drop --strict. "
                    "Auto-creating sessions on a typo'd id is how phantom agents appear.",
                )
            session = {
                "agent_id": agent_id,
                "agent_kind": resolve_agent_kind(args),
                "role": args.role or "",
                "terminal": args.terminal,
                "repo_root": str(ROOT),
                "pid": os.getpid(),
                "started_utc": iso(),
            }
            state["sessions"][agent_id] = session
        session["last_heartbeat_utc"] = iso()
        if args.terminal and args.terminal != "unknown":
            session["terminal"] = args.terminal
        if args.role:
            session["role"] = args.role
        if args.renew_leases:
            fresh = iso(utc_now() + timedelta(seconds=args.lease_seconds))
            renewed = 0
            for lock in state["locks"].values():
                if str(lock.get("locked_by")) == agent_id:
                    lock["renewed_utc"] = iso()
                    lock["expires_utc"] = fresh
                    renewed += 1
            if renewed:
                print(f"renewed_leases={renewed}")
        prune_leases(state)
        save_state(state)
        mode = mode_of(state, args.ttl_seconds)
    print(f"ok mode={mode}")
    return EXIT_OK
def cmd_status(args: argparse.Namespace) -> int:
    """Read-only. Reporting must never mutate shared state."""
    with state_mutex():
        state = load_state()
    live = live_sessions(state, args.ttl_seconds)
    held = {p: l for p, l in state.get("locks", {}).items() if not lease_expired(l)}
    stale = [s.get("agent_id") for s in state.get("sessions", {}).values()
             if s not in live]
    view = {
        "mode": mode_of(state, args.ttl_seconds),
        "now_utc": iso(),
        "active_count": len(live),
        "active": live,
        "stale_sessions": sorted(str(a) for a in stale),
        "locks": held,
        "expired_locks": sorted(p for p, l in state.get("locks", {}).items() if lease_expired(l)),
        "state_updated_utc": state.get("updated_utc"),
    }
    if args.json:
        print(json.dumps(view, indent=2, sort_keys=True))
        return EXIT_OK
    print_roster(state, args.ttl_seconds)
    if view["stale_sessions"]:
        print(f"stale_sessions={', '.join(view['stale_sessions'])}")
    if view["expired_locks"]:
        print(f"expired_leases={', '.join(view['expired_locks'])}")
    return EXIT_OK


def cmd_lock_add(args: argparse.Namespace) -> int:
    agent_id = resolve_agent_id(args)
    keys = [norm_path(p) for p in args.path]
    with state_mutex():
        state = load_state()
        prune_leases(state)
        conflicts: list[tuple[str, dict[str, Any]]] = []
        for key in keys:
            held = blocking_lease(state, key, agent_id)
            if held is not None:
                conflicts.append((key, held))
        if conflicts:
            # All-or-nothing: a partial grant leaves the caller unsure what it owns.
            for key, held in conflicts:
                print(
                    f"error=held_by_other path={key} locked_by={held.get('locked_by')}"
                    f" covering={held.get('path')} purpose={held.get('purpose') or '-'}"
                    f" expires_in={human_age(held.get('expires_utc'))}",
                    file=sys.stderr,
                )
            print("hint=ask the owner to release, or `lock steal --force --reason ...`",
                  file=sys.stderr)
            return EXIT_CONFLICT
        expires = iso(utc_now() + timedelta(seconds=args.lease_seconds))
        for key in keys:
            existing = state["locks"].get(key, {})
            state["locks"][key] = {
                "path": key,
                "locked_by": agent_id,
                "purpose": args.purpose or existing.get("purpose", ""),
                "locked_utc": str(existing.get("locked_utc", iso())),
                "renewed_utc": iso(),
                "expires_utc": expires,
            }
        save_state(state)
    append_event("lease_add", {"agent_id": agent_id, "paths": keys, "purpose": args.purpose})
    print(f"ok leased={len(keys)} expires_utc={expires}")
    for key in keys:
        print(f"- {key}")
    return EXIT_OK
def cmd_lock_remove(args: argparse.Namespace) -> int:
    agent_id = resolve_agent_id(args)
    keys = [norm_path(p) for p in args.path]
    removed: list[str] = []
    with state_mutex():
        state = load_state()
        for key in keys:
            existing = state["locks"].get(key)
            if existing is None:
                continue
            if str(existing.get("locked_by")) != agent_id:
                print(f"error=owned_by_other path={key} locked_by={existing.get('locked_by')}",
                      file=sys.stderr)
                print("hint=use `lock steal --force --reason ...` if the owner is gone",
                      file=sys.stderr)
                return EXIT_CONFLICT
            state["locks"].pop(key, None)
            removed.append(key)
        if removed:
            save_state(state)
    if removed:
        append_event("lease_remove", {"agent_id": agent_id, "paths": removed})
    print(f"ok released={len(removed)}")
    return EXIT_OK


def cmd_lock_renew(args: argparse.Namespace) -> int:
    agent_id = resolve_agent_id(args)
    with state_mutex():
        state = load_state()
        expires = iso(utc_now() + timedelta(seconds=args.lease_seconds))
        targets = [norm_path(p) for p in args.path] if args.path else [
            p for p, l in state["locks"].items() if str(l.get("locked_by")) == agent_id
        ]
        renewed = []
        for key in targets:
            lock = state["locks"].get(key)
            if lock is None or str(lock.get("locked_by")) != agent_id:
                print(f"error=not_yours path={key}", file=sys.stderr)
                return EXIT_CONFLICT
            lock["renewed_utc"] = iso()
            lock["expires_utc"] = expires
            renewed.append(key)
        save_state(state)
    print(f"ok renewed={len(renewed)} expires_utc={expires}")
    return EXIT_OK


def cmd_lock_list(args: argparse.Namespace) -> int:
    with state_mutex():
        state = load_state()
    held = {p: l for p, l in state.get("locks", {}).items() if not lease_expired(l)}
    if args.json:
        print(json.dumps(held, indent=2, sort_keys=True))
        return EXIT_OK
    if not held:
        print("no active leases")
        return EXIT_OK
    for path, lock in sorted(held.items()):
        print(f"{path}\t{lock.get('locked_by')}\t{lock.get('purpose') or '-'}"
              f"\texpires {lock.get('expires_utc')}")
    return EXIT_OK
def cmd_lock_steal(args: argparse.Namespace) -> int:
    """Take someone else's lease on purpose, on the record."""
    agent_id = resolve_agent_id(args)
    if not args.reason:
        raise CoordError(EXIT_USAGE, "--reason is required: a steal must be explainable later")
    keys = [norm_path(p) for p in args.path]
    stolen: list[dict[str, Any]] = []
    with state_mutex():
        state = load_state()
        expires = iso(utc_now() + timedelta(seconds=args.lease_seconds))
        for key in keys:
            previous = state["locks"].get(key)
            if previous is not None and str(previous.get("locked_by")) != agent_id:
                owner_live = any(s.get("agent_id") == previous.get("locked_by")
                                 for s in live_sessions(state, args.ttl_seconds))
                if owner_live and not args.force:
                    print(f"error=owner_still_live path={key} locked_by={previous.get('locked_by')}"
                          " (pass --force to override anyway)", file=sys.stderr)
                    return EXIT_CONFLICT
                stolen.append({"path": key, "from": previous.get("locked_by"),
                               "owner_was_live": owner_live})
            state["locks"][key] = {
                "path": key,
                "locked_by": agent_id,
                "purpose": args.purpose or f"stolen: {args.reason}",
                "locked_utc": iso(),
                "renewed_utc": iso(),
                "expires_utc": expires,
                "stolen_from": (previous or {}).get("locked_by", ""),
                "steal_reason": args.reason,
            }
        save_state(state)
    append_event("lease_steal", {"agent_id": agent_id, "reason": args.reason, "stolen": stolen,
                                 "paths": keys})
    print(f"ok stolen={len(stolen)} leased={len(keys)}")
    for row in stolen:
        print(f"- {row['path']} taken from {row['from']} (owner_was_live={row['owner_was_live']})")
    return EXIT_OK


def cmd_release_all(args: argparse.Namespace) -> int:
    """Clean shutdown: drop every lease and deregister. Run this when you finish."""
    agent_id = resolve_agent_id(args)
    with state_mutex():
        state = load_state()
        released = [p for p, l in state["locks"].items() if str(l.get("locked_by")) == agent_id]
        for path in released:
            state["locks"].pop(path, None)
        left = args.keep_session is False and state["sessions"].pop(agent_id, None) is not None
        save_state(state)
    append_event("release_all", {"agent_id": agent_id, "paths": released, "deregistered": left})
    print(f"ok released={len(released)} deregistered={left}")
    render_board()
    return EXIT_OK
def _paths_from_hook_payload(text: str) -> list[str]:
    """Pull edited paths out of a Claude Code PreToolUse payload."""
    try:
        payload = json.loads(text or "{}")
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    found: list[str] = []
    for field in ("file_path", "notebook_path", "path"):
        value = tool_input.get(field)
        if isinstance(value, str) and value.strip():
            found.append(value)
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for edit in edits:
            if isinstance(edit, dict) and isinstance(edit.get("file_path"), str):
                found.append(edit["file_path"])
    return list(dict.fromkeys(found))


def cmd_guard(args: argparse.Namespace) -> int:
    """Gate one write. Exit 0 allows, exit 2 blocks. Designed to fail open.

    A bug in coordination must never stop real work, so anything unexpected
    here allows the write and complains on stderr instead.
    """
    raw_paths = list(args.path or [])
    if args.stdin:
        raw_paths += _paths_from_hook_payload(sys.stdin.read())
    if not raw_paths:
        return EXIT_OK

    agent_id = resolve_agent_id(args, required=False)
    try:
        keys = []
        for raw in raw_paths:
            try:
                keys.append(norm_path(raw))
            except CoordError:
                continue  # outside the repo: not ours to police
        if not keys:
            return EXIT_OK
        with state_mutex(timeout=3.0):
            state = load_state()
        mode = mode_of(state, args.ttl_seconds)
    except CoordError as exc:
        warn(f"guard could not read coordination state ({exc}); allowing the write.")
        return EXIT_OK
    except Exception as exc:  # pragma: no cover - defensive
        warn(f"guard failed ({exc!r}); allowing the write.")
        return EXIT_OK

    if mode == "SOLO" and not args.always:
        return EXIT_OK
    if not agent_id:
        warn("AGENT_ID is not set, so writes cannot be attributed. Allowing, but run "
             "`export AGENT_ID=<your-id>` and boot to get real protection.")
        return EXIT_OK
    for key in keys:
        held = blocking_lease(state, key, agent_id)
        if held is not None:
            print(
                f"BLOCKED by multi-agent protocol: {key} is leased by "
                f"{held.get('locked_by')} (covering {held.get('path')}; purpose: "
                f"{held.get('purpose') or 'unspecified'}).\n"
                f"Do not edit it. Either work on something else, ask that agent to run "
                f"`agent_coord.py lock remove --path {key}`, or take it over deliberately "
                f"with `agent_coord.py lock steal --path {key} --reason '<why>'`.",
                file=sys.stderr,
            )
            append_event("guard_block", {"agent_id": agent_id, "path": key,
                                         "owner": held.get("locked_by")})
            return EXIT_CONFLICT

    if args.require_lease:
        mine = {p for p, l in state.get("locks", {}).items()
                if str(l.get("locked_by")) == agent_id and not lease_expired(l)}
        for key in keys:
            if not any(paths_overlap(key, held) for held in mine):
                print(
                    f"BLOCKED by multi-agent protocol: {mode} mode requires a lease before "
                    f"editing {key}, and you hold none covering it.\n"
                    f"Run: python agent_coord.py lock add --path {key} --purpose '<why>'\n"
                    f"then retry the edit.",
                    file=sys.stderr,
                )
                append_event("guard_block", {"agent_id": agent_id, "path": key,
                                             "owner": None, "reason": "no_lease"})
                return EXIT_CONFLICT
    return EXIT_OK


def cmd_log(args: argparse.Namespace) -> int:
    agent_id = resolve_agent_id(args)
    payload = {
        "agent_id": agent_id,
        "task": args.task,
        "files": list(args.files or []),
        "changes": args.changes,
        "tests": args.tests,
        "risks": args.risks,
        "next_ask": args.next_ask,
    }
    append_event("milestone", payload)
    if not args.no_render:
        render_board()
    print("ok logged")
    return EXIT_OK
def cmd_handoff(args: argparse.Namespace) -> int:
    """Record the handoff format the protocol asks for, in one call."""
    agent_id = resolve_agent_id(args)
    payload = {
        "agent_id": agent_id,
        "to": args.to,
        "task": args.task,
        "files": list(args.files or []),
        "changes": args.changes,
        "tests": args.tests,
        "risks": args.risks,
        "next_ask": args.next_ask,
        "leases_held": [],
    }
    with state_mutex():
        state = load_state()
        payload["leases_held"] = sorted(
            p for p, l in state.get("locks", {}).items()
            if str(l.get("locked_by")) == agent_id and not lease_expired(l)
        )
    append_event("handoff", payload)
    render_board()
    print(f"ok handoff to={args.to} leases_held={len(payload['leases_held'])}")
    return EXIT_OK


def cmd_decide(args: argparse.Namespace) -> int:
    """Append one durable decision. Separate from the noisy journal on purpose."""
    agent_id = resolve_agent_id(args)
    text = args.text.strip()
    if not text:
        raise CoordError(EXIT_USAGE, "--text must not be empty")
    ensure_files()
    line = f"- {iso()} [{agent_id}] {text}"
    if args.rationale:
        line += f"\n  - Why: {args.rationale.strip()}"
    with state_mutex():
        current = DECISIONS_PATH.read_text(encoding="utf-8")
        atomic_write(DECISIONS_PATH, current.rstrip(chr(10)) + chr(10) + line + chr(10))
    append_event("decision", {"agent_id": agent_id, "text": text, "rationale": args.rationale})
    print(f"ok decision recorded in {DECISIONS_PATH.relative_to(ROOT)}")
    return EXIT_OK


def ensure_files() -> None:
    ensure_dirs()
    seeds = {
        DECISIONS_PATH: "# Agent Decisions\n\nDurable multi-agent decisions, newest last.\n"
                        "Written by `agent_coord.py decide`; safe to edit by hand.\n\n"
                        "## Decision Log\n",
        ARCHIVE_MD: "# Agent Activity Archive\n\nCompaction receipts. Full event bodies live in "
                    "`agent_events.archive.ndjson`.\n\n## Receipts\n",
    }
    for path, seed in seeds.items():
        if not path.exists():
            atomic_write(path, seed)
    if not EVENTS_PATH.exists():
        atomic_write(EVENTS_PATH, "")
DEFAULT_HUMAN_BLOCK = """## Work Queue

_Owned by humans and agents. This tool never rewrites anything between the HUMAN
markers, so edit freely -- but only one agent at a time, and say so in the journal._

- [ ] (nothing queued)

## Defender Review Checklist

- Contract compatibility preserved
- Determinism and idempotency preserved where relevant
- No unsafe execution paths introduced
- No credential or sensitive data leakage
- Tests cover the changed behaviour and pass
"""


def split_board(text: str) -> str:
    """Return the human-owned block, preserving legacy content on first render."""
    if HUMAN_BEGIN in text and HUMAN_END in text:
        start = text.index(HUMAN_BEGIN) + len(HUMAN_BEGIN)
        return text[start:text.index(HUMAN_END)].strip(chr(10))
    if not text.strip():
        return DEFAULT_HUMAN_BLOCK.strip(chr(10))
    # Legacy board: keep every line the humans wrote, minus the title.
    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return chr(10).join(lines).strip(chr(10)) or DEFAULT_HUMAN_BLOCK.strip(chr(10))


def _table(headers: list[str], rows: list[list[str]], empty: str) -> list[str]:
    if not rows:
        return [f"_{empty}_"]
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        cells = [str(c).replace("|", chr(92) + "|").replace(chr(10), " ") for c in row]
        out.append("| " + " | ".join(cells) + " |")
    return out


def _render_events(events: list[dict[str, Any]], limit: int) -> list[str]:
    # guard_block stays in the journal for forensics but is diagnostics, not news.
    interesting = [e for e in events
                   if e.get("kind") in ("milestone", "handoff", "lease_steal", "decision")]
    out: list[str] = []
    for event in reversed(interesting[-limit:]):
        payload = event.get("payload", {}) if isinstance(event.get("payload"), dict) else {}
        who = payload.get("agent_id", "?")
        head = payload.get("task") or payload.get("text") or payload.get("reason") \
            or payload.get("path") or event.get("kind")
        out.append(f"- `{event.get('time_utc')}` **{who}** ({event.get('kind')}) — {head}")
        for label, key in (("Files", "files"), ("Changes", "changes"), ("Tests", "tests"),
                           ("Risks", "risks"), ("Next ask", "next_ask"), ("To", "to")):
            value = payload.get(key)
            if isinstance(value, list):
                value = ", ".join(str(v) for v in value)
            if value:
                out.append(f"  - {label}: {value}")
    return out or ["_no milestones recorded yet_"]
def render_board(ttl: int = SESSION_TTL_SECONDS, events_limit: int = BOARD_EVENTS) -> None:
    """Rewrite the machine half of the board from state. Single writer, no races."""
    ensure_files()
    with state_mutex():
        state = load_state()
        events = read_events()
        previous = SYNC_PATH.read_text(encoding="utf-8") if SYNC_PATH.exists() else ""
        human = split_board(previous)

        live = live_sessions(state, ttl)
        mode = mode_of(state, ttl)
        held = {p: l for p, l in state.get("locks", {}).items() if not lease_expired(l)}

        body: list[str] = [
            "# Agent Sync Board",
            "",
            GEN_BEGIN,
            "<!-- Generated by agent_coord.py. Edits here are overwritten;",
            "     put prose in the HUMAN block further down. -->",
            "",
            f"**Mode `{mode}`** · {len(live)} live agent(s) · {len(held)} active lease(s)"
            f" · rendered `{iso()}`",
            "",
            f"- Repo root: `{ROOT}`",
            f"- Session TTL: {ttl}s · lease default: {LEASE_SECONDS}s",
            "- `SOLO` = one live agent, work normally. `COLLAB` = two or more, lease before"
            " every edit.",
            "",
            "## Live Agents",
            "",
        ]
        body += _table(
            ["agent_id", "kind", "role", "terminal", "started (UTC)", "last seen"],
            [[s.get("agent_id"), s.get("agent_kind"), s.get("role") or "-", s.get("terminal"),
              s.get("started_utc"), human_age(s.get("last_heartbeat_utc"))] for s in live],
            "no live agents; run `agent_coord.py boot`",
        )
        body += ["", "## Active Leases", ""]
        body += _table(
            ["path", "locked_by", "purpose", "expires (UTC)"],
            [[p, l.get("locked_by"), l.get("purpose") or "-", l.get("expires_utc")]
             for p, l in sorted(held.items())],
            "no active leases",
        )
        body += ["", f"## Journal (latest {events_limit})", ""]
        body += _render_events(events, events_limit)
        body += [
            "",
            f"_Full journal: `docs/{EVENTS_PATH.name}` · archive: `docs/{EVENTS_ARCHIVE.name}`_",
            "",
            GEN_END,
            "",
            HUMAN_BEGIN,
            "",
            human,
            "",
            HUMAN_END,
            "",
        ]
        atomic_write(SYNC_PATH, chr(10).join(body))
def cmd_render(args: argparse.Namespace) -> int:
    render_board(args.ttl_seconds, args.events)
    print(f"ok rendered {SYNC_PATH.relative_to(ROOT)}")
    return EXIT_OK


def cmd_compact(args: argparse.Namespace) -> int:
    """Move old journal entries to the archive journal. Bodies are kept, not summarised away."""
    ensure_files()
    with state_mutex():
        lines = [l for l in EVENTS_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
        total = len(lines)
        if total <= args.keep_recent:
            print(f"no_compaction total={total} keep_recent={args.keep_recent}")
            return EXIT_OK
        cut = total - args.keep_recent
        old, kept = lines[:cut], lines[cut:]

        existing = EVENTS_ARCHIVE.read_text(encoding="utf-8") if EVENTS_ARCHIVE.exists() else ""
        if existing and not existing.endswith(chr(10)):
            existing += chr(10)
        # Archive first: if this fails we have not yet touched the live journal.
        atomic_write(EVENTS_ARCHIVE, existing + chr(10).join(old) + chr(10))
        atomic_write(EVENTS_PATH, (chr(10).join(kept) + chr(10)) if kept else "")

        receipt = (f"- {iso()}: moved {len(old)} event(s) to `{EVENTS_ARCHIVE.name}`, "
                   f"kept {len(kept)} in `{EVENTS_PATH.name}`.")
        if args.note:
            receipt += f" Note: {args.note.strip()}"
        current = ARCHIVE_MD.read_text(encoding="utf-8")
        atomic_write(ARCHIVE_MD, current.rstrip(chr(10)) + chr(10) + receipt + chr(10))
    render_board(args.ttl_seconds, BOARD_EVENTS)
    print(f"ok archived={len(old)} kept={len(kept)} archive={EVENTS_ARCHIVE.name}")
    return EXIT_OK


def _check(label: str, ok: bool, fail_hint: str = "", info: str = "") -> bool:
    """Print one check. ``info`` always shows; ``fail_hint`` only when failing."""
    detail = info if ok else (fail_hint or info)
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    return ok
def cmd_doctor(args: argparse.Namespace) -> int:
    """Everything a human should check before trusting the coordination layer."""
    ok = True
    ok &= _check("advisory locking available", fcntl is not None,
                 fail_hint="no fcntl on this platform: mutual exclusion is DISABLED",
                 info="POSIX flock")
    ok &= _check("docs directory writable", os.access(DOCS if DOCS.exists() else ROOT, os.W_OK))

    try:
        with state_mutex(timeout=5.0):
            state = load_state()
        ok &= _check("state file parses", True, info=f"{STATE_PATH.name} v{state.get('version')}")
    except CoordError as exc:
        ok &= _check("state file parses", False, fail_hint=str(exc))
        state = empty_state()

    live = live_sessions(state, args.ttl_seconds)
    stale = len(state.get("sessions", {})) - len(live)
    expired = [p for p, l in state.get("locks", {}).items() if lease_expired(l)]
    print(f"[INFO] mode={mode_of(state, args.ttl_seconds)} live={len(live)} stale={stale} "
          f"leases={len(state.get('locks', {}))} expired={len(expired)}")

    journal = read_events()
    raw_lines = len([l for l in EVENTS_PATH.read_text(encoding="utf-8").splitlines()
                     if l.strip()]) if EVENTS_PATH.exists() else 0
    ok &= _check("journal fully parseable", len(journal) == raw_lines,
                 info=f"{len(journal)}/{raw_lines} lines valid JSON")

    board = SYNC_PATH.read_text(encoding="utf-8") if SYNC_PATH.exists() else ""
    ok &= _check("board has generated/human markers",
                 HUMAN_BEGIN in board and GEN_BEGIN in board,
                 fail_hint="run `agent_coord.py render` to install them")

    gitignore = ROOT / ".gitignore"
    ignored = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    ok &= _check("runtime state is git-ignored", "agent_state.json" in ignored,
                 fail_hint="add docs/agent_state.json* and docs/agent_events*.ndjson "
                           "to .gitignore")

    hook = ROOT / ".claude" / "settings.json"
    ok &= _check("Claude Code guard hook installed",
                 hook.exists() and "agent_coord.py" in hook.read_text(encoding="utf-8"),
                 fail_hint="expected a PreToolUse hook in .claude/settings.json")

    drift = abs((utc_now() - datetime.now(timezone.utc)).total_seconds())
    ok &= _check("clock is UTC-consistent", drift < 5, info=f"{drift:.1f}s")

    for agent_id, session in sorted(state.get("sessions", {}).items()):
        # No pid liveness check: each command is its own short-lived process, so a
        # dead boot pid says nothing about whether the agent is still working.
        print(f"[INFO] session {agent_id}: role={session.get('role') or '-'}"
              f" terminal={session.get('terminal')}"
              f" seen {human_age(session.get('last_heartbeat_utc'))}")
    for path, lock in sorted(state.get("locks", {}).items()):
        flag = "EXPIRED" if lease_expired(lock) else "held"
        print(f"[INFO] lease {path}: {flag} by {lock.get('locked_by')}"
              f" until {lock.get('expires_utc')}")

    print("doctor=ok" if ok else "doctor=problems_found")
    return EXIT_OK if ok else EXIT_STATE
def _add_identity(parser: argparse.ArgumentParser, required_kind: bool = False) -> None:
    parser.add_argument("--agent-id", default=None,
                        help="your stable id (or export AGENT_ID)")
    parser.add_argument("--agent-kind", default=None,
                        choices=list(AGENT_KINDS),
                        required=required_kind,
                        help="codex | claude | other (or export AGENT_KIND)")


def _add_ttl(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ttl-seconds", type=int, default=SESSION_TTL_SECONDS,
                        help=f"session liveness window (default {SESSION_TTL_SECONDS})")


def _add_lease(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--lease-seconds", type=int, default=LEASE_SECONDS,
                        help=f"lease duration (default {LEASE_SECONDS})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent_coord.py",
        description="Atomic multi-agent coordination: sessions, file leases, journal, board.",
        epilog="Exit codes: 0 ok, 1 usage, 2 conflict/denied, 3 state problem.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    boot = sub.add_parser("boot", help="register this agent and print the mode")
    _add_identity(boot, required_kind=False)
    _add_ttl(boot)
    boot.add_argument("--terminal", default="unknown", help="how to find this session")
    boot.add_argument("--role", default="", help="e.g. builder or defender")
    boot.set_defaults(func=cmd_boot)

    hb = sub.add_parser("heartbeat", help="say you are still alive")
    _add_identity(hb)
    _add_ttl(hb)
    _add_lease(hb)
    hb.add_argument("--terminal", default="unknown")
    hb.add_argument("--role", default="")
    hb.add_argument("--strict", action="store_true", help="fail if not booted")
    hb.add_argument("--renew-leases", action="store_true", help="also extend your leases")
    hb.set_defaults(func=cmd_heartbeat)
    status = sub.add_parser("status", help="who is live, what is leased (read-only)")
    _add_ttl(status)
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    lock = sub.add_parser("lock", help="manage file leases")
    lock_sub = lock.add_subparsers(dest="lock_cmd", required=True)

    add = lock_sub.add_parser("add", help="take a lease (all-or-nothing)")
    _add_identity(add)
    _add_ttl(add)
    _add_lease(add)
    add.add_argument("--path", action="append", required=True,
                     help="file or directory; repeat for several")
    add.add_argument("--purpose", default="", help="why you need it")
    add.set_defaults(func=cmd_lock_add)

    remove = lock_sub.add_parser("remove", help="release your lease")
    _add_identity(remove)
    remove.add_argument("--path", action="append", required=True)
    remove.set_defaults(func=cmd_lock_remove)

    renew = lock_sub.add_parser("renew", help="extend your leases")
    _add_identity(renew)
    _add_lease(renew)
    renew.add_argument("--path", action="append", default=[],
                       help="default: everything you hold")
    renew.set_defaults(func=cmd_lock_renew)

    listing = lock_sub.add_parser("list", help="show active leases")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(func=cmd_lock_list)

    steal = lock_sub.add_parser("steal", help="take another agent's lease, on the record")
    _add_identity(steal)
    _add_ttl(steal)
    _add_lease(steal)
    steal.add_argument("--path", action="append", required=True)
    steal.add_argument("--reason", required=True, help="mandatory justification")
    steal.add_argument("--purpose", default="")
    steal.add_argument("--force", action="store_true", help="steal even from a live owner")
    steal.set_defaults(func=cmd_lock_steal)

    release = sub.add_parser("release-all", help="drop all your leases and sign off")
    _add_identity(release)
    release.add_argument("--keep-session", action="store_true",
                         help="stay registered, just drop leases")
    release.set_defaults(func=cmd_release_all)
    guard = sub.add_parser("guard", help="gate one write; exit 2 blocks (for editor hooks)")
    _add_identity(guard)
    _add_ttl(guard)
    guard.add_argument("--path", action="append", default=[])
    guard.add_argument("--stdin", action="store_true",
                       help="read a Claude Code PreToolUse payload from stdin")
    guard.add_argument("--require-lease", action="store_true",
                       help="in COLLAB, also block writes to files you have not leased")
    guard.add_argument("--always", action="store_true",
                       help="enforce in SOLO mode too")
    guard.set_defaults(func=cmd_guard)

    log = sub.add_parser("log", help="append a milestone to the journal")
    _add_identity(log)
    log.add_argument("--task", required=True)
    log.add_argument("--files", action="append", default=[])
    log.add_argument("--changes", default="")
    log.add_argument("--tests", default="")
    log.add_argument("--risks", default="")
    log.add_argument("--next-ask", default="")
    log.add_argument("--no-render", action="store_true", help="skip refreshing the board")
    log.set_defaults(func=cmd_log)

    handoff = sub.add_parser("handoff", help="record a structured handoff")
    _add_identity(handoff)
    handoff.add_argument("--to", required=True, help="agent id or role you are handing to")
    handoff.add_argument("--task", required=True)
    handoff.add_argument("--files", action="append", default=[])
    handoff.add_argument("--changes", default="")
    handoff.add_argument("--tests", default="")
    handoff.add_argument("--risks", default="")
    handoff.add_argument("--next-ask", default="")
    handoff.set_defaults(func=cmd_handoff)

    decide = sub.add_parser("decide", help="append a durable decision")
    _add_identity(decide)
    decide.add_argument("--text", required=True)
    decide.add_argument("--rationale", default="")
    decide.set_defaults(func=cmd_decide)

    render = sub.add_parser("render", help="regenerate the board from state")
    _add_ttl(render)
    render.add_argument("--events", type=int, default=BOARD_EVENTS)
    render.set_defaults(func=cmd_render)

    compact = sub.add_parser("compact", help="move old journal entries to the archive journal")
    _add_ttl(compact)
    compact.add_argument("--keep-recent", type=int, default=200)
    compact.add_argument("--note", default="")
    compact.set_defaults(func=cmd_compact)

    doctor = sub.add_parser("doctor", help="self-check the coordination layer")
    _add_ttl(doctor)
    doctor.set_defaults(func=cmd_doctor)

    return parser
def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Callable[[argparse.Namespace], int] = args.func
    try:
        return int(handler(args))
    except CoordError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:  # pragma: no cover
        print("interrupted", file=sys.stderr)
        return 130
    except BrokenPipeError:  # pragma: no cover
        return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
