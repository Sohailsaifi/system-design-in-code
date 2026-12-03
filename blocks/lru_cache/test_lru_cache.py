import random
import threading

import pytest

from blocks.lru_cache import LRUCache


def check_invariants(cache: LRUCache) -> None:
    """The dict and the linked list must always describe the same entries."""
    forward = []
    node = cache._head.next
    while node is not cache._tail:
        assert node.next.prev is node, "broken back pointer"
        forward.append(node.key)
        node = node.next
    backward = []
    node = cache._tail.prev
    while node is not cache._head:
        backward.append(node.key)
        node = node.prev
    assert forward == backward[::-1]
    assert sorted(map(str, forward)) == sorted(map(str, cache._nodes))
    assert len(forward) <= cache.capacity


class ReferenceLRU:
    """The slowest possible correct LRU: a list where the end is most recent."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.items: list[tuple[object, object]] = []

    def get(self, key):
        for index, (k, v) in enumerate(self.items):
            if k == key:
                self.items.append(self.items.pop(index))
                return v
        return None

    def put(self, key, value) -> None:
        self.items = [(k, v) for k, v in self.items if k != key]
        if len(self.items) >= self.capacity:
            self.items.pop(0)
        self.items.append((key, value))


def test_get_returns_what_put_stored():
    cache = LRUCache(2)
    cache.put("a", 1)
    assert cache.get("a") == 1
    assert cache.get("missing") is None
    assert cache.get("missing", "fallback") == "fallback"


def test_evicts_the_least_recently_used():
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")  # now b is the least recently used
    cache.put("c", 3)
    assert "b" not in cache
    assert cache.keys() == ["c", "a"]


def test_updating_a_key_refreshes_it_without_evicting():
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("a", 10)
    assert len(cache) == 2
    assert cache.keys() == ["a", "b"]
    cache.put("c", 3)
    assert cache.keys() == ["c", "a"]
    assert cache.get("a") == 10


def test_capacity_one_keeps_only_the_latest():
    cache = LRUCache(1)
    cache.put("a", 1)
    cache.put("b", 2)
    assert cache.keys() == ["b"]
    assert cache.evictions == 1


def test_membership_does_not_count_as_a_use():
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    assert "a" in cache
    cache.put("c", 3)
    assert "a" not in cache  # "in" did not save it


def test_delete():
    cache = LRUCache(3)
    cache.put("a", 1)
    cache.put("b", 2)
    assert cache.delete("a") is True
    assert cache.delete("a") is False
    assert cache.keys() == ["b"]
    check_invariants(cache)


def test_none_is_a_storable_value():
    cache = LRUCache(2)
    cache.put("a", None)
    assert "a" in cache
    assert cache.get("a", "fallback") is None


def test_counts_hits_misses_and_evictions():
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.get("a")
    cache.get("b")
    cache.put("b", 2)
    cache.put("c", 3)
    assert (cache.hits, cache.misses, cache.evictions) == (1, 1, 1)


def test_on_evict_receives_the_evicted_entry():
    evicted = []
    cache = LRUCache(2, on_evict=lambda key, value: evicted.append((key, value)))
    for key, value in [("a", 1), ("b", 2), ("c", 3), ("d", 4)]:
        cache.put(key, value)
    assert evicted == [("a", 1), ("b", 2)]


def test_on_evict_may_use_the_cache_without_deadlocking():
    cache: LRUCache[str, int] = LRUCache(1, on_evict=lambda key, value: cache.get(key))
    cache.put("a", 1)
    cache.put("b", 2)  # would hang forever if the callback ran under the lock
    assert cache.keys() == ["b"]


def test_rejects_a_capacity_below_one():
    with pytest.raises(ValueError):
        LRUCache(0)


def test_matches_a_reference_model_on_random_operations():
    rng = random.Random(7)
    cache = LRUCache(5)
    reference = ReferenceLRU(5)
    for step in range(5000):
        key = rng.randrange(12)
        if rng.random() < 0.5:
            assert cache.get(key) == reference.get(key), f"step {step}"
        else:
            cache.put(key, step)
            reference.put(key, step)
        assert cache.keys() == [k for k, _ in reversed(reference.items)]
    check_invariants(cache)


def test_survives_many_threads():
    cache = LRUCache(50)
    gets_per_thread = 2000

    def worker(seed: int) -> None:
        rng = random.Random(seed)
        for _ in range(gets_per_thread):
            key = rng.randrange(200)
            if cache.get(key) is None:
                cache.put(key, key * 10)

    threads = [threading.Thread(target=worker, args=(seed,)) for seed in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    check_invariants(cache)
    assert len(cache) == 50
    assert cache.hits + cache.misses == 8 * gets_per_thread
    assert all(cache.get(key) == key * 10 for key in cache.keys())
