import random
import threading
from collections import Counter

import pytest

from blocks.count_min_sketch import CountMinSketch, TopK


def skewed_stream(length: int, distinct: int, seed: int) -> list[str]:
    """Item q1 is the most common, q2 half as common, and so on (Zipf)."""
    rng = random.Random(seed)
    names = [f"q{rank}" for rank in range(1, distinct + 1)]
    weights = [1 / rank for rank in range(1, distinct + 1)]
    return rng.choices(names, weights=weights, k=length)


def test_from_error_picks_width_and_depth():
    sketch = CountMinSketch.from_error(epsilon=0.01, delta=0.01)
    assert sketch.width == 272  # ceil(e / 0.01) = ceil(271.83)
    assert sketch.depth == 5  # ceil(ln(100)) = ceil(4.61)


def test_a_single_item_is_counted_exactly():
    sketch = CountMinSketch(width=50, depth=4)
    for _ in range(7):
        sketch.add("chai")
    assert sketch.estimate("chai") == 7
    assert sketch.estimate("never seen") == 0


def test_add_returns_the_new_estimate_and_supports_counts():
    sketch = CountMinSketch(width=100, depth=3)
    assert sketch.add("order", 5) == 5
    assert sketch.add("order") == 6
    assert sketch.total == 6


def test_never_underestimates():
    stream = skewed_stream(20_000, 2_000, seed=1)
    sketch = CountMinSketch(width=200, depth=4)  # small on purpose: many collisions
    for item in stream:
        sketch.add(item)
    exact = Counter(stream)
    assert all(sketch.estimate(item) >= count for item, count in exact.items())


def test_errors_stay_within_the_bound_for_at_least_1_minus_delta():
    stream = skewed_stream(50_000, 10_000, seed=2)
    sketch = CountMinSketch.from_error(epsilon=0.005, delta=0.01)
    for item in stream:
        sketch.add(item)
    exact = Counter(stream)
    bound = sketch.error_bound()
    assert bound == pytest.approx(0.005 * 50_000, rel=0.01)
    within = sum(sketch.estimate(item) - count <= bound for item, count in exact.items())
    assert within / len(exact) >= 0.99


def test_merge_equals_counting_everything_in_one_sketch():
    stream = skewed_stream(10_000, 500, seed=3)
    left, right, together = (CountMinSketch(width=64, depth=4) for _ in range(3))
    for index, item in enumerate(stream):
        (left if index % 2 else right).add(item)
        together.add(item)
    left.merge(right)
    assert left._rows == together._rows
    assert left.total == together.total == 10_000


def test_merge_rejects_a_different_shape():
    with pytest.raises(ValueError):
        CountMinSketch(10, 3).merge(CountMinSketch(10, 4))


def test_str_and_utf8_bytes_are_the_same_item():
    sketch = CountMinSketch(width=100, depth=3)
    sketch.add("biryani")
    sketch.add(b"biryani")
    assert sketch.estimate("biryani") == 2


@pytest.mark.parametrize("make", [
    lambda: CountMinSketch(0, 3),
    lambda: CountMinSketch(10, 0),
    lambda: CountMinSketch.from_error(0, 0.1),
    lambda: CountMinSketch.from_error(0.1, 1),
    lambda: CountMinSketch(10, 3).add("x", -1),
    lambda: TopK(0, CountMinSketch(10, 3)),
])
def test_rejects_bad_arguments(make):
    with pytest.raises(ValueError):
        make()


def test_top_k_finds_the_heavy_hitters():
    stream = skewed_stream(100_000, 20_000, seed=4)
    top = TopK(5, CountMinSketch.from_error(epsilon=0.002, delta=0.01))
    for item in stream:
        top.add(item)
    exact = Counter(stream)
    assert [item for item, _ in top.top()] == [item for item, _ in exact.most_common(5)]
    for item, estimate in top.top():
        assert estimate >= exact[item]


def test_top_k_with_few_distinct_items_returns_them_all():
    top = TopK(10, CountMinSketch(width=100, depth=3))
    for item, times in [("a", 3), ("b", 1), ("c", 2)]:
        top.add(item, times)
    assert top.top() == [("a", 3), ("c", 2), ("b", 1)]


def test_concurrent_adds_lose_no_counts():
    sketch = CountMinSketch(width=100, depth=4)

    def worker() -> None:
        for _ in range(5000):
            sketch.add("same-item")

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sketch.estimate("same-item") == 40_000
    assert sketch.total == 40_000
