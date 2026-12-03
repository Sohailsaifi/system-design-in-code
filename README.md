# system-design-in-code

[![tests](https://github.com/Sohailsaifi/system-design-in-code/actions/workflows/ci.yml/badge.svg)](https://github.com/Sohailsaifi/system-design-in-code/actions/workflows/ci.yml)

System design interviews are full of building blocks that people describe
but have never built: "use a token bucket", "put a Bloom filter in front",
"consistent hashing handles that". This repo builds each one in small,
readable, tested Python, with a demo that shows how it behaves. Read a block
in one sitting, run it, and you will be able to explain it, trade-offs
included.

- **14 building blocks**, each in its own folder.
- **Standard library only.** Python 3.11 or newer, nothing to install to run
  the code.
- **Real output.** Every demo is deterministic (fake clocks, fixed random
  seeds), so what you see in a README is exactly what you get when you run it.
- **Tested.** Edge cases, and concurrency tests for everything meant to be
  shared between threads. The code examples in the READMEs run as tests too.

## The building blocks

| # | Block | What is inside | What the demo shows |
| --- | --- | --- | --- |
| 1 | [Rate limiters](blocks/rate_limiters/) | token bucket, leaky bucket, fixed window, sliding log, sliding window counter | a fixed window letting 10 requests through in 0.2 s under a limit of 5 per second |
| 2 | [Consistent hashing](blocks/consistent_hashing/) | hash ring, virtual nodes, weights, replicas | adding a fifth server moving 18.5% of keys, against 79.3% with `hash % N` |
| 3 | [LRU cache](blocks/lru_cache/) | dict plus doubly linked list, O(1) | a cache holding 1,000 of 10,000 products serving 67.1% of skewed traffic |
| 4 | [LFU cache](blocks/lfu_cache/) | frequency buckets, O(1) | LFU beating LRU on one-off scans (69.2% against 42.4%) and losing when popularity shifts |
| 5 | [Bloom filter](blocks/bloom_filter/) | sizing from n and p, double hashing | a filter built for 1% false positives measuring 0.96% on 100,000 names |
| 6 | [Count-min sketch](blocks/count_min_sketch/) | the sketch, merging, top-K heavy hitters | the exact top 10 of 300,000 searches from 6,800 counters |
| 7 | [Snowflake IDs](blocks/snowflake_ids/) | 64-bit time-ordered IDs, clock rollback handling | a burst of 10,000 IDs spanning 3 milliseconds, and a 2 second rollback refused |
| 8 | [Circuit breaker](blocks/circuit_breaker/) | closed, open and half-open states | 5 calls reaching a dead payment gateway instead of 13 |
| 9 | [Retry with backoff](blocks/retry_backoff/) | exponential backoff, full and equal jitter | 100 clients through in 202 ms with full jitter, 4,550 ms with none |
| 10 | [URL shortener](blocks/url_shortener/) | base62, block counters, custom aliases | 3 app servers making 7,500 codes with no collisions and 9 trips to the ticket server |
| 11 | [Pub/sub](blocks/pub_sub/) | topics, acks, redelivery, dead letters | a crashed consumer's messages redelivered, and the duplicates skipped |
| 12 | [Key-value store with a WAL](blocks/kv_store_wal/) | write-ahead log, checksums, snapshots | a killed process losing none of its 200 writes, and a torn write cut off cleanly |
| 13 | [Geohash](blocks/geohash/) | encode, decode, neighbours, nearby search | drivers within 1 km found with 142 distance checks instead of 5,000 |
| 14 | [Load balancer](blocks/load_balancer/) | round robin, weighted round robin, least connections, power of two choices | least connections stampeding on stale data (p99 694 ms) while two random choices stays at 153 ms |

## Run it

```bash
git clone https://github.com/Sohailsaifi/system-design-in-code.git
cd system-design-in-code
python -m blocks.rate_limiters.demo
```

Every block runs the same way, from the repo root:
`python -m blocks.<folder name>.demo`, for example
`python -m blocks.geohash.demo`.

To run the tests:

```bash
python -m venv .venv
source .venv/bin/activate        # on Windows: .venv\Scripts\activate
pip install -e ".[dev]"          # or simply: pip install pytest
pytest -q
```

## How each block is organised

```text
blocks/<block>/
  __init__.py          the public names
  <implementation>.py  the code: typed, with docstrings that explain why
  test_<...>.py        pytest tests
  demo.py              a short simulation or benchmark that prints what happens
  README.md            the explanation
```

Each block README follows the same plan: what it is and when to use it, how it
works (with a Mermaid diagram), the demo's real output and what to notice in
it, a short usage example, complexity, trade-offs, and a script for
explaining it in an interview, with the follow-up questions to expect.

## A suggested order

If you are preparing for interviews, this order builds each idea on the last:

1. **Caching**: [LRU](blocks/lru_cache/), then [LFU](blocks/lfu_cache/).
2. **Protecting services**: [rate limiters](blocks/rate_limiters/),
   [retry with backoff](blocks/retry_backoff/),
   [circuit breaker](blocks/circuit_breaker/),
   [load balancer](blocks/load_balancer/).
3. **Spreading data and naming things**:
   [consistent hashing](blocks/consistent_hashing/),
   [Snowflake IDs](blocks/snowflake_ids/),
   [URL shortener](blocks/url_shortener/).
4. **Counting with less memory**: [Bloom filter](blocks/bloom_filter/),
   [count-min sketch](blocks/count_min_sketch/).
5. **Not losing data**: [key-value store with a WAL](blocks/kv_store_wal/),
   [pub/sub](blocks/pub_sub/).
6. **Location**: [geohash](blocks/geohash/).

## Design choices

- **Injectable clocks.** Anything that depends on time takes a `clock`
  argument (and a `sleep` where it waits), so tests and demos control time
  exactly instead of sleeping.
- **Thread-safe where it matters.** Rate limiters, caches, ID generators,
  breakers, brokers and stores are meant to be shared by request threads, so
  each one has a lock and a test that hammers it from several threads.
- **Readable over clever.** Short functions, plain data structures, and
  comments only where they explain a decision.
- **Honest numbers.** Every measured result in these READMEs (hit rates,
  error rates, latencies, counts) was printed by a demo. If you change a demo,
  paste its new output.

## Contributing

Fixes, clearer explanations and new blocks are welcome.

- For a new block, open an issue first so we can agree on its scope.
- Standard library only, Python 3.11 or newer.
- Follow the block layout above, with type hints and docstrings that explain
  why, not just what.
- Test edge cases, and concurrency if the block is meant to be shared between
  threads.
- Keep the demo deterministic (a fake clock, a fixed seed) and paste its real
  output into the README. Never write a number the demo did not print.
- Before opening a pull request, run `pytest -q` and the demo you changed.

## License

[MIT](LICENSE).
