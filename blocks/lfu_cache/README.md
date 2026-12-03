# LFU cache

An LFU (least frequently used) cache evicts the entry with the fewest uses.
Where LRU asks "what was used longest ago?", LFU asks "what is used least?".
When several entries tie on uses, the least recently used of them goes.

The naive version scans every entry to find the minimum, which is O(n). This
one does get, put and delete in O(1) by grouping keys into buckets by use
count.

## When to use it

- Popularity is stable over time: a few items stay hot for hours or days
  (popular products, country and currency lists, feature flags).
- Traffic mixes hot items with one-off reads, such as crawlers or reports that
  touch every item once. Those one-off reads push hot items out of an LRU, but
  an LFU keeps them (the demo shows this).
- Not when popularity shifts quickly (news, trending posts) unless you add
  aging. The demo shows this too.

## How it works

Three dicts and one number:

- `values[key]`: the cached value.
- `counts[key]`: how many times `key` has been used.
- `buckets[n]`: every key used exactly `n` times, from least to most recently
  used. Each bucket is an `OrderedDict`, which is a dict plus a doubly linked
  list (the structure the [`lru_cache`](../lru_cache/) block
  builds by hand): it deletes any key in O(1) and pops the oldest in O(1).
- `min_count`: the smallest `n` that has keys.

This is the cache at the end of the demo's step-by-step trace (`A:3 D:2 E:1`):

```mermaid
flowchart LR
    subgraph b1["buckets[1]: min_count points here"]
        E["E"]
    end
    subgraph b2["buckets[2], oldest first"]
        D["D"]
    end
    subgraph b3["buckets[3]"]
        A["A"]
    end
    b1 -- "one more use" --> b2 -- "one more use" --> b3
```

- **A use** (a `get` hit, or a `put` to an existing key) moves the key from
  bucket `n` to the newest end of bucket `n + 1`. If bucket `n` is now empty
  and was the minimum, `min_count` becomes `n + 1`.
- **Eviction** pops the oldest key from `buckets[min_count]`: the least used
  key, and among those the least recently used.
- **A new key** goes into bucket 1, and `min_count` becomes 1, since nothing
  can have fewer uses than a brand new key.
- **Delete** removes the key from its bucket and leaves `min_count` alone even
  if it now points at an empty bucket. That is safe: `min_count` is only read
  when evicting, eviction only happens when the cache is full, and refilling
  the cache means inserting a new key, which resets `min_count` to 1.

## Run the demo

```bash
python -m blocks.lfu_cache.demo
```

```text
1. Step by step, capacity 3 (each key shown with its use count)
   put A        A:1
   put B        A:1 B:1
   get A  hit   A:2 B:1
   get A  hit   A:3 B:1
   put C        A:3 B:1 C:1
   get B  hit   A:3 B:2 C:1
   put D        A:3 B:2 D:1  evicted C
   get C  miss  A:3 B:2 D:1
   get D  hit   A:3 B:2 D:2
   put E        A:3 D:2 E:1  evicted B

2. LRU or LFU? Hit rates with room for 100 items, 100,000 requests each
   traffic                                     LRU      LFU
   100 hot products, plus one-off scans       42.4%    69.2%
   hot products change halfway through        99.8%    50.4%
     the same, second half only               99.8%     1.0%
```

What to notice:

- `put D` evicted C, the only key with 1 use. `put E` had to choose between B
  and D (2 uses each) and evicted B, which reached 2 uses first.
- **One-off scans**: 30% of requests touched a product never seen before.
  LRU let those push hot products out and hit 42.4%. LFU evicted the
  single-use products first, kept the hot ones and hit 69.2%.
- **Popularity shift**: halfway through, a new set of 100 products became hot.
  LRU adapted within a few requests (99.8%). LFU kept the old products, each
  with hundreds of uses, and new products kept evicting each other from the
  one free slot. In the second half, LFU hit 1.0% against LRU's 99.8%.

## Use it

```python
>>> from blocks.lfu_cache import LFUCache
>>> cache = LFUCache(2)
>>> cache.put("INR", "Indian rupee")
>>> cache.put("USD", "US dollar")
>>> for _ in range(3):
...     _ = cache.get("INR")
>>> cache.frequency("INR"), cache.frequency("USD")
(4, 1)
>>> cache.put("EUR", "Euro")  # full: USD has the fewest uses
>>> "USD" in cache, "INR" in cache
(False, True)

```

## Complexity

| Operation | Time | Notes |
| --- | --- | --- |
| `get` | O(1) | move the key one bucket up |
| `put` | O(1) | at most one eviction from `buckets[min_count]` |
| `delete` | O(1) | `min_count` is fixed lazily by the next insert |
| Memory | O(capacity) | a value, a count and a bucket entry per key |

## Trade-offs

- **Resists scans.** One-off reads never build up a count, so they are the
  first to go.
- **No aging.** Counts only grow, so items that were hot last week can sit in
  the cache forever. The demo's second workload shows the damage. Real systems
  decay the counts: halve every count from time to time, or count only within
  a recent window.
- **New items struggle.** A new key starts at 1 use, so it is the first
  candidate for eviction even if it is about to become popular. W-TinyLFU
  (used by the Caffeine library for Java) fixes this with a small LRU "window"
  in front of the frequency-based main area.
- **More bookkeeping than LRU.** Three dicts instead of one, and every hit
  moves a key between buckets.
- **Redis offers both.** Its `allkeys-lfu` policy uses a small counter per key
  that grows slower as it gets bigger (logarithmically) and decays over time,
  instead of exact counts.

## How to explain it in an interview

1. "LFU evicts the key with the fewest uses, with ties going to the least
   recently used. Scanning for the minimum would be O(n), so I group keys into
   buckets by use count."
2. "I keep `counts[key]`, `buckets[n]` (an ordered set of keys with exactly n
   uses, oldest first) and `min_count`, the smallest non-empty bucket."
3. "A use moves the key from bucket n to the end of bucket n + 1. If bucket n
   becomes empty and it was the minimum, `min_count` becomes n + 1. That is
   O(1)."
4. "To evict, I pop the oldest key from `buckets[min_count]`. A new key always
   goes into bucket 1 and sets `min_count` to 1."
5. "The weakness is aging: old popular keys keep high counts forever, so in
   production I'd decay the counts or use a policy like W-TinyLFU."

Follow-up questions to expect:

- *Why is `min_count` always right after an insert?* A new key has 1 use, and
  no key can have fewer.
- *Why does each bucket need an order?* To break ties between keys with the
  same count by recency, so eviction picks the least recently used of them.
- *LRU or LFU?* LRU when popularity changes quickly, LFU when it is stable and
  one-off reads are common. Measure both on real traffic, as the demo does on
  made-up traffic.

## Files

- `lfu_cache.py`: `LFUCache`.
- `test_lfu_cache.py`: eviction order and tie-breaks, the lazy `min_count` after delete, a comparison with a slow reference model over 5,000 random operations (gets, puts and deletes), and an 8-thread test.
- `demo.py`: the demo above. It imports `LRUCache` from the `lru_cache` block for the comparison.
