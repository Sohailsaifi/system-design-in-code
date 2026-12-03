"""Retries with exponential backoff and jitter.

When a call fails because a service is briefly overloaded or unreachable,
trying again often works. When you retry matters, though. Retrying at once
piles more load onto a struggling service, so exponential backoff waits
longer after each failure: base, 2 * base, 4 * base, ..., up to a cap.

Backoff alone has a catch: clients that failed together retry together, in
synchronized waves. Jitter adds randomness to break the waves up:

* full jitter:  wait a random time between 0 and the backoff
* equal jitter: wait half the backoff, plus a random time up to the other half
"""

from __future__ import annotations

import enum
import functools
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


class Jitter(enum.Enum):
    NONE = "none"
    FULL = "full"
    EQUAL = "equal"


@dataclass
class Backoff:
    """How long to wait before each retry, in seconds.

    Retry number n (1 for the first retry) has a ceiling of
    min(cap, base * 2 ** (n - 1)), and the jitter decides where below that
    ceiling the real wait lands.
    """

    base: float = 0.1
    cap: float = 10.0
    jitter: Jitter = Jitter.FULL
    rng: random.Random = field(default_factory=random.Random, repr=False)

    def __post_init__(self) -> None:
        if self.base <= 0:
            raise ValueError(f"base must be positive, got {self.base}")
        if self.cap < self.base:
            raise ValueError(f"cap ({self.cap}) must be at least base ({self.base})")

    def ceiling(self, retry: int) -> float:
        """The plain exponential backoff for retry number `retry`, capped."""
        if retry < 1:
            raise ValueError(f"retry numbers start at 1, got {retry}")
        # Past 2 ** 64 times the base, every sane cap has long been reached;
        # stopping there also keeps the float from overflowing.
        return min(self.cap, self.base * 2 ** min(retry - 1, 64))

    def delay(self, retry: int) -> float:
        """The wait before retry number `retry`, with jitter applied."""
        ceiling = self.ceiling(retry)
        if self.jitter is Jitter.FULL:
            return self.rng.uniform(0, ceiling)
        if self.jitter is Jitter.EQUAL:
            return ceiling / 2 + self.rng.uniform(0, ceiling / 2)
        return ceiling


def retry(
    fn: Callable[[], R],
    *,
    attempts: int = 5,
    backoff: Backoff | None = None,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> R:
    """Call `fn` until it succeeds, at most `attempts` times in total.

    Only exceptions listed in `retry_on` are retried; anything else is raised
    straight away. When every attempt fails, the last exception is raised, so
    callers catch the same errors they would without retries.

    If the exception has a `retry_after` attribute (seconds, as from an HTTP
    429 response or the circuit breaker's CircuitOpenError), the wait is at
    least that long: the server knows better than our guess.
    """
    if attempts < 1:
        raise ValueError(f"attempts must be at least 1, got {attempts}")
    policy = backoff if backoff is not None else Backoff()
    attempt = 1
    while True:
        try:
            return fn()
        except retry_on as error:
            if attempt >= attempts:
                raise
            wait = max(policy.delay(attempt), float(getattr(error, "retry_after", 0) or 0))
            if on_retry is not None:
                on_retry(attempt, error, wait)
            sleep(wait)
            attempt += 1


def retrying(**options: Any) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator form of retry(): @retrying(attempts=3, retry_on=(TimeoutError,))."""

    def decorate(fn: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            return retry(lambda: fn(*args, **kwargs), **options)

        return wrapper

    return decorate
