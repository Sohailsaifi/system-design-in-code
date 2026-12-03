# Count-min sketch

"What are the top 10 searches right now?" Counting every query exactly needs
one counter per distinct query, and a busy search box sees millions of them.
A count-min sketch counts a stream in a fixed, small table of counters. Its
estimates can be a little too high, never too low, and the error has a bound
you choose.

This folder has the sketch and a `TopK` tracker that uses it to find heavy
hitters: the items that make up a big share of the stream.

## When to use it

- Top-K questions over huge streams: trending searches or hashtags, most
  ordered dishes, most viewed products.
- Spotting heavy users: which IP addresses or API keys send the most requests
  (for abuse detection or rate limiting).
- Counting across many servers: sketches of the same shape add up cell by
  cell, so each server counts its own traffic and a collector merges them.
- Not for exact counts (billing, payments) or for rare items, whose counts it
  can overstate many times over.

## How it works

The sketch is a table with `depth` rows and `width` counters per row, all
starting at 0. Each row has its own hash function (here, `blake2b` with a
different salt per row).

- **Add an item**: in every row, hash the item to pick one column, and add 1
  to that counter.
- **Estimate an item**: read the same counter in every row and take the
  smallest.

```mermaid
flowchart LR
    I["add('q00042')"] --> R0["row 0: counter at h0(item) += 1"]
    I --> R1["row 1: counter at h1(item) += 1"]
    I --> R2["row 2: counter at h2(item) += 1"]
    R0 --> M["estimate = smallest of those counters"]
    R1 --> M
    R2 --> M
```

Why the minimum? Other items that land on the same counter can only add to
it, so every counter is at least the true count. The row with the fewest
collisions gives the smallest, most accurate number.

**Sizing.** Pick an error `epsilon` (as a fraction of the stream length `N`)
and a failure chance `delta`:

```text
width = ceil(e / epsilon)        depth = ceil(ln(1 / delta))
```

Then an estimate is at most `epsilon * N` too high, with probability at least
`1 - delta`. Width controls how big the error can be, depth how often you
exceed it. Neither depends on how many distinct items show up.

**Top K.** The sketch can tell you an item's count, but it cannot list items.
`TopK` keeps a small dict of the best `k` candidates. Each new arrival is
added to the sketch; if its estimate beats the weakest candidate, it takes
that candidate's place.

## Run the demo

```bash
python -m blocks.count_min_sketch.demo
```

```text
1. 300,000 searches, drawn from 50,000 possible queries
   sketch: 5 rows x 1,360 counters = 6,800 counters, fixed however many queries show up
   exact counting: one dict entry per distinct query = 34,410 entries, and growing

2. Top 10 from the sketch, next to the truth
   query    sketch says   true count   too high by
   q00001        26,598       26,528            70
   q00002        13,169       13,105            64
   q00003         8,773        8,719            54
   q00004         6,612        6,579            33
   q00005         5,244        5,197            47
   q00006         4,405        4,370            35
   q00007         3,911        3,822            89
   q00008         3,334        3,269            65
   q00009         3,034        2,943            91
   q00010         2,725        2,660            65
   same 10 queries in the same order as the truth: yes

3. Error over all 34,410 distinct queries
   estimates below the true count: 0
   average too high by: 61.8, worst: 243
   the guarantee: at most epsilon x N = 600 too high for 99% of queries; here 100.0% were

4. The same error is small for popular queries and huge for rare ones
   q00001: sketch 26,598, true 26,528
   q00500: sketch     93, true     53
   q40000: sketch     34, true      2
```

What to notice:

- **Fixed memory.** The sketch used 6,800 counters (`epsilon = 0.002`,
  `delta = 0.01`). Exact counting needed 34,410 dict entries, each holding the
  query text too, and that number keeps growing with every new query.
- **The top 10 came out right**, in the right order, even though every
  estimate was a little high (by 33 to 91).
