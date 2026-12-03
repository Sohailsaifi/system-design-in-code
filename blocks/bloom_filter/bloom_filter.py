"""A Bloom filter: a set that answers "definitely not" or "probably yes".

It is an array of m bits and k hash functions. Adding an item sets the k bits
its hashes point to. Checking an item reads the same k bits: if any of them is
0, the item was never added. If all are 1, it probably was, but other items
may have set those bits: that is a false positive. There are never false
negatives.

For n items and a target false positive rate p, the best sizes are:

    m = -n * ln(p) / (ln 2)^2      bits
    k = (m / n) * ln 2             hash functions
"""

from __future__ import annotations

import hashlib
import math
import threading


def optimal_num_bits(expected_items: int, false_positive_rate: float) -> int:
    """m = -n * ln(p) / (ln 2)^2, rounded up."""
    _check(expected_items, false_positive_rate)
    return math.ceil(-expected_items * math.log(false_positive_rate) / math.log(2) ** 2)


def optimal_num_hashes(num_bits: int, expected_items: int) -> int:
    """k = (m / n) * ln 2, rounded to the nearest whole number (at least 1)."""
    return max(1, round(num_bits / expected_items * math.log(2)))


def expected_false_positive_rate(num_bits: int, num_hashes: int, items: int) -> float:
    """The chance that an item never added still finds all its bits set.

    After `items` additions, each bit is still 0 with probability about
    e^(-k * n / m), so all k bits are 1 with probability (1 - e^(-kn/m))^k.
    """
    return (1 - math.exp(-num_hashes * items / num_bits)) ** num_hashes


class BloomFilter:
    """A Bloom filter sized for `expected_items` at `false_positive_rate`."""

    def __init__(self, expected_items: int, false_positive_rate: float = 0.01) -> None:
        self.num_bits = optimal_num_bits(expected_items, false_positive_rate)
        self.num_hashes = optimal_num_hashes(self.num_bits, expected_items)
        self.expected_items = expected_items
        self.false_positive_rate = false_positive_rate
        self.count = 0  # number of add() calls, repeats included
        self._bits = bytearray((self.num_bits + 7) // 8)
        # `bits[i] |= mask` is a read, then a write. Two threads setting bits
        # in the same byte could lose one of them, which would cause a false
        # negative, so add() takes a lock. Reads need none.
        self._lock = threading.Lock()

    def add(self, item: str | bytes) -> None:
        """Set the k bits for `item`."""
        positions = self._positions(item)
        with self._lock:
            for position in positions:
                self._bits[position >> 3] |= 1 << (position & 7)
            self.count += 1

    def __contains__(self, item: str | bytes) -> bool:
        """False means "definitely never added". True means "probably added"."""
        return all(self._bits[p >> 3] & (1 << (p & 7)) for p in self._positions(item))

    @property
    def size_in_bytes(self) -> int:
        return len(self._bits)

    def fill_ratio(self) -> float:
        """The fraction of bits set to 1. About 0.5 when full to the design size."""
        ones = sum(byte.bit_count() for byte in self._bits)
        return ones / self.num_bits

    def _positions(self, item: str | bytes) -> list[int]:
        """The k bit positions for `item`, all derived from one hash.

        k separate hash functions are slow. Instead, split one 128-bit hash
        into two 64-bit numbers h1 and h2 and use h1 + i * h2 for i = 0 to k-1
        (Kirsch and Mitzenmacher showed this works as well as k independent
        hashes for a Bloom filter). h2 is forced odd so it is never 0, which
        would point every position at the same bit.
        """
        data = item.encode("utf-8") if isinstance(item, str) else item
        digest = hashlib.blake2b(data, digest_size=16).digest()
        h1 = int.from_bytes(digest[:8], "big")
        h2 = int.from_bytes(digest[8:], "big") | 1
        return [(h1 + i * h2) % self.num_bits for i in range(self.num_hashes)]


def _check(expected_items: int, false_positive_rate: float) -> None:
    if expected_items < 1:
        raise ValueError(f"expected_items must be at least 1, got {expected_items}")
    if not 0 < false_positive_rate < 1:
        raise ValueError(f"false_positive_rate must be between 0 and 1, got {false_positive_rate}")
