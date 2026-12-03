# URL shortener

A URL shortener turns `https://example.com/trains/12951/live-status` into a
short code like `4c92`, and sends anyone who visits the short link to the
long URL. The core problem is making codes that are short and never collide,
even when many app servers create them at the same time.

This version gives every URL a number from a counter and writes that number
in base 62. App servers reserve blocks of numbers from a shared ticket server,
so they rarely need to coordinate, and users can claim custom aliases like
`final-score`.

## When to use it

- Short links for SMS, QR codes, printed posters and social posts, where long
  URLs are ugly or get cut off.
- Click tracking: every visit passes through your server first.
- More generally, the pattern behind it, "turn a counter into a compact,
  collision-free ID", works for invite codes, order numbers and file names.

## How it works

**Base 62.** The digits `0-9`, `a-z` and `A-Z` make 62 symbols, so a number
written in base 62 is short: `1,000,000` is `4c92`, and 7 characters cover
more than 3.5 trillion numbers. Encoding is repeated `divmod` by 62, exactly
like writing a number in base 10.

**The counter strategy.** Each new URL takes the next number, and its code is
that number in base 62. Different numbers give different codes, so there is
nothing to check and nothing to retry.

**Many app servers.** Asking one shared counter for every URL would make it a
bottleneck. So each app server reserves a whole block of numbers (1,000 here)
from a ticket server and hands them out from memory. The ticket server only
hears from an app server once per 1,000 URLs, and blocks never overlap, so
servers never produce the same code.

```mermaid
sequenceDiagram
    participant U as User
    participant A as App server
    participant T as Ticket server
    participant S as URL store
    U->>A: shorten(long URL)
    A->>T: reserve(), only when the current block is used up
    T-->>A: IDs 1,000,000 to 1,000,999
    A->>A: code = base62(next ID in the block)
    A->>S: insert_if_absent(code, long URL)
    S-->>A: inserted
    A-->>U: short code
```

**Custom aliases** go into the same store as counter codes. The store's
`insert_if_absent` works like an `INSERT` into a table whose primary key is
the code: it fails instead of overwriting. That single rule settles every
clash:

- an alias that is already taken is refused (`AliasTakenError`);
- an alias can never overwrite a counter code;
- if someone claimed, as an alias, the exact code the counter is about to
  produce (aliases like `4c94` are valid base62 numbers too), the insert
  fails and the counter moves on to the next number.

**Resolving** a code is one lookup in the store. A real service answers
`GET /4c92` with an HTTP redirect to the long URL.

## Run the demo

```bash
python -m blocks.url_shortener.demo
```

```text
1. Base 62: numbers to short codes
                   1 -> 1
                  61 -> Z
                  62 -> 10
           1,000,000 -> 4c92
   3,521,614,606,207 -> ZZZZZZZ
   6 characters give 56,800,235,584 codes
   7 characters give 3,521,614,606,208 codes
   8 characters give 218,340,105,584,896 codes

2. One app server; the ticket server starts counting at 1,000,000
   4c92         <- https://example.com/trains/12951/live-status
   4c93         <- https://example.com/recipes/hyderabadi-biryani
   4c92         <- https://example.com/trains/12951/live-status
   (the repeated URL got its first code back)
   final-score  <- custom alias, resolves to https://example.com/cricket/final-scorecard
   alias 'final-score': refused, the alias 'final-score' is already taken
   alias 'admin': refused, 'admin' is reserved
   alias 'no spaces': refused, an alias must be 3 to 30 letters, digits, '-' or '_'
   alias '4c94' was claimed first, so the counter skipped it and made '4c95'

3. Three app servers, one ticket server handing out blocks of 1,000 IDs
   app-1: 2,500 codes, first '4c92', last '4dPR'
   app-2: 2,500 codes, first '4cpa', last '4e5Z'
   app-3: 2,500 codes, first '4cFi', last '4em7'
   distinct codes: 7,500 of 7,500
   trips to the ticket server: 9 (one per block, not per URL)
```

What to notice:

- **Starting the counter at 1,000,000** gives 4-character codes from day one
  instead of `1`, `2`, `3`.
