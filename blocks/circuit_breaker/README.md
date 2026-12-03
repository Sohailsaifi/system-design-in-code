# Circuit breaker

When a service you depend on goes down, calling it anyway hurts twice. Your
callers wait for a timeout on every request, tying up threads and
connections, and the struggling service gets hammered by traffic just as it
tries to recover. A circuit breaker notices the failures and, for a while,
stops calling the service at all: calls fail at once with a clear error, and
you can serve a fallback instead.

Like the breaker in your home's electrical panel, it "trips" when something
is wrong, and after a pause it lets a little current through to test whether
the fault is gone.

## When to use it

- Calls to a remote dependency that can fail or hang: a payment gateway, an
  SMS provider, another team's service, a database replica.
- Anywhere a slow failure is worse than a fast one: request threads blocked on
  timeouts can take down your own service.
- Together with timeouts and [retries with backoff](../retry_backoff/):
  retries handle short blips, the breaker handles a dependency that is
  clearly down.

## How it works

```mermaid
stateDiagram-v2
    state "Half-open" as HalfOpen
    [*] --> Closed
    Closed --> Open: failure_threshold failures in a row
    Open --> HalfOpen: recovery_timeout has passed
    HalfOpen --> Closed: a trial call succeeds
    HalfOpen --> Open: a trial call fails
```

- **Closed** (normal): calls go through. Failures in a row are counted, and a
  success resets the count. At `failure_threshold`, the breaker opens.
- **Open**: every call raises `CircuitOpenError` immediately, without touching
  the service. The error carries `retry_after`, the seconds left until the
  breaker will try again.
- **Half-open**: once `recovery_timeout` has passed, up to
  `half_open_max_calls` trial calls go through (1 by default; extra calls are
  still rejected). If a trial succeeds, the breaker closes. If it fails, the
  breaker opens again for another full timeout.

Some details that matter in real use:

- **What counts as a failure** is up to you: `failure_exceptions` lists them
  (say `TimeoutError` and `ConnectionError`). Any other exception, such as a
  `ValueError` from bad input, passes straight through without counting,
  because it says nothing about the service's health.
- **Time is checked lazily.** There is no timer thread: the breaker notices
  that the timeout has passed the next time someone calls it or reads
  `breaker.state`. The clock is injectable, so tests move time by hand.
- **Late results are ignored.** Each state change bumps a generation number,
  and every call remembers the generation it started in. A slow call that
  began while the breaker was closed, and fails long after the breaker has
  recovered, must not trip it again. A test covers exactly this.
- **Thread-safe.** State changes happen under a lock; the call itself runs
  outside it.

## Run the demo

```bash
python -m blocks.circuit_breaker.demo
```

```text
Payment gateway is down from t = 10 s to t = 36 s.
Breaker: opens after 3 failures in a row, tries again after 10 s.

  time  breaker    what happened to the call
   0 s  closed     ok
   2 s  closed     ok
   4 s  closed     ok
   6 s  closed     ok
   8 s  closed     ok
  10 s  closed     timed out (1 of 3 in a row)
  12 s  closed     timed out (2 of 3 in a row)
  14 s  closed     timed out (3 of 3 in a row)  -> breaker open
  16 s  open       rejected at once, retry in 8 s
  18 s  open       rejected at once, retry in 6 s
  20 s  open       rejected at once, retry in 4 s
  22 s  open       rejected at once, retry in 2 s
  24 s  half-open  trial call timed out  -> breaker open
  26 s  open       rejected at once, retry in 8 s
  28 s  open       rejected at once, retry in 6 s
  30 s  open       rejected at once, retry in 4 s
  32 s  open       rejected at once, retry in 2 s
  34 s  half-open  trial call timed out  -> breaker open
  36 s  open       rejected at once, retry in 8 s
  38 s  open       rejected at once, retry in 6 s
  40 s  open       rejected at once, retry in 4 s
  42 s  open       rejected at once, retry in 2 s
  44 s  half-open  trial call ok  -> breaker closed
  46 s  closed     ok
  48 s  closed     ok
  50 s  closed     ok
  52 s  closed     ok
  54 s  closed     ok
  56 s  closed     ok

Calls that hit the dead gateway:  5 with the breaker, 13 without
Time callers spent on timeouts:   10 s with the breaker, 26 s without
Calls rejected after the gateway had recovered: 4
```

