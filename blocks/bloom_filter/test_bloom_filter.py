import math
import threading

import pytest

from blocks.bloom_filter import (
    BloomFilter,
    expected_false_positive_rate,
    optimal_num_bits,
    optimal_num_hashes,
)


def test_sizing_follows_the_formulas():
    # m = -1000 * ln(0.01) / (ln 2)^2 = 9585.06, rounded up; k = 9.586 * ln 2 = 6.64
    assert optimal_num_bits(1000, 0.01) == 9586
    assert optimal_num_hashes(9586, 1000) == 7
    bloom = BloomFilter(1000, 0.01)
    assert (bloom.num_bits, bloom.num_hashes) == (9586, 7)
    assert bloom.size_in_bytes == math.ceil(9586 / 8)


def test_a_lower_error_rate_costs_more_bits_and_hashes():
    loose = BloomFilter(10_000, 0.05)
    tight = BloomFilter(10_000, 0.001)
    assert tight.num_bits > loose.num_bits
    assert tight.num_hashes > loose.num_hashes


def test_the_formula_predicts_the_target_rate_at_design_size():
    bloom = BloomFilter(10_000, 0.01)
    predicted = expected_false_positive_rate(bloom.num_bits, bloom.num_hashes, 10_000)
    assert predicted == pytest.approx(0.01, rel=0.05)


def test_an_empty_filter_contains_nothing():
    bloom = BloomFilter(100)
    assert "anything" not in bloom
    assert bloom.fill_ratio() == 0


def test_never_gives_a_false_negative():
    bloom = BloomFilter(5000, 0.01)
    members = [f"member-{i}" for i in range(5000)]
    for item in members:
        bloom.add(item)
    assert all(item in bloom for item in members)
    assert bloom.count == 5000


def test_false_positive_rate_is_close_to_the_target():
    bloom = BloomFilter(5000, 0.01)
    for i in range(5000):
        bloom.add(f"member-{i}")
    false_positives = sum(f"outsider-{i}" in bloom for i in range(50_000))
    assert 0.005 < false_positives / 50_000 < 0.02


def test_about_half_the_bits_are_set_at_design_size():
    bloom = BloomFilter(5000, 0.01)
    for i in range(5000):
        bloom.add(f"member-{i}")
    assert 0.45 < bloom.fill_ratio() < 0.55


def test_overfilling_raises_the_false_positive_rate():
    bloom = BloomFilter(1000, 0.01)
    for i in range(1000):
        bloom.add(f"member-{i}")
    at_capacity = sum(f"outsider-{i}" in bloom for i in range(20_000))
    for i in range(1000, 5000):
        bloom.add(f"member-{i}")
    overfilled = sum(f"outsider-{i}" in bloom for i in range(20_000))
    assert overfilled > 10 * at_capacity


def test_str_and_utf8_bytes_are_the_same_item():
    bloom = BloomFilter(100)
    bloom.add("chai")
    assert b"chai" in bloom
    bloom.add("dosa".encode())
    assert "dosa" in bloom


def test_adding_twice_changes_nothing_but_the_count():
    bloom = BloomFilter(100)
    bloom.add("same")
    ratio = bloom.fill_ratio()
    bloom.add("same")
    assert bloom.fill_ratio() == ratio
    assert bloom.count == 2


@pytest.mark.parametrize("items, rate", [(0, 0.01), (-5, 0.01), (10, 0.0), (10, 1.0), (10, 1.5)])
def test_rejects_bad_settings(items, rate):
    with pytest.raises(ValueError):
        BloomFilter(items, rate)


def test_concurrent_adds_lose_no_bits():
    bloom = BloomFilter(40_000, 0.01)

    def worker(start: int) -> None:
        for i in range(start, start + 5000):
            bloom.add(f"item-{i}")

    threads = [threading.Thread(target=worker, args=(n * 5000,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(f"item-{i}" in bloom for i in range(40_000))
    assert bloom.count == 40_000
