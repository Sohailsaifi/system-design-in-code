import threading

import pytest

from blocks.rate_limiters import (
    FixedWindow,
    KeyedLimiter,
    LeakyBucket,
    RateLimiter,
    SlidingLog,
    SlidingWindowCounter,
    TokenBucket,
)


class FakeClock:
    """A clock that only moves when the test moves it."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def five_per_second(kind: str, clock: FakeClock) -> RateLimiter:
    """Every limiter configured for 5 requests per second."""
    if kind == "token":
        return TokenBucket(capacity=5, refill_rate=5, clock=clock)
    if kind == "leaky":
        return LeakyBucket(capacity=5, leak_rate=5, clock=clock)
    if kind == "fixed":
        return FixedWindow(limit=5, window=1.0, clock=clock)
    if kind == "log":
        return SlidingLog(limit=5, window=1.0, clock=clock)
    return SlidingWindowCounter(limit=5, window=1.0, clock=clock)


KINDS = ["token", "leaky", "fixed", "log", "counter"]


def count_allowed(limiter: RateLimiter, requests: int) -> int:
    return sum(limiter.allow() for _ in range(requests))


# Behaviour every limiter shares.


@pytest.mark.parametrize("kind", KINDS)
def test_allows_exactly_the_limit_when_time_stands_still(kind):
    limiter = five_per_second(kind, FakeClock())
    assert count_allowed(limiter, 20) == 5


@pytest.mark.parametrize("kind", KINDS)
def test_recovers_after_a_quiet_period(kind):
    clock = FakeClock()
    limiter = five_per_second(kind, clock)
    count_allowed(limiter, 5)
    assert not limiter.allow()
    clock.advance(2.0)  # long enough for every algorithm to forget the burst
    assert count_allowed(limiter, 20) == 5


@pytest.mark.parametrize("kind", KINDS)
def test_is_thread_safe(kind):
    limiter = five_per_second(kind, FakeClock())
    results: list[bool] = []
    results_lock = threading.Lock()
    start = threading.Barrier(16)

    def worker() -> None:
        start.wait()  # release all threads at once to maximise contention
        mine = [limiter.allow() for _ in range(50)]
        with results_lock:
            results.extend(mine)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 800
    assert sum(results) == 5


@pytest.mark.parametrize("kind", KINDS)
def test_a_clock_that_jumps_backwards_grants_nothing_extra(kind):
    clock = FakeClock(now=10.0)
    limiter = five_per_second(kind, clock)
    count_allowed(limiter, 5)
    clock.now = 9.0
    assert not limiter.allow()


@pytest.mark.parametrize(
    "make",
    [
        lambda: TokenBucket(capacity=0, refill_rate=1),
        lambda: TokenBucket(capacity=1, refill_rate=0),
        lambda: LeakyBucket(capacity=0, leak_rate=1),
        lambda: LeakyBucket(capacity=1, leak_rate=-1),
        lambda: FixedWindow(limit=0, window=1),
        lambda: FixedWindow(limit=1, window=0),
        lambda: SlidingLog(limit=0, window=1),
        lambda: SlidingLog(limit=1, window=0),
        lambda: SlidingWindowCounter(limit=0, window=1),
        lambda: SlidingWindowCounter(limit=1, window=-2),
    ],
)
def test_rejects_bad_settings(make):
    with pytest.raises(ValueError):
        make()


# Token bucket.


def test_token_bucket_refills_one_token_per_interval():
    clock = FakeClock()
    bucket = TokenBucket(capacity=5, refill_rate=5, clock=clock)
    count_allowed(bucket, 5)
    clock.advance(0.1)  # half a token is not enough
    assert not bucket.allow()
    clock.advance(0.1)  # now a whole token has dripped in
    assert bucket.allow()
    assert not bucket.allow()


def test_token_bucket_never_holds_more_than_capacity():
    clock = FakeClock()
    bucket = TokenBucket(capacity=3, refill_rate=1, clock=clock)
    clock.advance(1000)
    assert count_allowed(bucket, 10) == 3


def test_token_bucket_allows_a_burst_then_the_steady_rate():
    clock = FakeClock()
    bucket = TokenBucket(capacity=4, refill_rate=2, clock=clock)
    allowed_at = []
    for tick in range(40):  # one request every 0.1 s for 4 seconds
        clock.now = tick / 10
        if bucket.allow():
            allowed_at.append(clock.now)
    assert allowed_at[:4] == [0.0, 0.1, 0.2, 0.3]  # the burst
    gaps = [round(b - a, 6) for a, b in zip(allowed_at[4:], allowed_at[5:])]
    assert set(gaps) == {0.5}  # then exactly one request per 1 / refill_rate


# Leaky bucket.


def test_leaky_bucket_spaces_admitted_requests_evenly():
    bucket = LeakyBucket(capacity=4, leak_rate=2, clock=FakeClock())
    waits = [bucket.admit() for _ in range(6)]
    assert waits == [0.0, 0.5, 1.0, 1.5, None, None]


def test_leaky_bucket_makes_room_as_it_leaks():
    clock = FakeClock()
    bucket = LeakyBucket(capacity=2, leak_rate=1, clock=clock)
    assert count_allowed(bucket, 3) == 2
    clock.advance(1.0)
    assert bucket.admit() == pytest.approx(1.0)  # one request still ahead of us
    assert bucket.admit() is None


def test_leaky_bucket_admits_what_a_token_bucket_admits():
    # Read as a meter, a leaky bucket is a token bucket upside down.
    clock = FakeClock()
    leaky = LeakyBucket(capacity=3, leak_rate=2, clock=clock)
    token = TokenBucket(capacity=3, refill_rate=2, clock=clock)
    for tick in range(60):
        clock.now = tick * 0.07
        assert leaky.allow() == token.allow()


# Fixed window.


def test_fixed_window_resets_at_the_boundary():
    clock = FakeClock(now=0.5)
    window = FixedWindow(limit=2, window=1.0, clock=clock)
    assert count_allowed(window, 3) == 2
    clock.now = 0.999
    assert not window.allow()
    clock.now = 1.0
    assert count_allowed(window, 3) == 2


def test_fixed_window_lets_twice_the_limit_through_around_a_boundary():
    clock = FakeClock()
    window = FixedWindow(limit=5, window=1.0, clock=clock)
    clock.now = 0.9
    first = count_allowed(window, 5)
    clock.now = 1.1
    second = count_allowed(window, 5)
    assert first + second == 10  # ten requests inside 0.2 seconds


# Sliding log.


def test_sliding_log_blocks_the_boundary_burst():
    clock = FakeClock()
    log = SlidingLog(limit=5, window=1.0, clock=clock)
    clock.now = 0.9
    assert count_allowed(log, 5) == 5
    clock.now = 1.1
    assert count_allowed(log, 5) == 0
    clock.now = 1.9  # the requests from t = 0.9 have slid out
    assert count_allowed(log, 5) == 5


def test_sliding_log_window_is_open_at_the_old_end():
    clock = FakeClock()
    log = SlidingLog(limit=1, window=1.0, clock=clock)
    assert log.allow()
    clock.now = 0.999
    assert not log.allow()
    clock.now = 1.0  # a request exactly one window old no longer counts
    assert log.allow()


# Sliding window counter.


def test_sliding_window_counter_weights_the_previous_window():
    clock = FakeClock()
    counter = SlidingWindowCounter(limit=10, window=1.0, clock=clock)
    clock.now = 0.5
    assert count_allowed(counter, 8) == 8
    # 25% into the next window, 75% of the previous 8 still counts: 6.
    # So 4 more requests fit under the limit of 10.
    clock.now = 1.25
    assert count_allowed(counter, 10) == 4


def test_sliding_window_counter_forgets_after_an_empty_window():
    clock = FakeClock()
    counter = SlidingWindowCounter(limit=3, window=1.0, clock=clock)
    count_allowed(counter, 3)
    clock.now = 2.1  # window 1 had no requests, so window 0 cannot overlap
    assert count_allowed(counter, 5) == 3


def test_sliding_window_counter_softens_the_boundary_burst():
    clock = FakeClock()
    counter = SlidingWindowCounter(limit=5, window=1.0, clock=clock)
    clock.now = 0.9
    assert count_allowed(counter, 5) == 5
    clock.now = 1.1  # 90% of the previous window still counts: 4.5
    assert count_allowed(counter, 5) == 0


# Keyed limiter.


def test_keyed_limiter_keeps_keys_independent():
    clock = FakeClock()
    limiter = KeyedLimiter(lambda: TokenBucket(capacity=2, refill_rate=1, clock=clock))
    assert [limiter.allow("asha") for _ in range(3)] == [True, True, False]
    assert [limiter.allow("ravi") for _ in range(3)] == [True, True, False]
    assert len(limiter) == 2


def test_keyed_limiter_builds_one_limiter_per_key_under_contention():
    built = []

    def factory() -> RateLimiter:
        built.append(1)
        return FixedWindow(limit=10, window=1.0, clock=FakeClock())

    limiter = KeyedLimiter(factory)
    results: list[bool] = []
    start = threading.Barrier(8)

    def worker() -> None:
        start.wait()
        for _ in range(5):
            results.append(limiter.allow("same-user"))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(built) == 1
    assert sum(results) == 10
