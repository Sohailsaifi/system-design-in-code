"""An LRU cache with O(1) get and put, built from a dict and a doubly linked list.

The dict finds an entry in O(1). The linked list keeps entries in order of
use: most recently used at the front, least recently used at the back. Moving
an entry to the front, or dropping the one at the back, only rewires a few
pointers, so that is O(1) too.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Hashable
from typing import Any, Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class _Node:
    """One entry in the linked list."""

    __slots__ = ("key", "value", "prev", "next")

    def __init__(self, key: Any = None, value: Any = None) -> None:
        self.key: Any = key
        self.value: Any = value
        self.prev: _Node = self
        self.next: _Node = self


class LRUCache(Generic[K, V]):
    """Holds up to `capacity` entries and evicts the least recently used one.

    Every method takes a lock, even get(): a read moves the entry to the front
    of the list, so reads change the cache too.
    """

    def __init__(self, capacity: int, on_evict: Callable[[K, V], None] | None = None) -> None:
        if capacity < 1:
            raise ValueError(f"capacity must be at least 1, got {capacity}")
        self.capacity = capacity
        self._on_evict = on_evict
        self._nodes: dict[K, _Node] = {}
        # Two sentinel nodes mean the list is never empty, so linking and
        # unlinking need no special cases. head.next is the most recently used
        # entry and tail.prev the least recently used.
        self._head = _Node()
        self._tail = _Node()
        self._head.next = self._tail
        self._tail.prev = self._head
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(self, key: K, default: V | None = None) -> V | None:
        """Return the value for `key` and mark it as just used."""
        with self._lock:
            node = self._nodes.get(key)
            if node is None:
                self.misses += 1
                return default
            self.hits += 1
            self._move_to_front(node)
            return node.value

    def put(self, key: K, value: V) -> None:
        """Insert or update `key`, evicting the least recently used entry if full."""
        evicted: _Node | None = None
        with self._lock:
            node = self._nodes.get(key)
            if node is not None:
                node.value = value
                self._move_to_front(node)
                return
            if len(self._nodes) >= self.capacity:
                evicted = self._pop_least_recent()
            node = _Node(key, value)
            self._nodes[key] = node
            self._push_front(node)
        # Call back outside the lock: the callback may be slow, or may even
        # use this cache, and must not be able to deadlock it.
        if evicted is not None and self._on_evict is not None:
            self._on_evict(evicted.key, evicted.value)

    def delete(self, key: K) -> bool:
        """Remove `key`. Returns True if it was there."""
        with self._lock:
            node = self._nodes.pop(key, None)
            if node is None:
                return False
            self._unlink(node)
            return True

    def keys(self) -> list[K]:
        """Keys from most recently used to least recently used."""
        with self._lock:
            keys = []
            node = self._head.next
            while node is not self._tail:
                keys.append(node.key)
                node = node.next
            return keys

    def __contains__(self, key: object) -> bool:
        """Membership test that does not count as a use."""
        with self._lock:
            return key in self._nodes

    def __len__(self) -> int:
        with self._lock:
            return len(self._nodes)

    # The linked list. Each helper touches a fixed number of pointers: O(1).

    def _push_front(self, node: _Node) -> None:
        node.prev = self._head
        node.next = self._head.next
        self._head.next.prev = node
        self._head.next = node

    def _unlink(self, node: _Node) -> None:
        node.prev.next = node.next
        node.next.prev = node.prev

    def _move_to_front(self, node: _Node) -> None:
        self._unlink(node)
        self._push_front(node)

    def _pop_least_recent(self) -> _Node:
        node = self._tail.prev
        self._unlink(node)
        del self._nodes[node.key]
        self.evictions += 1
        return node
