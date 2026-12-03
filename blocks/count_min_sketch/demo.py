"""Find the most searched queries in a stream, using a count-min sketch.

    python -m blocks.count_min_sketch.demo

The stream comes from a fixed random seed, so the output is the same on every
run. Each query is named by its true popularity rank (q00001 is the most
popular), so you can check the sketch's answers at a glance.
"""

import random
from collections import Counter

from blocks.count_min_sketch import CountMinSketch, TopK

SEARCHES = 300_000
POSSIBLE_QUERIES = 50_000


def search_stream() -> list[str]:
    """Query number r is searched in proportion to 1 / r (a Zipf distribution)."""
    rng = random.Random(5)
    names = [f"q{rank:05d}" for rank in range(1, POSSIBLE_QUERIES + 1)]
    weights = [1 / rank for rank in range(1, POSSIBLE_QUERIES + 1)]
    return rng.choices(names, weights=weights, k=SEARCHES)


def main() -> None:
    stream = search_stream()
    sketch = CountMinSketch.from_error(epsilon=0.002, delta=0.01)
    top = TopK(10, sketch)
    for query in stream:
        top.add(query)
    exact = Counter(stream)  # the expensive way, only to check the sketch

    print(f"1. {SEARCHES:,} searches, drawn from {POSSIBLE_QUERIES:,} possible queries")
    print(f"   sketch: {sketch.depth} rows x {sketch.width:,} counters = {sketch.depth * sketch.width:,}"
          " counters, fixed however many queries show up")
    print(f"   exact counting: one dict entry per distinct query = {len(exact):,} entries, and growing")
    print()

    print("2. Top 10 from the sketch, next to the truth")
    print("   query    sketch says   true count   too high by")
    for query, estimate in top.top():
        print(f"   {query}   {estimate:>11,}   {exact[query]:>10,}   {estimate - exact[query]:>11,}")
    sketch_top = [query for query, _ in top.top()]
    true_top = [query for query, _ in exact.most_common(10)]
    print(f"   same 10 queries in the same order as the truth: {'yes' if sketch_top == true_top else 'no'}")
    print()

    errors = [sketch.estimate(query) - count for query, count in exact.items()]
    bound = sketch.error_bound()
    within = sum(error <= bound for error in errors) / len(errors)
    print(f"3. Error over all {len(exact):,} distinct queries")
    print(f"   estimates below the true count: {sum(error < 0 for error in errors)}")
    print(f"   average too high by: {sum(errors) / len(errors):.1f}, worst: {max(errors):,}")
    print(f"   the guarantee: at most epsilon x N = {bound:.0f} too high for 99% of queries;"
          f" here {within:.1%} were")
    print()

    print("4. The same error is small for popular queries and huge for rare ones")
    for query in ("q00001", "q00500", "q40000"):
        print(f"   {query}: sketch {sketch.estimate(query):>6,}, true {exact[query]:>6,}")


if __name__ == "__main__":
    main()
