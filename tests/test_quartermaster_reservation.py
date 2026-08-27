from concurrent.futures import ThreadPoolExecutor

from core.quartermaster import Quartermaster, Refusal, Reservation


def config(index=0, *, universe="TOP3000", decay=0):
    return {
        "type": "REGULAR",
        "settings": {"region": "USA", "universe": universe, "delay": 1, "language": "FASTEXPR", "decay": decay},
        "regular": f"rank(field_{index})",
    }


def quartermaster(tmp_path, *, remaining=100, parents=6, permissions=("MULTI_SIMULATION",)):
    headers = None if remaining is None else {"X-Ratelimit-Limit": "5000", "X-Ratelimit-Remaining": str(remaining)}
    return Quartermaster(tmp_path / "qm.db", project_parent_ceiling=parents, safety_floor=10, permissions=permissions, quota_headers=headers)


def test_batch_cost_is_every_child_and_unknown_quota_refuses(tmp_path):
    qm = quartermaster(tmp_path)
    reserved = qm.reserve([config(i) for i in range(10)])
    assert isinstance(reserved, Reservation)
    assert reserved.cost == 10 and reserved.parents == 1
    unknown = quartermaster(tmp_path / "unknown", remaining=None)
    refused = unknown.reserve([config()])
    assert isinstance(refused, Refusal) and refused.code == "QUOTA_UNKNOWN"


def test_refusals_consume_nothing(tmp_path):
    qm = quartermaster(tmp_path, remaining=10)
    before = qm.capacity().quota_remaining
    for _ in range(100):
        result = qm.reserve([config()])
        assert isinstance(result, Refusal) and result.code == "QUOTA_FLOOR"
    assert qm.capacity().quota_remaining == before


def test_multisim_permission_and_parent_capacity_are_binding(tmp_path):
    denied = quartermaster(tmp_path / "denied", permissions=())
    assert denied.reserve([config(1), config(2)]).code == "NO_MULTISIM_PERMISSION"
    qm = quartermaster(tmp_path / "capacity", parents=1)
    assert isinstance(qm.reserve([config(1)]), Reservation)
    assert qm.reserve([config(2)]).code == "NO_CAPACITY"


def test_atomic_concurrent_reservations_never_share_slots(tmp_path):
    qm = quartermaster(tmp_path, parents=6)

    def reserve(index):
        return qm.reserve([config(index)])

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(reserve, range(8)))
    successes = [result for result in results if isinstance(result, Reservation)]
    assert len(successes) == 6
    assert len({result.slot_ids[0] for result in successes}) == 6


def test_failed_terminal_row_can_be_retried_with_same_config(tmp_path):
    qm = quartermaster(tmp_path)
    first = qm.reserve([config(1)])
    qm._release_pre_acceptance(first.key, first.cost, "HTTP_4XX", 400)

    second = qm.reserve([config(1)])
    assert isinstance(second, Reservation)
    assert second.key == first.key


def test_terminal_without_ids_does_not_poison_hash_cache(tmp_path):
    qm = quartermaster(tmp_path)
    first = qm.reserve([config(9)])
    qm.record_simulation_result(first.key, alpha_ids=(), simulation_ids=())

    with qm.store.transaction() as connection:
        row = connection.execute(
            "SELECT count(*) AS total FROM qm_simulation_hash_cache WHERE reservation_key=?",
            (first.key,),
        ).fetchone()
    assert int(row["total"]) == 0

    retried = qm.reserve([config(9)])
    assert isinstance(retried, Reservation)
