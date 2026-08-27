"""Adversarial tests for the multi-agent coordination layer.

Each test names the failure it prevents. The concurrency tests run real
subprocesses because the bugs they guard against only appear across processes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

SCRIPT_SRC = Path(__file__).resolve().parents[1] / "agent_coord.py"


@pytest.fixture()
def sandbox(tmp_path: Path) -> Path:
    """An isolated repo root holding its own copy of the coordinator."""
    shutil.copy2(SCRIPT_SRC, tmp_path / "agent_coord.py")
    (tmp_path / ".gitignore").write_text("docs/agent_state.json*\n", encoding="utf-8")
    return tmp_path


def run(sandbox: Path, *args: str, env: dict[str, str] | None = None,
        stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    merged = {**os.environ, "AGENT_ID": "", "AGENT_KIND": ""}
    merged.update(env or {})
    return subprocess.run(
        [sys.executable, str(sandbox / "agent_coord.py"), *args],
        cwd=str(sandbox), capture_output=True, text=True, input=stdin, env=merged, timeout=120,
    )


def boot(sandbox: Path, agent_id: str, kind: str = "other") -> None:
    result = run(sandbox, "boot", "--agent-id", agent_id, "--agent-kind", kind)
    assert result.returncode == 0, result.stderr


def state_of(sandbox: Path) -> dict:
    return json.loads((sandbox / "docs" / "agent_state.json").read_text(encoding="utf-8"))
def journal(sandbox: Path) -> list[dict]:
    path = sandbox / "docs" / "agent_events.ndjson"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# --------------------------------------------------------------------------
# mutual exclusion
# --------------------------------------------------------------------------


@pytest.mark.parametrize("attempt", range(12))
def test_racing_lease_grants_exactly_one_owner(sandbox: Path, attempt: int) -> None:
    """Two agents grabbing one path concurrently: at most one may be told 'ok'.

    Without a mutex around read-modify-write, both read a free table, both write,
    and both believe they own the file.
    """
    boot(sandbox, "A", "claude")
    boot(sandbox, "B", "codex")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, sandbox, "lock", "add", "--agent-id", who,
                               "--path", "core/shared.py") for who in ("A", "B")]
        results = [f.result() for f in futures]
    granted = [r for r in results if r.returncode == 0]
    assert len(granted) == 1, [(r.returncode, r.stdout, r.stderr) for r in results]
    assert [r.returncode for r in results if r.returncode != 0] == [2]
    owners = {lock["locked_by"] for lock in state_of(sandbox)["locks"].values()}
    assert len(owners) == 1


@pytest.mark.parametrize("attempt", range(12))
def test_racing_boot_never_loses_a_session(sandbox: Path, attempt: int) -> None:
    """A lost session makes both agents think they are SOLO and skip leasing entirely."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, sandbox, "boot", "--agent-id", who, "--agent-kind", kind)
                   for who, kind in (("A", "claude"), ("B", "codex"))]
        results = [f.result() for f in futures]
    assert all(r.returncode == 0 for r in results)
    assert sorted(state_of(sandbox)["sessions"]) == ["A", "B"]
    assert not all("mode=SOLO" in r.stdout for r in results)
    assert run(sandbox, "status").stdout.startswith("mode=COLLAB")
def test_parallel_storm_keeps_every_lease_and_journal_line(sandbox: Path) -> None:
    agents = ["A", "B", "C", "D", "E", "F"]
    for who in agents:
        boot(sandbox, who)
    jobs = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for index in range(6):
            for who in agents:
                jobs.append(pool.submit(run, sandbox, "lock", "add", "--agent-id", who,
                                        "--path", f"pkg/{who}_{index}.py"))
                jobs.append(pool.submit(run, sandbox, "log", "--agent-id", who,
                                        "--task", f"step {index}", "--no-render"))
        results = [job.result() for job in jobs]
    assert all(r.returncode == 0 for r in results)
    state = state_of(sandbox)
    assert len(state["locks"]) == 36
    assert len(state["sessions"]) == 6
    assert len([e for e in journal(sandbox) if e["kind"] == "milestone"]) == 36


