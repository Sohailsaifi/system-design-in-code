"""Bloom filter: a compact set with no false negatives and tunable false positives."""

from .bloom_filter import (
    BloomFilter,
    expected_false_positive_rate,
    optimal_num_bits,
    optimal_num_hashes,
)

__all__ = [
    "BloomFilter",
    "expected_false_positive_rate",
    "optimal_num_bits",
    "optimal_num_hashes",
]
