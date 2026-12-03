import threading

import pytest

from blocks.url_shortener import (
    AliasTakenError,
    IdBlock,
    TicketServer,
    UrlShortener,
    UrlStore,
    decode,
    encode,
)


@pytest.mark.parametrize("number, code", [
    (0, "0"), (9, "9"), (10, "a"), (35, "z"), (36, "A"), (61, "Z"),
    (62, "10"), (3843, "ZZ"), (3844, "100"),
])
def test_encode_known_values(number, code):
    assert encode(number) == code
    assert decode(code) == number


def test_encode_and_decode_round_trip():
    for number in [*range(5000), 62**6 - 1, 62**6, 2**63 - 1]:
        assert decode(encode(number)) == number


def test_code_length_grows_with_powers_of_62():
    assert len(encode(62**6 - 1)) == 6
    assert len(encode(62**6)) == 7


def test_bad_input_is_rejected():
    with pytest.raises(ValueError):
        encode(-1)
    with pytest.raises(ValueError):
        decode("ab-c")
    with pytest.raises(ValueError):
        decode("")


def test_ticket_server_hands_out_back_to_back_blocks():
    tickets = TicketServer(block_size=100, first_id=1)
    assert tickets.reserve() == range(1, 101)
    assert tickets.reserve() == range(101, 201)
    assert tickets.blocks_handed_out == 2


def test_id_block_uses_its_block_then_reserves_another():
    tickets = TicketServer(block_size=3, first_id=10)
    ids = IdBlock(tickets)
    assert [ids.next_id() for _ in range(5)] == [10, 11, 12, 13, 14]
    assert tickets.blocks_handed_out == 2


def test_servers_sharing_a_ticket_server_never_overlap():
    tickets = TicketServer(block_size=7)
    servers = [IdBlock(tickets) for _ in range(3)]
    seen = [servers[i % 3].next_id() for i in range(300)]
    assert len(set(seen)) == 300


def test_shorten_and_resolve():
    shortener = UrlShortener()
    code = shortener.shorten("https://example.com/trains/12951")
    assert shortener.resolve(code) == "https://example.com/trains/12951"
    with pytest.raises(KeyError):
        shortener.resolve("nope")


def test_codes_follow_the_counter():
    shortener = UrlShortener(IdBlock(TicketServer(first_id=61)))
    first = shortener.shorten("https://example.com/a")
    second = shortener.shorten("https://example.com/b")
    assert (first, second) == ("Z", "10")


def test_the_same_url_gets_the_same_code():
    shortener = UrlShortener()
    first = shortener.shorten("https://example.com/menu")
    assert shortener.shorten("https://example.com/menu") == first
    assert shortener.shorten("https://example.com/cart") != first


def test_custom_alias():
    shortener = UrlShortener()
    assert shortener.shorten("https://example.com/final", alias="ipl-final") == "ipl-final"
    assert shortener.resolve("ipl-final") == "https://example.com/final"
    with pytest.raises(AliasTakenError):
        shortener.shorten("https://example.com/other", alias="ipl-final")


@pytest.mark.parametrize("alias", ["ab", "x" * 31, "has space", "slash/es", "admin", "API"])
def test_invalid_or_reserved_aliases_are_rejected(alias):
    with pytest.raises(ValueError):
        UrlShortener().shorten("https://example.com", alias=alias)


def test_the_counter_skips_a_code_already_taken_as_an_alias():
    # "abc" is a valid base62 number (39134). Start the counter just before it.
    shortener = UrlShortener(IdBlock(TicketServer(first_id=decode("abc") - 1)))
    shortener.shorten("https://example.com/squatter", alias="abc")
    first = shortener.shorten("https://example.com/one")
    second = shortener.shorten("https://example.com/two")
    assert first == encode(decode("abc") - 1)
    assert second == "abd"  # "abc" was skipped
    assert shortener.resolve("abc") == "https://example.com/squatter"


def test_an_alias_cannot_take_over_a_counter_code():
    shortener = UrlShortener(IdBlock(TicketServer(first_id=decode("aaa"))))
    assert shortener.shorten("https://example.com/original") == "aaa"
    with pytest.raises(AliasTakenError):
        shortener.shorten("https://example.com/hijack", alias="aaa")
    assert shortener.resolve("aaa") == "https://example.com/original"


@pytest.mark.parametrize("url", ["example.com", "ftp://example.com/file", "https://", "javascript:alert(1)"])
def test_rejects_urls_that_are_not_http(url):
    with pytest.raises(ValueError):
        UrlShortener().shorten(url)


def test_many_threads_on_many_servers_never_collide():
    tickets, store = TicketServer(block_size=50), UrlStore()
    servers = [UrlShortener(IdBlock(tickets), store) for _ in range(3)]
    codes: list[str] = []
    lock = threading.Lock()

    def worker(number: int) -> None:
        server = servers[number % 3]
        mine = [server.shorten(f"https://example.com/{number}/{i}") for i in range(300)]
        with lock:
            codes.extend(mine)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(9)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(codes) == len(set(codes)) == 2700
    assert len(store) == 2700
    assert servers[0].resolve(codes[-1]).startswith("https://example.com/")