# --------------------------------------------------------------------------
# path identity
# --------------------------------------------------------------------------


def test_path_spellings_collapse_to_one_lease(sandbox: Path) -> None:
    """`core/x.py`, `./core/x.py` and the absolute path are the same file."""
    boot(sandbox, "A")
    boot(sandbox, "B")
    assert run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py").returncode == 0
    for alias in ("./core/x.py", "core/../core/x.py", str(sandbox / "core" / "x.py"),
                  "core//x.py"):
        result = run(sandbox, "lock", "add", "--agent-id", "B", "--path", alias)
        assert result.returncode == 2, f"{alias} was treated as a different file"
    assert list(state_of(sandbox)["locks"]) == ["core/x.py"]


def test_directory_lease_covers_descendants_both_ways(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    assert run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/fields").returncode == 0
    blocked = run(sandbox, "lock", "add", "--agent-id", "B", "--path", "core/fields/funnel.py")
    assert blocked.returncode == 2 and "held_by_other" in blocked.stderr
    assert run(sandbox, "lock", "add", "--agent-id", "B", "--path", "core/scouts").returncode == 0
    # And the reverse: a file lease blocks leasing its parent directory.
    assert run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/scouts/a/b.py"
               ).returncode == 2


def test_path_outside_repo_is_rejected(sandbox: Path) -> None:
    boot(sandbox, "A")
    result = run(sandbox, "lock", "add", "--agent-id", "A", "--path", "/etc/passwd")
    assert result.returncode == 1 and "outside the repo root" in result.stderr
# --------------------------------------------------------------------------
# lease lifetime
# --------------------------------------------------------------------------


def _set_heartbeat(sandbox: Path, agent_id: str, value: str) -> None:
    path = sandbox / "docs" / "agent_state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["sessions"][agent_id]["last_heartbeat_utc"] = value
    path.write_text(json.dumps(state), encoding="utf-8")


def test_lease_survives_a_lapsed_heartbeat(sandbox: Path) -> None:
    """A long build must not hand your file to the other agent mid-edit."""
    boot(sandbox, "A")
    boot(sandbox, "B")
    assert run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py",
               "--purpose", "mid-edit").returncode == 0
    _set_heartbeat(sandbox, "A", "2000-01-01T00:00:00+00:00")
    assert run(sandbox, "status").stdout.startswith("mode=SOLO")  # A is no longer live
    steal = run(sandbox, "lock", "add", "--agent-id", "B", "--path", "core/x.py")
    assert steal.returncode == 2, "a quiet owner still owns its lease"
    assert "core/x.py" in state_of(sandbox)["locks"]


def test_expired_lease_is_reclaimable(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    assert run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py",
               "--lease-seconds", "0").returncode == 0
    assert run(sandbox, "lock", "add", "--agent-id", "B", "--path", "core/x.py").returncode == 0
    assert state_of(sandbox)["locks"]["core/x.py"]["locked_by"] == "B"


def test_lease_add_is_all_or_nothing(sandbox: Path) -> None:
    """A partial grant leaves the caller unsure what it actually owns."""
    boot(sandbox, "A")
    boot(sandbox, "B")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "b.py")
    result = run(sandbox, "lock", "add", "--agent-id", "B", "--path", "a.py", "--path", "b.py",
                 "--path", "c.py")
    assert result.returncode == 2
    assert list(state_of(sandbox)["locks"]) == ["b.py"], "no partial grant may persist"


def test_renew_extends_only_your_own_lease(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "x.py", "--lease-seconds", "60")
    before = state_of(sandbox)["locks"]["x.py"]["expires_utc"]
    assert run(sandbox, "lock", "renew", "--agent-id", "B", "--path", "x.py").returncode == 2
    assert run(sandbox, "lock", "renew", "--agent-id", "A", "--lease-seconds", "7200"
               ).returncode == 0
    assert state_of(sandbox)["locks"]["x.py"]["expires_utc"] > before
