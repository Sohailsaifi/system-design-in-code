# Retry with exponential backoff and jitter

Networks drop packets, servers restart, and a busy service sometimes answers
"try again later". Retrying is the obvious fix, but how you retry decides
whether you help or make things worse. Retry instantly, and a struggling
service gets hit even harder. Retry on a fixed schedule, and every client that
failed together retries together, again and again.

Exponential backoff waits longer after each failure. Jitter adds randomness so
that clients spread out instead of moving in lockstep. This folder has both,
plus a `retry()` helper and a decorator.

## When to use it

- Calls that fail for temporary reasons: timeouts, dropped connections,
  `429 Too Many Requests`, `503 Service Unavailable`.
- Clients reconnecting after an outage, when thousands of them would
  otherwise come back at the same instant.
- Polling a slow job ("is my payment confirmed yet?") without hammering the
  server.
- Not for errors that will never succeed on retry: bad input, a missing
  record, a failed permission check.

## How it works

Retry number `n` (1 for the first retry) gets a ceiling:

```text
ceiling(n) = min(cap, base * 2^(n - 1))       10 ms, 20 ms, 40 ms, 80 ms, ... up to cap
```

The jitter decides the real wait below that ceiling:

| Strategy | Wait before retry `n` | Idea |
| --- | --- | --- |
| No jitter | `ceiling(n)` | predictable, but clients stay in lockstep |
| Full jitter | random between `0` and `ceiling(n)` | the widest spread |
| Equal jitter | `ceiling(n) / 2` plus random up to `ceiling(n) / 2` | spread, but never shorter than half the backoff |

`retry()` runs this loop:

```mermaid
flowchart TD
    A["call fn()"] --> B{"Did it work?"}
    B -- "yes" --> R["return the result"]
    B -- "error not in retry_on" --> X["raise it straight away"]
    B -- "error in retry_on" --> C{"Attempts left?"}
    C -- "no" --> L["raise the last error"]
    C -- "yes" --> D["wait = backoff.delay(n), at least the error's retry_after"]
    D --> S["sleep(wait)"]
    S --> A
```

Two details:

