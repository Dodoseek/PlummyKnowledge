"""The split of the test files between parallel CI jobs (``PYTEST_SHARD``)."""

from __future__ import annotations

import pytest

from tests.conftest import shard_files


def test_every_file_lands_in_exactly_one_shard_and_the_split_is_stable() -> None:
    weights = {f"tests/integration/test_{n}.py": n % 7 + 1 for n in range(40)}
    first = shard_files(weights, 3)
    assert set(first) == set(weights)
    assert set(first.values()) == {0, 1, 2}
    assert shard_files(dict(reversed(list(weights.items()))), 3) == first


def test_the_shards_carry_similar_loads() -> None:
    weights = {f"f{n}": w for n, w in enumerate([50, 40, 30, 20, 10, 10, 5, 5, 5, 5])}
    loads = [0, 0, 0]
    for name, shard in shard_files(weights, 3).items():
        loads[shard] += weights[name]
    assert max(loads) - min(loads) <= 10


@pytest.mark.parametrize("total", [1, 4])
def test_one_shard_or_more_shards_than_files(total: int) -> None:
    assignment = shard_files({"a": 1, "b": 2}, total)
    assert set(assignment) == {"a", "b"}
    assert all(0 <= shard < total for shard in assignment.values())
