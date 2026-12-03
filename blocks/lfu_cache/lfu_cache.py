"""An LFU cache with O(1) get, put and delete.

LFU (least frequently used) evicts the entry with the fewest uses. When
several entries tie on uses, the least recently used of them goes.

The trick that makes it O(1) is to group keys by use count. `buckets[n]`
holds every key that has been used exactly n times, oldest first, and
`min_count` remembers the smallest n that has keys. Then:

* one more use moves a key from bucket n to bucket n + 1: O(1);
* eviction pops the oldest key from bucket `min_count`: O(1).

Each bucket is an OrderedDict: a dict plus a doubly linked list, the same
structure the lru_cache block builds by hand. It deletes any key in O(1) and
pops the oldest key in O(1).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Hashable
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class LFUCache(Generic[K, V]):
    """Holds up to `capacity` entries and evicts the least frequently used one."""

    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError(f"capacity must be at least 1, got {capacity}")
        self.capacity = capacity
        self._values: dict[K, V] = {}
        self._counts: dict[K, int] = {}
        self._buckets: dict[int, OrderedDict[K, None]] = {}
        self._min_count = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(self, key: K, default: V | None = None) -> V | None:
        """Return the value for `key` and count one more use of it."""
        with self._lock:
            if key not in self._values:
                self.misses += 1
                return default
            self.hits += 1
            self._count_use(key)
            return self._values[key]

    def put(self, key: K, value: V) -> None:
        """Insert or update `key`. Updating counts as a use."""
        with self._lock:
            if key in self._values:
                self._values[key] = value
                self._count_use(key)
                return
            if len(self._values) >= self.capacity:
                self._evict()
            self._values[key] = value
            self._counts[key] = 1
            self._buckets.setdefault(1, OrderedDict())[key] = None
            self._min_count = 1  # a brand new key always has the fewest uses

    def delete(self, key: K) -> bool:
        """Remove `key`. Returns True if it was there."""
        with self._lock:
            if key not in self._values:
                return False
            count = self._counts.pop(key)
            del self._values[key]
            self._remove_from_bucket(key, count)
            # min_count may now point at an empty bucket. That is fine: it is
            # only read when evicting, eviction only happens when the cache is
            # full, and refilling it means inserting a key, which resets
            # min_count to 1. So delete stays O(1).
            return True

    def frequency(self, key: K) -> int:
        """How many times `key` has been used since it entered the cache (0 if absent)."""
        with self._lock:
            return self._counts.get(key, 0)

    def __contains__(self, key: object) -> bool:
        """Membership test that does not count as a use."""
        with self._lock:
            return key in self._values

    def __len__(self) -> int:
        with self._lock:
            return len(self._values)

    def _count_use(self, key: K) -> None:
        """Move `key` from bucket n to bucket n + 1."""
        count = self._counts[key]
        emptied = self._remove_from_bucket(key, count)
        if emptied and count == self._min_count:
            self._min_count = count + 1  # key itself is about to be there
        self._counts[key] = count + 1
        # Appending puts the key at the newest end of its new bucket, so each
        # bucket stays ordered from least to most recently used.
        self._buckets.setdefault(count + 1, OrderedDict())[key] = None

    def _remove_from_bucket(self, key: K, count: int) -> bool:
        """Take `key` out of bucket `count`. Returns True if the bucket is now empty."""
        bucket = self._buckets[count]
        del bucket[key]
        if bucket:
            return False
        del self._buckets[count]
        return True

    def _evict(self) -> None:
        bucket = self._buckets[self._min_count]
        key, _ = bucket.popitem(last=False)  # least recently used of the least used
        if not bucket:
            del self._buckets[self._min_count]
        del self._values[key]
        del self._counts[key]
        self.evictions += 1