def test_steal_needs_a_reason_and_leaves_a_trail(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "x.py")
    assert run(sandbox, "lock", "steal", "--agent-id", "B", "--path", "x.py").returncode != 0
    polite = run(sandbox, "lock", "steal", "--agent-id", "B", "--path", "x.py",
                 "--reason", "owner wedged")
    assert polite.returncode == 2, "a live owner is not stolen from without --force"
    forced = run(sandbox, "lock", "steal", "--agent-id", "B", "--path", "x.py",
                 "--reason", "owner wedged", "--force")
    assert forced.returncode == 0
    lock = state_of(sandbox)["locks"]["x.py"]
    assert lock["locked_by"] == "B" and lock["stolen_from"] == "A"
    assert any(e["kind"] == "lease_steal" for e in journal(sandbox))


def test_release_all_drops_leases_and_deregisters(sandbox: Path) -> None:
    boot(sandbox, "A")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "x.py", "--path", "y.py")
    assert run(sandbox, "release-all", "--agent-id", "A").returncode == 0
    state = state_of(sandbox)
    assert state["locks"] == {} and state["sessions"] == {}


# --------------------------------------------------------------------------
# durability
# --------------------------------------------------------------------------


def test_torn_state_file_is_quarantined_and_recovered(sandbox: Path) -> None:
    """A crash mid-write must not silently blank every session and lease."""
    boot(sandbox, "A")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/critical.py")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/second.py")
    path = sandbox / "docs" / "agent_state.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(text[: len(text) // 2], encoding="utf-8")

    result = run(sandbox, "status", "--json")
    assert result.returncode == 0
    assert "is unusable" in result.stderr and "recovered" in result.stderr
    view = json.loads(result.stdout)
    assert "core/critical.py" in view["locks"], "the backup must restore known leases"
    assert list((sandbox / "docs").glob("agent_state.json.corrupt.*")), "no forensic copy kept"


def test_naive_timestamp_does_not_crash(sandbox: Path) -> None:
    boot(sandbox, "A")
    path = sandbox / "docs" / "agent_state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["sessions"]["A"]["last_heartbeat_utc"] = "2026-08-27T10:00:00"  # hand-edited, no zone
    state["locks"]["x.py"] = {"locked_by": "A", "purpose": "", "locked_utc": "not a date"}
    path.write_text(json.dumps(state), encoding="utf-8")
    for argv in (["status"], ["status", "--json"], ["lock", "list"], ["render"], ["doctor"]):
        result = run(sandbox, *argv)
        assert "Traceback" not in result.stderr, f"{argv} crashed: {result.stderr}"
def test_compaction_keeps_event_bodies(sandbox: Path) -> None:
    """Compaction moves history to an archive journal; it must not delete findings."""
    boot(sandbox, "A")
    for index in range(12):
        run(sandbox, "log", "--agent-id", "A", "--task", f"finding-{index:02d}",
            "--risks", f"risk-{index:02d}", "--no-render")
    result = run(sandbox, "compact", "--keep-recent", "3", "--note", "weekly")
    assert result.returncode == 0
    archive = (sandbox / "docs" / "agent_events.archive.ndjson").read_text(encoding="utf-8")
    for index in range(9):
        assert f"finding-{index:02d}" in archive, "an archived event body was destroyed"
        assert f"risk-{index:02d}" in archive
    assert len(journal(sandbox)) == 3
    receipt = (sandbox / "docs" / "agent_log_archive.md").read_text(encoding="utf-8")
    assert "weekly" in receipt and "agent_events.archive.ndjson" in receipt


def test_status_does_not_mutate_state(sandbox: Path) -> None:
    boot(sandbox, "A")
    path = sandbox / "docs" / "agent_state.json"
    before = path.read_bytes()
    for _ in range(3):
        assert run(sandbox, "status", "--json").returncode == 0
        assert run(sandbox, "lock", "list", "--json").returncode == 0
    assert path.read_bytes() == before, "reporting commands must be read-only"


