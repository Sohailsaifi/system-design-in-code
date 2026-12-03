"""Generate Snowflake IDs, look inside one, and survive the clock jumping back.

    python -m blocks.snowflake_ids.demo

The demo uses a scripted clock: time moves only when the demo moves it, or
when the generator sleeps. So the output is the same on every run.
"""

from collections import Counter
from datetime import datetime, timezone

from blocks.snowflake_ids import (
    DEFAULT_EPOCH_MS,
    ClockMovedBackwardsError,
    SnowflakeGenerator,
    parse_id,
)
from blocks.snowflake_ids.snowflake import (
    MACHINE_BITS,
    MAX_MACHINE_ID,
    MAX_SEQUENCE,
    MAX_TIMESTAMP,
    SEQUENCE_BITS,
    TIMESTAMP_BITS,
)


class ScriptedClock:
    def __init__(self, now_ms: int) -> None:
        self.now_ms = now_ms
        self.sleeps = 0

    def __call__(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now_ms += max(1, round(seconds * 1000))


def utc(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def inside_one_id(ids: SnowflakeGenerator) -> None:
    snowflake = ids.next_id()
    bits = f"{snowflake:064b}"
    sign, stamp = bits[0], bits[1:1 + TIMESTAMP_BITS]
    machine = bits[1 + TIMESTAMP_BITS:1 + TIMESTAMP_BITS + MACHINE_BITS]
    sequence = bits[-SEQUENCE_BITS:]
    parts = parse_id(snowflake)
    print(f"1. Inside one ID: {snowflake}")
    print(f"   sign       {sign}")
    print(f"   timestamp  {stamp}")
    print(f"              = {parts.timestamp_ms - DEFAULT_EPOCH_MS:,} ms after the epoch"
          f" = {utc(parts.timestamp_ms)} UTC")
    print(f"   machine    {machine} = {parts.machine_id}")
    print(f"   sequence   {sequence} = {parts.sequence}")
    print()


def in_order(ids: SnowflakeGenerator, clock: ScriptedClock) -> None:
    print("2. IDs sort by time: three in one millisecond, then one in the next")
    clock.now_ms += 1
    batch = [ids.next_id() for _ in range(3)]
    clock.now_ms += 1
    batch.append(ids.next_id())
    for snowflake in batch:
        parts = parse_id(snowflake)
        print(f"   {snowflake}   {utc(parts.timestamp_ms)}   sequence {parts.sequence}")
    print(f"   strictly increasing: {all(a < b for a, b in zip(batch, batch[1:]))}")
    print()


def burst(ids: SnowflakeGenerator, clock: ScriptedClock) -> None:
    print("3. A burst: 10,000 IDs while the clock stands still")
    clock.now_ms += 1
    sleeps_before = clock.sleeps
    batch = [ids.next_id() for _ in range(10_000)]
    per_ms = Counter(parse_id(snowflake).timestamp_ms for snowflake in batch)
    spread = " + ".join(f"{count:,}" for _, count in sorted(per_ms.items()))
    print(f"   used {len(per_ms)} milliseconds: {spread}")
    print(f"   the generator waited for a new millisecond {clock.sleeps - sleeps_before} times")
    print(f"   all unique: {len(set(batch)) == len(batch)}")
    print()


def rollback(ids: SnowflakeGenerator, clock: ScriptedClock) -> None:
    print(f"4. The clock jumps backwards (the generator tolerates up to {ids.max_backward_ms} ms)")
    clock.now_ms += 1
    before = ids.next_id()
    clock.now_ms -= 4
    sleeps_before = clock.sleeps
    after = ids.next_id()
    print(f"   back 4 ms:     sleeps while catching up: {clock.sleeps - sleeps_before};"
          f" next ID still larger: {after > before}")
    clock.now_ms -= 2_000
    try:
        ids.next_id()
    except ClockMovedBackwardsError as error:
        print("   back 2,000 ms: ClockMovedBackwardsError")
        print(f"                  {error}")
    print()


def limits() -> None:
    print("5. Limits of the 41 / 10 / 12 bit split")
    print(f"   IDs per millisecond per machine: {MAX_SEQUENCE + 1:,}"
          f" (so {(MAX_SEQUENCE + 1) * 1000:,} per second)")
    print(f"   machines: {MAX_MACHINE_ID + 1:,}")
    print(f"   timestamps run out on {utc(DEFAULT_EPOCH_MS + MAX_TIMESTAMP)} UTC,"
          f" {MAX_TIMESTAMP / (1000 * 60 * 60 * 24 * 365.25):.1f} years after the 2025-01-01 epoch")


def main() -> None:
    start = datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc)
    clock = ScriptedClock(int(start.timestamp() * 1000))
    ids = SnowflakeGenerator(machine_id=7, clock=clock, sleep=clock.sleep)
    inside_one_id(ids)
    in_order(ids, clock)
    burst(ids, clock)
    rollback(ids, clock)
    limits()


if __name__ == "__main__":
    main()
