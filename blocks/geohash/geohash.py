"""Geohash: turn a latitude and longitude into a short string.

Split the world map in half, again and again, alternating between longitude
(is the point in the left or right half?) and latitude (bottom or top half?).
Every answer is one bit, and every 5 bits become one base32 character. A
longer geohash is a smaller cell, and points that share a long prefix sit in
the same small cell, so "near each other" becomes "same prefix", which any
ordinary database index can search.
"""

from __future__ import annotations

import math
import threading
from collections import defaultdict
from dataclasses import dataclass

BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"  # no a, i, l or o: they look like digits
_VALUE = {char: value for value, char in enumerate(BASE32)}

EARTH_RADIUS_M = 6_371_000.0  # the mean radius; the Earth is treated as a sphere
METERS_PER_DEGREE = math.pi * EARTH_RADIUS_M / 180  # along any meridian

# Neighbour directions as (rows up, columns right).
DIRECTIONS = {
    "n": (1, 0), "ne": (1, 1), "e": (0, 1), "se": (-1, 1),
    "s": (-1, 0), "sw": (-1, -1), "w": (0, -1), "nw": (1, -1),
}


@dataclass(frozen=True)
class Box:
    """A geohash cell: a rectangle of latitudes and longitudes."""

    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.min_lat + self.max_lat) / 2, (self.min_lon + self.max_lon) / 2

    @property
    def height(self) -> float:
        """In degrees of latitude."""
        return self.max_lat - self.min_lat

    @property
    def width(self) -> float:
        """In degrees of longitude."""
        return self.max_lon - self.min_lon

    def contains(self, lat: float, lon: float) -> bool:
        return self.min_lat <= lat <= self.max_lat and self.min_lon <= lon <= self.max_lon


def encode(lat: float, lon: float, precision: int = 9) -> str:
    """The geohash of a point, `precision` characters long."""
    _check_point(lat, lon)
    if not 1 <= precision <= 12:
        raise ValueError(f"precision must be between 1 and 12, got {precision}")
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    chars, value, bits, use_lon = [], 0, 0, True
    while len(chars) < precision:
        point, interval = (lon, lon_range) if use_lon else (lat, lat_range)
        middle = (interval[0] + interval[1]) / 2
        if point >= middle:  # upper half: bit 1
            value = value * 2 + 1
            interval[0] = middle
        else:  # lower half: bit 0
            value = value * 2
            interval[1] = middle
        use_lon = not use_lon
        bits += 1
        if bits == 5:
            chars.append(BASE32[value])
            value, bits = 0, 0
    return "".join(chars)


def bounds(geohash: str) -> Box:
    """The cell a geohash stands for."""
    if not geohash:
        raise ValueError("a geohash needs at least one character")
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    use_lon = True
    for char in geohash:
        if char not in _VALUE:
            raise ValueError(f"{char!r} is not a geohash character")
        value = _VALUE[char]
        for shift in range(4, -1, -1):  # replay the 5 halvings, highest bit first
            interval = lon_range if use_lon else lat_range
            middle = (interval[0] + interval[1]) / 2
            if (value >> shift) & 1:
                interval[0] = middle
            else:
                interval[1] = middle
            use_lon = not use_lon
    return Box(lat_range[0], lat_range[1], lon_range[0], lon_range[1])


def decode(geohash: str) -> tuple[float, float]:
    """The center of the cell, as (lat, lon)."""
    return bounds(geohash).center


def neighbours(geohash: str) -> dict[str, str]:
    """The 8 cells around this one, keyed "n", "ne", "e", ... "nw".

    Steps one cell height or width from the center and encodes the result.
    East of longitude 180 wraps around to -180. Beyond a pole there is no
    cell, so a cell touching a pole has fewer than 8 neighbours.
    """
    box = bounds(geohash)
    lat, lon = box.center
    found = {}
    for name, (rows, columns) in DIRECTIONS.items():
        neighbour_lat = lat + rows * box.height
        if not -90 < neighbour_lat < 90:
            continue
        neighbour_lon = _wrap_longitude(lon + columns * box.width)
        found[name] = encode(neighbour_lat, neighbour_lon, len(geohash))
    return found


def cell_size_m(geohash: str) -> tuple[float, float]:
    """(width, height) of the cell in meters, measured at its center."""
    box = bounds(geohash)
    width = box.width * METERS_PER_DEGREE * math.cos(math.radians(box.center[0]))
    return width, box.height * METERS_PER_DEGREE


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, in meters."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


