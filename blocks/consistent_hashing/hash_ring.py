"""A consistent hash ring with virtual nodes.

Plain `hash(key) % N` moves almost every key when N changes. A hash ring puts
servers and keys on the same circle of hash values, and each key belongs to
the first server clockwise from it. Adding or removing a server then only
moves the keys in the arcs next to that server.

Each server appears on the ring many times as "virtual nodes". That evens out
the arcs, so every server gets a similar share of keys, and when a server
leaves, its keys spread over all the others instead of landing on one
neighbour.
"""

from __future__ import annotations

import bisect
import hashlib
import threading
from collections.abc import Callable, Iterable

HashFunction = Callable[[str], int]


def stable_hash(text: str) -> int:
    """A 64-bit hash that is the same in every process and on every machine.

    Python's built-in hash() of a string changes from run to run (hash
    randomisation). Every server must agree on where a key lives, so the ring
    uses a real hash function instead.
    """
    digest = hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big")


class HashRing:
    """Maps keys to nodes so that membership changes move as few keys as possible.

    Lookups never take a lock. Writers build a new ring and swap it in with a
    single assignment, so a reader always sees either the old ring or the new
    one, never a half-built mix.
    """

    def __init__(
        self,
        nodes: Iterable[str] = (),
        vnodes: int = 100,
        hash_fn: HashFunction = stable_hash,
    ) -> None:
        if vnodes < 1:
            raise ValueError(f"vnodes must be at least 1, got {vnodes}")
        self.vnodes = vnodes
        self._hash = hash_fn
        self._write_lock = threading.Lock()
        # The ring is a sorted list of points plus "which node owns each point",
        # kept together in one tuple so it can be replaced in one step.
        self._ring: tuple[list[int], dict[int, str]] = ([], {})
        self._weights: dict[str, int] = {}
        for node in nodes:
            self.add_node(node)

    def add_node(self, node: str, weight: int = 1) -> None:
        """Place `node` on the ring with `vnodes * weight` virtual nodes.

        Give a bigger server a bigger weight and it gets a bigger share of keys.
        """
        if weight < 1:
            raise ValueError(f"weight must be at least 1, got {weight}")
        with self._write_lock:
            if node in self._weights:
                raise ValueError(f"{node!r} is already on the ring")
            owners = dict(self._ring[1])
            for replica in range(self.vnodes * weight):
                point = self._hash(f"{node}#{replica}")
                # Two labels landing on the same 64-bit point is vanishingly
                # rare. If it happens, the earlier owner keeps the point.
                owners.setdefault(point, node)
            self._weights = {**self._weights, node: weight}
            self._ring = (sorted(owners), owners)

    def remove_node(self, node: str) -> None:
        """Take `node` off the ring. Its keys move to the next nodes clockwise."""
        with self._write_lock:
            if node not in self._weights:
                raise KeyError(node)
            owners = {point: name for point, name in self._ring[1].items() if name != node}
            self._weights = {name: w for name, w in self._weights.items() if name != node}
            self._ring = (sorted(owners), owners)

    def get_node(self, key: str) -> str:
        """The node that owns `key`: the first point at or after its hash."""
        points, owners = self._ring  # one read, so a consistent snapshot
        if not points:
            raise LookupError("the ring has no nodes")
        index = bisect.bisect_left(points, self._hash(key))
        if index == len(points):  # past the last point: wrap around to the start
            index = 0
        return owners[points[index]]

    def get_nodes(self, key: str, count: int) -> list[str]:
        """The first `count` distinct nodes clockwise from `key`.

        This is where replicas of `key` live: the owner first, then the next
        different nodes around the ring. Virtual nodes of a server that is
        already in the list are skipped.
        """
        points, owners = self._ring
        distinct = len(set(owners.values()))
        if not 1 <= count <= distinct:
            raise ValueError(f"count must be between 1 and {distinct}, got {count}")
        start = bisect.bisect_left(points, self._hash(key))
        chosen: list[str] = []
        for step in range(len(points)):
            node = owners[points[(start + step) % len(points)]]
            if node not in chosen:
                chosen.append(node)
                if len(chosen) == count:
                    break
        return chosen

    @property
    def nodes(self) -> list[str]:
        """The nodes on the ring, in the order they were added."""
        return list(self._weights)

    def __len__(self) -> int:
        return len(self._weights)

    def __contains__(self, node: object) -> bool:
        return node in self._weights
