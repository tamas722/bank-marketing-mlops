"""The split count reads who answered from the answers themselves (HW4 R5)."""
from __future__ import annotations

from mlops_project.traffic import format_split, measure_split


class _Answer:
    def __init__(self, status: int, version: str | None = None) -> None:
        self.status_code = status
        self._body = {"store_version": version, "revision": f"rev-{version}"}

    def json(self) -> dict:
        return self._body


class _Alternating:
    """Every tenth request goes to v2, one in fifty is a 503."""

    def __init__(self) -> None:
        self.n = 0

    def post(self, url: str, json: dict) -> _Answer:
        self.n += 1
        if self.n % 50 == 0:
            return _Answer(503)
        return _Answer(200, "v2" if self.n % 10 == 0 else "v1")


def test_the_split_is_counted_by_version_and_errors_are_kept():
    summary = measure_split(_Alternating(), 200)
    assert summary["statuses"] == {200: 196, 503: 4}
    assert summary["by_version"] == {"v1": 180, "v2": 16}
    text = format_split(summary, declared=10)
    assert "declared canary percentage" in text and "v2" in text
