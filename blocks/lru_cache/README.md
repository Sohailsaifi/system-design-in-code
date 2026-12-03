# LRU cache

A cache keeps a small number of things in fast memory so you do not have to
fetch them again from somewhere slow (a database, another service, the disk).
When it is full and something new arrives, something old must go. An LRU
(least recently used) cache throws out the entry that has gone unused the
longest, betting that what you used recently you will use again soon.

This is the classic O(1) version, built by hand from a dict and a doubly
linked list (no `functools.lru_cache`, no `OrderedDict`).

## When to use it

- Caching database rows, API responses or rendered pages in front of a slow
  store.
- Any workload where popularity is uneven and changes over time: trending
  products, recent chats, the last few files a user opened.
- As the eviction policy inside a bigger system (page caches, CDNs and
  in-memory stores all evict by recency in some form).

## How it works

You need two things at once, both in O(1):

1. **Find an entry by key.** A dict does that.
2. **Know which entry was used least recently, and update that order on every
   access.** A doubly linked list does that: the most recently used node sits
   at the front, the least recently used at the back.

The dict maps each key straight to its node in the list:

```mermaid
flowchart LR
    subgraph dict["dict: key to node"]
        KA["'A'"]
        KC["'C'"]
        KB["'B'"]
    end
    H["head sentinel"] <--> A["A: most recent"] <--> C["C"] <--> B["B: least recent"] <--> T["tail sentinel"]
    KA -.-> A
    KC -.-> C
    KB -.-> B
```

- **get(key)**: look up the node in the dict. If it is there, unlink it and
  move it to the front, then return its value.
- **put(key, value)**: if the key exists, update the value and move the node to
  the front. Otherwise, if the cache is full, take the node just before the
  tail (the least recently used), unlink it and delete its key from the dict.
  Then add the new node at the front.

Every step rewires a fixed number of pointers, so both operations are O(1).
Two details make the code short:

- **Sentinel nodes** at both ends. The list is never empty, so linking and
  unlinking have no `if node is None` special cases.
- **The node stores its key.** On eviction you start from the node at the back
  and must delete it from the dict, which needs the key.

`get()` takes the lock too, because a read moves the entry to the front.
`on_evict` callbacks run after the lock is released, so a callback that calls
back into the cache cannot deadlock it (a test checks this).

## Run the demo

```bash
python -m blocks.lru_cache.demo
```

```text
1. Step by step, capacity 3 (the list runs from most to least recently used)
   put A        [A]
   put B        [B, A]
   put C        [C, B, A]
   get A  hit   [A, C, B]
   put D        [D, A, C]   evicted B
   get B  miss  [D, A, C]
   get C  hit   [C, D, A]
   put E        [E, C, D]   evicted A

2. Hit rate for 100,000 requests over 10,000 products
   cache size   skewed traffic   uniform traffic
           10           13.2%             0.1%
          100           38.9%             1.0%
        1,000           67.1%             9.8%
        5,000           87.5%            48.6%
```

What to notice:

- `get A` moved A to the front, so when D arrived, B (now at the back) was
  evicted, not A.
- With skewed traffic (product number `r` is requested in proportion to
  `1 / r`, so a few products are hot), a cache holding 1,000 of the 10,000
  products served 67.1% of requests. With uniform traffic, the same cache
  served 9.8%. A cache only pays off when some items are more popular than
  others, which is why real traffic caches well.

## Use it

```python
>>> from blocks.lru_cache import LRUCache
>>> cache = LRUCache(2)
>>> cache.put("home", "<html>home</html>")
>>> cache.put("cart", "<html>cart</html>")
>>> cache.get("home")
'<html>home</html>'
>>> cache.put("offers", "<html>offers</html>")  # full: "cart" was used least recently
>>> cache.keys()
['offers', 'home']
>>> cache.get("cart") is None
True
>>> cache.hits, cache.misses, cache.evictions
(1, 1, 1)

```

## Complexity

| Operation | Time | Notes |
| --- | --- | --- |
| `get` | O(1) | dict lookup plus moving one node |
| `put` | O(1) | at most one eviction |
| `delete` | O(1) | |
| `keys` | O(n) | walks the list |
| Memory | O(capacity) | one dict entry and one node (two pointers) per entry |

## Trade-offs

- **Simple and quick to adapt.** When popularity shifts, new hot items push
  out old ones within a few requests.
- **Scans hurt it.** One big pass over cold data (a nightly report that reads
  every product once) pushes every hot item out. Policies such as LFU (see
  [`lfu_cache`](../lfu_cache/)), 2Q, ARC and W-TinyLFU are designed to resist
  this.
- **Memory per entry.** Two pointers per entry add up for millions of small
  values. Redis avoids the list entirely: it approximates LRU by sampling a
  few keys and evicting the oldest of the sample.
- **One lock for everything.** Under heavy concurrency, split the cache into
  several independent shards by key hash, each with its own lock.
- **Counts entries, not bytes.** Real caches usually cap memory, so a 1 MB
  value should count for more than a 10 byte one.
- **No expiry.** LRU never notices that data went stale. Add a TTL if the
  source data changes.

## How to explain it in an interview

1. "I need get and put in O(1). A dict gives O(1) lookup but no order. A list
   keeps order, but finding an item in it is O(n). So I use both: a dict from
   key to node, and a doubly linked list of nodes ordered by recency."
2. "On get, I find the node through the dict, unlink it and put it at the
   front. On put, if the key is new and the cache is full, I remove the node at
   the back from both the list and the dict, then insert the new node at the
   front."
3. "The list is doubly linked so I can unlink a node in O(1) when all I have
   is the node itself: I need its previous node."
4. "Sentinel head and tail nodes remove the empty-list edge cases, and each
   node stores its key so eviction can delete it from the dict."
5. "In a multithreaded server, even get changes the list, so every operation
   takes the lock."

Follow-up questions to expect:

- *Why not a singly linked list?* Unlinking needs the previous node, and
  finding it would be O(n).
- *What does Python give you?* `functools.lru_cache` for memoising a function,
  and `OrderedDict` with `move_to_end()` and `popitem(last=False)`, which is
  this same structure.
- *How would you make it distributed?* Put the cache in its own tier (for
  example Memcached or Redis) and spread keys over the cache servers with
  [consistent hashing](../consistent_hashing/).

## Files

- `lru_cache.py`: `LRUCache`.
- `test_lru_cache.py`: eviction order, updates, callbacks, a comparison with a slow reference model over 5,000 random operations, and an 8-thread test that checks the list is never corrupted.
- `demo.py`: the demo above.
