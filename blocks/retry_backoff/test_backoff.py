import random
import statistics

import pytest

from blocks.retry_backoff import Backoff, Jitter, retry, retrying


class Flaky:
    """Fails `failures` times with `error`, then returns "ok"."""

    def __init__(self, failures: int, error: BaseException | None = None) -> None:
        self.failures = failures
        self.error = error or ConnectionError("try again")
        self.calls = 0

    def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return "ok"


def test_plain_backoff_doubles_up_to_the_cap():
    policy = Backoff(base=0.1, cap=1.0, jitter=Jitter.NONE)
    assert [policy.delay(n) for n in range(1, 7)] == [0.1, 0.2, 0.4, 0.8, 1.0, 1.0]


def test_a_huge_retry_number_just_returns_the_cap():
    assert Backoff(base=0.1, cap=5.0, jitter=Jitter.NONE).delay(10_000) == 5.0


def test_full_jitter_stays_between_zero_and_the_ceiling():
    policy = Backoff(base=1.0, cap=8.0, jitter=Jitter.FULL, rng=random.Random(1))
    for retry_number in range(1, 8):
        ceiling = policy.ceiling(retry_number)
        samples = [policy.delay(retry_number) for _ in range(500)]
        assert all(0 <= s <= ceiling for s in samples)
        assert statistics.mean(samples) == pytest.approx(ceiling / 2, rel=0.15)


def test_equal_jitter_stays_in_the_upper_half():
    policy = Backoff(base=1.0, cap=8.0, jitter=Jitter.EQUAL, rng=random.Random(2))
    for retry_number in range(1, 8):
        ceiling = policy.ceiling(retry_number)
        samples = [policy.delay(retry_number) for _ in range(500)]
        assert all(ceiling / 2 <= s <= ceiling for s in samples)


def test_jitter_spreads_clients_that_failed_together():
    def first_waits(jitter: Jitter) -> set[float]:
        rng = random.Random(3)
        return {Backoff(base=1.0, jitter=jitter, rng=rng).delay(1) for _ in range(1000)}

    assert len(first_waits(Jitter.NONE)) == 1  # every client waits exactly the same
    assert len(first_waits(Jitter.FULL)) == 1000


def test_seeded_jitter_is_repeatable():
    def waits(seed: int) -> list[float]:
        policy = Backoff(rng=random.Random(seed))
        return [policy.delay(n) for n in range(1, 6)]

    assert waits(7) == waits(7)


@pytest.mark.parametrize("options", [{"base": 0}, {"base": -1}, {"base": 2, "cap": 1}])
def test_rejects_bad_backoff_settings(options):
    with pytest.raises(ValueError):
        Backoff(**options)


def test_retry_numbers_start_at_one():
    with pytest.raises(ValueError):
        Backoff().delay(0)


def test_returns_at_once_when_the_first_call_works():
    sleeps: list[float] = []
    assert retry(Flaky(0), sleep=sleeps.append) == "ok"
    assert sleeps == []


def test_retries_until_success_with_growing_waits():
    sleeps: list[float] = []
    flaky = Flaky(3)
    policy = Backoff(base=0.5, cap=10, jitter=Jitter.NONE)
    assert retry(flaky, attempts=5, backoff=policy, sleep=sleeps.append) == "ok"
    assert flaky.calls == 4
    assert sleeps == [0.5, 1.0, 2.0]


def test_gives_up_and_raises_the_last_error():
    sleeps: list[float] = []
    flaky = Flaky(10, TimeoutError("still down"))
    with pytest.raises(TimeoutError, match="still down"):
        retry(flaky, attempts=3, sleep=sleeps.append)
    assert flaky.calls == 3
    assert len(sleeps) == 2  # no pointless wait after the final attempt


def test_does_not_retry_errors_outside_retry_on():
    sleeps: list[float] = []
    flaky = Flaky(1, ValueError("bad card number"))
    with pytest.raises(ValueError):
        retry(flaky, retry_on=(ConnectionError, TimeoutError), sleep=sleeps.append)
    assert flaky.calls == 1
    assert sleeps == []


def test_reports_each_retry():
    seen = []
    policy = Backoff(base=1, cap=10, jitter=Jitter.NONE)
    retry(Flaky(2), backoff=policy, sleep=lambda _: None,
          on_retry=lambda attempt, error, wait: seen.append((attempt, type(error).__name__, wait)))
    assert seen == [(1, "ConnectionError", 1), (2, "ConnectionError", 2)]


def test_waits_at_least_as_long_as_the_server_asks():
    class TooManyRequests(Exception):
        retry_after = 30.0  # what a 429 response's Retry-After header said

    sleeps: list[float] = []
    retry(Flaky(1, TooManyRequests()), backoff=Backoff(base=0.1), sleep=sleeps.append)
    assert sleeps == [30.0]


def test_rejects_zero_attempts():
    with pytest.raises(ValueError):
        retry(Flaky(0), attempts=0)


def test_decorator_retries_and_keeps_the_function_name():
    flaky = Flaky(2)

    @retrying(attempts=3, sleep=lambda _: None)
    def fetch_order(order_id: str) -> str:
        """Fetch one order."""
        return f"{order_id}: {flaky()}"

    assert fetch_order("ord-17") == "ord-17: ok"
    assert fetch_order.__name__ == "fetch_order"
