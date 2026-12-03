"""Watch keys move (or not) when cache servers join and leave.

    python -m blocks.consistent_hashing.demo

Compares a hash ring with the naive `hash(key) % number_of_servers`.
The hash function is deterministic, so the output is the same on every run.
"""

from collections import Counter

from blocks.consistent_hashing import HashRing, stable_hash

KEYS = [f"user:{i}" for i in range(10_000)]
SERVERS = ["cache-a", "cache-b", "cache-c", "cache-d"]


def ring_owners(ring: HashRing) -> dict[str, str]:
    return {key: ring.get_node(key) for key in KEYS}


def modulo_owners(servers: list[str]) -> dict[str, str]:
    return {key: servers[stable_hash(key) % len(servers)] for key in KEYS}


def moved(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return [key for key in KEYS if before[key] != after[key]]


def balance() -> None:
    print("1. Balance: 4 servers, 10,000 keys. Keys per server:")
    print("   virtual nodes  " + "  ".join(SERVERS) + "  busiest / quietest")
    for vnodes in (1, 10, 100, 1000):
        counts = Counter(ring_owners(HashRing(SERVERS, vnodes=vnodes)).values())
        cells = "  ".join(f"{counts[server]:>7,}" for server in SERVERS)
        ratio = max(counts.values()) / min(counts.values())
        print(f"   {vnodes:>13,}  {cells}  {ratio:>6.2f}")
    print()


def add_a_server() -> None:
    print("2. Add a fifth server, cache-e")
    ring = HashRing(SERVERS)
    before = ring_owners(ring)
    ring.add_node("cache-e")
    ring_moved = moved(before, ring_owners(ring))
    went_to_e = sum(1 for key in ring_moved if ring.get_node(key) == "cache-e")
    modulo_moved = moved(modulo_owners(SERVERS), modulo_owners([*SERVERS, "cache-e"]))

    print(f"   hash ring: {len(ring_moved):>5,} of 10,000 keys moved ({len(ring_moved) / 100:.1f}%),"
          f" {went_to_e:,} of them to cache-e")
    print(f"   hash % N:  {len(modulo_moved):>5,} of 10,000 keys moved ({len(modulo_moved) / 100:.1f}%)")
    print()


def remove_a_server() -> None:
    print("3. Remove cache-b (it crashed)")
    ring = HashRing(SERVERS)
    before = ring_owners(ring)
    ring.remove_node("cache-b")
    after = ring_owners(ring)
    ring_moved = moved(before, after)
    owned_by_b = sum(1 for key in KEYS if before[key] == "cache-b")
    from_b = sum(1 for key in ring_moved if before[key] == "cache-b")
    new_homes = Counter(after[key] for key in ring_moved)
    survivors = [server for server in SERVERS if server != "cache-b"]
    modulo_moved = moved(modulo_owners(SERVERS), modulo_owners(survivors))

    print(f"   hash ring: {len(ring_moved):>5,} keys moved, {from_b:,} of them from cache-b"
          f" (which owned {owned_by_b:,})")
    print("              new homes: " + ", ".join(f"{s} {new_homes[s]:,}" for s in survivors))
    print(f"   hash % N:  {len(modulo_moved):>5,} keys moved")
    print()


def replicas() -> None:
    print("4. Three replicas per key: get_nodes(key, 3) walks clockwise, skipping repeats")
    ring = HashRing(SERVERS)
    for number in range(5):
        key = f"user:{number}"
        print(f"   {key} -> {', '.join(ring.get_nodes(key, 3))}")


def main() -> None:
    balance()
    add_a_server()
    remove_a_server()
    replicas()


if __name__ == "__main__":
    main()
