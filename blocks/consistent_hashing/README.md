# Consistent hashing

You have 4 cache servers and millions of keys. Which server holds `user:42`?
The obvious answer, `hash(key) % 4`, works until you add a fifth server: now
it is `hash(key) % 5`, and almost every key maps somewhere new. For a cache,
that means almost every lookup misses at once and the database takes the full
load.

Consistent hashing fixes this. When a server joins or leaves, only the keys
next to it on the ring move. This folder has a hash ring with virtual nodes,
weights for bigger servers, and replica placement.

## When to use it

- Spreading keys over cache servers (a Memcached or Redis cluster without a
  central directory).
- Partitioning data across database or storage nodes, where moving data is
  expensive.
- Sticky routing: sending the same user or session to the same backend.
- Any time the set of servers changes while keys must keep a stable home.

## How it works

Imagine the hash values `0` to `2^64 - 1` bent into a circle. Hash each server
name onto the circle, and hash each key onto the same circle. A key belongs to
the first server you meet walking clockwise from it.

```mermaid
flowchart LR
    A0(("cache-a #0")) --> C1(("cache-c #1")) --> B0(("cache-b #0")) --> A1(("cache-a #1")) --> C0(("cache-c #0")) --> B1(("cache-b #1"))
    B1 -- "wraps around" --> A0
    K1["key 1"] -. "first point clockwise" .-> B0
    K2["key 2"] -. "first point clockwise" .-> C0
```

When `cache-d` joins, it lands between two points and takes over only the keys
in that arc. Everything else stays where it was. When a server leaves, its
keys go to the next point clockwise.

**Virtual nodes.** With one point per server, the arcs have random lengths and
one server can end up owning most of the circle (the demo shows one server
with 6,750 of 10,000 keys). So each server is placed many times, as
`cache-a#0`, `cache-a#1`, and so on. Many small arcs average out, and when a
server leaves, its keys spread across all the others instead of piling onto
one neighbour.

**The code.** The ring is a sorted list of points plus a dict from point to
server. A lookup hashes the key and binary searches the list (`bisect`) for the
first point at or after it, wrapping to the start past the end. Lookups never
lock: a membership change builds a new list and swaps it in with one
assignment, so readers always see a complete ring.

**Weights and replicas.** `add_node("big-box", weight=2)` gives a server twice
the points and so about twice the keys. `get_nodes(key, 3)` keeps walking
clockwise until it has found 3 different servers: that is where the key's
replicas live.

**A stable hash.** Python's `hash()` of a string changes every time Python
starts (hash randomisation), so two servers would disagree about where keys
live. The ring uses `blake2b` from `hashlib`, which is the same everywhere.

## Run the demo

```bash
python -m blocks.consistent_hashing.demo
```

```text
1. Balance: 4 servers, 10,000 keys. Keys per server:
   virtual nodes  cache-a  cache-b  cache-c  cache-d  busiest / quietest
               1    2,014      378      858    6,750   17.86
              10    3,804    1,491    2,676    2,029    2.55
             100    2,171    2,449    2,297    3,083    1.42
           1,000    2,502    2,579    2,473    2,446    1.05

2. Add a fifth server, cache-e
   hash ring: 1,853 of 10,000 keys moved (18.5%), 1,853 of them to cache-e
   hash % N:  7,926 of 10,000 keys moved (79.3%)

3. Remove cache-b (it crashed)
   hash ring: 2,449 keys moved, 2,449 of them from cache-b (which owned 2,449)
              new homes: cache-a 842, cache-c 845, cache-d 762
   hash % N:  7,501 keys moved

4. Three replicas per key: get_nodes(key, 3) walks clockwise, skipping repeats
   user:0 -> cache-a, cache-b, cache-d
   user:1 -> cache-b, cache-c, cache-d
   user:2 -> cache-b, cache-a, cache-c
   user:3 -> cache-c, cache-b, cache-a
   user:4 -> cache-d, cache-c, cache-a
```

What to notice:

- **Virtual nodes matter.** With 1 point per server, the busiest server had
  17.86 times the keys of the quietest. With 1,000 points, 1.05 times.
  100 points still left a 1.42x gap in this run: more points give a smoother
  spread, at the cost of a bigger ring to store and search.
- **Adding a server moved 18.5% of the keys, all of them to the new server.**
  The ideal is 1/5 = 20%. With `hash % N`, 79.3% moved.
- **Removing a server moved only the keys it owned**, and they spread over the
  three survivors in similar amounts instead of doubling one neighbour's load.

## Use it

```python
>>> from blocks.consistent_hashing import HashRing
>>> ring = HashRing(["cache-a", "cache-b", "cache-c"])
>>> ring.get_node("user:42")
'cache-b'
>>> ring.get_nodes("user:42", 2)  # the owner, then the next distinct server
['cache-b', 'cache-c']
>>> ring.add_node("cache-d", weight=2)  # a bigger box gets a bigger share
>>> ring.get_node("user:42")  # this key was not in cache-d's arcs, so it stayed
'cache-b'
>>> ring.nodes
['cache-a', 'cache-b', 'cache-c', 'cache-d']

```

## Complexity

With `N` servers and `V` virtual nodes each, the ring has `N * V` points.

| Operation | Time | Notes |
| --- | --- | --- |
| `get_node` | O(log(N * V)) | one hash and one binary search |
| `get_nodes(key, r)` | O(log(N * V) + steps) | walks until it finds `r` distinct servers |
| `add_node`, `remove_node` | O(N * V * log(N * V)) | rebuilds and re-sorts the point list; membership changes are rare |
| Memory | O(N * V) | one integer and one dict entry per point |

## Trade-offs

- **More virtual nodes, smoother spread, more memory.** The demo shows the
  spread tightening from 17.86x to 1.05x as points grow from 1 to 1,000 per
  server.
- **Moving keys is still real work.** Consistent hashing keeps movement small,
  not zero. For a cache, moved keys are misses; for a database, they are data
  that must be copied before the new node can serve it.
- **Hot keys are not solved.** If one key gets a huge share of traffic, its
  server is hot however even the key counts are. You need replication or key
  splitting for that.
- **Everyone must agree on the ring.** Clients or routers need the same server
  list. Systems usually keep it in a coordination service, or gossip it
  between nodes.
- **Alternatives**: rendezvous (highest random weight) hashing gives the same
  "move only what you must" property without a ring, at O(N) per lookup.
  Jump consistent hash needs no memory but only works when servers are
  numbered and leave from the end.

## How to explain it in an interview

1. "With `hash(key) % N`, changing N remaps almost every key. In the demo,
   adding a fifth server moved 79% of keys. For a cache that is a stampede of
   misses on the database."
2. "Consistent hashing puts servers and keys on one ring of hash values. A key
   belongs to the first server clockwise. When a server joins, it only takes
   keys from the arc before it; when one leaves, only its keys move."
3. "With one point per server the arcs are uneven, so each server gets many
   virtual nodes, for example 100 to 1,000. That balances the load and spreads
   a dead server's keys over everyone instead of one neighbour."
4. "Lookup is a binary search over the sorted points: O(log n)."
5. "For replication, I walk clockwise and take the next R distinct servers."

Follow-up questions to expect:

- *How many virtual nodes?* Enough that the spread is acceptable. Measure it,
  as the demo does: 100 points gave a 1.42x gap here, 1,000 gave 1.05x.
- *What about heterogeneous servers?* Give bigger servers more virtual nodes
  (the `weight` argument).
- *How does a client find the ring?* The server list lives in a coordination
  service or is gossiped. Every client builds the same ring from it, because
  the hash function is deterministic.

## Files

- `hash_ring.py`: `HashRing` and the deterministic `stable_hash`.
- `test_hash_ring.py`: placement rules, the "only move what you must" properties, balance, weights, replicas, and lookups racing with membership changes.
- `demo.py`: the demo above.
