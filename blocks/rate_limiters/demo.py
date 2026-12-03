"""Send the same traffic to all five rate limiters and print what each allows.

    python -m blocks.rate_limiters.demo

Every limiter is set to "5 requests per second" and reads a fake clock, so the
output is the same on every run.
"""

from blocks.rate_limiters import (
    FixedWindow,
    LeakyBucket,
    RateLimiter,
    SlidingLog,
    SlidingWindowCounter,
    TokenBucket,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def five_per_second(clock: FakeClock) -> dict[str, RateLimiter]:
    return {
        "token bucket": TokenBucket(capacity=5, refill_rate=5, clock=clock),
        "leaky bucket": LeakyBucket(capacity=5, leak_rate=5, clock=clock),
        "fixed window": FixedWindow(limit=5, window=1.0, clock=clock),
        "sliding log": SlidingLog(limit=5, window=1.0, clock=clock),
        "sliding window counter": SlidingWindowCounter(limit=5, window=1.0, clock=clock),
    }


def scenario(title: str, groups: list[list[float]]) -> None:
    """Replay the same arrival times against a fresh copy of every limiter.

    `groups` only changes how the result is printed: one block of marks per
    group, so you can see which part of the traffic got through.
    """
    print(title)
    clock = FakeClock()
    for name, limiter in five_per_second(clock).items():
        blocks = []
        allowed = total = 0
        for group in groups:
            marks = ""
            for arrival in group:
                clock.now = arrival
                ok = limiter.allow()
                marks += "#" if ok else "."
                allowed += ok
                total += 1
            blocks.append(marks)
        print(f"  {name:<24}{' '.join(blocks):<34}{allowed:>2} of {total} allowed")
    print()


def leaky_bucket_as_a_queue() -> None:
    print("4. The leaky bucket as a queue: the same 10-request burst at t = 0.0")
    bucket = LeakyBucket(capacity=5, leak_rate=5, clock=FakeClock())
    for number in range(1, 11):
        wait = bucket.admit()
        if wait is None:
            print(f"  request {number:>2}: rejected, the bucket is full")
        else:
            print(f"  request {number:>2}: admitted, leaves the queue at t = {wait:.1f} s")
    print()


def main() -> None:
    print("Five rate limiters, each set to 5 requests per second.")
    print("# = allowed, . = rejected\n")

    scenario("1. A burst: 10 requests at the same moment (t = 0.0)", [[0.0] * 10])

    scenario(
        "2. The window edge: 5 requests at t = 0.9, then 5 more at t = 1.1",
        [[0.9] * 5, [1.1] * 5],
    )

    steady = [[second + tenth / 10 for tenth in range(10)] for second in range(3)]
    scenario("3. Steady overload: one request every 0.1 s for 3 seconds (one block per second)", steady)

    leaky_bucket_as_a_queue()


if __name__ == "__main__":
    main()