- **The counter skipped `4c94`** because an alias already held it. No code was
  overwritten.
- **Three servers, 7,500 codes, no collisions, and only 9 trips** to the
  ticket server: each server used 3 blocks (1,000 + 1,000 + 500 IDs).
  `app-2` started at `4cpa` because its first block began at 1,001,000.

## Use it

```python
>>> from blocks.url_shortener import IdBlock, TicketServer, UrlShortener, decode, encode
>>> encode(125), decode("21")  # 125 = 2 * 62 + 1
('21', 125)
>>> shortener = UrlShortener(IdBlock(TicketServer(first_id=1_000_000)))
>>> shortener.shorten("https://example.com/menu")
'4c92'
>>> shortener.resolve("4c92")
'https://example.com/menu'
>>> shortener.shorten("https://example.com/sale", alias="diwali-sale")
'diwali-sale'

```

To run several app servers in one process, give them the same
`TicketServer` and the same `UrlStore`, as section 3 of the demo does.

## Complexity

With `n` URLs stored:

| Operation | Time | Notes |
| --- | --- | --- |
| `encode`, `decode` | O(log n) | one step per character, and codes have about log62(n) characters |
| `shorten` | O(log n) | plus one ticket server call per block of IDs |
| `resolve` | O(1) | one key lookup |
| Memory | O(n) | one entry per code, plus the long URL to first code index |

## Trade-offs

- **Counter codes are predictable.** Anyone can try `4c92`, `4c93`, `4c94`
  and walk through every link, including ones meant to be private. If that
  matters, scramble the number with a reversible shuffle before encoding (for
  example, multiply by a large number that has no factor 2 or 31, modulo
  `62^7`), or use random codes.
- **Random codes** need no ticket server, but every insert must check for a
  collision and retry, and collisions get more frequent as the code space
  fills.
- **Hashing the long URL** (for example the first 7 characters of its hash)
  gives the same URL the same code for free, but different URLs can collide,
  so you still need a collision check.
- **The ticket server is a single point of failure.** Blocks soften this: an
  app server keeps working until its block runs out. You can also run two
  ticket servers, one handing out odd numbers and one even.
- **Gaps are harmless.** If a server crashes with 600 unused IDs in its block,
  those numbers are skipped forever. Codes stay unique.
- **Same URL, same code?** Here, yes (best effort), using a long URL to code
  index. Many services skip this and give each request its own code, so that
  each one can have its own click statistics.
- **Redirect type.** A `301` (permanent) redirect is cached by browsers, which
  saves load but hides repeat clicks from your analytics. A `302` (temporary)
  sends every click through your server.

## How to explain it in an interview

1. "Two endpoints: `POST /shorten` with the long URL and an optional alias,
   returning a code, and `GET /{code}`, which redirects to the long URL."
2. "To make codes, I take a unique number from a counter and write it in base
   62. Seven characters give about 3.5 trillion codes, and unique numbers mean
   no collisions to check."
3. "So that the counter is not hit on every request, each app server reserves
   a block of, say, 1,000 numbers from a ticket server, a database sequence or
   a Redis `INCRBY`. Blocks never overlap."
4. "Codes and aliases live in one key-value table with the code as the primary
   key. Inserting an alias that exists fails, and if an alias took a number the
   counter later reaches, the counter's insert fails and it takes the next
   number."
5. "Reads far outnumber writes, and a code's URL never changes, so I cache
   lookups in Redis or at the CDN edge."

Follow-up questions to expect:

- *How do you stop people guessing links?* Scramble the counter or use random
  codes, and keep sensitive links out of short URLs.
- *What if the ticket server goes down?* Servers carry on with their current
  blocks; run a second ticket server for odd numbers if needed.
- *301 or 302?* 302 if you want to count every click, 301 if you want
  browsers to skip you on repeat visits.

## Files

- `shortener.py`: `encode`, `decode`, `TicketServer`, `IdBlock`, `UrlStore` and `UrlShortener`.
- `test_shortener.py`: base62 values and round trips, block allocation, aliases and every kind of clash, URL checks, and 9 threads on 3 app servers sharing one store.
- `demo.py`: the demo above.
