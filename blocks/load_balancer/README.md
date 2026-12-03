# Load balancer strategies

A load balancer sits in front of a group of identical-looking servers and
decides, for every request, which server gets it. The goal is not just to
share the work: it is to keep requests from waiting in a long queue on one
server while another sits idle. The slowest requests (the "tail", measured as
the 95th or 99th percentile latency) are where a bad choice shows.

This folder has four classic strategies behind one interface, and a
simulation that measures their tail latency in three situations.

## When to use it

- Spreading HTTP requests over app servers (the job of nginx, HAProxy, Envoy
  or a cloud load balancer).
- Client-side balancing, where each client picks a backend itself (common for
  calls between internal services).
- Choosing a worker for each job in a pool, or a replica for each read.

## How it works

```mermaid
flowchart LR
    C["clients"] --> LB{"load balancer: which server?"}
    LB --> S1["server 1"]
    LB --> S2["server 2"]
    LB --> S3["server 3"]
```

Every strategy implements `acquire()`, which chooses a server and counts the
request as in flight, and `release(server)`, called when the request
finishes. `with balancer.request() as server:` does both.

| Strategy | How it chooses | Knows about load? |
| --- | --- | --- |
| Round robin | each server in turn | no |
| Weighted round robin | in turn, in proportion to fixed weights | no, only the weights you give it |
| Least connections | the server with the fewest requests in flight | yes, all servers, every time |
| Power of two choices | two random servers, then the less busy of the two | yes, but only for two servers |

- **Weighted round robin** uses the "smooth" method that nginx uses: every
  pick, each server's score grows by its weight, the highest score wins, and
  the winner pays back the total weight. Weights 5, 1, 1 give the order
  `a, a, b, a, c, a, a`, so `a` gets 5 of every 7 requests without ever
  getting 5 in a row.
- **Least connections** breaks ties in turn, so an idle pool still spreads
  requests instead of sending everything to the first server.
- **Power of two choices** never picks the single busiest server, because it
  always loses its comparison, and it only ever looks at two servers.

```mermaid
flowchart TD
    A["request arrives"] --> B["choose 2 different servers at random"]
    B --> C{"which has fewer requests in flight?"}
    C --> D["send the request there"]
```

Sometimes the balancer cannot count requests itself, and servers report their
own queue length instead, every so often. `pick(loads)` chooses from such
numbers; the demo's third scenario uses it.

## Run the demo

```bash
python -m blocks.load_balancer.demo
```

Requests arrive at random and vary in size. Each server handles one request
at a time, first come first served, so a request's latency is its time in the
queue plus its own work. All strategies see exactly the same 100,000 requests.

```text
1. 10 identical servers, 10 ms of work per request on average, 80% busy
   strategy                 p50 ms     p95 ms     p99 ms
   round robin                    20         87        136
   weighted round robin           20         87        136
   least connections              10         40         59
   power of two choices           16         55         79

2. 7 fast servers (10 ms) and 3 slow ones (30 ms), 70% busy overall
   strategy                 p50 ms     p95 ms     p99 ms
   round robin                    18     99,551    116,067
   weighted round robin           16         80        148
   least connections              10         51        105
   power of two choices           16         97        181

3. The identical servers again, but load reports are up to 100 ms old
   strategy                 p50 ms     p95 ms     p99 ms
   round robin                    20         87        136
   least connections             108        511        694
   power of two choices           32        109        153
```

What to notice:

- **Identical servers still benefit from load awareness.** Request sizes vary,
  so round robin sometimes sends a request to a server stuck behind a big one
  while another server is free. Least connections cut the p99 from 136 ms to
  59 ms, power of two choices to 79 ms. With equal weights, weighted round
  robin is simply round robin.
- **Round robin falls apart when servers differ.** It gives each slow server a
  tenth of the traffic, which is more than a slow server can handle, so their
  queues grow for as long as the traffic lasts. Its p95 of 99,551 ms (over a
  minute and a half) only reflects how long this simulation ran; a longer run
  would show bigger numbers.
- **Weights fix known differences; load awareness fixes all of them.** With the
  right weights (3 for fast, 1 for slow), weighted round robin is fine (p99
  148 ms). Least connections (105 ms) and power of two choices (181 ms) stayed
  in the same range with no weights at all, so they would also cope with a
  server that slows down unexpectedly.
