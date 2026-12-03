"""Trace an LRU cache step by step, then measure its hit rate.

    python -m blocks.lru_cache.demo

The traffic is generated from a fixed random seed, so the output is the same
on every run.
"""

import random

from blocks.lru_cache import LRUCache


def trace() -> None:
    print("1. Step by step, capacity 3 (the list runs from most to least recently used)")
    evicted: list[str] = []
    cache: LRUCache[str, str] = LRUCache(3, on_evict=lambda key, value: evicted.append(key))
    steps = [("put", "A"), ("put", "B"), ("put", "C"), ("get", "A"),
             ("put", "D"), ("get", "B"), ("get", "C"), ("put", "E")]
    for action, key in steps:
        evicted.clear()
        if action == "put":
            cache.put(key, f"value of {key}")
            outcome = ""
        else:
            outcome = "hit" if cache.get(key) is not None else "miss"
        order = "[" + ", ".join(cache.keys()) + "]"
        note = f"evicted {evicted[0]}" if evicted else ""
        print(f"   {action} {key}  {outcome:<4}  {order:<10}  {note}".rstrip())
    print()


def hit_rate(capacity: int, requests: list[int]) -> float:
    cache: LRUCache[int, str] = LRUCache(capacity)
    for product in requests:
        if cache.get(product) is None:
            cache.put(product, f"page for product {product}")  # a miss: load and keep it
    return cache.hits / len(requests)


def hit_rates() -> None:
    products = 10_000
    rng = random.Random(42)
    # Skewed traffic: product number r is requested in proportion to 1 / r, so
    # a few products are hot and most are rarely seen (a Zipf distribution).
    weights = [1 / rank for rank in range(1, products + 1)]
    skewed = rng.choices(range(products), weights=weights, k=100_000)
    uniform = [rng.randrange(products) for _ in range(100_000)]

    print("2. Hit rate for 100,000 requests over 10,000 products")
    print("   cache size   skewed traffic   uniform traffic")
    for capacity in (10, 100, 1_000, 5_000):
        print(f"   {capacity:>10,}   {hit_rate(capacity, skewed):>13.1%}"
              f"   {hit_rate(capacity, uniform):>14.1%}")


def main() -> None:
    trace()
    hit_rates()


if __name__ == "__main__":
    main()
