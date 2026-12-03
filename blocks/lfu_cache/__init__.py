"""LFU cache: O(1) least-frequently-used eviction with frequency buckets."""

from .lfu_cache import LFUCache

__all__ = ["LFUCache"]
