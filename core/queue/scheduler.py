"""B4 weighted round-robin scheduler across hypotheses."""

from __future__ import annotations

from collections import defaultdict


class WeightedRoundRobinScheduler:
    """Interleave jobs across hypotheses while preserving intra-hypothesis priority."""

    def __init__(self) -> None:
        self._cursor = 0

    def order(self, claimable: list[dict]) -> list[dict]:
        if not claimable:
            return []

        buckets: dict[str, list[dict]] = defaultdict(list)
        for job in claimable:
            hypothesis_id = str(job.get("hypothesis_version_id") or "UNSCOPED")
            buckets[hypothesis_id].append(job)

        hypothesis_order = sorted(buckets)
        for hypothesis_id in hypothesis_order:
            buckets[hypothesis_id].sort(
                key=lambda item: (
                    -int(item.get("priority", 0)),
                    str(item.get("created_at") or ""),
                    str(item.get("job_id") or ""),
                )
            )

        if not hypothesis_order:
            return []
        start = self._cursor % len(hypothesis_order)
        rotated = hypothesis_order[start:] + hypothesis_order[:start]

        interleaved: list[dict] = []
        while True:
            progressed = False
            for hypothesis_id in rotated:
                if buckets[hypothesis_id]:
                    interleaved.append(buckets[hypothesis_id].pop(0))
                    progressed = True
            if not progressed:
                break

        self._cursor = (self._cursor + 1) % len(hypothesis_order)
        return interleaved

