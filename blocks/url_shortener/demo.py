"""Shorten some URLs, claim custom aliases, and run three app servers at once.

    python -m blocks.url_shortener.demo

Everything is deterministic, so the output is the same on every run.
"""

from blocks.url_shortener import (
    IdBlock,
    TicketServer,
    UrlShortener,
    UrlStore,
    encode,
)


def base62() -> None:
    print("1. Base 62: numbers to short codes")
    for number in (1, 61, 62, 1_000_000, 62**7 - 1):
        print(f"   {number:>17,} -> {encode(number)}")
    for length in (6, 7, 8):
        print(f"   {length} characters give {62**length:,} codes")
    print()


def shorten_and_alias() -> None:
    print("2. One app server; the ticket server starts counting at 1,000,000")
    shortener = UrlShortener(IdBlock(TicketServer(first_id=1_000_000)))
    codes = []
    for url in ("https://example.com/trains/12951/live-status",
                "https://example.com/recipes/hyderabadi-biryani",
                "https://example.com/trains/12951/live-status"):
        codes.append(shortener.shorten(url))
        print(f"   {codes[-1]:<12} <- {url}")
    if codes[0] == codes[2]:
        print("   (the repeated URL got its first code back)")

    alias = shortener.shorten("https://example.com/cricket/final-scorecard", alias="final-score")
    print(f"   {alias:<12} <- custom alias, resolves to {shortener.resolve(alias)}")
    for attempt in ("final-score", "admin", "no spaces"):
        try:
            shortener.shorten("https://example.com/anything", alias=attempt)
        except ValueError as error:  # AliasTakenError is a ValueError too
            print(f"   alias {attempt!r}: refused, {error}")

    # Someone claims, as an alias, the exact code the counter will make next.
    upcoming = encode(1_000_002)
    shortener.shorten("https://example.com/squatter", alias=upcoming)
    code = shortener.shorten("https://example.com/next-new-link")
    print(f"   alias {upcoming!r} was claimed first, so the counter skipped it and made {code!r}")
    print()


def three_servers() -> None:
    print("3. Three app servers, one ticket server handing out blocks of 1,000 IDs")
    tickets, store = TicketServer(block_size=1_000, first_id=1_000_000), UrlStore()
    servers = {name: UrlShortener(IdBlock(tickets), store) for name in ("app-1", "app-2", "app-3")}
    made: dict[str, list[str]] = {name: [] for name in servers}
    for i in range(7_500):  # round robin, like a load balancer
        name = f"app-{i % 3 + 1}"
        made[name].append(servers[name].shorten(f"https://example.com/order/{i}"))
    for name, codes in made.items():
        print(f"   {name}: {len(codes):,} codes, first {codes[0]!r}, last {codes[-1]!r}")
    every_code = [code for codes in made.values() for code in codes]
    print(f"   distinct codes: {len(set(every_code)):,} of {len(every_code):,}")
    print(f"   trips to the ticket server: {tickets.blocks_handed_out} (one per block, not per URL)")


def main() -> None:
    base62()
    shorten_and_alias()
    three_servers()


if __name__ == "__main__":
    main()
