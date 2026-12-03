"""Snowflake IDs: unique, time-ordered 64-bit IDs with no central server.

Layout, from the most significant bit:

    1 bit    always 0, so the ID fits a signed 64-bit integer as a positive number
    41 bits  milliseconds since a custom epoch (about 69 years of IDs)
    10 bits  machine id (up to 1,024 generators)
    12 bits  sequence number within one millisecond (4,096 IDs per ms)

The timestamp sits in the high bits, so sorting IDs sorts them by creation
time. Each machine has its own id, so two machines can never produce the same
ID, and they never need to talk to each other.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

TIMESTAMP_BITS = 41
MACHINE_BITS = 10
SEQUENCE_BITS = 12

MAX_TIMESTAMP = (1 << TIMESTAMP_BITS) - 1
MAX_MACHINE_ID = (1 << MACHINE_BITS) - 1
MAX_SEQUENCE = (1 << SEQUENCE_BITS) - 1

MACHINE_SHIFT = SEQUENCE_BITS
TIMESTAMP_SHIFT = SEQUENCE_BITS + MACHINE_BITS

DEFAULT_EPOCH_MS = 1_735_689_600_000  # 2025-01-01 00:00:00 UTC


class ClockMovedBackwardsError(RuntimeError):
    """The wall clock jumped back too far to wait out safely."""


@dataclass(frozen=True)
class SnowflakeParts:
    """The three fields packed inside an ID."""

    timestamp_ms: int  # Unix time in milliseconds
    machine_id: int
    sequence: int

    @property
    def created_at(self) -> datetime:
        return datetime.fromtimestamp(self.timestamp_ms / 1000, tz=timezone.utc)


def wall_clock_ms() -> int:
    """Unix time in milliseconds.

    Snowflake uses the wall clock on purpose: IDs from different machines must
    be comparable in time. The wall clock is also the one that can jump
    backwards (an NTP correction, say), which is why the generator checks.
    """
    return time.time_ns() // 1_000_000


def parse_id(snowflake: int, epoch_ms: int = DEFAULT_EPOCH_MS) -> SnowflakeParts:
    """Unpack an ID into its timestamp, machine id and sequence number."""
    return SnowflakeParts(
        timestamp_ms=(snowflake >> TIMESTAMP_SHIFT) + epoch_ms,
        machine_id=(snowflake >> MACHINE_SHIFT) & MAX_MACHINE_ID,
        sequence=snowflake & MAX_SEQUENCE,
    )


class SnowflakeGenerator:
    """Hands out strictly increasing, unique IDs for one machine.

    If the clock moves backwards by at most `max_backward_ms`, the generator
    waits for it to catch up. If it moves back further than that, waiting would
    stall the service, so next_id() raises ClockMovedBackwardsError instead of
    risking a duplicate ID.
    """

    def __init__(
        self,
        machine_id: int,
        epoch_ms: int = DEFAULT_EPOCH_MS,
        clock: Callable[[], int] = wall_clock_ms,
        sleep: Callable[[float], None] = time.sleep,
        max_backward_ms: int = 10,
    ) -> None:
        if not 0 <= machine_id <= MAX_MACHINE_ID:
            raise ValueError(f"machine_id must be between 0 and {MAX_MACHINE_ID}, got {machine_id}")
        if max_backward_ms < 0:
            raise ValueError("max_backward_ms cannot be negative")
        self.machine_id = machine_id
        self.epoch_ms = epoch_ms
        self.max_backward_ms = max_backward_ms
        self._clock = clock
        self._sleep = sleep
        self._last_ms = -1
        self._sequence = 0
        self._lock = threading.Lock()

    def next_id(self) -> int:
        """The next ID: larger than every ID this generator returned before."""
        with self._lock:
            now = self._clock()
            if now < self._last_ms:
                now = self._recover_from_rollback(now)
            if now == self._last_ms:
                self._sequence = (self._sequence + 1) & MAX_SEQUENCE
                if self._sequence == 0:
                    # All 4,096 sequence numbers of this millisecond are used.
                    now = self._wait_until(self._last_ms + 1)
            else:
                self._sequence = 0
            self._last_ms = now
            return self._pack(now)

    def _recover_from_rollback(self, now: int) -> int:
        behind = self._last_ms - now
        if behind > self.max_backward_ms:
            raise ClockMovedBackwardsError(
                f"clock moved back {behind} ms, more than the {self.max_backward_ms} ms"
                " this generator will wait out"
            )
        # Wait until the clock is back where it was. The sequence number then
        # carries on from where it stopped, so no ID repeats.
        return self._wait_until(self._last_ms)

    def _wait_until(self, target_ms: int) -> int:
        now = self._clock()
        while now < target_ms:
            self._sleep((target_ms - now) / 1000)
            now = self._clock()
        return now

    def _pack(self, now_ms: int) -> int:
        elapsed = now_ms - self.epoch_ms
        if elapsed < 0:
            raise ValueError("the clock is earlier than the epoch")
        if elapsed > MAX_TIMESTAMP:
            raise OverflowError("41 bits of milliseconds have run out for this epoch")
        return (elapsed << TIMESTAMP_SHIFT) | (self.machine_id << MACHINE_SHIFT) | self._sequence
