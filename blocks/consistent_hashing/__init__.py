"""Consistent hashing: a hash ring with virtual nodes."""

from .hash_ring import HashRing, stable_hash

__all__ = ["HashRing", "stable_hash"]
