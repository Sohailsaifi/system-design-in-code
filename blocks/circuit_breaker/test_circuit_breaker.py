import threading

import pytest

from blocks.circuit_breaker import CircuitBreaker, CircuitOpenError, State


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Service:
    """A fake dependency that counts how often it is really called."""

    def __init__(self) -> None:
        self.calls = 0
        self.healthy = True
        self._lock = threading.Lock()

    def __call__(self) -> str:
        with self._lock:  # threads may call at once; never lose a count
            self.calls += 1
        if not self.healthy:
            raise ConnectionError("service is down")
        return "ok"


def breaker_for_tests(clock: FakeClock, **options) -> CircuitBreaker:
    settings = {"failure_threshold": 3, "recovery_timeout": 10.0, "clock": clock}
    settings.update(options)
    return CircuitBreaker(**settings)


def fail(breaker: CircuitBreaker, service: Service, times: int) -> None:
    service.healthy = False
    for _ in range(times):
        with pytest.raises(ConnectionError):
            breaker.call(service)


def test_closed_breaker_passes_calls_and_results_through():
    breaker = breaker_for_tests(FakeClock())
    assert breaker.call(lambda x, y: x + y, 2, y=3) == 5
    assert breaker.state is State.CLOSED


def test_opens_after_the_threshold_of_failures_in_a_row():
    breaker, service = breaker_for_tests(FakeClock()), Service()
    fail(breaker, service, 2)
    assert breaker.state is State.CLOSED
    assert breaker.failure_count == 2
    fail(breaker, service, 1)
    assert breaker.state is State.OPEN


def test_a_success_resets_the_count():
    breaker, service = breaker_for_tests(FakeClock()), Service()
    fail(breaker, service, 2)
    service.healthy = True
    breaker.call(service)
    fail(breaker, service, 2)
    assert breaker.state is State.CLOSED  # never 3 failures in a row


def test_open_breaker_fails_fast_without_calling_the_service():
    clock = FakeClock()
    breaker, service = breaker_for_tests(clock), Service()
    fail(breaker, service, 3)
    calls_so_far = service.calls
    clock.now = 4.0
    with pytest.raises(CircuitOpenError) as raised:
        breaker.call(service)
    assert service.calls == calls_so_far
    assert raised.value.retry_after == pytest.approx(6.0)


def test_turns_half_open_after_the_timeout_and_a_good_trial_closes_it():
    clock = FakeClock()
    breaker, service = breaker_for_tests(clock), Service()
    fail(breaker, service, 3)
    clock.now = 9.999
    assert breaker.state is State.OPEN
    clock.now = 10.0
    assert breaker.state is State.HALF_OPEN
    service.healthy = True
    assert breaker.call(service) == "ok"
    assert breaker.state is State.CLOSED
    assert breaker.failure_count == 0


def test_a_failed_trial_reopens_for_a_fresh_full_timeout():
    clock = FakeClock()
    breaker, service = breaker_for_tests(clock), Service()
    fail(breaker, service, 3)
    clock.now = 10.0
    fail(breaker, service, 1)  # the trial call
    assert breaker.state is State.OPEN
    clock.now = 19.0
    assert breaker.state is State.OPEN  # 10 seconds from the failed trial, not from the first opening
    clock.now = 20.0
    assert breaker.state is State.HALF_OPEN


def test_half_open_lets_only_the_allowed_number_of_trials_through():
    clock = FakeClock()
    breaker, service = breaker_for_tests(clock, half_open_max_calls=1), Service()
    fail(breaker, service, 3)
    clock.now = 10.0

    trial_started, release_trial = threading.Event(), threading.Event()

    def slow_trial() -> str:
        trial_started.set()
        release_trial.wait(timeout=5)
        return "ok"

    worker = threading.Thread(target=breaker.call, args=(slow_trial,))
    worker.start()
    trial_started.wait(timeout=5)
    with pytest.raises(CircuitOpenError, match="busy"):
        breaker.call(service)  # the one trial slot is taken
    release_trial.set()
    worker.join()
    assert breaker.state is State.CLOSED


def test_exceptions_that_are_not_failures_pass_through_without_counting():
    clock = FakeClock()
    breaker = breaker_for_tests(clock, failure_exceptions=(ConnectionError, TimeoutError))

    def bad_input() -> None:
        raise ValueError("amount must be positive")

    for _ in range(10):
        with pytest.raises(ValueError):
            breaker.call(bad_input)
    assert breaker.state is State.CLOSED
    assert breaker.failure_count == 0


def test_an_ignored_exception_frees_the_trial_slot():
    clock = FakeClock()
    breaker, service = breaker_for_tests(clock, failure_exceptions=(ConnectionError,)), Service()
    fail(breaker, service, 3)
    clock.now = 10.0
    with pytest.raises(KeyError):
        breaker.call(lambda: {}["missing"])
    assert breaker.state is State.HALF_OPEN
    service.healthy = True
    assert breaker.call(service) == "ok"  # the slot was released, so this trial can run
    assert breaker.state is State.CLOSED


def test_a_slow_call_from_before_a_state_change_is_ignored():
    clock = FakeClock()
    breaker, service = breaker_for_tests(clock, failure_threshold=1), Service()
    started, release = threading.Event(), threading.Event()

    def slow_failure() -> None:
        started.set()
        release.wait(timeout=5)
        raise ConnectionError("finally timed out")

    def run_slow() -> None:
        with pytest.raises(ConnectionError):
            breaker.call(slow_failure)

    slow = threading.Thread(target=run_slow)
    slow.start()  # starts while the breaker is closed
    started.wait(timeout=5)
    fail(breaker, service, 1)  # opens the breaker
    clock.now = 10.0
    service.healthy = True
    breaker.call(service)  # a good trial closes it again
    release.set()
    slow.join()
    # The old call's failure belongs to an earlier generation, so it must not
    # reopen a breaker that has already recovered.
    assert breaker.state is State.CLOSED


def test_reports_every_state_change():
    clock = FakeClock()
    changes = []
    breaker = breaker_for_tests(clock, on_state_change=lambda old, new: changes.append((old, new)))
    service = Service()
    fail(breaker, service, 3)
    clock.now = 10.0
    service.healthy = True
    breaker.call(service)
    assert changes == [
        (State.CLOSED, State.OPEN),
        (State.OPEN, State.HALF_OPEN),
        (State.HALF_OPEN, State.CLOSED),
    ]


def test_works_as_a_decorator():
    breaker = breaker_for_tests(FakeClock())

    @breaker
    def fetch_balance(account: str) -> int:
        """Look up a balance."""
        return 500

    assert fetch_balance("acct-1") == 500
    assert fetch_balance.__name__ == "fetch_balance"


@pytest.mark.parametrize("options", [
    {"failure_threshold": 0},
    {"recovery_timeout": 0},
    {"half_open_max_calls": 0},
])
def test_rejects_bad_settings(options):
    with pytest.raises(ValueError):
        CircuitBreaker(**options)


def test_many_threads_hitting_a_dead_service():
    breaker = CircuitBreaker(failure_threshold=5, recovery_timeout=60)
    service = Service()
    service.healthy = False
    outcomes: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        for _ in range(50):
            try:
                breaker.call(service)
                result = "ok"
            except ConnectionError:
                result = "failed"
            except CircuitOpenError:
                result = "rejected"
            with lock:
                outcomes.append(result)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert breaker.state is State.OPEN
    assert len(outcomes) == 400
    assert outcomes.count("failed") == service.calls
    # Only calls already running when the breaker opened can get past the threshold.
    assert service.calls < 5 + 8
    assert outcomes.count("rejected") == 400 - service.calls
