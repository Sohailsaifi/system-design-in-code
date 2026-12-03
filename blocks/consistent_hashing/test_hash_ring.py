import threading
from collections import Counter

import pytest

from blocks.consistent_hashing import HashRing, stable_hash

KEYS = [f"user:{i}" for i in range(5000)]
NODES = ["cache-a", "cache-b", "cache-c", "cache-d"]


def owners(ring: HashRing) -> dict[str, str]:
    return {key: ring.get_node(key) for key in KEYS}


def fixed_hash(points: dict[str, int]):
    """A hash function we control, so a test can place nodes and keys by hand."""
    return lambda text: points[text]


def test_stable_hash_is_the_same_in_every_process():
    # A fixed value: if this changes, every ring built before would reshuffle.
    assert stable_hash("hello") == 12085107955937391741
    assert 0 <= stable_hash("anything") < 2**64


def test_empty_ring_has_no_owner():
    with pytest.raises(LookupError):
        HashRing().get_node("user:1")


def test_a_single_node_owns_everything():
    ring = HashRing(["only"])
    assert set(owners(ring).values()) == {"only"}


def test_mapping_is_deterministic_and_ignores_insertion_order():
    first = HashRing(NODES)
    second = HashRing(reversed(NODES))
    assert owners(first) == owners(second)


def test_key_goes_to_the_first_point_at_or_after_its_hash():
    points = {"a#0": 100, "b#0": 200, "early": 50, "middle": 150, "exact": 200, "late": 250}
    ring = HashRing(["a", "b"], vnodes=1, hash_fn=fixed_hash(points))
    assert ring.get_node("early") == "a"
    assert ring.get_node("middle") == "b"
    assert ring.get_node("exact") == "b"
    assert ring.get_node("late") == "a"  # past the last point: wraps around


def test_adding_a_node_only_moves_keys_to_the_new_node():
    ring = HashRing(NODES)
    before = owners(ring)
    ring.add_node("cache-e")
    after = owners(ring)
    moved = [key for key in KEYS if before[key] != after[key]]
    assert moved, "the new node should take some keys"
    assert all(after[key] == "cache-e" for key in moved)
    # About 1/5 of the keys should move to the fifth node.
    assert 0.10 < len(moved) / len(KEYS) < 0.30


def test_removing_a_node_only_moves_the_keys_it_owned():
    ring = HashRing(NODES)
    before = owners(ring)
    ring.remove_node("cache-b")
    after = owners(ring)
    for key in KEYS:
        if before[key] != "cache-b":
            assert after[key] == before[key]
        else:
            assert after[key] != "cache-b"


def test_removed_keys_spread_over_all_remaining_nodes():
    ring = HashRing(NODES)
    before = owners(ring)
    ring.remove_node("cache-b")
    new_homes = {ring.get_node(key) for key in KEYS if before[key] == "cache-b"}
    assert new_homes == {"cache-a", "cache-c", "cache-d"}


def test_remove_then_add_restores_the_original_mapping():
    ring = HashRing(NODES)
    before = owners(ring)
    ring.remove_node("cache-c")
    ring.add_node("cache-c")
    assert owners(ring) == before


def test_more_virtual_nodes_give_a_more_even_spread():
    def spread(vnodes: int) -> float:
        counts = Counter(owners(HashRing(NODES, vnodes=vnodes)).values())
        return max(counts.values()) / min(counts.values())

    assert spread(200) < 1.25
    assert spread(1) > spread(200)


def test_weight_gives_a_proportionally_bigger_share():
    ring = HashRing()
    ring.add_node("big", weight=2)
    ring.add_node("small", weight=1)
    counts = Counter(owners(ring).values())
    assert 1.5 < counts["big"] / counts["small"] < 2.5


def test_get_nodes_returns_distinct_nodes_in_ring_order():
    points = {"a#0": 100, "a#1": 150, "b#0": 200, "c#0": 300, "key": 120}
    ring = HashRing(vnodes=1, hash_fn=fixed_hash(points))
    ring.add_node("a", weight=2)  # two points: a#0 and a#1
    ring.add_node("b")
    ring.add_node("c")
    # Clockwise from 120: a#1 (a), b#0 (b), c#0 (c), then the walk wraps
    # around to a#0, which is skipped because a is already chosen.
    assert ring.get_nodes("key", 3) == ["a", "b", "c"]
    assert ring.get_nodes("key", 1) == [ring.get_node("key")]


def test_get_nodes_rejects_impossible_counts():
    ring = HashRing(NODES)
    with pytest.raises(ValueError):
        ring.get_nodes("user:1", 5)
    with pytest.raises(ValueError):
        ring.get_nodes("user:1", 0)


def test_membership_helpers_and_errors():
    ring = HashRing(NODES)
    assert len(ring) == 4
    assert "cache-a" in ring
    assert ring.nodes == NODES
    with pytest.raises(ValueError):
        ring.add_node("cache-a")
    with pytest.raises(KeyError):
        ring.remove_node("cache-z")
    with pytest.raises(ValueError):
        ring.add_node("cache-e", weight=0)
    with pytest.raises(ValueError):
        HashRing(vnodes=0)


def test_lookups_stay_correct_while_nodes_join_and_leave():
    ring = HashRing(NODES)
    errors: list[BaseException] = []
    stop = threading.Event()

    def reader() -> None:
        try:
            while not stop.is_set():
                for key in KEYS[:200]:
                    assert ring.get_node(key) in {*NODES, "cache-e"}
        except BaseException as error:  # report any failure to the main thread
            errors.append(error)

    readers = [threading.Thread(target=reader) for _ in range(4)]
    for thread in readers:
        thread.start()
    for _ in range(50):
        ring.add_node("cache-e")
        ring.remove_node("cache-e")
    stop.set()
    for thread in readers:
        thread.join()

    assert errors == []
