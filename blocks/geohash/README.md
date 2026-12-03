# Geohash

A ride app gets a request from a rider and must find the closest drivers,
out of thousands, within a second. Measuring the distance to every driver
works for 50 drivers, not for 50,000. You need an index: a way to jump
straight to "the drivers around this spot".

A geohash turns a latitude and longitude into a short string like `tdr1v9`.
Each extra character shrinks the area 32 times, and points that share a long
prefix are close together. So "find what is near me" becomes "find what
shares my prefix", which a dict, a sorted set or any database index can do.

This folder has encode, decode, bounds and neighbours, plus a `GeoIndex`
that answers "which drivers are within 1 km of this rider?".

## When to use it

- Nearby search: drivers near a rider, restaurants near a customer, stores
  near a pin.
- Bucketing locations for maps and heatmaps: count orders per geohash cell.
- Sharding location data by prefix, so each shard holds one region.
- Storing locations in systems that only index strings or numbers (Redis's
  GEO commands keep positions in a sorted set as 52-bit geohash scores).

## How it works

**Encoding.** Start with the whole map, longitudes -180 to 180 and latitudes
-90 to 90. Ask "is the point in the upper half of the longitude range?" and
write 1 or 0, then halve the range. Do the same for latitude, and keep
alternating. Every 5 bits become one character from a 32 letter alphabet
(`0-9` and `b-z` without `a`, `i`, `l`, `o`). The first character for
central Bengaluru:

```mermaid
flowchart LR
    B1["longitude 77.59: east of 0? yes: 1"] --> B2["latitude 12.97: north of 0? yes: 1"]
    B2 --> B3["longitude: east of 90? no: 0"]
    B3 --> B4["latitude: north of 45? no: 0"]
    B4 --> B5["longitude: east of 45? yes: 1"]
    B5 --> C["bits 11001 = 25 = 't'"]
```

**Decoding** replays the bits to rebuild the cell's rectangle (`bounds`), and
its center is the decoded point.

**The boundary problem.** Two points 20 meters apart can sit on either side of
a cell edge and get different geohashes, and near the equator or the prime
meridian they may share no prefix at all (the demo shows both). So a nearby
search never looks at one cell only: it also looks at the neighbouring cells.
`neighbours()` steps one cell width or height from the center and encodes the
result, wrapping around at longitude 180 and stopping at the poles.

**The nearby query.** `GeoIndex` files every driver under their cell at a fixed
precision. To answer "who is within `r` meters?":

```mermaid
flowchart TD
    A["rider at (12.9716, 77.5946)"] --> B["the rider's cell at precision 6: tdr1v9"]
    B --> C["add enough rings of neighbouring cells to cover r meters on every side"]
    C --> D["gather the drivers filed under those cells"]
    D --> E["keep drivers whose real distance is at most r"]
    E --> F["sort by distance, closest first"]
```

The number of rings depends on the radius. A degree of longitude shrinks
towards the poles, so the code measures it at the edge of the search circle
nearest a pole. A test compares the index against checking every driver, at
Bengaluru, Helsinki, Sydney and on the 180 degree meridian.

## Run the demo

```bash
python -m blocks.geohash.demo
```

```text
1. One point, central Bengaluru (12.9716, 77.5946), at every precision
   chars  geohash     cell width x height
       1  t           4,622.9 km x 5,003.8 km
       2  td          1,213.5 km x 625.5 km
       3  tdr         152.1 km x 156.4 km
       4  tdr1        38.1 km x 19.5 km
       5  tdr1v       4.8 km x 4.9 km
       6  tdr1v9      1.2 km x 611 m
       7  tdr1v9q     149 m x 153 m
       8  tdr1v9qt    37 m x 19 m
       9  tdr1v9qtj   5 m x 5 m

2. Close points can have different geohashes
   20 m apart: tdr1v9 and tdr1vc (share 5 of 6 characters)
   but tdr1vc is the 'e' neighbour of tdr1v9: True
   at the equator, 31 m apart: s00000 and 7zzzzz (share 0 characters)
   so a nearby search must look at the neighbouring cells too, not just one prefix

3. 5,000 drivers spread over about 20 km x 20 km; who is within 1.0 km of the rider?
   searched 15 cells of precision 6, checked the distance to 142 of 5,000 drivers
   found 50 drivers within 1.0 km; same answer as checking every driver: True
   the five closest:
     driver-1250   113 m  (12.9706, 77.5945)  cell tdr1v9
     driver-0974   129 m  (12.9704, 77.5947)  cell tdr1v9
     driver-4365   162 m  (12.9701, 77.5945)  cell tdr1v9
     driver-0744   176 m  (12.9700, 77.5943)  cell tdr1v9
     driver-2765   199 m  (12.9734, 77.5948)  cell tdr1v9

4. The same 1.0 km search with a coarser or finer index
   precision   cell size           cells searched   drivers checked
           5   4.8 km x 4.9 km                  9             2,669
           6   1.2 km x 611 m                  15               142
           7   149 m x 153 m                  225                70
```

