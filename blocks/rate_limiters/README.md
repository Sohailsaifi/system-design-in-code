# Rate limiters

A rate limiter caps how many requests a client can make in a period of time,
for example "5 requests per second per user". Requests over the limit are
rejected straight away (in HTTP, with status `429 Too Many Requests`) instead
of reaching the service.

This folder has the five classic algorithms behind one interface. Each one is
thread-safe and reads an injectable clock, so the tests move time by hand
instead of sleeping.

```python
limiter.allow()  # True: go ahead. False: reject this request.
```

## When to use it

- Stop one client from hogging an API: limit per user id, per API key or per IP.
- Slow down brute force: "3 OTP requests per phone number per 10 minutes".
- Stay under a paid partner's quota, such as an SMS or payment gateway API.
- Turn bursty traffic into a steady stream for a worker (the leaky bucket).

## How it works

The limiter sits in front of the service and answers one question per request.

```mermaid
flowchart LR
    C[Client] --> L{"limiter.allow()"}
    L -- "True" --> S[Service]
    L -- "False" --> R["429 Too Many Requests"]
```

The five algorithms differ only in what they remember about the past:

| Algorithm | What it stores | How it treats a burst |
| --- | --- | --- |
| Token bucket | tokens left, time of last refill | lets up to `capacity` through at once |
| Leaky bucket | water level, time of last leak | queues up to `capacity`, releases them at a steady rate |
| Fixed window | current window number, count | up to 2x the limit around a window boundary |
| Sliding log | time of every request in the last window | never more than `limit` in any window |
| Sliding window counter | two counts: this window and the last | close to `limit`, by estimation |

**Token bucket.** Picture a bucket that holds `capacity` tokens and gains
`refill_rate` tokens per second. Each request takes a token; no token, no
entry. There is no timer: on every request the code works out how many tokens
dripped in since the last one (`elapsed * refill_rate`), so it stores just two
numbers.

```mermaid
flowchart TD
    A[Request arrives] --> B["Add elapsed * refill_rate tokens, up to capacity"]
    B --> C{"At least 1 token?"}
    C -- yes --> D["Take 1 token and allow"]
    C -- no --> E[Reject]
```

**Leaky bucket.** The mirror image: each request pours one unit of water into a
bucket that drains at `leak_rate`. If the water would overflow, reject. Read as
a meter it admits exactly what a token bucket of the same size admits (a test
checks this). Read as a queue it does something extra: admitted requests leave
at a steady `leak_rate`. `admit()` returns how long each request waits.

**Fixed window.** Cut time into windows (`[0, 1)`, `[1, 2)`, ...) and keep one
counter per window. Simple, but a client can spend a whole window's limit at
the end of one window and another at the start of the next.

**Sliding log.** Keep the timestamp of every admitted request from the last
`window` seconds. Allow a new one if fewer than `limit` are still inside. Exact,
but it stores up to `limit` timestamps per client.

**Sliding window counter.** Keep only the count for this window and the
previous one, and assume the previous window's requests were spread evenly. If
you are 30% into the current window, 70% of the previous window still
overlaps the last second, so `estimate = previous * 0.7 + current`.

`KeyedLimiter` wraps any of them to keep one limiter per key (user, API key,
IP address).

## Run the demo

```bash
python -m blocks.rate_limiters.demo
```

The demo sends the same traffic to all five limiters, each set to 5 requests
per second, using a fake clock so the output is the same on every run:

```text
Five rate limiters, each set to 5 requests per second.
# = allowed, . = rejected

1. A burst: 10 requests at the same moment (t = 0.0)
  token bucket            #####.....                         5 of 10 allowed
  leaky bucket            #####.....                         5 of 10 allowed
  fixed window            #####.....                         5 of 10 allowed
  sliding log             #####.....                         5 of 10 allowed
  sliding window counter  #####.....                         5 of 10 allowed

2. The window edge: 5 requests at t = 0.9, then 5 more at t = 1.1
  token bucket            ##### #....                        6 of 10 allowed
  leaky bucket            ##### #....                        6 of 10 allowed
  fixed window            ##### #####                       10 of 10 allowed
  sliding log             ##### .....                        5 of 10 allowed
  sliding window counter  ##### .....                        5 of 10 allowed

3. Steady overload: one request every 0.1 s for 3 seconds (one block per second)
  token bucket            #########. #.#.#.#.#. #.#.#.#.#.  19 of 30 allowed
  leaky bucket            #########. #.#.#.#.#. #.#.#.#.#.  19 of 30 allowed
  fixed window            #####..... #####..... #####.....  15 of 30 allowed
  sliding log             #####..... #####..... #####.....  15 of 30 allowed
  sliding window counter  #####..... ..#.#.#.#. #..#.#..#.  13 of 30 allowed

4. The leaky bucket as a queue: the same 10-request burst at t = 0.0
  request  1: admitted, leaves the queue at t = 0.0 s
  request  2: admitted, leaves the queue at t = 0.2 s
  request  3: admitted, leaves the queue at t = 0.4 s
  request  4: admitted, leaves the queue at t = 0.6 s
  request  5: admitted, leaves the queue at t = 0.8 s
  request  6: rejected, the bucket is full
  request  7: rejected, the bucket is full
  request  8: rejected, the bucket is full
  request  9: rejected, the bucket is full
  request 10: rejected, the bucket is full
```

