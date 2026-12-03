"""Size a Bloom filter, fill it, and measure its real false positive rate.

    python -m blocks.bloom_filter.demo

The hash function is deterministic, so the output is the same on every run.
"""

from blocks.bloom_filter import BloomFilter, expected_false_positive_rate

ITEMS = 10_000
TRIALS = 100_000  # names that were never added, used to count false positives


def false_positives(bloom: BloomFilter) -> int:
    return sum(f"guest_{i:06d}" in bloom for i in range(TRIALS))


def sizing() -> None:
    print(f"1. How big? A filter for {ITEMS:,} items")
    print("   target rate        bits      bytes   bits per item   hash functions")
    for rate in (0.1, 0.01, 0.001, 0.0001):
        bloom = BloomFilter(ITEMS, rate)
        print(f"   {rate:>11.2%}  {bloom.num_bits:>10,}  {bloom.size_in_bytes:>9,}"
              f"  {bloom.num_bits / ITEMS:>14.1f}  {bloom.num_hashes:>15}")
    print()


def measure() -> None:
    bloom = BloomFilter(ITEMS, 0.01)
    usernames = [f"user_{i:05d}" for i in range(ITEMS)]
    for name in usernames:
        bloom.add(name)
    raw_bytes = sum(len(name.encode()) for name in usernames)
    found = sum(name in bloom for name in usernames)
    wrong = false_positives(bloom)
    predicted = expected_false_positive_rate(bloom.num_bits, bloom.num_hashes, ITEMS)

    print(f"2. Add {ITEMS:,} usernames to the 1% filter ({bloom.size_in_bytes:,} bytes;"
          f" the names alone are {raw_bytes:,} bytes)")
    verdict = "no false negatives" if found == ITEMS else "FALSE NEGATIVES: that is a bug"
    print(f"   added names it finds:          {found:,} of {ITEMS:,} ({verdict})")
    print(f"   never-added names it 'finds':  {wrong:,} of {TRIALS:,} = {wrong / TRIALS:.2%}")
    print(f"   the formula predicted:         {predicted:.2%}")
    print(f"   bits set to 1:                 {bloom.fill_ratio():.1%}")
    print()


def overfill() -> None:
    print(f"3. Keep adding past the {ITEMS:,} it was sized for")
    print("   names added   bits set   false positives   formula")
    bloom = BloomFilter(ITEMS, 0.01)
    added = 0
    for target in (5_000, 10_000, 20_000, 40_000, 80_000):
        while added < target:
            bloom.add(f"user_{added:05d}")
            added += 1
        rate = false_positives(bloom) / TRIALS
        predicted = expected_false_positive_rate(bloom.num_bits, bloom.num_hashes, added)
        print(f"   {added:>11,}   {bloom.fill_ratio():>8.1%}   {rate:>15.2%}   {predicted:>7.2%}")


def main() -> None:
    sizing()
    measure()
    overfill()


if __name__ == "__main__":
    main()
