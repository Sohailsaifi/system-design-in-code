"""Five rate limiters behind one interface.

A rate limiter answers one question for every request: "may this go ahead
right now?" The five classic algorithms differ only in what they remember
about the past, and that choice decides how they treat bursts and how much
memory they need.

Every limiter here is thread-safe and takes an injectable clock (any function
that returns seconds as a float), so tests can move time by hand instead of
sleeping.
"""

from __future__ import annotations

import math
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable

Clock = Callable[[], float]

# Time is a float, and 0.1 + 0.2 is not exactly 0.3. This tolerance, far below
# a nanosecond, stops a request from being rejected by a rounding error.
_EPSILON = 1e-9


class RateLimiter(ABC):
    """The one interface: call allow() before doing the work."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._lock = threading.Lock()

    def allow(self) -> bool:
        """Return True if one request may go ahead now, and count it."""
        # Read the clock, update the state and decide as one locked step, so
        # two threads can never both take the last free slot.
        with self._lock:
            return self._allow(self._clock())

    @abstractmethod
    def _allow(self, now: float) -> bool:
        """Decide for a request that arrives at `now`. Runs with the lock held."""


class TokenBucket(RateLimiter):
    """Up to `capacity` tokens, refilled at `refill_rate` tokens per second.

    Every request spends one token. A full bucket lets a burst of `capacity`
    requests through at once; after that, requests pass at `refill_rate`.
    """

    def __init__(self, capacity: int, refill_rate: float, clock: Clock = time.monotonic) -> None:
        _require(capacity >= 1, f"capacity must be at least 1, got {capacity}")
        _require(refill_rate > 0, f"refill_rate must be positive, got {refill_rate}")
        super().__init__(clock)
        self.capacity = capacity
        self.refill_rate = refill_rate
        self._tokens = float(capacity)  # start full, so the first burst passes
        self._last_refill = clock()

    def _allow(self, now: float) -> bool:
        self._refill(now)
        if self._tokens + _EPSILON >= 1:
            self._tokens = max(0.0, self._tokens - 1)
            return True
        return False

    def _refill(self, now: float) -> None:
        # No background timer: work out how many tokens dripped in since the
        # last request. That is why a token bucket needs only two numbers.
        if now > self._last_refill:
            earned = (now - self._last_refill) * self.refill_rate
            self._tokens = min(float(self.capacity), self._tokens + earned)
            self._last_refill = now


class LeakyBucket(RateLimiter):
    """A bucket that holds `capacity` requests and leaks `leak_rate` per second.

    Each admitted request pours one unit of water in, and a request that would
    overflow the bucket is rejected. Read the water as a queue of waiting
    requests and you see the leaky bucket's real job: admitted requests leave
    at a steady `leak_rate`, however bursty they arrived. `admit()` tells you
    how long each one waits in that queue.
    """

    def __init__(self, capacity: int, leak_rate: float, clock: Clock = time.monotonic) -> None:
        _require(capacity >= 1, f"capacity must be at least 1, got {capacity}")
        _require(leak_rate > 0, f"leak_rate must be positive, got {leak_rate}")
        super().__init__(clock)
        self.capacity = capacity
        self.leak_rate = leak_rate
        self._water = 0.0  # start empty
        self._last_leak = clock()

    def admit(self) -> float | None:
        """Admit one request and return its wait in seconds, or None if full.

        The wait is how long the request sits in the queue before a worker
        that handles `leak_rate` requests per second gets to it.
        """
        with self._lock:
            return self._admit(self._clock())

    def _allow(self, now: float) -> bool:
        return self._admit(now) is not None

    def _admit(self, now: float) -> float | None:
        self._leak(now)
        if self._water + 1 > self.capacity + _EPSILON:
            return None
        wait = self._water / self.leak_rate  # everything ahead of us drains first
        self._water += 1
        return wait

    def _leak(self, now: float) -> None:
        if now > self._last_leak:
            drained = (now - self._last_leak) * self.leak_rate
            self._water = max(0.0, self._water - drained)
            self._last_leak = now


class FixedWindow(RateLimiter):
    """At most `limit` requests in each fixed window of `window` seconds.

    Time is cut into back-to-back windows ([0, 1), [1, 2), ... for a one second
    window) with one counter each. Cheap and simple, but a client can send
    `limit` requests just before a boundary and `limit` more just after it.
    """

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic) -> None:
        _require(limit >= 1, f"limit must be at least 1, got {limit}")
        _require(window > 0, f"window must be positive, got {window}")
        super().__init__(clock)
        self.limit = limit
        self.window = window
        self._window_id = _which_window(clock(), window)
        self._count = 0

    def _allow(self, now: float) -> bool:
        window_id = _which_window(now, self.window)
        if window_id > self._window_id:  # a new window started: reset the counter
            self._window_id = window_id
            self._count = 0
        if self._count < self.limit:
            self._count += 1
            return True
        return False


class SlidingLog(RateLimiter):
    """At most `limit` requests in any rolling `window` seconds, exactly.

    Remembers the time of every admitted request in the last window. A new
    request is allowed if fewer than `limit` of those are still inside the
    window. Exact, but it stores up to `limit` timestamps per client.
    """

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic) -> None:
        _require(limit >= 1, f"limit must be at least 1, got {limit}")
        _require(window > 0, f"window must be positive, got {window}")
        super().__init__(clock)
        self.limit = limit
        self.window = window
        self._log: deque[float] = deque()

    def _allow(self, now: float) -> bool:
        # Forget requests that slid out of the window (now - window, now].
        cutoff = now - self.window
        while self._log and self._log[0] <= cutoff + _EPSILON:
            self._log.popleft()
        if len(self._log) < self.limit:
            self._log.append(now)
            return True
        return False


class SlidingWindowCounter(RateLimiter):
    """Approximates a rolling window with just two counters.

    Keeps counts for the current fixed window and the one before it, and
    assumes the previous window's requests were spread evenly. If we are 30%
    into the current window, 70% of the previous window still overlaps the
    rolling window, so:

        estimate = previous_count * 0.7 + current_count

    The request is allowed if the estimate, plus this request, stays within
    `limit`.
    """

    def __init__(self, limit: int, window: float, clock: Clock = time.monotonic) -> None:
        _require(limit >= 1, f"limit must be at least 1, got {limit}")
        _require(window > 0, f"window must be positive, got {window}")
        super().__init__(clock)
        self.limit = limit
        self.window = window
        self._window_id = _which_window(clock(), window)
        self._previous = 0
        self._current = 0

    def _allow(self, now: float) -> bool:
        window_id = _which_window(now, self.window)
        if window_id > self._window_id:
            # Slide forward. If a whole window went by with no requests at all,
            # the old count is too old to overlap and drops to zero.
            self._previous = self._current if window_id == self._window_id + 1 else 0
            self._current = 0
            self._window_id = window_id
        progress = min(1.0, max(0.0, now / self.window - self._window_id))
        estimate = self._previous * (1 - progress) + self._current
        if estimate + 1 <= self.limit + _EPSILON:
            self._current += 1
            return True
        return False


class KeyedLimiter:
    """One limiter per key (a user id, an API key, an IP address).

    `factory` builds a fresh limiter the first time a key shows up. This map
    lives in one process; with many servers, the counters must live in a
    shared store such as Redis so every server sees the same numbers.
    """

    def __init__(self, factory: Callable[[], RateLimiter]) -> None:
        self._factory = factory
        self._limiters: dict[str, RateLimiter] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """Return True if one request for `key` may go ahead now."""
        with self._lock:  # make sure two threads never build two limiters
            limiter = self._limiters.get(key)
            if limiter is None:
                limiter = self._limiters[key] = self._factory()
        return limiter.allow()

    def __len__(self) -> int:
        return len(self._limiters)


def _which_window(now: float, window: float) -> int:
    """Which fixed window `now` falls in: 0 for [0, window), 1 for the next."""
    return math.floor(now / window + _EPSILON)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)