# --------------------------------------------------------------------------
# board
# --------------------------------------------------------------------------


def test_render_preserves_the_human_block(sandbox: Path) -> None:
    boot(sandbox, "A", "claude")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py", "--purpose", "fix bug")
    board = sandbox / "docs" / "agent_sync.md"
    text = board.read_text(encoding="utf-8")
    marker = "PRECIOUS HUMAN NOTE 12345"
    text = text.replace("- [ ] (nothing queued)", f"- [ ] {marker}")
    board.write_text(text, encoding="utf-8")

    for _ in range(3):
        assert run(sandbox, "render").returncode == 0
    final = board.read_text(encoding="utf-8")
    assert final.count(marker) == 1, "human prose was dropped or duplicated"
    assert "core/x.py" in final and "fix bug" in final
    assert final.count("<!-- AGENT-COORD:HUMAN:BEGIN -->") == 1


def test_legacy_board_content_is_migrated_not_lost(sandbox: Path) -> None:
    docs = sandbox / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "agent_sync.md").write_text(
        "# Agent Sync Board\n\n## Work Queue\n- irreplaceable legacy line\n", encoding="utf-8")
    assert run(sandbox, "render").returncode == 0
    text = (docs / "agent_sync.md").read_text(encoding="utf-8")
    assert "irreplaceable legacy line" in text
# --------------------------------------------------------------------------
# guard (editor-hook enforcement)
# --------------------------------------------------------------------------


HOOK_PAYLOAD = '{{"tool_name": "Edit", "tool_input": {{"file_path": "{path}"}}}}'


def test_guard_is_silent_when_working_alone(sandbox: Path) -> None:
    boot(sandbox, "A")
    result = run(sandbox, "guard", "--require-lease", "--path", "core/x.py",
                 env={"AGENT_ID": "A"})
    assert result.returncode == 0, "SOLO work must never be blocked"


