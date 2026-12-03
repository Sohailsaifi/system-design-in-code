"""Four ways for a load balancer to choose a backend server.

* RoundRobin: take turns. Fair when every server and every request is alike.
* WeightedRoundRobin: take turns in proportion to fixed weights, for servers
  of different sizes (the smooth variant nginx uses, which spreads picks out).
* LeastConnections: send each request to the server with the fewest requests
  in flight right now.
* PowerOfTwoChoices: pick two servers at random and use the less busy one.

All four share one interface. acquire() chooses a server and counts the
request as in flight, and release(server) records that it finished. pick()
chooses from load numbers that come from somewhere else, such as servers
reporting their own queue length.
"""

from __future__ import annotations

import random
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager


class Balancer(ABC):
    """Chooses a backend for each request and tracks requests in flight."""

    def __init__(self, backends: Sequence[str]) -> None:
        if not backends:
            raise ValueError("a load balancer needs at least one backend")
        if len(set(backends)) != len(backends):
            raise ValueError("backend names must be unique")
        self.backends = list(backends)
        self._in_flight = dict.fromkeys(self.backends, 0)
        self._lock = threading.Lock()

    def acquire(self) -> str:
        """Choose a backend for a new request and count it as in flight."""
        with self._lock:
            backend = self._choose(self._in_flight)
            self._in_flight[backend] += 1
            return backend

    def release(self, backend: str) -> None:
        """Record that a request on `backend` has finished."""
        with self._lock:
            if self._in_flight[backend] == 0:
                raise ValueError(f"{backend!r} has no requests in flight")
            self._in_flight[backend] -= 1

    @contextmanager
    def request(self) -> Iterator[str]:
        """`with balancer.request() as backend:` acquires and always releases."""
        backend = self.acquire()
        try:
            yield backend
        finally:
            self.release(backend)

    def pick(self, loads: Mapping[str, int]) -> str:
        """Choose a backend from load numbers supplied by the caller.

        Use this when the load comes from somewhere else, for example servers
        reporting their queue length every few hundred milliseconds. The
        numbers may be out of date. Nothing is counted as in flight.
        """
        with self._lock:
            return self._choose(loads)

    def in_flight(self, backend: str) -> int:
        with self._lock:
            return self._in_flight[backend]

    @abstractmethod
    def _choose(self, loads: Mapping[str, int]) -> str:
        """Pick one backend. Runs with the lock held."""


class RoundRobin(Balancer):
    """Each backend in turn: a, b, c, a, b, c, ..."""

    def __init__(self, backends: Sequence[str]) -> None:
        super().__init__(backends)
        self._next = 0

    def _choose(self, loads: Mapping[str, int]) -> str:
        backend = self.backends[self._next]
        self._next = (self._next + 1) % len(self.backends)
        return backend


class WeightedRoundRobin(Balancer):
    """Turns in proportion to weights, spread out rather than bunched.

    Smooth weighted round robin: on every pick, each backend's score grows by
    its weight, the highest score wins, and the winner's score drops by the
    total weight. With weights a=5, b=1, c=1 the order is
    a, a, b, a, c, a, a: a gets 5 of every 7 picks, but never 5 in a row.
    """

    def __init__(self, weights: Mapping[str, int]) -> None:
        super().__init__(list(weights))
        for backend, weight in weights.items():
            if not isinstance(weight, int) or weight < 1:
                raise ValueError(f"weight for {backend!r} must be a whole number of at least 1")
        self.weights = dict(weights)
        self._total = sum(self.weights.values())
        self._score = dict.fromkeys(self.backends, 0)

    def _choose(self, loads: Mapping[str, int]) -> str:
        for backend, weight in self.weights.items():
            self._score[backend] += weight
        best = max(self.backends, key=self._score.__getitem__)  # first one wins a tie
        self._score[best] -= self._total
        return best


class LeastConnections(Balancer):
    """The backend with the fewest requests in flight.

    Ties are broken in turn, so an idle pool still spreads requests instead of
    sending all of them to the first backend.
    """

    def __init__(self, backends: Sequence[str]) -> None:
        super().__init__(backends)
        self._start = 0

    def _choose(self, loads: Mapping[str, int]) -> str:
        count = len(self.backends)
        in_turn = [self.backends[(self._start + i) % count] for i in range(count)]
        self._start = (self._start + 1) % count
        return min(in_turn, key=lambda backend: loads[backend])  # min keeps the first tie


class PowerOfTwoChoices(Balancer):
    """Pick two different backends at random and use the less busy one.

    Looking at only two backends costs O(1), yet it avoids the worst choices:
    the busiest backend can never win. And because the pair is random, many
    balancers reading the same out-of-date numbers do not all rush to the
    same backend.
    """

    def __init__(self, backends: Sequence[str], rng: random.Random | None = None) -> None:
        super().__init__(backends)
        self._rng = rng if rng is not None else random.Random()

    def _choose(self, loads: Mapping[str, int]) -> str:
        if len(self.backends) == 1:
            return self.backends[0]
        first, second = self._rng.sample(self.backends, 2)
        return first if loads[first] <= loads[second] else second
