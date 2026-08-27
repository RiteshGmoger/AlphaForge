from core.queue import WeightedRoundRobinScheduler


def _job(job_id: str, hypothesis: str, priority: int, created_at: str) -> dict:
    return {
        "job_id": job_id,
        "hypothesis_version_id": hypothesis,
        "priority": priority,
        "created_at": created_at,
    }


def test_scheduler_interleaves_hypotheses_without_starvation():
    scheduler = WeightedRoundRobinScheduler()
    claimable = []
    for index in range(50):
        claimable.append(_job(f"a-{index}", "A", 0, f"2026-01-01T00:00:{index:02d}+00:00"))
    for index in range(30):
        claimable.append(_job(f"b-{index}", "B", 0, f"2026-01-01T00:01:{index:02d}+00:00"))
    for index in range(20):
        claimable.append(_job(f"c-{index}", "C", 0, f"2026-01-01T00:02:{index:02d}+00:00"))

    ordered = scheduler.order(claimable)
    assert len(ordered) == 100
    first_nine = [item["hypothesis_version_id"] for item in ordered[:9]]
    assert set(first_nine) == {"A", "B", "C"}


def test_scheduler_keeps_priority_order_within_hypothesis():
    scheduler = WeightedRoundRobinScheduler()
    claimable = [
        _job("h1-p1", "H1", 1, "2026-01-01T00:00:00+00:00"),
        _job("h1-p5", "H1", 5, "2026-01-01T00:00:01+00:00"),
        _job("h2-p1", "H2", 1, "2026-01-01T00:00:00+00:00"),
    ]
    ordered = scheduler.order(claimable)
    h1 = [item["job_id"] for item in ordered if item["hypothesis_version_id"] == "H1"]
    assert h1 == ["h1-p5", "h1-p1"]