What to notice:

- **Each character makes the cell much smaller**: 6 characters give a cell of
  about 1.2 km by 611 m in Bengaluru, 9 characters about 5 m by 5 m. Odd
  lengths give roughly square cells and even lengths give cells about twice as
  wide as tall: with an even length, longitude and latitude get the same
  number of bits, but longitude has twice the range (360 degrees against 180).
- **Prefixes lie at the edges.** Section 2 shows points 31 m apart with nothing
  in common. Searching neighbouring cells is what makes the query correct.
- **The index did 142 distance checks instead of 5,000**, and found exactly
  the same 50 drivers as checking everyone.
- **Precision is a dial.** Coarse cells (precision 5) mean few lookups but
  2,669 distance checks. Fine cells (precision 7) mean only 70 checks but 225
  cell lookups. Cells roughly the size of the search radius balance the two.

## Use it

```python
>>> from blocks.geohash import GeoIndex, decode, encode, neighbours
>>> encode(12.9716, 77.5946, 6)
'tdr1v9'
>>> lat, lon = decode("tdr1v9")  # the center of the cell
>>> round(lat, 4), round(lon, 4)
(12.9721, 77.5909)
>>> neighbours("tdr1v9")["e"]
'tdr1vc'

>>> index = GeoIndex(precision=6)
>>> index.update("driver-1", 12.9721, 77.5950)
>>> index.update("driver-2", 12.9352, 77.6245)
>>> [(name, round(meters)) for name, meters in index.nearby(12.9716, 77.5946, radius_m=1000)]
[('driver-1', 70)]

```

Call `update()` again whenever a driver sends a new position; the driver moves
to their new cell.

## Complexity

With precision `p`:

| Operation | Time | Notes |
| --- | --- | --- |
| `encode`, `decode`, `bounds` | O(p) | 5 halvings per character |
| `neighbours` | O(p) | 8 encodes |
| `GeoIndex.update`, `remove` | O(p) | |
| `GeoIndex.nearby` | O(c * p + k log k) | `c` cells searched, `k` drivers found in them |
| Memory | O(drivers) | one cell entry and one position per driver |

## Trade-offs

- **Neighbours are not optional.** Without them, a search misses drivers just
  across a cell edge, as section 2 shows.
- **Cells are not squares**, and they get narrower towards the poles. The
  rings of cells to search are computed per query, for that latitude.
- **Pick the precision for the query.** Section 4 shows the trade between
  cells to look up and distances to check. A service that answers both
  "within 500 m" and "within 20 km" can index at two precisions.
- **Busy and empty areas get the same cell size.** A quadtree splits busy areas
  into smaller cells and leaves empty ones large. Google's S2 library and
  Uber's H3 (which uses hexagons) are other ways to cut up the globe.
- **Locations change constantly.** Drivers report positions every few seconds,
  so the index lives in memory (or Redis) and each update is a cheap move from
  one cell to another, not a database write that must be indexed.

## How to explain it in an interview

1. "Checking the distance to every driver doesn't scale, so I index drivers by
   geohash: a string where each character narrows the area 32 times."
2. "At precision 6 a cell is about 1.2 km by 0.6 km here. I keep a map from
   cell to the set of drivers in it, and move a driver between cells whenever
   their location update crosses a cell edge."
3. "For a query, I take the rider's cell plus its neighbours, because a driver
   a few meters away can be in the next cell. For a bigger radius I add more
   rings of cells."
4. "I gather the drivers in those cells, compute exact distances with the
   haversine formula, filter by radius and sort."
5. "The precision is chosen so that a cell is about the size of the search
   radius, which keeps both the number of cells and the number of candidates
   small."

Follow-up questions to expect:

- *Why not just a prefix match on the rider's geohash?* Edge effects: two
  points meters apart can share no prefix. The neighbours fix that.
- *How do you handle millions of location updates?* Keep the index in memory,
  partitioned by region (by geohash prefix), so each server owns some cells.
- *Geohash or quadtree?* Geohash is simple and works in any key-value store. A
  quadtree adapts to density, at the cost of a tree to maintain.

## Files

- `geohash.py`: `encode`, `decode`, `bounds`, `neighbours`, `cell_size_m`, `haversine_m` and `GeoIndex`.
- `test_geohash.py`: known test vectors, cells and prefixes, neighbours (including the antimeridian and a pole), the nearby query against brute force in four places at three precisions, and drivers moving while queries run.
- `demo.py`: the demo above.
