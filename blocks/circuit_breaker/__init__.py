"""Circuit breaker: closed, open and half-open states with an injectable clock."""

from .circuit_breaker import CircuitBreaker, CircuitOpenError, State

__all__ = ["CircuitBreaker", "CircuitOpenError", "State"]
