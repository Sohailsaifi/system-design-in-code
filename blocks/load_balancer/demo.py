"""Compare tail latency for four load balancing strategies in a simulation.

    python -m blocks.load_balancer.demo

Requests arrive at random (a Poisson process) and vary in size. Each server
handles one request at a time, first come first served, so a request's
latency is its wait in the queue plus its own work. Every strategy sees
exactly the same arrivals and request sizes, from fixed seeds, so the output
is the same on every run.
"""

import heapq
import math
import random

from blocks.load_balancer import (
    Balancer,
    LeastConnections,
    PowerOfTwoChoices,
    RoundRobin,
    WeightedRoundRobin,
)

REQUESTS = 100_000


def simulate(balancer: Balancer, service_ms: dict[str, float], per_ms: float,
             report_every_ms: float | None = None) -> list[float]:
    """Latency of every request, in milliseconds.

    With `report_every_ms`, the balancer cannot see requests in flight. It
    only gets each server's queue length as reported at the last report,
    which may be up to that many milliseconds old.
    """
    arrivals, sizes = random.Random(1), random.Random(2)
    free_at = dict.fromkeys(service_ms, 0.0)  # when each server's queue empties
    finishing: list[tuple[float, str]] = []
    queue_length = dict.fromkeys(service_ms, 0)
    report, last_report = dict(queue_length), 0.0
    latencies, now = [], 0.0
    for _ in range(REQUESTS):
        now += arrivals.expovariate(per_ms)
        while finishing and finishing[0][0] <= now:
            _, server = heapq.heappop(finishing)
            queue_length[server] -= 1
            if report_every_ms is None:
                balancer.release(server)
        if report_every_ms is None:
            server = balancer.acquire()
        else:
            if now - last_report >= report_every_ms:
                report, last_report = dict(queue_length), now
            server = balancer.pick(report)
        queue_length[server] += 1
        start = max(now, free_at[server])
        free_at[server] = start + sizes.expovariate(1.0) * service_ms[server]
        heapq.heappush(finishing, (free_at[server], server))
        latencies.append(free_at[server] - now)
    return latencies


def percentile(ordered: list[float], fraction: float) -> float:
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def report_on(title: str, service_ms: dict[str, float], busy: float,
              strategies: dict[str, Balancer], report_every_ms: float | None = None) -> None:
    capacity_per_ms = sum(1 / ms for ms in service_ms.values())
    print(title)
    print("   strategy                 p50 ms     p95 ms     p99 ms")
    for name, balancer in strategies.items():
        ordered = sorted(simulate(balancer, service_ms, busy * capacity_per_ms, report_every_ms))
        cells = "".join(f"{percentile(ordered, q):>11,.0f}" for q in (0.50, 0.95, 0.99))
        print(f"   {name:<22}{cells}")


def main() -> None:
    same = {f"server-{n}": 10.0 for n in range(10)}
    report_on(
        "1. 10 identical servers, 10 ms of work per request on average, 80% busy",
        same, 0.8,
        {
            "round robin": RoundRobin(list(same)),
            "weighted round robin": WeightedRoundRobin(dict.fromkeys(same, 1)),
            "least connections": LeastConnections(list(same)),
            "power of two choices": PowerOfTwoChoices(list(same), rng=random.Random(3)),
        },
    )
    print()

    mixed = {**{f"fast-{n}": 10.0 for n in range(7)}, **{f"slow-{n}": 30.0 for n in range(3)}}
    weights = {name: 3 if name.startswith("fast") else 1 for name in mixed}
    report_on(
        "2. 7 fast servers (10 ms) and 3 slow ones (30 ms), 70% busy overall",
        mixed, 0.7,
        {
            "round robin": RoundRobin(list(mixed)),
            "weighted round robin": WeightedRoundRobin(weights),
            "least connections": LeastConnections(list(mixed)),
            "power of two choices": PowerOfTwoChoices(list(mixed), rng=random.Random(3)),
        },
    )
    print()

    report_on(
        "3. The identical servers again, but load reports are up to 100 ms old",
        same, 0.8,
        {
            "round robin": RoundRobin(list(same)),
            "least connections": LeastConnections(list(same)),
            "power of two choices": PowerOfTwoChoices(list(same), rng=random.Random(3)),
        },
        report_every_ms=100,
    )


if __name__ == "__main__":
    main()
