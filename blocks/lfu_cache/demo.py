"""Trace an LFU cache, then race it against LRU on two kinds of traffic.

    python -m blocks.lfu_cache.demo

The traffic comes from a fixed random seed, so the output is the same on
every run.
"""

import random

from blocks.lfu_cache import LFUCache
from blocks.lru_cache import LRUCache


def trace() -> None:
    print("1. Step by step, capacity 3 (each key shown with its use count)")
    cache: LFUCache[str, str] = LFUCache(3)
    steps = [("put", "A"), ("put", "B"), ("get", "A"), ("get", "A"), ("put", "C"),
             ("get", "B"), ("put", "D"), ("get", "C"), ("get", "D"), ("put", "E")]
    present: list[str] = []
    for action, key in steps:
        before = set(present)
        if action == "put":
            cache.put(key, f"value of {key}")
            outcome = ""
        else:
            outcome = "hit" if cache.get(key) is not None else "miss"
        present = [k for k in "ABCDE" if k in cache]
        gone = sorted(before - set(present))
        state = " ".join(f"{k}:{cache.frequency(k)}" for k in present)
        note = f"evicted {gone[0]}" if gone else ""
        print(f"   {action} {key}  {outcome:<4}  {state:<12} {note}".rstrip())
    print()


def hit_rates(requests: list[int], capacity: int, measure_from: int = 0) -> list[float]:
    """LRU and LFU hit rates, counting only requests from `measure_from` on."""
    rates = []
    for cache in (LRUCache(capacity), LFUCache(capacity)):
        hits = 0
        for index, item in enumerate(requests):
            if cache.get(item) is not None:
                hits += index >= measure_from
            else:
                cache.put(item, item)
        rates.append(hits / (len(requests) - measure_from))
    return rates


def hot_items_with_scans(rng: random.Random) -> list[int]:
    """70% of requests go to 100 hot products; 30% are a one-off scan of others."""
    requests, next_cold = [], 1_000
    for _ in range(100_000):
        if rng.random() < 0.7:
            requests.append(rng.randrange(100))
        else:
            requests.append(next_cold)  # each cold product is seen exactly once
            next_cold += 1
    return requests


def popularity_shift(rng: random.Random) -> list[int]:
    """Products 0 to 99 are hot for 50,000 requests, then products 100 to 199."""
    first = [rng.randrange(0, 100) for _ in range(50_000)]
    second = [rng.randrange(100, 200) for _ in range(50_000)]
    return first + second


def compare() -> None:
    rng = random.Random(3)
    print("2. LRU or LFU? Hit rates with room for 100 items, 100,000 requests each")
    print("   traffic                                     LRU      LFU")
    scans, shift = hot_items_with_scans(rng), popularity_shift(rng)
    rows = [
        ("100 hot products, plus one-off scans", hit_rates(scans, 100)),
        ("hot products change halfway through", hit_rates(shift, 100)),
        ("  the same, second half only", hit_rates(shift, 100, measure_from=50_000)),
    ]
    for name, (lru, lfu) in rows:
        print(f"   {name:<40}  {lru:>6.1%}   {lfu:>6.1%}")


def main() -> None:
    trace()
    compare()


if __name__ == "__main__":
    main()
