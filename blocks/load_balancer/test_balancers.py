import random
import threading
from collections import Counter

import pytest

from blocks.load_balancer import (
    LeastConnections,
    PowerOfTwoChoices,
    RoundRobin,
    WeightedRoundRobin,
)

SERVERS = ["s1", "s2", "s3"]


def every_kind(backends=SERVERS):
    return [
        RoundRobin(backends),
        WeightedRoundRobin(dict.fromkeys(backends, 1)),
        LeastConnections(backends),
        PowerOfTwoChoices(backends, rng=random.Random(1)),
    ]


def test_round_robin_takes_turns():
    balancer = RoundRobin(SERVERS)
    assert [balancer.acquire() for _ in range(7)] == ["s1", "s2", "s3", "s1", "s2", "s3", "s1"]


def test_smooth_weighted_round_robin_order():
    balancer = WeightedRoundRobin({"a": 5, "b": 1, "c": 1})
    assert [balancer.acquire() for _ in range(7)] == ["a", "a", "b", "a", "c", "a", "a"]


def test_weighted_round_robin_matches_the_weights_exactly_each_cycle():
    weights = {"big": 4, "medium": 2, "small": 1}
    balancer = WeightedRoundRobin(weights)
    picks = Counter(balancer.acquire() for _ in range(7 * 100))
    assert picks == {"big": 400, "medium": 200, "small": 100}


def test_least_connections_picks_the_least_busy():
    balancer = LeastConnections(SERVERS)
    first, second, third = balancer.acquire(), balancer.acquire(), balancer.acquire()
    assert {first, second, third} == set(SERVERS)  # ties spread the load
    balancer.release("s2")
    assert balancer.acquire() == "s2"  # the only one with nothing in flight


def test_least_connections_breaks_ties_in_turn():
    balancer = LeastConnections(SERVERS)
    picks = []
    for _ in range(6):
        backend = balancer.acquire()
        picks.append(backend)
        balancer.release(backend)  # the pool is idle again before each pick
    assert picks == ["s1", "s2", "s3", "s1", "s2", "s3"]


def test_power_of_two_never_picks_the_single_busiest():
    balancer = PowerOfTwoChoices(["a", "b", "c", "d"], rng=random.Random(5))
    loads = {"a": 1, "b": 2, "c": 3, "d": 9}
    picks = Counter(balancer.pick(loads) for _ in range(2000))
    assert "d" not in picks
    assert picks["a"] > picks["b"] > picks["c"]  # less busy servers win more often


def test_power_of_two_is_repeatable_with_a_seed():
    def run(seed: int) -> list[str]:
        balancer = PowerOfTwoChoices(SERVERS, rng=random.Random(seed))
        return [balancer.acquire() for _ in range(20)]

    assert run(3) == run(3)


def test_pick_uses_the_given_loads_and_counts_nothing():
    balancer = LeastConnections(SERVERS)
    assert balancer.pick({"s1": 4, "s2": 0, "s3": 7}) == "s2"
    assert balancer.in_flight("s2") == 0


@pytest.mark.parametrize("balancer", every_kind(["only"]), ids=lambda b: type(b).__name__)
def test_a_single_backend_always_wins(balancer):
    assert [balancer.acquire() for _ in range(3)] == ["only"] * 3


@pytest.mark.parametrize("balancer", every_kind(), ids=lambda b: type(b).__name__)
def test_request_context_releases_even_on_error(balancer):
    with pytest.raises(RuntimeError):
        with balancer.request() as backend:
            assert balancer.in_flight(backend) == 1
            raise RuntimeError("the call failed")
    assert all(balancer.in_flight(name) == 0 for name in SERVERS)


@pytest.mark.parametrize("balancer", every_kind(), ids=lambda b: type(b).__name__)
def test_releasing_more_than_acquired_is_an_error(balancer):
    with pytest.raises(ValueError):
        balancer.release("s1")
    with pytest.raises(KeyError):
        balancer.release("unknown")


@pytest.mark.parametrize("make", [
    lambda: RoundRobin([]),
    lambda: LeastConnections(["a", "a"]),
    lambda: WeightedRoundRobin({"a": 0}),
    lambda: WeightedRoundRobin({"a": 1.5}),
])
def test_rejects_bad_setups(make):
    with pytest.raises(ValueError):
        make()


@pytest.mark.parametrize("kind", ["round", "weighted", "least", "two"])
def test_threads_acquiring_and_releasing_keep_counts_exact(kind):
    balancer = {
        "round": lambda: RoundRobin(SERVERS),
        "weighted": lambda: WeightedRoundRobin({"s1": 3, "s2": 2, "s3": 1}),
        "least": lambda: LeastConnections(SERVERS),
        "two": lambda: PowerOfTwoChoices(SERVERS, rng=random.Random(2)),
    }[kind]()
    peak = Counter()
    lock = threading.Lock()

    def worker() -> None:
        for _ in range(2000):
            with balancer.request() as backend:
                load = balancer.in_flight(backend)
                with lock:
                    peak[backend] = max(peak[backend], load)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(balancer.in_flight(name) == 0 for name in SERVERS)
    assert all(1 <= value <= 8 for value in peak.values())
