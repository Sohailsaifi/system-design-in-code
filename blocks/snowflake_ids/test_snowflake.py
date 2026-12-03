import threading
from datetime import datetime, timezone

import pytest

from blocks.snowflake_ids import (
    DEFAULT_EPOCH_MS,
    ClockMovedBackwardsError,
    SnowflakeGenerator,
    parse_id,
)

START_MS = DEFAULT_EPOCH_MS + 1_000_000


class FakeClock:
    """Milliseconds that move only when a test moves them, or when the
    generator sleeps (sleeping for x seconds moves the clock x seconds on)."""

    def __init__(self, now_ms: int = START_MS) -> None:
        self.now_ms = now_ms
        self.sleeps: list[float] = []

    def __call__(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now_ms += max(1, round(seconds * 1000))


def generator(clock: FakeClock, machine_id: int = 1, **options) -> SnowflakeGenerator:
    return SnowflakeGenerator(machine_id, clock=clock, sleep=clock.sleep, **options)


def test_packs_timestamp_machine_and_sequence_into_the_bits():
    clock = FakeClock(DEFAULT_EPOCH_MS + 5)
    first = generator(clock, machine_id=3).next_id()
    assert first == (5 << 22) | (3 << 12) | 0


def test_parse_reverses_packing():
    clock = FakeClock()
    ids = generator(clock, machine_id=1023)
    ids.next_id()
    parts = parse_id(ids.next_id())
    assert (parts.timestamp_ms, parts.machine_id, parts.sequence) == (START_MS, 1023, 1)


def test_created_at_is_the_utc_time():
    clock = FakeClock(DEFAULT_EPOCH_MS)
    parts = parse_id(generator(clock).next_id())
    assert parts.created_at == datetime(2025, 1, 1, tzinfo=timezone.utc)


def test_sequence_counts_within_a_millisecond_and_resets_after():
    clock = FakeClock()
    ids = generator(clock)
    same_ms = [parse_id(ids.next_id()).sequence for _ in range(3)]
    clock.now_ms += 1
    assert same_ms == [0, 1, 2]
    assert parse_id(ids.next_id()).sequence == 0


def test_running_out_of_sequence_numbers_waits_for_the_next_millisecond():
    clock = FakeClock()
    ids = generator(clock)
    batch = [ids.next_id() for _ in range(4097)]
    last = parse_id(batch[-1])
    assert last.timestamp_ms == START_MS + 1 and last.sequence == 0
    assert parse_id(batch[-2]).sequence == 4095
    assert len(clock.sleeps) == 1
    assert len(set(batch)) == 4097


def test_ids_strictly_increase():
    clock = FakeClock()
    ids = generator(clock)
    previous = -1
    for step in range(10_000):
        if step % 7 == 0:
            clock.now_ms += step % 3  # sometimes the same ms, sometimes later
        current = ids.next_id()
        assert current > previous
        previous = current


def test_two_machines_never_collide_even_with_the_same_clock():
    clock = FakeClock()
    first, second = generator(clock, machine_id=1), generator(clock, machine_id=2)
    a = {first.next_id() for _ in range(1000)}
    b = {second.next_id() for _ in range(1000)}
    assert not a & b


def test_a_small_rollback_waits_for_the_clock_to_catch_up():
    clock = FakeClock()
    ids = generator(clock, max_backward_ms=10)
    before = ids.next_id()
    clock.now_ms -= 3  # an NTP correction moves the clock back 3 ms
    after = ids.next_id()
    assert after > before
    assert clock.sleeps == [0.003]
    assert parse_id(after).timestamp_ms == START_MS
    assert parse_id(after).sequence == 1  # carried on, no repeat


def test_a_big_rollback_raises_instead_of_risking_duplicates():
    clock = FakeClock()
    ids = generator(clock, max_backward_ms=10)
    before = ids.next_id()
    clock.now_ms -= 5_000
    with pytest.raises(ClockMovedBackwardsError, match="5000 ms"):
        ids.next_id()
    clock.now_ms += 5_001  # once the clock is past the old time, IDs flow again
    assert ids.next_id() > before


def test_rejects_bad_machine_ids():
    with pytest.raises(ValueError):
        SnowflakeGenerator(-1)
    with pytest.raises(ValueError):
        SnowflakeGenerator(1024)
    with pytest.raises(ValueError):
        SnowflakeGenerator(1, max_backward_ms=-1)


def test_a_clock_before_the_epoch_is_an_error():
    clock = FakeClock(DEFAULT_EPOCH_MS - 1)
    with pytest.raises(ValueError):
        generator(clock).next_id()


def test_running_out_of_timestamp_bits_is_an_error():
    clock = FakeClock(DEFAULT_EPOCH_MS + 2**41)
    with pytest.raises(OverflowError):
        generator(clock).next_id()


def test_real_clock_ids_are_unique_and_increasing_across_threads():
    ids = SnowflakeGenerator(machine_id=5)
    per_thread: list[list[int]] = [[] for _ in range(8)]

    def worker(index: int) -> None:
        mine = per_thread[index]
        for _ in range(5000):
            mine.append(ids.next_id())

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    everything = [value for chunk in per_thread for value in chunk]
    assert len(set(everything)) == 40_000
    for chunk in per_thread:
        assert chunk == sorted(chunk)
    assert all(value < 2**63 for value in everything)
