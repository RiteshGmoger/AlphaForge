import inspect

from core.planner import PlannerResult
from core.scheduling import SimulationCandidate, SlotBudgetNegotiator
from core.simulation_counter import SimulationCounter
from core.simulator_tester import SimulationSettings, SimulatorTester
from core.slot_manager import SlotManager, SlotStatus
from evolution.advanced_bandits import HypothesisPriority


def _counter(tmp_path):
    return SimulationCounter(str(tmp_path / "counter.db"))


def _items():
    return [SimulationCandidate(str(i), f"expr{i}", "USA", priority=p, sequence=i)
            for i, p in enumerate((.2, .9, .5, None, .5))]


def test_ordering_capacity_missing_and_duplicates(tmp_path):
    manager = SlotManager(max_slots=3)
    scheduler = SlotBudgetNegotiator(manager, _counter(tmp_path))
    items = _items()
    result = scheduler.schedule(items + [items[1]])
    assert [x.candidate_id for x in result.scheduled] == ["1", "2", "4"]
    assert [x.candidate_id for x in result.pending] == ["0", "3"]
    assert len({x.candidate_id for x in result.scheduled}) == 3


def test_zero_and_dynamic_capacity_preserve_pending(tmp_path):
    manager = SlotManager(max_slots=2)
    manager.slots[0].status = manager.slots[1].status = SlotStatus.RUNNING
    scheduler = SlotBudgetNegotiator(manager, _counter(tmp_path))
    first = scheduler.schedule(_items()[:2])
    assert first.scheduled == () and len(first.pending) == 2
    manager.slots[0].status = SlotStatus.IDLE
    second = scheduler.schedule(first.pending)
    assert [x.candidate_id for x in second.scheduled] == ["1"]
    assert [x.candidate_id for x in second.pending] == ["0"]


def test_glb_requires_real_contiguous_capacity(tmp_path):
    manager = SlotManager(max_slots=3)
    manager.slots[1].status = SlotStatus.RUNNING
    scheduler = SlotBudgetNegotiator(manager, _counter(tmp_path))
    result = scheduler.schedule([SimulationCandidate("g", "expr", "GLB", .9)])
    assert result.scheduled == ()
    assert result.pending[0].candidate_id == "g"


def test_real_priority_contracts_and_simulator_handoff(tmp_path):
    idea = HypothesisPriority("x", "h", .4, 1, 2, 1, (), (), "real 3.6 evidence")
    planner = PlannerResult("Sentiment / EUR", 1, .8, True, (), idea.to_dict(), {}, None, None, "unavailable", "pass", ())
    candidate = SimulationCandidate.from_priority_sources(candidate_id="x", template="rank(close)", region="EUR", idea_priority=idea, planner_result=planner)
    result = SlotBudgetNegotiator(SlotManager(1), _counter(tmp_path)).schedule([candidate])
    assert result.scheduled[0].effective_priority == .8
    parameters = inspect.signature(SimulatorTester.submit_simulation).parameters
    assert {"template", "region", "settings"}.issubset(parameters)
    assert isinstance(SimulationSettings(region=result.scheduled[0].region), SimulationSettings)


def test_fail_closed_when_counter_status_unavailable():
    class BrokenCounter:
        def get_status(self):
            raise OSError("unavailable")
    result = SlotBudgetNegotiator(SlotManager(2), BrokenCounter()).schedule(_items()[:1])
    assert result.scheduled == () and len(result.pending) == 1