class GeoIndex:
    """Finds drivers near a point by searching the geohash cells around it.

    Each driver is filed under the geohash of their position, at a fixed
    `precision`. A query gathers the drivers in every cell the search circle
    could touch, then keeps those that are truly within the radius.
    """

    def __init__(self, precision: int = 6) -> None:
        if not 1 <= precision <= 12:
            raise ValueError(f"precision must be between 1 and 12, got {precision}")
        self.precision = precision
        self._cells: defaultdict[str, set[str]] = defaultdict(set)
        self._positions: dict[str, tuple[float, float, str]] = {}  # driver -> lat, lon, cell
        self._lock = threading.Lock()

    def update(self, driver: str, lat: float, lon: float) -> None:
        """Add a driver, or move one to a new position."""
        cell = encode(lat, lon, self.precision)
        with self._lock:
            self._forget(driver)
            self._cells[cell].add(driver)
            self._positions[driver] = (lat, lon, cell)

    def remove(self, driver: str) -> bool:
        with self._lock:
            return self._forget(driver)

    def __len__(self) -> int:
        with self._lock:
            return len(self._positions)

    def cells_around(self, lat: float, lon: float, radius_m: float) -> list[str]:
        """Every cell that may hold a point within `radius_m` of (lat, lon)."""
        if radius_m < 0:
            raise ValueError("radius_m cannot be negative")
        box = bounds(encode(lat, lon, self.precision))
        # How far the circle reaches, in degrees. A degree of longitude gets
        # shorter towards the poles, so measure it at the circle's latitude
        # closest to a pole, where it is shortest.
        reach_lat = radius_m / METERS_PER_DEGREE
        cos_lat = math.cos(math.radians(min(90.0, abs(lat) + reach_lat)))
        reach_lon = 180.0 if cos_lat < 1e-12 else min(180.0, reach_lat / cos_lat)
        # The point may sit anywhere in its cell, so we need enough whole
        # cells on every side to cover the reach.
        rows = math.ceil(reach_lat / box.height)
        columns = min(math.ceil(reach_lon / box.width), math.ceil(180 / box.width))
        center_lat, center_lon = box.center
        cells: dict[str, None] = {}  # a dict keeps the order and drops repeats
        for row in range(-rows, rows + 1):
            cell_lat = center_lat + row * box.height
            if not -90 < cell_lat < 90:
                continue
            for column in range(-columns, columns + 1):
                cell_lon = _wrap_longitude(center_lon + column * box.width)
                cells[encode(cell_lat, cell_lon, self.precision)] = None
        return list(cells)

    def candidates(self, lat: float, lon: float, radius_m: float) -> list[str]:
        """Drivers in the cells around the point: a superset of the answer."""
        cells = self.cells_around(lat, lon, radius_m)
        with self._lock:
            return [driver for cell in cells for driver in self._cells.get(cell, ())]

    def nearby(self, lat: float, lon: float, radius_m: float, limit: int | None = None) -> list[tuple[str, float]]:
        """Drivers within `radius_m` meters, closest first, as (driver, meters)."""
        cells = self.cells_around(lat, lon, radius_m)
        found = []
        with self._lock:
            for cell in cells:
                for driver in self._cells.get(cell, ()):
                    driver_lat, driver_lon, _ = self._positions[driver]
                    distance = haversine_m(lat, lon, driver_lat, driver_lon)
                    if distance <= radius_m:
                        found.append((driver, distance))
        found.sort(key=lambda pair: (pair[1], pair[0]))
        return found if limit is None else found[:limit]

    def _forget(self, driver: str) -> bool:
        old = self._positions.pop(driver, None)
        if old is None:
            return False
        cell = old[2]
        self._cells[cell].discard(driver)
        if not self._cells[cell]:
            del self._cells[cell]
        return True


def _check_point(lat: float, lon: float) -> None:
    if not -90 <= lat <= 90:
        raise ValueError(f"latitude must be between -90 and 90, got {lat}")
    if not -180 <= lon <= 180:
        raise ValueError(f"longitude must be between -180 and 180, got {lon}")


def _wrap_longitude(lon: float) -> float:
    """Bring a longitude back into [-180, 180): 181 becomes -179."""
    return (lon + 180) % 360 - 180
