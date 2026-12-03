# Snowflake IDs

Every order, message and payment needs an ID. A database auto-increment
column works until you have many database servers, and then every insert
must ask one central counter. Random UUIDs need no coordination, but they are
128 bits and land in random places in an index.

A Snowflake ID is a 64-bit integer that any server can generate on its own,
that never collides with another server's IDs, and that sorts by creation
time. The scheme was published by Twitter, and many systems use variations of
it.

## When to use it

- Primary keys in a sharded or multi-region database, without a central
  counter.
- IDs that should sort by time: messages in a chat, events in a feed, orders.
- Anywhere you want a compact 64-bit key (a `BIGINT`) that keeps B-tree
  inserts near the end of the index, like an auto-increment would.

## How it works

The 64 bits are split into four fields:

```mermaid
flowchart LR
    S["1 bit: always 0"] --- T["41 bits: milliseconds since the epoch"] --- M["10 bits: machine id"] --- Q["12 bits: sequence"]
```

- **Sign bit, always 0**, so the ID is a positive number even in languages
  that only have signed 64-bit integers.
- **41 bits of time**: milliseconds since a custom epoch (here
  2025-01-01 UTC). Time is in the high bits, so comparing IDs compares
  creation times.
- **10 bits of machine id**: up to 1,024 generators, each configured with its
  own number. This is what makes IDs from different machines distinct without
  any communication.
- **12 bits of sequence**: a counter for IDs made in the same millisecond on
  the same machine, so 4,096 per millisecond.

The generator remembers the last millisecond it used and the sequence number:

```mermaid
flowchart TD
    A["next_id()"] --> B["now = clock()"]
    B --> C{"now earlier than the last ID's time?"}
    C -- "by at most max_backward_ms" --> W["sleep until the clock catches up"]
    C -- "by more" --> E["raise ClockMovedBackwardsError"]
    C -- "no" --> D{"same millisecond as the last ID?"}
    W --> D
    D -- "yes" --> F{"sequence + 1 wraps to 0?"}
    F -- "yes: all 4,096 used" --> N["wait for the next millisecond, sequence = 0"]
    F -- "no" --> P
    N --> P
    D -- "no" --> R["sequence = 0"]
    R --> P["pack: time << 22 | machine << 12 | sequence"]
```

**Clock rollback.** Snowflake uses the wall clock, because IDs from different
machines must be comparable in time. But the wall clock can jump backwards,
for example when NTP corrects a clock that ran fast. Issuing IDs with an
earlier timestamp could repeat IDs already handed out. So:

- a small jump back (up to `max_backward_ms`, 10 ms by default) is waited
  out: the generator sleeps until the clock passes the last timestamp again,
  then carries on with the sequence;
- a bigger jump raises `ClockMovedBackwardsError`. Stalling for seconds would
  hang every request, and a duplicate ID would be worse. The caller can fail
  the request or switch to another generator.

The clock and the sleep function are injectable, so the tests (and the demo)
control time exactly.

## Run the demo

```bash
python -m blocks.snowflake_ids.demo
```

```text
1. Inside one ID: 187128034099228672
   sign       0
   timestamp  00000101001100011001111111101001010000000
              = 44,614,800,000 ms after the epoch = 2026-06-01 09:00:00.000 UTC
   machine    0000000111 = 7
   sequence   000000000000 = 0

2. IDs sort by time: three in one millisecond, then one in the next
   187128034103422976   2026-06-01 09:00:00.001   sequence 0
   187128034103422977   2026-06-01 09:00:00.001   sequence 1
   187128034103422978   2026-06-01 09:00:00.001   sequence 2
   187128034107617280   2026-06-01 09:00:00.002   sequence 0
   strictly increasing: True

3. A burst: 10,000 IDs while the clock stands still
   used 3 milliseconds: 4,096 + 4,096 + 1,808
   the generator waited for a new millisecond 2 times
   all unique: True

4. The clock jumps backwards (the generator tolerates up to 10 ms)
   back 4 ms:     sleeps while catching up: 1; next ID still larger: True
   back 2,000 ms: ClockMovedBackwardsError
                  clock moved back 2000 ms, more than the 10 ms this generator will wait out

5. Limits of the 41 / 10 / 12 bit split
   IDs per millisecond per machine: 4,096 (so 4,096,000 per second)
   machines: 1,024
   timestamps run out on 2094-09-07 15:47:35.551 UTC, 69.7 years after the 2025-01-01 epoch
```

What to notice:

- **The fields are readable.** Section 1 decodes the bits back into the time,
  the machine and the sequence number.
- **Within a millisecond, the sequence breaks the tie.** The three IDs from
  `09:00:00.001` differ only in their last bits.
- **The sequence is a hard limit.** 10,000 IDs in a burst needed 3
  milliseconds; the generator paused twice rather than reuse a sequence
  number.
- **A small rollback costs a short pause; a big one is refused.** No ID was
  ever repeated.
- **The custom epoch buys time.** 41 bits of milliseconds last 69.7 years from
  whatever epoch you choose, so pick one close to your launch date.

## Use it

```python
>>> from blocks.snowflake_ids import SnowflakeGenerator, parse_id
>>> ids = SnowflakeGenerator(machine_id=7)  # uses the real wall clock
>>> first, second = ids.next_id(), ids.next_id()
>>> first < second
True
>>> parse_id(second).machine_id
7

>>> frozen = SnowflakeGenerator(machine_id=7, clock=lambda: 1_735_689_600_123)
>>> frozen.next_id()  # 123 ms after the epoch: 123 << 22 | 7 << 12 | 0
515928064
>>> parse_id(515928064)
SnowflakeParts(timestamp_ms=1735689600123, machine_id=7, sequence=0)
>>> parse_id(515928064).created_at.isoformat()
'2025-01-01T00:00:00.123000+00:00'

```

## Complexity

| Operation | Time | Notes |
| --- | --- | --- |
| `next_id` | O(1) | can wait up to 1 ms when a millisecond's 4,096 IDs are used up, or up to `max_backward_ms` after a small rollback |
| `parse_id` | O(1) | shifts and masks |
| Memory | O(1) | the last timestamp and the sequence number |

## Trade-offs

- **Machine ids must be unique.** Two generators with the same machine id will
  produce duplicates. Assign them from configuration, a coordination service
  (ZooKeeper, etcd) or a stable pod ordinal, and never reuse one while its old
  owner may still be running.
- **It trusts the clock.** Rollbacks are handled, but a machine whose clock
  runs far ahead will issue IDs "from the future", and nothing can go back to
  fix them. Configure NTP to slew (adjust gradually) rather than step.
- **Only roughly ordered across machines.** IDs from one machine are strictly
  increasing. Across machines, order is only as good as the clocks agree, and
  within one millisecond it follows the machine id, not real arrival order.
- **IDs leak information**: when something was created, by which machine, and
  roughly how busy that machine was. Do not use them where that matters.
- **JavaScript numbers are 64-bit floats**, exact only up to 2^53. Send these
  IDs to browsers as strings.
- **Alternatives**: UUIDv4 (random, 128 bits, no ordering), UUIDv7 (time
  ordered, 128 bits, no machine ids to manage), a ticket server handing out
  blocks of numbers (see the [`url_shortener`](../url_shortener/) block), or
  a plain auto-increment when one database is enough.

## How to explain it in an interview

1. "I need unique IDs across many servers without a central counter. I'd use
   a Snowflake-style 64-bit ID: 41 bits of milliseconds since a custom epoch,
   10 bits of machine id, 12 bits of per-millisecond sequence."
2. "Uniqueness comes from the machine id: no two generators share one. Within
   a machine, the sequence separates IDs in the same millisecond. That gives
   4,096 IDs per millisecond per machine."
3. "Because the timestamp is in the high bits, IDs sort by time, and inserts
   go to the end of the index like an auto-increment."
4. "If the sequence runs out, I wait for the next millisecond. If the clock
   goes backwards a little, I wait for it to catch up; if it goes back a lot,
   I refuse to generate rather than risk a duplicate."
5. "41 bits of milliseconds last about 69 years, so the epoch is set near the
   launch date."

Follow-up questions to expect:

- *How do servers get machine ids?* From configuration or a coordination
  service that hands out leases, so a crashed server's id is not reused while
  it might still be alive.
- *Need more throughput per machine?* Move bits from the machine id to the
  sequence (fewer machines, more IDs each), or run several generators per
  machine with different ids.
- *Why not UUIDs?* They need no coordination at all, but they are twice the
  size, and random UUIDs scatter inserts across the index.

## Files

- `snowflake.py`: `SnowflakeGenerator`, `parse_id` and the bit layout constants.
- `test_snowflake.py`: bit packing, sequence overflow, strict ordering, two machines sharing a clock, small and big rollbacks, the epoch limits, and 8 threads on the real clock.
- `demo.py`: the demo above.
