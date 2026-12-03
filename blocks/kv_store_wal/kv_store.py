"""A key-value store with a write-ahead log (WAL) and crash recovery.

The data lives in a dict in memory, which is fast but vanishes in a crash. So
every change is first appended to a log file and pushed to disk, and only
then applied to the dict. That is the write-ahead rule: log first, then
apply. After a crash, replaying the log rebuilds the dict.

Each log record is one line:

    <crc32 of the JSON, as 8 hex digits> <JSON>

The checksum catches a record that was only half written when the power went
out (a "torn write"). Recovery replays records until the first one that is
incomplete or fails its checksum, and cuts the file there.

The log grows with every write, so compact() saves the current data as a
snapshot file and starts a fresh, empty log. Recovery then means: load the
snapshot, then replay the log on top of it.
"""

from __future__ import annotations

import json
import os
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WAL_NAME = "wal.log"
SNAPSHOT_NAME = "snapshot.json"


@dataclass(frozen=True)
class RecoveryReport:
    """What happened when the store opened."""

    snapshot_keys: int  # keys loaded from the snapshot
    records_replayed: int  # log records applied on top of it
    bytes_discarded: int  # a torn or corrupt tail that was cut off


class KVStore:
    """A durable dict: string keys, JSON values, one directory on disk."""

    def __init__(self, directory: str | os.PathLike[str], fsync: bool = True) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._wal_path = self.directory / WAL_NAME
        self._snapshot_path = self.directory / SNAPSHOT_NAME
        self._fsync = fsync
        self._data: dict[str, Any] = {}
        self._lock = threading.Lock()
        self.recovery = self._recover()
        self._wal = open(self._wal_path, "ab")

    # Reads come straight from memory.

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return key in self._data

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def items(self) -> list[tuple[str, Any]]:
        with self._lock:
            return list(self._data.items())

    # Writes go to the log first.

    def put(self, key: str, value: Any) -> None:
        """Store `value` (anything JSON can encode) under `key`, durably."""
        with self._lock:
            self._append({"op": "put", "key": key, "value": value})
            self._data[key] = value  # only after the record is safely on disk

    def delete(self, key: str) -> bool:
        """Remove `key`, durably. Returns True if it was there."""
        with self._lock:
            if key not in self._data:
                return False
            self._append({"op": "delete", "key": key})
            del self._data[key]
            return True

    def compact(self) -> None:
        """Save everything to a fresh snapshot, then empty the log."""
        with self._lock:
            temporary = self._snapshot_path.with_suffix(".tmp")
            with open(temporary, "w", encoding="utf-8") as file:
                json.dump(self._data, file)
                file.flush()
                os.fsync(file.fileno())
            # The rename is atomic: a crash leaves either the old snapshot or
            # the new one, never half of one.
            os.replace(temporary, self._snapshot_path)
            _fsync_directory(self.directory)
            # A crash right here leaves the new snapshot next to the old log.
            # That is safe: replaying a record that "sets" or "deletes" a key
            # twice gives the same result as once.
            self._wal.close()
            self._wal = open(self._wal_path, "wb")  # truncate to empty
            self._sync(self._wal)

    def close(self) -> None:
        with self._lock:
            self._wal.close()

    def __enter__(self) -> KVStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _append(self, record: dict[str, Any]) -> None:
        self._wal.write(_encode(record))
        self._sync(self._wal)

    def _sync(self, file: Any) -> None:
        # flush() moves the bytes from Python's buffer to the operating system,
        # which is enough to survive the process crashing. fsync() asks the OS
        # to put them on the disk itself, which is what survives a power cut.
        file.flush()
        if self._fsync:
            os.fsync(file.fileno())

    def _recover(self) -> RecoveryReport:
        if self._snapshot_path.exists():
            self._data = json.loads(self._snapshot_path.read_text(encoding="utf-8"))
        snapshot_keys = len(self._data)
        if not self._wal_path.exists():
            return RecoveryReport(snapshot_keys, 0, 0)

        raw = self._wal_path.read_bytes()
        replayed, good_bytes = 0, 0
        for line in raw.splitlines(keepends=True):
            record = _decode(line)
            if record is None:
                # A torn or corrupt record. Writes happen in order, so nothing
                # after it can be trusted either: stop here.
                break
            self._apply(record)
            replayed += 1
            good_bytes += len(line)
        discarded = len(raw) - good_bytes
        if discarded:
            os.truncate(self._wal_path, good_bytes)  # new records must follow good ones
        return RecoveryReport(snapshot_keys, replayed, discarded)

    def _apply(self, record: dict[str, Any]) -> None:
        if record["op"] == "put":
            self._data[record["key"]] = record["value"]
        else:
            self._data.pop(record["key"], None)


def _encode(record: dict[str, Any]) -> bytes:
    # ensure_ascii and compact separators keep each record on exactly one line:
    # a newline inside a value is written as the two characters \n.
    payload = json.dumps(record, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return b"%08x %s\n" % (zlib.crc32(payload), payload)


def _decode(line: bytes) -> dict[str, Any] | None:
    """Parse one log line, or return None if it is torn or corrupt."""
    if not line.endswith(b"\n") or len(line) < 10 or line[8:9] != b" ":
        return None
    checksum, payload = line[:8], line[9:-1]
    try:
        if int(checksum, 16) != zlib.crc32(payload):
            return None
        record = json.loads(payload)
    except ValueError:  # bad hex digits or bad JSON
        return None
    if not isinstance(record, dict) or record.get("op") not in ("put", "delete"):
        return None
    if not isinstance(record.get("key"), str) or (record["op"] == "put" and "value" not in record):
        return None
    return record


def _fsync_directory(directory: Path) -> None:
    """Make a rename inside `directory` durable (needed on Linux)."""
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:  # some platforms cannot open a directory; skip there
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
