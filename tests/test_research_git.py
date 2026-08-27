from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from core.research_git import ChangeEvent, ResearchGit

BASE = datetime(2025, 1, 15, tzinfo=timezone.utc)


def record(day, decision, prompt_config_version=None):
    return SimpleNamespace(
        created_at=(BASE + timedelta(days=day)).isoformat(),
        final_decision=decision,
        prompt_config_version=prompt_config_version,
        metrics={},
    )


def event(change_id="a", day=0):
    return ChangeEvent(change_id, (BASE + timedelta(days=day)).isoformat(), "tester", change_id, ("core/x.py",), "code", "fixture")


def test_known_dip():
    rows = [record(-2, "kept"), record(-1, "kept"), record(1, "rejected"), record(2, "rejected")]
    result = ResearchGit().correlate_events([event()], rows)
    assert result[0].status == "ASSOCIATED_CHANGE"
    assert result[0].delta == -1.0


def test_no_effect():
    rows = [record(-2, "kept"), record(-1, "rejected"), record(1, "kept"), record(2, "rejected")]
    assert ResearchGit().correlate_events([event()], rows)[0].status == "NO_MEASURED_EFFECT"


def test_multiple_changes_are_confounded():
    rows = [record(-2, "kept"), record(-1, "kept"), record(1, "rejected"), record(2, "rejected")]
    assert ResearchGit().correlate_events([event(), event("b", 1)], rows)[0].status == "CONFOUNDED"


def test_insufficient_sample():
    assert ResearchGit().correlate_events([event()], [record(-1, "kept"), record(1, "rejected")])[0].status == "INSUFFICIENT_DATA"


def test_real_git_history():
    assert ResearchGit().changes(1)


def test_one_report_per_change_event():
    rows = [record(-2, "kept"), record(-1, "kept"), record(1, "rejected"), record(2, "rejected")]
    result = ResearchGit().correlate_events([event()], rows)
    assert [item.change_id for item in result] == ["a"]


def test_public_correlate_preserves_confounders(monkeypatch):
    research_git = ResearchGit()
    monkeypatch.setattr(research_git, "changes", lambda limit: [event(), event("b", 1)])
    query = type("Query", (), {"query": lambda self: [record(-2, "kept"), record(-1, "kept"), record(1, "rejected"), record(2, "rejected")]})()
    result = research_git.correlate(query)
    assert len(result) == 2
    assert all(item.status == "CONFOUNDED" for item in result)


def test_prompt_memory_versions_are_linked_without_fabricated_time():
    class PromptMemoryFixture:
        def rank_prompts(self):
            return [type("Stats", (), {"prompt_config_version": "prompt-v2", "total": 3})()]

    events = ResearchGit(prompt_memory=PromptMemoryFixture()).prompt_changes()
    assert events[0].change_id == "prompt:prompt-v2"
    assert events[0].timestamp == ""
    report = ResearchGit().correlate_events(events, [record(-1, "kept")])
    assert report[0].status == "NO_OUTCOME_LINK"
