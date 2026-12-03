"""Compare no jitter, full jitter and equal jitter when 100 clients retry at once.

    python -m blocks.retry_backoff.demo

A small simulation: 100 clients all fail at t = 0 (say, the server restarted)
and retry until they get through. The server can handle 10 requests in any
10 ms slot and rejects the rest. Randomness comes from a fixed seed, so the
output is the same on every run. Times are in milliseconds.
"""

import heapq
import random
from collections import Counter
from dataclasses import dataclass

from blocks.retry_backoff import Backoff, Jitter

CLIENTS = 100
SLOT_MS = 10
PER_SLOT = 10  # requests the server can handle in one slot
BASE_MS, CAP_MS = 10, 2_000
STRATEGIES = [("no jitter", Jitter.NONE), ("full jitter", Jitter.FULL), ("equal jitter", Jitter.EQUAL)]


def one_client_waits() -> None:
    print(f"1. Waits before each retry for one client (base {BASE_MS} ms, cap {CAP_MS:,} ms)")
    print("   retry number  " + "".join(f"{n:>7}" for n in range(1, 10)))
    for name, jitter in STRATEGIES:
        policy = Backoff(base=BASE_MS, cap=CAP_MS, jitter=jitter, rng=random.Random(1))
        waits = "".join(f"{policy.delay(n):>7,.0f}" for n in range(1, 10))
        print(f"   {name:<12}  {waits}")
    print()


@dataclass
class Outcome:
    calls: int
    finished: list[float]  # when each client got through, in order
    calls_at: Counter[float]  # calls sent at each exact moment
    successes_at: Counter[float]


def simulate(jitter: Jitter) -> Outcome:
    policy = Backoff(base=BASE_MS, cap=CAP_MS, jitter=jitter, rng=random.Random(42))
    # Each event is (time, tie-breaker, client, retries so far).
    pending = [(0.0, client, client, 0) for client in range(CLIENTS)]
    heapq.heapify(pending)
    load: Counter[int] = Counter()  # requests seen in each slot, rejected ones included
    outcome = Outcome(calls=0, finished=[], calls_at=Counter(), successes_at=Counter())
    tie_breaker = CLIENTS
    while pending:
        now, _, client, retries = heapq.heappop(pending)
        outcome.calls += 1
        outcome.calls_at[now] += 1
        slot = int(now // SLOT_MS)
        load[slot] += 1
        if load[slot] <= PER_SLOT:
            outcome.finished.append(now)
            outcome.successes_at[now] += 1
            continue
        tie_breaker += 1
        retry_at = now + policy.delay(retries + 1)
        heapq.heappush(pending, (retry_at, tie_breaker, client, retries + 1))
    return outcome


def thundering_herd() -> None:
    print(f"2. {CLIENTS} clients fail at t = 0 and retry until they get through")
    print(f"   (the server handles {PER_SLOT} requests per {SLOT_MS} ms and rejects the rest)")
    print("   strategy       total calls   rejected   half done by   all done by")
    for name, jitter in STRATEGIES:
        outcome = simulate(jitter)
        half, last = outcome.finished[CLIENTS // 2 - 1], outcome.finished[-1]
        print(f"   {name:<12}   {outcome.calls:>11,}   {outcome.calls - CLIENTS:>8,}"
              f"   {half:>9,.0f} ms   {last:>8,.0f} ms")
    print()


def waves() -> None:
    print("3. Why no jitter is slow: every retry lands at the same instant")
    outcome = simulate(Jitter.NONE)
    for moment, calls in sorted(outcome.calls_at.items()):
        print(f"   at {moment:>5,.0f} ms: {calls:>3} calls at once, {outcome.successes_at[moment]} get through")


def main() -> None:
    one_client_waits()
    thundering_herd()
    waves()


if __name__ == "__main__":
    main()
