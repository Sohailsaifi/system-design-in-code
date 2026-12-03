"""Kill a process mid-work, tear a write in half, then compact the log.

    python -m blocks.kv_store_wal.demo

The crashes are real: a child Python process writes orders and then kills
itself with os._exit(), which skips every cleanup step, like kill -9.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from blocks.kv_store_wal import KVStore

REPO_ROOT = Path(__file__).resolve().parents[2]
ORDERS = 200

WAL_WORKER = """
import os, sys
from blocks.kv_store_wal import KVStore

store = KVStore(sys.argv[1])
for i in range(int(sys.argv[2])):
    store.put(f"order:{i}", {"status": "paid"})
os._exit(1)  # crash: no close(), no cleanup
"""

NAIVE_WORKER = """
import json, os, sys

class NaiveStore:
    '''Keeps data in a dict and saves it to a file in close().'''

    def __init__(self, path):
        self.path, self.data = path, {}

    def put(self, key, value):
        self.data[key] = value

    def close(self):
        with open(self.path, "w") as file:
            json.dump(self.data, file)

store = NaiveStore(os.path.join(sys.argv[1], "data.json"))
for i in range(int(sys.argv[2])):
    store.put(f"order:{i}", {"status": "paid"})
os._exit(1)  # crash before close()
"""


def run_worker(code: str, directory: Path) -> int:
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    command = [sys.executable, "-c", code, str(directory), str(ORDERS)]
    return subprocess.run(command, env=env).returncode


def crash(workdir: Path) -> Path:
    print(f"1. A worker writes {ORDERS} orders, then its process is killed")
    wal_dir, naive_dir = workdir / "wal", workdir / "naive"
    naive_dir.mkdir()
    wal_exit = run_worker(WAL_WORKER, wal_dir)
    with KVStore(wal_dir) as store:
        print(f"   with a write-ahead log:  exit code {wal_exit}, reopened with {len(store)}"
              f" of {ORDERS} orders ({store.recovery.records_replayed} log records replayed)")
    naive_exit = run_worker(NAIVE_WORKER, naive_dir)
    data_file = naive_dir / "data.json"
    survived = len(json.loads(data_file.read_text())) if data_file.exists() else 0
    print(f"   dict saved on close():   exit code {naive_exit}, data file written:"
          f" {data_file.exists()}, so {survived} of {ORDERS} orders survived")
    print()
    return wal_dir


def torn_write(wal_dir: Path, workdir: Path) -> None:
    print("2. The power fails halfway through writing a record")
    # Make a real log record for one more order, and keep only its first half.
    with KVStore(workdir / "scratch") as scratch:
        scratch.put(f"order:{ORDERS}", {"status": "paid"})
    record = (workdir / "scratch" / "wal.log").read_bytes()
    torn = record[: len(record) // 2]
    with open(wal_dir / "wal.log", "ab") as log:
        log.write(torn)
    print(f"   the log now ends with {len(torn)} bytes of a {len(record)} byte record: {torn.decode()!r}")
    with KVStore(wal_dir) as store:
        report = store.recovery
        print(f"   reopened: {report.records_replayed} records replayed,"
              f" {report.bytes_discarded} torn bytes cut off, {len(store)} orders")
        store.put(f"order:{ORDERS}", {"status": "paid"})
    with KVStore(wal_dir) as store:
        print(f"   writing again after recovery works: reopened with {len(store)} orders,"
              f" {store.recovery.bytes_discarded} bytes discarded")
    print()


def compaction(workdir: Path) -> None:
    print("3. Compaction (fsync is off here only to keep the demo quick; the files are the same)")
    directory = workdir / "compact"
    with KVStore(directory, fsync=False) as store:
        for i in range(1000):
            store.put(f"user:{i}", {"visits": 1})
        for i in range(500):
            store.put(f"user:{i}", {"visits": 2})
        for i in range(800, 1000):
            store.delete(f"user:{i}")
        log = (directory / "wal.log").read_bytes()
        print(f"   1,000 puts, 500 overwrites, 200 deletes: the log holds"
              f" {len(log.splitlines()):,} records ({len(log):,} bytes) for {len(store)} keys")
        store.compact()
        snapshot_bytes = (directory / "snapshot.json").stat().st_size
        print(f"   after compact(): snapshot.json is {snapshot_bytes:,} bytes,"
              f" wal.log is {(directory / 'wal.log').stat().st_size} bytes")
    with KVStore(directory) as store:
        report = store.recovery
        print(f"   reopened: {report.snapshot_keys} keys from the snapshot,"
              f" {report.records_replayed} log records replayed")


def main() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        workdir = Path(temporary)
        wal_dir = crash(workdir)
        torn_write(wal_dir, workdir)
        compaction(workdir)


if __name__ == "__main__":
    main()
