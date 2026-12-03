import random
import threading

import pytest

from blocks.geohash import (
    GeoIndex,
    bounds,
    cell_size_m,
    decode,
    encode,
    haversine_m,
    neighbours,
)


def test_known_encoding():
    # A standard test vector (it is the example in many geohash write-ups).
    assert encode(57.64911, 10.40744, 11) == "u4pruydqqvj"


def test_known_decoding():
    lat, lon = decode("ezs42")
    assert lat == pytest.approx(42.605, abs=0.001)
    assert lon == pytest.approx(-5.603, abs=0.001)


def test_known_neighbours():
    # The same vector the ngeohash library tests against.
    assert neighbours("dqcjq") == {
        "n": "dqcjw", "ne": "dqcjx", "e": "dqcjr", "se": "dqcjp",
        "s": "dqcjn", "sw": "dqcjj", "w": "dqcjm", "nw": "dqcjt",
    }


def test_a_point_lies_inside_its_own_cell():
    rng = random.Random(1)
    for _ in range(500):
        lat, lon = rng.uniform(-90, 90), rng.uniform(-180, 180)
        for precision in (1, 4, 7, 10):
            assert bounds(encode(lat, lon, precision)).contains(lat, lon)


def test_a_shorter_geohash_is_a_prefix_of_a_longer_one():
    long_hash = encode(12.9716, 77.5946, 9)
    for precision in range(1, 9):
        assert long_hash.startswith(encode(12.9716, 77.5946, precision))


def test_each_character_shrinks_the_cell_32_times():
    big, small = bounds("tdr1"), bounds("tdr1v")
    ratio = (big.height * big.width) / (small.height * small.width)
    assert ratio == pytest.approx(32)


def test_cell_size_in_meters():
    width, height = cell_size_m(encode(0.0, 0.0001, 6))
    assert width == pytest.approx(1223, rel=0.01)  # 360 / 2**15 degrees at the equator
    assert height == pytest.approx(611, rel=0.01)


def test_neighbours_touch_the_cell_and_point_back():
    rng = random.Random(2)
    for _ in range(200):
        center = encode(rng.uniform(-80, 80), rng.uniform(-179, 179), 6)
        box = bounds(center)
        around = neighbours(center)
        assert len(set(around.values())) == 8 and center not in around.values()
        for cell in around.values():
            other = bounds(cell)
            touching_lat = other.max_lat >= box.min_lat - 1e-9 and other.min_lat <= box.max_lat + 1e-9
            touching_lon = other.max_lon >= box.min_lon - 1e-9 and other.min_lon <= box.max_lon + 1e-9
            assert touching_lat and touching_lon
        assert neighbours(around["n"])["s"] == center
        assert neighbours(around["e"])["w"] == center


def test_neighbours_wrap_around_the_antimeridian():
    east_edge = encode(10, 179.999, 4)
    east = neighbours(east_edge)["e"]
    assert bounds(east).min_lon == pytest.approx(-180)


def test_a_cell_at_the_north_pole_has_nothing_north_of_it():
    top = encode(89.99, 10, 5)
    assert set(neighbours(top)) == {"e", "se", "s", "sw", "w"}


def test_haversine_distance():
    assert haversine_m(0, 0, 1, 0) == pytest.approx(111_195, rel=1e-4)  # one degree of latitude
    assert haversine_m(12.97, 77.59, 12.97, 77.59) == 0
    assert haversine_m(0, 179.9, 0, -179.9) == pytest.approx(haversine_m(0, 0, 0, 0.2))


@pytest.mark.parametrize("make", [
    lambda: encode(91, 0),
    lambda: encode(0, 181),
    lambda: encode(0, 0, 0),
    lambda: encode(0, 0, 13),
    lambda: bounds(""),
    lambda: bounds("abc"),  # "a" is not in the geohash alphabet
    lambda: GeoIndex(precision=0),
])
def test_rejects_bad_input(make):
    with pytest.raises(ValueError):
        make()


def brute_force(drivers: dict[str, tuple[float, float]], lat: float, lon: float, radius: float):
    found = [(name, haversine_m(lat, lon, *position)) for name, position in drivers.items()]
    return sorted((pair for pair in found if pair[1] <= radius), key=lambda p: (p[1], p[0]))


@pytest.mark.parametrize("center", [(12.97, 77.59), (60.17, 24.94), (-33.87, 151.21), (0.0, 179.99)])
@pytest.mark.parametrize("precision", [5, 6, 7])
def test_nearby_matches_brute_force(center, precision):
    rng = random.Random(f"{center}-{precision}")
    index, drivers = GeoIndex(precision), {}
    for number in range(800):
        lat = center[0] + rng.uniform(-0.05, 0.05)
        lon = ((center[1] + rng.uniform(-0.05, 0.05) + 180) % 360) - 180
        drivers[f"driver-{number}"] = (lat, lon)
        index.update(f"driver-{number}", lat, lon)
    for _ in range(10):
        lat = center[0] + rng.uniform(-0.03, 0.03)
        lon = ((center[1] + rng.uniform(-0.03, 0.03) + 180) % 360) - 180
        for radius in (100, 700, 2_500):
            assert index.nearby(lat, lon, radius) == brute_force(drivers, lat, lon, radius)


def test_moving_and_removing_drivers():
    index = GeoIndex(precision=6)
    index.update("ravi", 12.9716, 77.5946)
    assert [name for name, _ in index.nearby(12.9716, 77.5946, 50)] == ["ravi"]
    index.update("ravi", 12.9352, 77.6245)  # drove about 5 km away
    assert index.nearby(12.9716, 77.5946, 1_000) == []
    assert [name for name, _ in index.nearby(12.9352, 77.6245, 50)] == ["ravi"]
    assert index.remove("ravi") is True and index.remove("ravi") is False
    assert len(index) == 0


def test_limit_and_order():
    index = GeoIndex(precision=7)
    for number, offset in enumerate([0.004, 0.001, 0.003, 0.002]):
        index.update(f"d{number}", 12.97 + offset, 77.59)
    assert [name for name, _ in index.nearby(12.97, 77.59, 1_000, limit=2)] == ["d1", "d3"]


def test_queries_while_drivers_move():
    index = GeoIndex(precision=6)
    errors: list[BaseException] = []
    stop = threading.Event()

    def mover(seed: int) -> None:
        rng = random.Random(seed)
        while not stop.is_set():
            index.update(f"driver-{rng.randrange(50)}", 12.97 + rng.uniform(-0.02, 0.02),
                         77.59 + rng.uniform(-0.02, 0.02))

    def asker() -> None:
        try:
            for _ in range(300):
                for name, distance in index.nearby(12.97, 77.59, 1_500):
                    assert name.startswith("driver-") and distance <= 1_500
        except BaseException as error:
            errors.append(error)

    movers = [threading.Thread(target=mover, args=(seed,)) for seed in range(3)]
    askers = [threading.Thread(target=asker) for _ in range(3)]
    for thread in movers + askers:
        thread.start()
    for thread in askers:
        thread.join()
    stop.set()
    for thread in movers:
        thread.join()

    assert errors == []
    assert len(index) <= 50
