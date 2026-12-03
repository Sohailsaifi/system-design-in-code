"""A circuit breaker: stop calling a service that keeps failing.

It has three states:

* CLOSED: calls go through and failures in a row are counted. At
  `failure_threshold` failures in a row, the breaker opens.
* OPEN: calls fail at once with CircuitOpenError, without touching the
  service, for `recovery_timeout` seconds. Callers get a fast answer instead
  of a slow timeout, and the struggling service gets room to recover.
* HALF_OPEN: once the timeout has passed, a few trial calls go through. A
  successful trial closes the breaker; a failed one opens it again for
  another full timeout.
"""

from __future__ import annotations

import enum
import functools
import threading
import time
from collections.abc import Callable
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


class State(enum.Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half-open"


class CircuitOpenError(RuntimeError):
    """Raised instead of calling the service while the breaker is open."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after  # seconds until a call may be tried again


class CircuitBreaker:
    """Wraps calls to one dependency, such as a payment gateway.

    `failure_exceptions` lists the exceptions that mean "the service is
    unhealthy" (timeouts, connection errors). Any other exception, such as a
    ValueError from bad input, passes through without counting either way.
    """

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        half_open_max_calls: int = 1,
        failure_exceptions: tuple[type[BaseException], ...] = (Exception,),
        clock: Callable[[], float] = time.monotonic,
        on_state_change: Callable[[State, State], None] | None = None,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError(f"failure_threshold must be at least 1, got {failure_threshold}")
        if recovery_timeout <= 0:
            raise ValueError(f"recovery_timeout must be positive, got {recovery_timeout}")
        if half_open_max_calls < 1:
            raise ValueError(f"half_open_max_calls must be at least 1, got {half_open_max_calls}")
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls
        self.failure_exceptions = failure_exceptions
        self._clock = clock
        self._on_state_change = on_state_change
        # Re-entrant, so a state-change listener may read breaker.state.
        self._lock = threading.RLock()
        self._state = State.CLOSED
        self._failures = 0  # failures in a row while closed
        self._trials_in_flight = 0  # calls running while half-open
        self._opened_at = 0.0
        # Bumped on every state change. A call remembers the generation it
        # started in, and its result is ignored if the breaker has moved on:
        # a slow call that began while closed must not reopen a breaker that
        # has since recovered.
        self._generation = 0

    @property
    def state(self) -> State:
        with self._lock:
            return self._current_state(self._clock())

    @property
    def failure_count(self) -> int:
        """Failures in a row so far (only counted while closed)."""
        with self._lock:
            return self._failures

    def call(self, fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        """Run `fn(*args, **kwargs)` through the breaker."""
        generation = self._before_call()
        try:
            result = fn(*args, **kwargs)
        except self.failure_exceptions:
            self._after_call(generation, succeeded=False)
            raise
        except BaseException:
            self._after_call(generation, succeeded=None)  # not the service's fault
            raise
        self._after_call(generation, succeeded=True)
        return result

    def __call__(self, fn: Callable[P, R]) -> Callable[P, R]:
        """Use the breaker as a decorator: @breaker above a function."""

        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            return self.call(fn, *args, **kwargs)

        return wrapper

    def _before_call(self) -> int:
        """Let the call through, or raise CircuitOpenError. Returns the generation."""
        with self._lock:
            now = self._clock()
            state = self._current_state(now)
            if state is State.OPEN:
                wait = self._opened_at + self.recovery_timeout - now
                raise CircuitOpenError(f"circuit is open; retry in {wait:.1f} s", wait)
            if state is State.HALF_OPEN:
                if self._trials_in_flight >= self.half_open_max_calls:
                    raise CircuitOpenError("circuit is half-open and its trial calls are busy", 0.0)
                self._trials_in_flight += 1
            return self._generation

    def _after_call(self, generation: int, succeeded: bool | None) -> None:
        """Record a call's outcome: True, False, or None for "does not count"."""
        with self._lock:
            now = self._clock()
            state = self._current_state(now)
            if generation != self._generation:
                return  # the breaker changed state while this call ran
            if state is State.HALF_OPEN:
                self._trials_in_flight -= 1
            if succeeded is None:
                return
            if succeeded:
                if state is State.HALF_OPEN:
                    self._move_to(State.CLOSED, now)  # the trial worked: back to normal
                else:
                    self._failures = 0  # only failures in a row count
            elif state is State.HALF_OPEN:
                self._move_to(State.OPEN, now)  # still broken: wait another full timeout
            else:
                self._failures += 1
                if self._failures >= self.failure_threshold:
                    self._move_to(State.OPEN, now)

    def _current_state(self, now: float) -> State:
        """The state right now. An open breaker turns half-open once its timeout passes."""
        if self._state is State.OPEN and now - self._opened_at >= self.recovery_timeout:
            self._move_to(State.HALF_OPEN, now)
        return self._state

    def _move_to(self, new_state: State, now: float) -> None:
        old_state = self._state
        self._state = new_state
        self._generation += 1
        self._failures = 0
        self._trials_in_flight = 0
        if new_state is State.OPEN:
            self._opened_at = now
        if self._on_state_change is not None:
            # Runs with the lock held, so keep listeners quick (log, count a metric).
            self._on_state_change(old_state, new_state)