What to notice:

- **Three failures, then fast rejections.** From t = 16 s, callers got an
  answer straight away instead of waiting 2 seconds for a timeout.
- **The gateway was barely touched while down**: 5 calls with the breaker
  (3 to trip it, plus 2 trial calls) instead of 13.
- **The cost is a slower recovery.** The gateway came back at t = 36 s, but the
  breaker only found out at its next trial, at t = 44 s. Four calls were
  rejected that would have worked. A shorter `recovery_timeout` recovers
  faster but probes a sick service more often.

## Use it

```python
>>> from blocks.circuit_breaker import CircuitBreaker, CircuitOpenError
>>> now = 0.0
>>> breaker = CircuitBreaker(failure_threshold=2, recovery_timeout=30, clock=lambda: now)
>>> def flaky_gateway():
...     raise TimeoutError("no response")
>>> for _ in range(2):
...     try:
...         breaker.call(flaky_gateway)
...     except TimeoutError:
...         pass
>>> breaker.state
<State.OPEN: 'open'>
>>> try:
...     breaker.call(flaky_gateway)  # not even called
... except CircuitOpenError as error:
...     print(error)
circuit is open; retry in 30.0 s
>>> now = 30.0
>>> breaker.state
<State.HALF_OPEN: 'half-open'>
>>> breaker.call(lambda: "paid")  # the trial call succeeds
'paid'
>>> breaker.state
<State.CLOSED: 'closed'>

>>> sms_breaker = CircuitBreaker(failure_threshold=5, recovery_timeout=60)
>>> @sms_breaker
... def send_otp(phone):
...     return f"sent to {phone}"
>>> send_otp("98xxxxxx01")
'sent to 98xxxxxx01'

```

## Complexity

Every operation is O(1) time and the breaker uses O(1) memory: a state, a
failure count, a trial count, the time it opened and a generation number.

## Trade-offs

- **Choosing the threshold.** Too low and one network blip trips it; too high
  and callers suffer many timeouts before it helps.
- **Failures in a row, or a failure rate?** Counting failures in a row is
  simple, but under heavy traffic a single lucky success resets the count.
  Libraries such as resilience4j instead trip on the failure rate (and the
  rate of slow calls) over a sliding window of recent calls.
- **Recovery delay**: up to `recovery_timeout` of errors after the service is
  healthy again, as the demo shows.
- **Fail fast, then do something useful.** An open breaker is a good moment
  for a fallback: cached data, a default answer, or queueing the work for
  later.
- **One breaker per dependency**, and often per remote host, so one bad
  replica does not cut you off from healthy ones. Each client process learns
  on its own, unless the breaker lives in a shared proxy or service mesh.
- **Retries must respect it.** Retrying `CircuitOpenError` straight away
  defeats the purpose; wait for `retry_after`.

## How to explain it in an interview

1. "If a dependency is failing, calling it anyway ties up our threads on
   timeouts and piles load onto a service that is trying to recover. A
   circuit breaker wraps calls to that dependency and fails fast once it is
   clearly down."
2. "Closed is normal: I count failures, say timeouts and 5xx errors, and open
   after N in a row or above a failure rate."
3. "Open: reject calls immediately for a cooldown period and serve a fallback,
   such as cached data."
4. "Half-open: after the cooldown, let one trial call through. If it works,
   close; if not, open for another cooldown."
5. "I'd keep one breaker per dependency, and emit a metric and alert on every
   state change, because an open breaker means users are getting fallbacks."

Follow-up questions to expect:

- *What should count as a failure?* Timeouts, connection errors and server
  errors. Not client errors like a 400 for bad input: the service is fine.
- *Breaker or retries?* Both. Retries with backoff ride out short blips; the
  breaker stops all those retries when the service is down for real.
- *Why half-open and not straight back to closed?* Letting all traffic back at
  once could knock over a service that has only just recovered. One trial call
  is a cheap test.

## Files

- `circuit_breaker.py`: `CircuitBreaker`, `CircuitOpenError` and `State`.
- `test_circuit_breaker.py`: every state transition, fast failure, the half-open trial limit with real threads, ignored exceptions, late results from an older generation, the decorator, and 8 threads calling a dead service.
- `demo.py`: the demo above.
