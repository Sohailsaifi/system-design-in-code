"""Count-min sketch: approximate counts for a huge stream in fixed memory.

The sketch is a table of `depth` rows by `width` counters, and every row has
its own hash function. To count an item, add 1 to the one counter its hash
picks in each row. To estimate an item's count, read those same counters and
take the smallest.

Other items that hash to the same counter only ever add to it, so every
counter is at least the true count: the estimate is never too low. The row
with the fewest collisions gives the smallest, most accurate value, hence
"min". With

    width = ceil(e / epsilon)      depth = ceil(ln(1 / delta))

an estimate is at most epsilon * N too high (N = the total of all counts),
with probability at least 1 - delta.
"""

from __future__ import annotations

import hashlib
import math
import threading


class CountMinSketch:
    """Approximate counts in `width * depth` counters, never underestimating."""

    def __init__(self, width: int, depth: int) -> None:
        if width < 1 or depth < 1:
            raise ValueError(f"width and depth must be at least 1, got {width} and {depth}")
        self.width = width
        self.depth = depth
        self.total = 0  # N: the sum of every count added
        self._rows = [[0] * width for _ in range(depth)]
        # Each row gets its own hash function: blake2b with a different salt.
        self._salts = [row.to_bytes(16, "little") for row in range(depth)]
        self._lock = threading.Lock()

    @classmethod
    def from_error(cls, epsilon: float, delta: float) -> CountMinSketch:
        """A sketch whose estimates are within epsilon * N, with chance 1 - delta."""
        if not 0 < epsilon < 1 or not 0 < delta < 1:
            raise ValueError("epsilon and delta must both be between 0 and 1")
        return cls(width=math.ceil(math.e / epsilon), depth=math.ceil(math.log(1 / delta)))

    def add(self, item: str | bytes, count: int = 1) -> int:
        """Count `item` `count` more times and return its new estimate."""
        if count < 0:
            raise ValueError("a count-min sketch can only count up")
        columns = self._columns(item)
        with self._lock:
            for row, column in zip(self._rows, columns):
                row[column] += count
            self.total += count
            return min(row[column] for row, column in zip(self._rows, columns))

    def estimate(self, item: str | bytes) -> int:
        """How many times `item` was counted: never too low, maybe too high."""
        columns = self._columns(item)
        return min(row[column] for row, column in zip(self._rows, columns))

    def error_bound(self) -> float:
        """epsilon * N: how far too high an estimate can be (with chance 1 - delta)."""
        return math.e / self.width * self.total

    def merge(self, other: CountMinSketch) -> None:
        """Add another sketch's counts into this one.

        Sketches of the same shape simply add up cell by cell, so each server
        can count its own traffic and a collector can combine them.
        """
        if (other.width, other.depth) != (self.width, self.depth):
            raise ValueError("only sketches with the same width and depth can be merged")
        with self._lock:
            for mine, theirs in zip(self._rows, other._rows):
                for column, value in enumerate(theirs):
                    mine[column] += value
            self.total += other.total

    def _columns(self, item: str | bytes) -> list[int]:
        data = item.encode("utf-8") if isinstance(item, str) else item
        return [
            int.from_bytes(hashlib.blake2b(data, digest_size=8, salt=salt).digest(), "big")
            % self.width
            for salt in self._salts
        ]


class TopK:
    """The `k` most frequent items of a stream: the heavy hitters.

    The sketch counts everything in fixed memory. On top of it, a small dict
    keeps the best `k` candidates seen so far. When a new item's estimate beats
    the weakest candidate, it takes that candidate's place.
    """

    def __init__(self, k: int, sketch: CountMinSketch) -> None:
        if k < 1:
            raise ValueError(f"k must be at least 1, got {k}")
        self.k = k
        self.sketch = sketch
        self._candidates: dict[str | bytes, int] = {}
        self._lock = threading.Lock()

    def add(self, item: str | bytes, count: int = 1) -> None:
        estimate = self.sketch.add(item, count)
        with self._lock:
            if item in self._candidates or len(self._candidates) < self.k:
                self._candidates[item] = estimate
                return
            # O(k) scan for the weakest candidate. Fine for small k; use a
            # heap with lazy updates if k is in the thousands.
            weakest = min(self._candidates, key=self._candidates.__getitem__)
            if estimate > self._candidates[weakest]:
                del self._candidates[weakest]
                self._candidates[item] = estimate

    def top(self) -> list[tuple[str | bytes, int]]:
        """The candidates with fresh estimates, most frequent first."""
        with self._lock:
            items = list(self._candidates)
        ranked = [(item, self.sketch.estimate(item)) for item in items]
        return sorted(ranked, key=lambda pair: (-pair[1], str(pair[0])))