def test_guard_blocks_a_write_to_someone_elses_file(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py", "--purpose", "refactor")
    result = run(sandbox, "guard", "--path", "core/x.py", env={"AGENT_ID": "B"})
    assert result.returncode == 2
    assert "BLOCKED" in result.stderr and "leased by A" in result.stderr
    assert any(e["kind"] == "guard_block" for e in journal(sandbox))


def test_guard_requires_a_lease_in_collab(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    unleased = run(sandbox, "guard", "--require-lease", "--path", "core/new.py",
                   env={"AGENT_ID": "B"})
    assert unleased.returncode == 2 and "requires a lease" in unleased.stderr
    run(sandbox, "lock", "add", "--agent-id", "B", "--path", "core/new.py")
    assert run(sandbox, "guard", "--require-lease", "--path", "core/new.py",
               env={"AGENT_ID": "B"}).returncode == 0


def test_guard_reads_a_hook_payload_from_stdin(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py")
    blocked = run(sandbox, "guard", "--stdin", env={"AGENT_ID": "B"},
                  stdin=HOOK_PAYLOAD.format(path=str(sandbox / "core" / "x.py")))
    assert blocked.returncode == 2
    allowed = run(sandbox, "guard", "--stdin", env={"AGENT_ID": "B"},
                  stdin=HOOK_PAYLOAD.format(path=str(sandbox / "core" / "other.py")))
    assert allowed.returncode == 0


def test_guard_ignores_paths_outside_the_repo(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    result = run(sandbox, "guard", "--require-lease", "--stdin", env={"AGENT_ID": "B"},
                 stdin=HOOK_PAYLOAD.format(path="/tmp/scratch.txt"))
    assert result.returncode == 0
def test_guard_fails_open_when_coordination_is_broken(sandbox: Path) -> None:
    """A bug in coordination must never stop real work."""
    boot(sandbox, "A")
    boot(sandbox, "B")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py")
    (sandbox / "docs" / "agent_state.json").write_text("{not json", encoding="utf-8")
    (sandbox / "docs" / "agent_state.json.bak").write_text("{also not json", encoding="utf-8")
    result = run(sandbox, "guard", "--require-lease", "--path", "core/x.py",
                 env={"AGENT_ID": "B"})
    assert result.returncode == 0


def test_guard_without_an_identity_warns_but_allows(sandbox: Path) -> None:
    boot(sandbox, "A")
    boot(sandbox, "B")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py")
    result = run(sandbox, "guard", "--path", "core/x.py")
    assert result.returncode == 0 and "AGENT_ID is not set" in result.stderr


# --------------------------------------------------------------------------
# journal, decisions, doctor
# --------------------------------------------------------------------------


def test_handoff_records_the_required_fields(sandbox: Path) -> None:
    boot(sandbox, "A", "claude")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "core/x.py")
    assert run(sandbox, "handoff", "--agent-id", "A", "--to", "codex-defender",
               "--task", "funnel fix", "--files", "core/x.py", "--tests", "200 passed",
               "--risks", "none", "--next-ask", "review").returncode == 0
    event = [e for e in journal(sandbox) if e["kind"] == "handoff"][-1]
    assert event["payload"]["to"] == "codex-defender"
    assert event["payload"]["leases_held"] == ["core/x.py"]
    assert "funnel fix" in (sandbox / "docs" / "agent_sync.md").read_text(encoding="utf-8")


def test_decide_appends_without_rewriting_history(sandbox: Path) -> None:
    boot(sandbox, "A")
    assert run(sandbox, "decide", "--agent-id", "A", "--text", "board is generated",
               "--rationale", "two hand-writers clobber each other").returncode == 0
    assert run(sandbox, "decide", "--agent-id", "A", "--text", "leases outlive heartbeats"
               ).returncode == 0
    text = (sandbox / "docs" / "agent_decisions.md").read_text(encoding="utf-8")
    assert text.index("board is generated") < text.index("leases outlive heartbeats")
    assert "two hand-writers clobber each other" in text
    assert len([e for e in journal(sandbox) if e["kind"] == "decision"]) == 2


def test_heartbeat_strict_rejects_an_unknown_agent(sandbox: Path) -> None:
    """A typo'd id would otherwise create a phantom agent and force COLLAB forever."""
    boot(sandbox, "A")
    typo = run(sandbox, "heartbeat", "--agent-id", "A-typo", "--strict")
    assert typo.returncode == 1 and "never booted" in typo.stderr
    assert list(state_of(sandbox)["sessions"]) == ["A"]
    assert run(sandbox, "heartbeat", "--agent-id", "A").returncode == 0


def test_heartbeat_can_renew_leases(sandbox: Path) -> None:
    boot(sandbox, "A")
    run(sandbox, "lock", "add", "--agent-id", "A", "--path", "x.py", "--lease-seconds", "30")
    before = state_of(sandbox)["locks"]["x.py"]["expires_utc"]
    assert run(sandbox, "heartbeat", "--agent-id", "A", "--renew-leases",
               "--lease-seconds", "9000").returncode == 0
    assert state_of(sandbox)["locks"]["x.py"]["expires_utc"] > before


def test_identity_can_come_from_the_environment(sandbox: Path) -> None:
    assert run(sandbox, "boot", env={"AGENT_ID": "env-agent", "AGENT_KIND": "claude"}
               ).returncode == 0
    assert list(state_of(sandbox)["sessions"]) == ["env-agent"]
    missing = run(sandbox, "lock", "add", "--path", "x.py")
    assert missing.returncode == 1 and "no agent id" in missing.stderr


def test_doctor_reports_and_never_crashes(sandbox: Path) -> None:
    boot(sandbox, "A")
    result = run(sandbox, "doctor")
    assert "Traceback" not in result.stderr
    assert "advisory locking available" in result.stdout
    assert result.stdout.strip().endswith(("doctor=ok", "doctor=problems_found"))