- **The server's hint wins.** If the exception has a `retry_after` attribute
  (a 429 response's `Retry-After` header, or the
  [circuit breaker's](../circuit_breaker/) `CircuitOpenError`), the wait is at
  least that long.
- **Everything is injectable.** `sleep` and the random generator can be passed
  in, so the tests check exact waits without sleeping, and the demo is
  repeatable.

## Run the demo

```bash
python -m blocks.retry_backoff.demo
```

The second and third sections are a simulation: 100 clients fail at the same
moment and retry until they get through, against a server that can handle 10
requests in any 10 ms slot.

```text
1. Waits before each retry for one client (base 10 ms, cap 2,000 ms)
   retry number        1      2      3      4      5      6      7      8      9
   no jitter          10     20     40     80    160    320    640  1,280  2,000
   full jitter         1     17     31     20     79    144    417  1,010    188
   equal jitter        6     18     35     50    120    232    529  1,145  1,094

2. 100 clients fail at t = 0 and retry until they get through
   (the server handles 10 requests per 10 ms and rejects the rest)
   strategy       total calls   rejected   half done by   all done by
   no jitter              550        450         150 ms      4,550 ms
   full jitter            408        308          45 ms        202 ms
   equal jitter           395        295          52 ms        269 ms

3. Why no jitter is slow: every retry lands at the same instant
   at     0 ms: 100 calls at once, 10 get through
   at    10 ms:  90 calls at once, 10 get through
   at    30 ms:  80 calls at once, 10 get through
   at    70 ms:  70 calls at once, 10 get through
   at   150 ms:  60 calls at once, 10 get through
   at   310 ms:  50 calls at once, 10 get through
   at   630 ms:  40 calls at once, 10 get through
   at 1,270 ms:  30 calls at once, 10 get through
   at 2,550 ms:  20 calls at once, 10 get through
   at 4,550 ms:  10 calls at once, 10 get through
```

What to notice:

- **Without jitter, the clients move as a herd.** Section 3 shows every
  remaining client retrying at the same instant. Each wave, the server can
  take only 10, and the gaps between waves double. The last client got through
  at 4,550 ms, and the server sat idle between waves.
- **With jitter, retries spread out** and the server's capacity is used
  steadily: all 100 clients were through by 202 ms (full jitter) or 269 ms
  (equal jitter), with 142 and 155 fewer calls in total.
- **Full and equal jitter trade places.** In this run, full jitter got
  clients through sooner, while equal jitter sent a few fewer calls, because
  it never retries almost instantly. Both beat no jitter by a wide margin.
  Section 1 shows why: full jitter's waits are all over the place (188 ms on
  the 9th retry), equal jitter's never drop below half the ceiling.

## Use it

```python
>>> from blocks.retry_backoff import Backoff, Jitter, retry
>>> policy = Backoff(base=0.1, cap=2.0, jitter=Jitter.NONE)
>>> [policy.delay(n) for n in range(1, 7)]
[0.1, 0.2, 0.4, 0.8, 1.6, 2.0]

>>> calls = []
>>> def check_payment_status():
...     calls.append(1)
...     if len(calls) < 3:
...         raise ConnectionError("gateway busy")
...     return "SUCCESS"
>>> waits = []
>>> retry(check_payment_status, attempts=5, backoff=policy,
...       retry_on=(ConnectionError,), sleep=waits.append)
'SUCCESS'
>>> waits  # two failures, so two waits
[0.1, 0.2]

>>> jittered = Backoff(base=0.1, cap=2.0, jitter=Jitter.FULL)
>>> 0 <= jittered.delay(3) <= 0.4
True

```

As a decorator:

```python
from blocks.retry_backoff import retrying

@retrying(attempts=4, retry_on=(TimeoutError, ConnectionError))
def fetch_train_status(train_number: str) -> dict:
    ...
```

## Complexity

Each retry decision is O(1) time and memory. The real cost is time: with
`attempts` tries, the worst case waits the sum of all the ceilings, so set a
`cap` and keep `attempts` small.

## Trade-offs

- **Only retry what is safe to repeat.** A timeout does not mean the request
  failed; the server may have done the work and lost the reply. Retrying a
  payment that way can charge twice, unless the API takes an idempotency key
  so the server can recognise the repeat.
- **Retries multiply across layers.** If the app retries 3 times, and the
  service behind it retries 3 times, and the one behind that also retries 3
  times, one user click can become 27 calls at the bottom during an outage.
  Retry in one layer, or give each service a retry budget (say, retries may
  add at most 10% to normal traffic).
- **Cap the total time, not just the attempts.** A user waiting on a screen
  needs an answer within a deadline, whatever the retry count says.
- **Full or equal jitter?** Both break up the herd. Full jitter spreads
  retries the most but sometimes retries almost at once; equal jitter keeps a
  minimum wait. The demo shows the difference is small next to having no
  jitter.
- **Respect the server's hint.** `Retry-After` and an open circuit breaker
  know more than your formula.

## How to explain it in an interview

1. "I only retry transient errors: timeouts, connection resets, 429 and 503.
   Errors like 400 or 404 are permanent, so retrying them only adds load."
2. "I wait exponentially longer between attempts: base, 2 x base, 4 x base, up
   to a cap, so a struggling service gets room to recover."
3. "I add jitter, because without it all the clients that failed together
   retry together, in waves. With full jitter each client waits a random time
   between zero and the backoff, which spreads the load."
4. "I cap attempts and total time, honour `Retry-After`, and put a circuit
   breaker in front so we stop retrying a service that is down for real."
5. "Retried operations must be idempotent. For payments, I'd send an
   idempotency key so a retried request cannot charge twice."

Follow-up questions to expect:

- *Why does jitter matter if every client backs off?* Backing off by the same
  amount keeps them synchronized. Section 3 of the demo shows 90 clients
  retrying in the same millisecond.
- *What if retries come from many layers?* Retry at one layer only, or use a
  retry budget, or the retries themselves become the outage.
- *Where else does this pattern show up?* Reconnecting websockets, message
  consumers retrying a failed job, and any client SDK talking to a rate
  limited API.

## Files

- `backoff.py`: `Backoff`, `Jitter`, `retry()` and the `@retrying` decorator.
- `test_backoff.py`: the exponential schedule and cap, jitter ranges, retries until success or give-up, errors that must not be retried, `retry_after` hints and the decorator.
- `demo.py`: the demo above.