- **Stale information turns least connections into a stampede.** When load
  reports arrive every 100 ms, every request in between goes to the server
  that looked emptiest at the last report. Its p99 rose to 694 ms, far worse
  than round robin. Power of two choices spreads its picks over random pairs,
  so it stayed at 153 ms.

## Use it

```python
>>> import random
>>> from blocks.load_balancer import LeastConnections, PowerOfTwoChoices, RoundRobin, WeightedRoundRobin
>>> rr = RoundRobin(["s1", "s2", "s3"])
>>> [rr.acquire() for _ in range(4)]
['s1', 's2', 's3', 's1']
>>> wrr = WeightedRoundRobin({"big": 3, "small": 1})
>>> [wrr.acquire() for _ in range(4)]
['big', 'big', 'small', 'big']

>>> lc = LeastConnections(["s1", "s2"])
>>> with lc.request() as first:  # released when the block ends
...     second = lc.acquire()  # s1 is busy, so s2
>>> first, second
('s1', 's2')

>>> p2c = PowerOfTwoChoices(["a", "b", "c"], rng=random.Random(0))
>>> p2c.pick({"a": 5, "b": 1, "c": 9}) != "c"  # the busiest server always loses
True

```

## Complexity

With `n` backends:

| Strategy | Time per request | Memory |
| --- | --- | --- |
| Round robin | O(1) | O(n) |
| Weighted round robin | O(n): every score grows on every pick | O(n) |
| Least connections | O(n) here; a heap makes it O(log n) | O(n) |
| Power of two choices | O(1) | O(n) |

## Trade-offs

- **Round robin** is simple, stateless about load and fine for identical
  servers with similar requests. It cannot notice a slow or overloaded server.
- **Weighted round robin** handles servers of different sizes, but the weights
  are fixed. A server slowed by a bad deploy or a noisy neighbour keeps its
  full share.
- **Least connections** gives the best tail when one balancer sees every
  request (scenarios 1 and 2). It needs an exact, up-to-date count for every
  server, which is hard when many balancer instances share the traffic or load
  numbers arrive late (scenario 3).
- **Power of two choices** costs O(1), comes close to least connections, and
  copes much better with stale numbers. Envoy's least-request balancer, for
  example, uses two random choices by default.
- **Health checks come first.** Any strategy must stop sending traffic to a
  server that is down. A dead server that fails requests instantly looks
  "least busy" to least connections and can attract more traffic.
- **Sticky sessions** (the same user to the same server) need a different
  tool, such as [consistent hashing](../consistent_hashing/).

## How to explain it in an interview

1. "The load balancer's job is to keep tail latency low, not just to split
   traffic evenly. A request that lands behind a slow one waits."
2. "Round robin is the default for identical servers. Weighted round robin
   handles servers of different sizes, but the weights are static."
3. "Least connections sends each request to the server with the fewest
   requests in flight, so it adapts to slow servers automatically."
4. "With many load balancer instances, or delayed load data, least
   connections herds: everyone picks the same 'emptiest' server. Power of two
   choices, comparing just two random servers, avoids that and is O(1)."
5. "Underneath all of it, health checks remove failed servers from the pool."

Follow-up questions to expect:

- *Why does picking from only two random servers help so much?* It never
  chooses the worst of the pair, and that alone stops queues from building
  up. Classic results (Mitzenmacher's work on "the power of two choices")
  show the longest queue shrinks dramatically compared with one random choice.
- *Layer 4 or layer 7?* A layer 4 balancer routes TCP connections by address
  and port; a layer 7 balancer reads the HTTP request, so it can route by path
  or header and balance each request rather than each connection.
- *What breaks least connections?* Stale or partial counts (scenario 3), and
  failing servers that look idle because they reject requests quickly.

## Files

- `balancers.py`: `Balancer`, `RoundRobin`, `WeightedRoundRobin`, `LeastConnections` and `PowerOfTwoChoices`.
- `test_balancers.py`: each strategy's choices, exact weighted proportions, tie-breaking, power of two choices never picking the busiest, the request context manager, error cases, and 8 threads per strategy keeping the counts exact.
- `demo.py`: the simulation above.
