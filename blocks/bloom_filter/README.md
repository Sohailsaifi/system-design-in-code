# Bloom filter

A Bloom filter is a set that can answer only two things: "definitely not in
the set" or "probably in the set". In exchange for that small doubt, it is
tiny. In the demo, a filter for 10,000 usernames takes 11,982 bytes, while the
names themselves take 100,000 bytes, and it would take the same 11,982 bytes
if every name were 100 characters long.

It never gives a false negative: if it says "not there", the item was never
added. It sometimes gives a false positive, at a rate you choose up front.

## When to use it

- **Skip expensive lookups that would find nothing.** "Is this username
  taken?" Ask the filter first; only a "probably" needs the database.
- **Storage engines.** Databases built on LSM trees (Cassandra, RocksDB,
  LevelDB) keep a Bloom filter per data file, so a read can skip every file
  that cannot contain the key.
- **"Have we seen this before?" at scale**: URLs a crawler already fetched,
  posts a user was already shown, or objects a cache should store only on
  their second request.
- Not when a false positive is unacceptable on its own, or when you need to
  delete items or list them.

## How it works

The filter is an array of `m` bits, all 0 at the start, and `k` hash
functions.

- **Add**: hash the item `k` ways to get `k` positions, and set those bits to 1.
- **Check**: compute the same `k` positions. If any bit is 0, the item was
  never added. If all are 1, it probably was, though other items may have set
  those bits.

```mermaid
flowchart TD
    Q["Is 'chai_lover' taken?"] --> P["Hash it to k positions"]
    P --> C{"All k bits are 1?"}
    C -- "no" --> N["Definitely not taken: no database call"]
    C -- "yes" --> M["Probably taken"]
    M --> DB[("Ask the database to be sure")]
```

**Sizing.** For `n` items and a false positive rate `p`, the best choices are:

```text
m = -n * ln(p) / (ln 2)^2      bits
k = (m / n) * ln 2             hash functions
```

Notice that `m / n`, the bits per item, depends only on `p`. The size of the
items does not matter at all. The demo's table shows each 10x lower false
positive rate costing about 4.8 more bits per item.

**Hashing.** Computing `k` separate hashes is slow. The code computes one
128-bit `blake2b` hash, splits it into two numbers `h1` and `h2`, and uses
`h1 + i * h2` for `i = 0` to `k - 1`. Kirsch and Mitzenmacher showed that this
"double hashing" works as well as `k` independent hash functions for a Bloom
filter.

**Threads.** Setting a bit is a read followed by a write of one byte, so two
threads setting bits in the same byte could lose one, which would cause a
false negative. `add()` takes a lock. Checks need no lock.

## Run the demo

```bash
python -m blocks.bloom_filter.demo
```

```text
1. How big? A filter for 10,000 items
   target rate        bits      bytes   bits per item   hash functions
        10.00%      47,926      5,991             4.8                3
         1.00%      95,851     11,982             9.6                7
         0.10%     143,776     17,972            14.4               10
         0.01%     191,702     23,963            19.2               13

2. Add 10,000 usernames to the 1% filter (11,982 bytes; the names alone are 100,000 bytes)
   added names it finds:          10,000 of 10,000 (no false negatives)
   never-added names it 'finds':  963 of 100,000 = 0.96%
   the formula predicted:         1.00%
   bits set to 1:                 51.9%

3. Keep adding past the 10,000 it was sized for
   names added   bits set   false positives   formula
         5,000      30.6%             0.03%     0.03%
        10,000      51.9%             0.96%     1.00%
        20,000      76.6%            15.58%    15.75%
        40,000      94.6%            67.91%    67.87%
        80,000      99.7%            97.95%    97.99%
```

What to notice:

- **The real rate matches the math.** Against 100,000 names that were never
  added, the 1% filter was wrong 0.96% of the time. The formula said 1.00%.
- **A well-sized filter is about half ones.** At its design size, 51.9% of the
  bits were set. That is no accident: the formula for `k` is the one that
  leaves about half the bits set, where each bit tells you the most.
- **Overfilling ruins it fast.** At twice the planned items, false positives
  jumped from 0.96% to 15.58%. At 8 times, the filter says "probably" to
  97.95% of names and is useless. Size for the number of items you will really
  have.

## Use it

```python
>>> from blocks.bloom_filter import BloomFilter
>>> taken = BloomFilter(expected_items=1_000, false_positive_rate=0.01)
>>> taken.num_bits, taken.num_hashes
(9586, 7)
>>> taken.add("chai_lover")
>>> "chai_lover" in taken
True
>>> "samosa_fan" in taken
False

```

## Complexity

With `k` hash functions and `m` bits for `n` items at false positive rate `p`:

| Operation | Time | Notes |
| --- | --- | --- |
| `add` | O(k) | one hash, then `k` bit writes |
| `in` | O(k) | stops at the first 0 bit |
| Memory | `m = 1.44 * n * log2(1 / p)` bits | about 9.6 bits per item at 1%, whatever the item size |

## Trade-offs

- **No delete.** Clearing a bit might also "remove" other items that share it,
  which would create false negatives. A counting Bloom filter (small counters
  instead of bits) or a cuckoo filter supports deletes, at more memory.
- **You must know `n` up front.** Section 3 of the demo shows what happens when
  you guess too low. Scalable Bloom filters add a new, bigger filter when the
  current one fills up.
- **You cannot list what is inside.** It stores bits, not items.
- **Merging is cheap.** Two filters with the same `m`, `k` and hashing combine
  with a bitwise OR, so servers can build filters separately and merge them.
- **The answer "probably" must be safe.** Use the filter to skip work, never as
  the final word on something like "this payment was already made".

## How to explain it in an interview

1. "A Bloom filter is a bit array plus k hash functions. To add an item I set
   its k bits; to check one I test them. Any 0 means definitely not there; all
   1s means probably there."
2. "It never has false negatives. False positives happen when other items set
   all of an item's bits, and I control the rate with the size."
3. "For n items at false positive rate p, I need about `1.44 * log2(1/p)` bits
   per item, so roughly 10 bits per item for 1%, and k is about 7."
4. "I'd put it in front of the database for 'does this exist?' checks: a 'no'
   saves a query, and a 'maybe' just does the query we would have done
   anyway."
5. "It cannot delete or list items, and overfilling it raises the false
   positive rate sharply, so I size it for the real item count."

Follow-up questions to expect:

- *How do you delete?* You can't with plain bits. Use a counting Bloom filter
  or a cuckoo filter.
- *How many hash functions do you really compute?* One. Double hashing derives
  all k positions from two halves of a single hash.
- *Bloom filter or a hash set?* A set is exact but stores the items. The
  filter stores about 10 bits per item at 1%, however long the items are.

## Files

- `bloom_filter.py`: `BloomFilter` and the sizing formulas.
- `test_bloom_filter.py`: sizing, no false negatives, the measured false positive rate, overfilling, bytes versus strings, and an 8-thread add test.
- `demo.py`: the demo above.
