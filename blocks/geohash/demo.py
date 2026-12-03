"""Geohash a point at every precision, see why neighbours matter, then find
nearby drivers for a rider.

    python -m blocks.geohash.demo

Driver positions come from a fixed random seed, so the output is the same on
every run.
"""

import math
import random

from blocks.geohash import (
    GeoIndex,
    cell_size_m,
    encode,
    haversine_m,
    neighbours,
)
from blocks.geohash.geohash import METERS_PER_DEGREE, bounds

RIDER = (12.9716, 77.5946)  # central Bengaluru


def common_prefix(a: str, b: str) -> int:
    length = 0
    while length < min(len(a), len(b)) and a[length] == b[length]:
        length += 1
    return length


def size(meters: float) -> str:
    return f"{meters / 1000:,.1f} km" if meters >= 1000 else f"{meters:,.0f} m"


def precision_ladder() -> None:
    print(f"1. One point, central Bengaluru {RIDER}, at every precision")
    print("   chars  geohash     cell width x height")
    for precision in range(1, 10):
        geohash = encode(*RIDER, precision)
        width, height = cell_size_m(geohash)
        print(f"   {precision:>5}  {geohash:<10}  {size(width)} x {size(height)}")
    print()


def boundary_problem() -> None:
    print("2. Close points can have different geohashes")
    cell = bounds(encode(*RIDER, 6))
    ten_meters_of_lon = 10 / (METERS_PER_DEGREE * math.cos(math.radians(RIDER[0])))
    west = (RIDER[0], cell.max_lon - ten_meters_of_lon)  # 10 m inside the cell's east edge
    east = (RIDER[0], cell.max_lon + ten_meters_of_lon)  # 10 m past it
    a, b = encode(*west, 6), encode(*east, 6)
    print(f"   {haversine_m(*west, *east):.0f} m apart: {a} and {b}"
          f" (share {common_prefix(a, b)} of 6 characters)")
    print(f"   but {b} is the 'e' neighbour of {a}: {neighbours(a)['e'] == b}")
    north, south = (0.0001, 0.0001), (-0.0001, -0.0001)  # either side of the equator
    c, d = encode(*north, 6), encode(*south, 6)
    print(f"   at the equator, {haversine_m(*north, *south):.0f} m apart: {c} and {d}"
          f" (share {common_prefix(c, d)} characters)")
    print("   so a nearby search must look at the neighbouring cells too, not just one prefix")
    print()


def nearby_drivers() -> None:
    rng = random.Random(7)
    drivers = {
        f"driver-{number:04d}": (RIDER[0] + rng.uniform(-0.09, 0.09), RIDER[1] + rng.uniform(-0.09, 0.09))
        for number in range(5000)
    }
    radius = 1000
    print(f"3. {len(drivers):,} drivers spread over about 20 km x 20 km; who is within"
          f" {size(radius)} of the rider?")
    index = GeoIndex(precision=6)
    for name, (lat, lon) in drivers.items():
        index.update(name, lat, lon)
    cells = index.cells_around(*RIDER, radius)
    candidates = index.candidates(*RIDER, radius)
    found = index.nearby(*RIDER, radius)
    exact = sorted(
        ((name, haversine_m(*RIDER, *position)) for name, position in drivers.items()
         if haversine_m(*RIDER, *position) <= radius),
        key=lambda pair: (pair[1], pair[0]),
    )
    print(f"   searched {len(cells)} cells of precision 6, checked the distance to"
          f" {len(candidates):,} of {len(drivers):,} drivers")
    print(f"   found {len(found)} drivers within {size(radius)};"
          f" same answer as checking every driver: {found == exact}")
    print("   the five closest:")
    for name, distance in found[:5]:
        lat, lon = drivers[name]
        print(f"     {name}  {distance:>4.0f} m  ({lat:.4f}, {lon:.4f})  cell {encode(lat, lon, 6)}")
    print()

    print(f"4. The same {size(radius)} search with a coarser or finer index")
    print("   precision   cell size           cells searched   drivers checked")
    for precision in (5, 6, 7):
        other = GeoIndex(precision)
        for name, (lat, lon) in drivers.items():
            other.update(name, lat, lon)
        width, height = cell_size_m(encode(*RIDER, precision))
        searched = len(other.cells_around(*RIDER, radius))
        checked = len(other.candidates(*RIDER, radius))
        print(f"   {precision:>9}   {size(width) + ' x ' + size(height):<18}  {searched:>14}   {checked:>15,}")


def main() -> None:
    precision_ladder()
    boundary_problem()
    nearby_drivers()


if __name__ == "__main__":
    main()
