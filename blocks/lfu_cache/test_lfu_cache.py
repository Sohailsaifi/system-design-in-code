import random
import threading

import pytest

from blocks.lfu_cache import LFUCache


def check_invariants(cache: LFUCache) -> None:
    """Values, counts and buckets must all describe the same entries."""
    in_buckets = {key: count for count, bucket in cache._buckets.items() for key in bucket}
    assert in_buckets == cache._counts
    assert set(cache._values) == set(cache._counts)
    assert all(cache._buckets.values()), "no empty buckets are kept"
    if len(cache._values) == cache.capacity:
        assert cache._min_count == min(cache._buckets)


class ReferenceLFU:
    """The slowest possible correct LFU: scan everything to find the victim."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.entries: dict[object, list] = {}  # key -> [value, uses, last_used]
        self.clock = 0

    def _use(self, key) -> None:
        self.clock += 1
        self.entries[key][1] += 1
        self.entries[key][2] = self.clock

    def get(self, key):
        if key not in self.entries:
            return None
        self._use(key)
        return self.entries[key][0]

    def put(self, key, value) -> None:
        if key in self.entries:
            self.entries[key][0] = value
            self._use(key)
            return
        if len(self.entries) >= self.capacity:
            victim = min(self.entries, key=lambda k: (self.entries[k][1], self.entries[k][2]))
            del self.entries[victim]
        self.clock += 1
        self.entries[key] = [value, 1, self.clock]

    def delete(self, key) -> None:
        self.entries.pop(key, None)


def test_get_returns_what_put_stored():
    cache = LFUCache(2)
    cache.put("a", 1)
    assert cache.get("a") == 1
    assert cache.get("missing") is None
    assert cache.get("missing", 0) == 0


def test_evicts_the_least_frequently_used():
    cache = LFUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")
    cache.get("a")
    cache.get("b")
    cache.put("c", 3)  # a has 3 uses, b has 2: b goes
    assert "b" not in cache
    assert "a" in cache and "c" in cache


def test_ties_go_to_the_least_recently_used():
    cache = LFUCache(3)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("c", 3)  # all have 1 use, and a is the oldest
    cache.put("d", 4)
    assert "a" not in cache
    cache.get("b")
    cache.get("c")
    cache.get("d")  # all have 2 uses, and b got there first
    cache.put("e", 5)
    assert "b" not in cache
    assert "c" in cache and "d" in cache and "e" in cache


def test_least_recent_tie_break_follows_the_latest_use():
    cache = LFUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("b")
    cache.get("a")  # both have 2 uses; b reached 2 first, so b is older
    cache.put("c", 3)
    assert "b" not in cache
    assert "a" in cache


def test_updating_a_value_counts_as_a_use():
    cache = LFUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("a", 10)
    assert cache.frequency("a") == 2
    cache.put("c", 3)
    assert "b" not in cache
    assert cache.get("a") == 10


def test_frequency_counts_uses():
    cache = LFUCache(2)
    cache.put("a", 1)
    for _ in range(4):
        cache.get("a")
    assert cache.frequency("a") == 5
    assert cache.frequency("never") == 0


def test_capacity_one():
    cache = LFUCache(1)
    cache.put("a", 1)
    cache.get("a")
    cache.put("b", 2)
    assert "a" not in cache
    assert cache.get("b") == 2


def test_delete_and_the_stale_minimum():
    cache = LFUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("b")
    cache.get("b")  # b has 3 uses, a has 1, so min_count is 1
    assert cache.delete("a") is True
    assert cache.delete("a") is False
    # Bucket 1 is gone and min_count is stale. Refilling resets it.
    cache.put("c", 3)
    cache.put("d", 4)  # full: c (1 use) must go, not b (3 uses)
    assert "c" not in cache
    assert "b" in cache and "d" in cache
    check_invariants(cache)


def test_contains_does_not_count_as_a_use():
    cache = LFUCache(2)
    cache.put("a", 1)
    assert "a" in cache
    assert cache.frequency("a") == 1


def test_counts_hits_misses_and_evictions():
    cache = LFUCache(1)
    cache.put("a", 1)
    cache.get("a")
    cache.get("z")
    cache.put("b", 2)
    assert (cache.hits, cache.misses, cache.evictions) == (1, 1, 1)


def test_rejects_a_capacity_below_one():
    with pytest.raises(ValueError):
        LFUCache(0)


def test_matches_a_reference_model_on_random_operations():
    rng = random.Random(11)
    cache = LFUCache(4)
    reference = ReferenceLFU(4)
    for step in range(5000):
        key = rng.randrange(10)
        roll = rng.random()
        if roll < 0.45:
            assert cache.get(key) == reference.get(key), f"step {step}"
        elif roll < 0.9:
            cache.put(key, step)
            reference.put(key, step)
        else:
            cache.delete(key)
            reference.delete(key)
        assert set(cache._values) == set(reference.entries), f"step {step}"
        assert all(cache.frequency(k) == reference.entries[k][1] for k in reference.entries)
        check_invariants(cache)


def test_survives_many_threads():
    cache = LFUCache(30)

    def worker(seed: int) -> None:
        rng = random.Random(seed)
        for _ in range(2000):
            key = rng.randrange(100)
            if rng.random() < 0.1:
                cache.delete(key)
            elif cache.get(key) is None:
                cache.put(key, key)

    threads = [threading.Thread(target=worker, args=(seed,)) for seed in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    check_invariants(cache)
    assert len(cache) <= 30