- **Never too low.** Not one of 34,410 estimates was below the true count. The
  worst overestimate was 243, well inside the guaranteed 600.
- **Error is absolute, not relative.** Being 70 too high on 26,528 searches is
  nothing. Being 32 too high on a query searched twice is 17 times the truth.
  That is why the sketch is for heavy hitters, not for the long tail.

## Use it

```python
>>> from blocks.count_min_sketch import CountMinSketch, TopK
>>> sketch = CountMinSketch.from_error(epsilon=0.01, delta=0.01)
>>> sketch.width, sketch.depth
(272, 5)
>>> orders = ["biryani"] * 5 + ["dosa"] * 3 + ["poha"]
>>> for dish in orders:
...     _ = sketch.add(dish)
>>> sketch.estimate("biryani"), sketch.estimate("dosa"), sketch.estimate("poha")
(5, 3, 1)

>>> top = TopK(2, CountMinSketch(width=100, depth=4))
>>> for dish in orders:
...     top.add(dish)
>>> top.top()
[('biryani', 5), ('dosa', 3)]

```

## Complexity

| Operation | Time | Notes |
| --- | --- | --- |
| `add` | O(depth) | one hash and one increment per row |
| `estimate` | O(depth) | one hash and one read per row |
| `TopK.add` | O(depth + k) | the `k` part is the scan for the weakest candidate |
| `merge` | O(width * depth) | add the tables cell by cell |
| Memory | O(width * depth) = O((1 / epsilon) * log(1 / delta)) | independent of the number of distinct items |

## Trade-offs

- **Only overestimates.** Good for "is this item big?", bad for "is this item
  small?". Section 4 of the demo shows a query searched twice estimated at 34.
- **Cannot list items.** Pair it with a candidate list such as `TopK`.
- **Counts never expire.** For "trending in the last hour", keep one sketch per
  minute and add up the last 60 (they merge), or decay old counts.
- **No deletes in this version.** Subtracting is possible in theory, but then
  the "never too low" guarantee breaks if counts go below zero.
- **Conservative update** is a common tweak: on add, raise only the counters
  that are at the current minimum. Estimates get closer to the truth, but
  sketches built this way no longer merge exactly.
- **Alternatives**: Misra-Gries and Space-Saving find heavy hitters with a
  fixed number of counters, one per tracked item, and deterministic error
  bounds. HyperLogLog answers a different question: how many distinct items
  there are.

## How to explain it in an interview

1. "To find the top K searches over a huge stream, I can't keep a counter per
   query. A count-min sketch is a small 2D array: d rows of w counters, one
   hash function per row."
2. "To count a query I increment one counter per row. To estimate, I take the
   minimum of those d counters. Collisions only add, so the estimate is never
   too low, and the minimum picks the least collided row."
3. "With w = e / epsilon and d = ln(1 / delta), the error is at most
   epsilon * N with probability 1 - delta, and the memory doesn't depend on how
   many distinct queries there are."
4. "Next to it I keep a heap or small map of the current top K candidates and
   update it on each arrival."
5. "At scale, each server keeps its own sketch per time window; an aggregator
   merges them by adding cell by cell, and the top K is served from a cache."

Follow-up questions to expect:

- *Why take the minimum and not the average?* Every counter overestimates, so
  the smallest is closest to the truth. An average would include the worst
  collisions.
- *What do width and depth each control?* Width sets how big the error can be;
  depth sets how often an estimate goes past that bound.
- *Exact top K instead?* Count exactly per time window and aggregate in a
  batch job, at much higher cost. In the demo the approximate top 10 matched
  the exact one, which is why a sketch is often good enough for a trending
  list.

## Files

- `count_min_sketch.py`: `CountMinSketch` and `TopK`.
- `test_count_min_sketch.py`: sizing, never underestimating, the error bound, merging, top-K correctness and an 8-thread counting test.
- `demo.py`: the demo above.
