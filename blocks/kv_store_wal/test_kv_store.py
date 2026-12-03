import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from blocks.kv_store_wal import KVStore

REPO_ROOT = Path(__file__).resolve().parents[2]


def wal(directory: Path) -> Path:
    return directory / "wal.log"


def test_put_get_delete(tmp_path):
    with KVStore(tmp_path) as store:
        store.put("order:1", {"status": "paid"})
        store.put("order:2", "cancelled")
        assert store.get("order:1") == {"status": "paid"}
        assert store.delete("order:2") is True
        assert store.delete("order:2") is False
        assert store.get("order:2", "gone") == "gone"
        assert len(store) == 1 and "order:1" in store


def test_a_fresh_directory_recovers_nothing(tmp_path):
    with KVStore(tmp_path / "new") as store:
        assert (store.recovery.snapshot_keys, store.recovery.records_replayed,
                store.recovery.bytes_discarded) == (0, 0, 0)


def test_data_survives_a_clean_restart(tmp_path):
    with KVStore(tmp_path) as store:
        store.put("a", 1)
        store.put("a", 2)  # last write wins
        store.put("b", 3)
        store.delete("b")
    with KVStore(tmp_path) as reopened:
        assert reopened.items() == [("a", 2)]
        assert reopened.recovery.records_replayed == 4


def test_data_survives_when_the_store_is_never_closed(tmp_path):
    crashed = KVStore(tmp_path)
    crashed.put("a", 1)
    crashed.put("b", 2)
    # No close(): the next open must rebuild everything from the log alone.
    with KVStore(tmp_path) as reopened:
        assert dict(reopened.items()) == {"a": 1, "b": 2}
    crashed.close()


def test_data_survives_a_killed_process(tmp_path):
    child = (
        "import os, sys\n"
        "from blocks.kv_store_wal import KVStore\n"
        "store = KVStore(sys.argv[1])\n"
        "for i in range(50):\n"
        "    store.put(f'order:{i}', i)\n"
        "os._exit(1)  # die at once: no close, no cleanup, like kill -9\n"
    )
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    result = subprocess.run([sys.executable, "-c", child, str(tmp_path)], env=env)
    assert result.returncode == 1
    with KVStore(tmp_path) as reopened:
        assert len(reopened) == 50
        assert reopened.get("order:49") == 49


def test_a_torn_last_record_is_cut_off(tmp_path):
    with KVStore(tmp_path) as store:
        store.put("a", 1)
        store.put("b", 2)
    good_size = wal(tmp_path).stat().st_size
    with open(wal(tmp_path), "ab") as file:
        file.write(b'1f2e3d4c {"op":"put","key":"c","va')  # power cut mid-write
    with KVStore(tmp_path) as reopened:
        assert dict(reopened.items()) == {"a": 1, "b": 2}
        assert reopened.recovery.bytes_discarded == 34
        assert wal(tmp_path).stat().st_size == good_size
        reopened.put("c", 3)  # new records must land right after the good ones
    with KVStore(tmp_path) as again:
        assert dict(again.items()) == {"a": 1, "b": 2, "c": 3}
        assert again.recovery.bytes_discarded == 0


def test_a_record_with_a_bad_checksum_is_not_trusted(tmp_path):
    with KVStore(tmp_path) as store:
        store.put("a", 1)
        store.put("b", 2)
    data = wal(tmp_path).read_bytes()
    wal(tmp_path).write_bytes(data.replace(b'"value":2', b'"value":9'))  # flip one byte
    with KVStore(tmp_path) as reopened:
        assert dict(reopened.items()) == {"a": 1}


def test_recovery_stops_at_the_first_bad_record(tmp_path):
    with KVStore(tmp_path) as store:
        for key in "abcd":
            store.put(key, key)
    lines = wal(tmp_path).read_bytes().splitlines(keepends=True)
    lines[1] = b"zzzzzzzz not a record\n"
    wal(tmp_path).write_bytes(b"".join(lines))
    with KVStore(tmp_path) as reopened:
        # "c" and "d" are fine on their own, but they came after a bad record,
        # and the log is only trusted up to its first bad record.
        assert dict(reopened.items()) == {"a": "a"}
        assert reopened.recovery.records_replayed == 1


def test_compaction_keeps_the_data_and_empties_the_log(tmp_path):
    with KVStore(tmp_path) as store:
        for i in range(100):
            store.put(f"k{i}", i)
        for i in range(50):
            store.delete(f"k{i}")
        store.compact()
        assert wal(tmp_path).stat().st_size == 0
        store.put("after", "compaction")
    with KVStore(tmp_path) as reopened:
        assert reopened.recovery.snapshot_keys == 50
        assert reopened.recovery.records_replayed == 1
        assert len(reopened) == 51
        assert reopened.get("k99") == 99 and "k0" not in reopened


def test_a_crash_between_snapshot_and_log_truncation_is_harmless(tmp_path):
    with KVStore(tmp_path) as store:
        store.put("a", 1)
        store.put("b", 2)
        store.delete("a")
        old_log = wal(tmp_path).read_bytes()
        store.compact()
    # Pretend the crash came after the new snapshot, before the log was emptied.
    wal(tmp_path).write_bytes(old_log)
    with KVStore(tmp_path) as reopened:
        assert dict(reopened.items()) == {"b": 2}  # replaying twice changes nothing


def test_awkward_values_round_trip(tmp_path):
    awkward = {"text": "line 1\nline 2", "rupees": "₹ 499", "nested": [1, {"x": None}]}
    with KVStore(tmp_path) as store:
        store.put("awkward", awkward)
    assert len(wal(tmp_path).read_bytes().splitlines()) == 1  # still one record per line
    with KVStore(tmp_path) as reopened:
        assert reopened.get("awkward") == awkward


def test_a_value_json_cannot_store_is_rejected_cleanly(tmp_path):
    with KVStore(tmp_path) as store:
        store.put("a", 1)
        with pytest.raises(TypeError):
            store.put("b", object())
        assert "b" not in store
    with KVStore(tmp_path) as reopened:
        assert dict(reopened.items()) == {"a": 1}


def test_concurrent_writers(tmp_path):
    store = KVStore(tmp_path, fsync=False)

    def writer(number: int) -> None:
        for i in range(100):
            store.put(f"w{number}:{i}", i)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    store.close()

    with KVStore(tmp_path) as reopened:
        assert len(reopened) == 800
        assert reopened.recovery.bytes_discarded == 0
        assert reopened.get("w7:99") == 99
