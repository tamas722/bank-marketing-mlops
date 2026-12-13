"""Counting a traffic split (HW4 R5): which model version answered each request?

Every /predict answer names its `store_version` and the Knative `revision` that produced it
(api.py), so the split is counted from the answers themselves, not inferred from the manifest.
Run inside the cluster as a Job (`make split-measure`), so the requests take the same route
as real traffic.
"""
from __future__ import annotations

import time
from collections import Counter
from typing import Any

from .records import EXAMPLE_RECORD


def measure_split(client: Any, requests: int) -> dict[str, Any]:
    """Send `requests` predictions one by one; count statuses and who answered."""
    served_by: Counter = Counter()
    statuses: Counter = Counter()
    started = time.perf_counter()
    for _ in range(requests):
        try:
            response = client.post("/predict", json=EXAMPLE_RECORD)
            status = response.status_code
        except Exception:  # noqa: BLE001 - a refused connection is a result (status 0), not a crash
            status = 0
        statuses[status] += 1
        if status == 200:
            body = response.json()
            served_by[(body.get("store_version"), body.get("revision"))] += 1
    return {
        "requests": requests,
        "seconds": round(time.perf_counter() - started, 2),
        "statuses": dict(statuses),
        "served_by": {f"{v}  ({r})": n for (v, r), n in sorted(served_by.items(), key=str)},
        "by_version": dict(Counter({v: n for (v, _), n in served_by.items()})),
    }


def format_split(summary: dict[str, Any], declared: int | None = None) -> str:
    total = summary["requests"]
    lines = [f"{total} requests in {summary['seconds']} s, statuses {summary['statuses']}", "answered by:"]
    for who, count in summary["served_by"].items():
        lines.append(f"  {who:60} {count:5}  {100 * count / total:5.1f} %")
    if declared is not None:
        lines.append(f"declared canary percentage (release.yaml canary.percent): {declared} %")
    return "\n".join(lines)
