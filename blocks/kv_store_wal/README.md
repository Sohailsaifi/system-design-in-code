# Key-value store with a write-ahead log

A dict in memory is the fastest store there is, until the process crashes
and every key is gone. A write-ahead log (WAL) fixes that with one rule:
**before changing anything in memory, append the change to a log file on
disk.** If the process dies, the log is still there, and replaying it
rebuilds the data exactly.

PostgreSQL's WAL, SQLite's WAL mode and Redis's append-only file are all
built on this rule. This block is a small, complete version: checksummed
records, recovery from torn writes, and compaction with snapshots.

## When to use it

- Any store that keeps data in memory but must not lose acknowledged writes.
- The "commit log" inside databases, message brokers and replicated systems:
  replicas stay in sync by replaying the same log.
- Whenever a crash can happen in the middle of an update and you need a clear
  answer about what was saved.

## How it works

**Writing.** `put()` and `delete()` turn the change into one line of text,
append it to `wal.log`, flush it and `fsync` it, and only then update the
dict. When `put()` returns, the change is on disk.

```mermaid
sequenceDiagram
    participant C as Caller
    participant S as KVStore
    participant L as wal.log on disk
    participant M as dict in memory
    C->>S: put("order:7", {"status": "paid"})
    S->>L: append one record line
    S->>L: flush, then fsync
    S->>M: data["order:7"] = {"status": "paid"}
    S-->>C: return: the write is durable
```

`flush()` moves the bytes from Python's buffer to the operating system, which
is enough to survive the process crashing. `fsync()` asks the operating
system to put them on the disk itself, which is what survives a power cut.

**The record format.** Each record is one line: a CRC32 checksum of the JSON,
a space, and the JSON:

```text
c79e466a {"op":"put","key":"c","value":3}
```

JSON escapes newlines inside values, so one record is always exactly one
line. The checksum catches a record that was only partly written when the
power failed (a torn write), or that got damaged on disk.

**Recovering.** Opening the store loads the snapshot (if there is one), then
replays the log on top of it:

```mermaid
flowchart TD
    A["open the directory"] --> B{"snapshot.json exists?"}
    B -- "yes" --> C["load it into the dict"]
    B -- "no" --> D["start with an empty dict"]
    C --> E["read the next line of wal.log"]
    D --> E
    E --> F{"complete line with a good checksum?"}
    F -- "yes" --> G["apply it: put or delete"]
    G --> E
    F -- "no, or end of file" --> H["cut the file here and stop"]
```

Recovery stops at the first bad record, even if good-looking records follow.
Writes happen in order, so a record after a damaged one cannot be trusted to
make sense on its own. The file is cut at that point so that new records go
right after the last good one.

**Compacting.** The log keeps every change, including overwritten and deleted
keys, so it only grows. `compact()` writes the current dict to a temporary
file, fsyncs it, renames it over `snapshot.json` (a rename is atomic), and
then empties the log. If the process dies between the rename and emptying the
log, the next open replays the old log over the new snapshot. That is safe,
because every record says "set this key" or "delete this key", and doing that
twice has the same result as doing it once.

## Run the demo

```bash
python -m blocks.kv_store_wal.demo
```

The crashes are real: a child Python process writes orders and then kills
itself with `os._exit()`, which skips all cleanup, like `kill -9`.

```text
1. A worker writes 200 orders, then its process is killed
   with a write-ahead log:  exit code 1, reopened with 200 of 200 orders (200 log records replayed)
   dict saved on close():   exit code 1, data file written: False, so 0 of 200 orders survived

2. The power fails halfway through writing a record
   the log now ends with 33 bytes of a 66 byte record: 'f46cc467 {"op":"put","key":"order'
   reopened: 200 records replayed, 33 torn bytes cut off, 200 orders
   writing again after recovery works: reopened with 201 orders, 0 bytes discarded

3. Compaction (fsync is off here only to keep the demo quick; the files are the same)
   1,000 puts, 500 overwrites, 200 deletes: the log holds 1,700 records (98,180 bytes) for 800 keys
   after compact(): snapshot.json is 21,490 bytes, wal.log is 0 bytes
   reopened: 800 keys from the snapshot, 0 log records replayed
```