What to notice:

- **Scenario 2 is the fixed window's weak spot.** It let 10 requests through
  in 0.2 seconds, twice the limit, because t = 0.9 and t = 1.1 fall in
  different windows. The sliding log and the sliding window counter allowed 5.
  The buckets allowed 6: the 5 saved-up tokens, plus 1 that refilled during the
  0.2 second gap.
- **Scenario 3 shows the burst allowance.** The buckets let 9 through in the
  first second (the 5 saved-up tokens plus refills), then settle at exactly
  one request every 0.2 seconds.
- **The sliding window counter is an estimate.** In scenario 3 it allowed 13,
  fewer than the sliding log's exact 15. It assumed the previous second's 5
  requests were spread evenly, but they all came in that second's first half,
  so it counted more of them as "still in the window" than really were.
- **Scenario 4 is the leaky bucket's real job.** Five requests arrived at the
  same moment and leave 0.2 seconds apart: a steady 5 per second for whatever
  worker drains the queue.

## Use it

```python
>>> from blocks.rate_limiters import KeyedLimiter, LeakyBucket, SlidingLog, TokenBucket
>>> now = 0.0
>>> bucket = TokenBucket(capacity=3, refill_rate=1, clock=lambda: now)
>>> [bucket.allow() for _ in range(4)]
[True, True, True, False]
>>> now = 2.0  # two seconds later, two tokens have dripped back in
>>> [bucket.allow() for _ in range(3)]
[True, True, False]

>>> otp = KeyedLimiter(lambda: SlidingLog(limit=3, window=600, clock=lambda: now))
>>> [otp.allow("98xxxxxx01") for _ in range(4)]
[True, True, True, False]
>>> otp.allow("98xxxxxx02")  # every phone number has its own limit
True

>>> queue = LeakyBucket(capacity=2, leak_rate=4, clock=lambda: now)
>>> queue.admit(), queue.admit(), queue.admit()  # seconds each request waits
(0.0, 0.25, None)

```

Leave out `clock` to use the real `time.monotonic`.

## Complexity

| Algorithm | Time per request | Memory per client |
| --- | --- | --- |
| Token bucket | O(1) | O(1): two numbers |
| Leaky bucket | O(1) | O(1): two numbers |
| Fixed window | O(1) | O(1): two numbers |
| Sliding log | O(1) amortised (each timestamp is removed once) | O(limit) |
| Sliding window counter | O(1) | O(1): three numbers |

## Trade-offs

- **Token bucket**: two knobs (burst size and steady rate) and short bursts are
  allowed, which suits user-facing APIs where a page load fires a few calls at
  once. The cost: a client can always spend a full bucket in one go.
- **Leaky bucket**: protects a fragile worker with a steady pace, but in queue
  form a burst becomes waiting time, and a full queue rejects even well-behaved
  clients until it drains.
- **Fixed window**: the cheapest to run in a shared store (one counter that
  expires with the window), but up to 2x the limit at boundaries, and every
  client's counter resets at the same moment.
- **Sliding log**: exact, but memory grows with the limit. "10,000 requests per
  hour" means storing up to 10,000 timestamps per client.
- **Sliding window counter**: O(1) memory and no 2x edge burst, but it is an
  estimate. Scenario 3 shows it rejecting requests that were within the limit.
- **Many servers**: these limiters count one process's traffic. With several
  API servers, keep the counters in a shared store such as Redis and update
  them atomically (for example in a Lua script), or two servers can both hand
  out the last token. Splitting the limit evenly (`limit / servers`) avoids the
  shared store but is wrong whenever load is uneven.
- **When the shared store is down**: fail open (allow everything) to keep the
  product working, or fail closed for limits that guard money or security,
  such as OTP attempts.

## How to explain it in an interview

1. "The limiter sits in front of the service, usually in the API gateway. For
   each request it allows or rejects, and a rejection is a 429 with a
   `Retry-After` header so the client knows when to come back."
2. "I key it by user id or API key, and by IP address for anonymous traffic."
3. "I'd start with a token bucket: two numbers per user, the tokens left and
   the last refill time. On each request I add `elapsed * rate` tokens, capped
   at the bucket size, then take one if I can. No background timers."
4. "If the product needs hard per-window limits, the sliding window counter is
   a cheap approximation and the sliding log is exact but costs memory."
5. "With many gateway servers, the counts live in Redis, read and updated in
   one atomic step so two servers can't both spend the last token."

Follow-up questions to expect:

- *What is wrong with a fixed window?* It allows 2x the limit around a
  boundary. Scenario 2 in the demo shows 10 requests passing in 0.2 seconds.
- *Token bucket or leaky bucket?* Token bucket when short bursts are fine and
  you want them served right away. Leaky bucket when the thing behind it needs
  a steady pace.
- *Where does the limiter live?* In the gateway for coarse limits, or inside a
  service for limits that need business context (for example per merchant).

## Files

- `rate_limiters.py`: the five limiters, the shared `RateLimiter` interface and `KeyedLimiter`.
- `test_rate_limiters.py`: behaviour tests for each algorithm, boundary cases, a clock that jumps backwards, and a 16-thread contention test.
- `demo.py`: the demo above.
