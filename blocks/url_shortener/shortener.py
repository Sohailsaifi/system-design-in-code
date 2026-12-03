"""A URL shortener: base62 codes from a counter, plus custom aliases.

Every new long URL gets the next number from a counter, and its short code is
that number written in base 62 (0-9, a-z, A-Z). Two URLs never get the same
number, so they never get the same code: no random guessing, no "is this
code taken?" retries.

A single shared counter would be a bottleneck for many app servers, so each
server reserves a block of numbers (say 1,000 at a time) from a ticket
server and hands them out locally. Blocks never overlap, so codes from
different servers never collide either.
"""

from __future__ import annotations

import re
import threading
from urllib.parse import urlsplit

ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
BASE = len(ALPHABET)  # 62
_DIGIT_VALUE = {char: value for value, char in enumerate(ALPHABET)}

ALIAS_PATTERN = re.compile(r"[A-Za-z0-9_-]{3,30}")
RESERVED_ALIASES = frozenset({"admin", "api", "help", "login", "static"})


def encode(number: int) -> str:
    """Write a non-negative integer in base 62: 0 -> '0', 61 -> 'Z', 62 -> '10'."""
    if number < 0:
        raise ValueError(f"cannot encode a negative number: {number}")
    if number == 0:
        return ALPHABET[0]
    digits = []
    while number:
        number, remainder = divmod(number, BASE)
        digits.append(ALPHABET[remainder])
    return "".join(reversed(digits))


def decode(code: str) -> int:
    """Turn a base62 code back into its number."""
    if not code:
        raise ValueError("cannot decode an empty code")
    number = 0
    for char in code:
        if char not in _DIGIT_VALUE:
            raise ValueError(f"{char!r} is not a base62 digit")
        number = number * BASE + _DIGIT_VALUE[char]
    return number


class AliasTakenError(ValueError):
    """The custom alias already points somewhere."""


class TicketServer:
    """Hands out non-overlapping blocks of IDs. All app servers share one.

    In production this is one row in a database
    (UPDATE ... SET next_id = next_id + 1000 RETURNING next_id), or a Redis
    INCRBY. Each app server asks it once per block, not once per URL.
    """

    def __init__(self, block_size: int = 1000, first_id: int = 1) -> None:
        if block_size < 1:
            raise ValueError(f"block_size must be at least 1, got {block_size}")
        if first_id < 0:
            raise ValueError(f"first_id cannot be negative, got {first_id}")
        self.block_size = block_size
        self.blocks_handed_out = 0
        self._next_id = first_id
        self._lock = threading.Lock()

    def reserve(self) -> range:
        """Reserve the next block of IDs for one app server."""
        with self._lock:
            start = self._next_id
            self._next_id += self.block_size
            self.blocks_handed_out += 1
            return range(start, start + self.block_size)


class IdBlock:
    """Runs on one app server: hands out IDs from its reserved block.

    When the block runs out it reserves another. If the server crashes, the
    unused rest of its block is simply skipped: gaps are fine, duplicates
    are not.
    """

    def __init__(self, tickets: TicketServer) -> None:
        self._tickets = tickets
        self._next = 0
        self._end = 0  # empty until the first call reserves a block
        self._lock = threading.Lock()

    def next_id(self) -> int:
        with self._lock:
            if self._next >= self._end:
                block = self._tickets.reserve()
                self._next, self._end = block.start, block.stop
            number = self._next
            self._next += 1
            return number


class UrlStore:
    """Stands in for the database table: short code -> long URL.

    `insert_if_absent` is atomic, like an INSERT into a table whose primary
    key is the code: if the code exists, the insert fails instead of
    overwriting. That one rule settles every collision between aliases and
    counter codes, even with many app servers sharing the store.
    """

    def __init__(self) -> None:
        self._urls: dict[str, str] = {}
        self._first_code_for: dict[str, str] = {}  # long URL -> its first counter code
        self._lock = threading.Lock()

    def insert_if_absent(self, code: str, url: str) -> bool:
        with self._lock:
            if code in self._urls:
                return False
            self._urls[code] = url
            return True

    def get(self, code: str) -> str | None:
        with self._lock:
            return self._urls.get(code)

    def remember_code(self, url: str, code: str) -> None:
        with self._lock:
            self._first_code_for.setdefault(url, code)

    def code_for(self, url: str) -> str | None:
        with self._lock:
            return self._first_code_for.get(url)

    def __len__(self) -> int:
        with self._lock:
            return len(self._urls)


class UrlShortener:
    """The service: shorten() makes a code, resolve() follows one."""

    def __init__(self, ids: IdBlock | None = None, store: UrlStore | None = None) -> None:
        self._ids = ids if ids is not None else IdBlock(TicketServer())
        self.store = store if store is not None else UrlStore()

    def shorten(self, url: str, alias: str | None = None) -> str:
        """Return a short code for `url`, or claim `alias` for it."""
        _check_url(url)
        if alias is not None:
            _check_alias(alias)
            if not self.store.insert_if_absent(alias, url):
                raise AliasTakenError(f"the alias {alias!r} is already taken")
            return alias
        # The same long URL gets the same code back. This is best effort: two
        # servers shortening the same new URL at the same moment may both make
        # a code. Both codes work, so that is harmless.
        existing = self.store.code_for(url)
        if existing is not None:
            return existing
        while True:
            code = encode(self._ids.next_id())
            # Someone may have claimed this exact code as a custom alias
            # earlier (an alias like "abc" is also a valid base62 number).
            # Then this number is skipped and the next one tried.
            if self.store.insert_if_absent(code, url):
                self.store.remember_code(url, code)
                return code

    def resolve(self, code: str) -> str:
        """The long URL behind `code`. Raises KeyError if there is none."""
        url = self.store.get(code)
        if url is None:
            raise KeyError(f"no URL for code {code!r}")
        return url


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"not an http or https URL: {url!r}")


def _check_alias(alias: str) -> None:
    if not ALIAS_PATTERN.fullmatch(alias):
        raise ValueError("an alias must be 3 to 30 letters, digits, '-' or '_'")
    if alias.lower() in RESERVED_ALIASES:
        raise ValueError(f"{alias!r} is reserved")