What to notice:

- **The log saved everything.** The worker never closed the store, yet all
  200 orders came back. The store that only saved its dict on `close()` lost
  all 200.
- **A half-written record is ignored, not misread.** The torn tail failed the
  check, was cut off, and the order it belonged to was simply not there (it
  was never acknowledged). New writes then landed cleanly after the good
  records.
- **Compaction shrank the files from 98,180 bytes of log to a 21,490 byte
  snapshot**, because 900 of the 1,700 records described values that had since
  been overwritten or deleted. Reopening read 800 keys from the snapshot and
  had no log to replay.

## Use it

```python
>>> import tempfile
>>> from blocks.kv_store_wal import KVStore
>>> folder = tempfile.TemporaryDirectory()
>>> store = KVStore(folder.name)
>>> store.put("order:7", {"status": "paid"})
>>> store.get("order:7")
{'status': 'paid'}
>>> store.close()

>>> reopened = KVStore(folder.name)  # rebuilt from the log
>>> reopened.get("order:7"), reopened.recovery.records_replayed
({'status': 'paid'}, 1)
>>> reopened.compact()
>>> reopened.close()
>>> folder.cleanup()

```

`KVStore` also works as a context manager: `with KVStore(path) as store: ...`.

## Complexity

With `n` keys and a log of `r` records:

| Operation | Time | Notes |
| --- | --- | --- |
| `get` | O(1) | memory only |
| `put`, `delete` | O(1) plus one disk append and fsync | the fsync is the real cost |
| opening (recovery) | O(n + r) | load the snapshot, replay the log |
| `compact` | O(n) | writes every key once |
| Memory | O(n) | every key and value lives in RAM |

## Trade-offs

- **An fsync per write is slow.** Each `put` waits for the disk. Databases
  batch many writes into one fsync (group commit). Redis can instead fsync once
  a second, accepting that a crash may lose about the last second of writes.
  Note also that on
  macOS, `fsync` only reaches the drive's own cache, and `fcntl.F_FULLFSYNC`
  is needed to go all the way to permanent storage.
- **All data must fit in memory.** Storage engines built on LSM trees
  (LevelDB, RocksDB) use a WAL to protect an in-memory table, and regularly
  write that table out as sorted files on disk, so the data can grow far
  beyond RAM.
- **Compaction blocks writers here.** It holds the lock while writing the
  snapshot. Real systems snapshot in the background, for example Redis forks
  a child process that writes a copy while the parent keeps serving.
- **Stopping at the first bad record** may drop good records that came after
  it, in exchange for never applying changes out of order. Some databases
  offer recovery modes that choose differently.
- **One machine.** If the disk dies, the log dies with it. Replication sends
  the same log records to other machines, which replay them to stay in sync.

## How to explain it in an interview

1. "I keep the data in an in-memory hash map for fast reads, and make it
   durable with a write-ahead log: every write is appended to a log file and
   fsynced before I update the map and acknowledge the client."
2. "On restart, I replay the log from the start to rebuild the map. Each record
   has a checksum, so a record torn by a crash mid-write is detected, and I
   truncate the log there."
3. "Replaying works because records are idempotent: 'set key to value' or
   'delete key'."
4. "The log grows forever, so I periodically write a snapshot of the map
   (write to a temp file, fsync, atomic rename) and start a new log. Recovery
   becomes: load the snapshot, replay the short log."
5. "Fsync on every write limits throughput, so under load I'd batch writes into
   one fsync, which is group commit."

Follow-up questions to expect:

- *What if the process crashes during compaction?* Before the rename, the old
  snapshot and log are untouched. After the rename but before the log is
  emptied, replaying the old log over the new snapshot gives the same result.
- *Why not just write the whole map to disk on every change?* That costs O(n)
  per write. Appending one record costs O(1).
- *How does this relate to replication?* Send the same log records to a
  replica; it replays them in order and ends up with the same data.

## Files

- `kv_store.py`: `KVStore` and `RecoveryReport`.
- `test_kv_store.py`: reads and writes, recovery without close, a real killed subprocess, torn and corrupted records, stopping at the first bad record, compaction (including a crash between its two steps), awkward values, and 8 writer threads.
- `demo.py`: the demo above.
