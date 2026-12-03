"""Watch a circuit breaker protect callers from a payment gateway outage.

    python -m blocks.circuit_breaker.demo

The gateway is down from t = 10 s to t = 36 s, and a call arrives every
2 seconds. Time is simulated, so the output is the same on every run.
"""

from blocks.circuit_breaker import CircuitBreaker, CircuitOpenError, State

DOWN_FROM, DOWN_UNTIL = 10, 36
TIMEOUT_SECONDS = 2  # how long a caller waits before giving up on a dead gateway
CALL_TIMES = range(0, 58, 2)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class PaymentGateway:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.calls_while_down = 0

    def is_down(self) -> bool:
        return DOWN_FROM <= self.clock.now < DOWN_UNTIL

    def charge(self) -> str:
        if self.is_down():
            self.calls_while_down += 1
            raise TimeoutError(f"no response in {TIMEOUT_SECONDS} s")
        return "ok"


def main() -> None:
    clock = FakeClock()
    gateway = PaymentGateway(clock)
    changes: list[State] = []
    breaker = CircuitBreaker(
        failure_threshold=3,
        recovery_timeout=10,
        failure_exceptions=(TimeoutError,),
        clock=clock,
        on_state_change=lambda old, new: changes.append(new),
    )
    rejected_after_recovery = 0

    print(f"Payment gateway is down from t = {DOWN_FROM} s to t = {DOWN_UNTIL} s.")
    print("Breaker: opens after 3 failures in a row, tries again after 10 s.\n")
    print("  time  breaker    what happened to the call")
    for second in CALL_TIMES:
        clock.now = second
        state = breaker.state  # may turn open into half-open: time is up
        failures_before = breaker.failure_count
        changes.clear()
        try:
            breaker.call(gateway.charge)
            outcome = "trial call ok" if state is State.HALF_OPEN else "ok"
        except TimeoutError:
            if state is State.HALF_OPEN:
                outcome = "trial call timed out"
            else:
                outcome = f"timed out ({failures_before + 1} of 3 in a row)"
        except CircuitOpenError as error:
            outcome = f"rejected at once, retry in {error.retry_after:.0f} s"
            if not gateway.is_down():
                rejected_after_recovery += 1
        note = "".join(f"  -> breaker {new.value}" for new in changes)
        print(f"  {second:>2} s  {state.value:<9}  {outcome}{note}")

    without_breaker = sum(1 for second in CALL_TIMES if DOWN_FROM <= second < DOWN_UNTIL)
    with_breaker = gateway.calls_while_down
    print()
    print(f"Calls that hit the dead gateway:  {with_breaker} with the breaker,"
          f" {without_breaker} without")
    print(f"Time callers spent on timeouts:   {with_breaker * TIMEOUT_SECONDS} s with the breaker,"
          f" {without_breaker * TIMEOUT_SECONDS} s without")
    print(f"Calls rejected after the gateway had recovered: {rejected_after_recovery}")


if __name__ == "__main__":
    main()
