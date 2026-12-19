import numpy as np
import pytest

from gui.orbits import snapshot_at, slerp_positions


def test_slerp_keeps_satellites_outside_earth_and_ground_fixed():
    radius = 7000.0
    left = {"sat": (radius, 0.0, 0.0), "site": (6378.0, 0.0, 0.0)}
    right = {"sat": (0.0, radius, 0.0), "site": (6378.0, 0.0, 0.0)}
    middle = slerp_positions(left, right, 0.5, {"site"})
    assert np.linalg.norm(middle["sat"]) == pytest.approx(radius)
    assert middle["sat"][0] == pytest.approx(middle["sat"][1])
    assert middle["site"] == left["site"]


def test_snapshot_interpolates_positions_but_keeps_left_topology():
    snaps = [
        {"time_s": 0.0, "positions": {"sat": (7000.0, 0.0, 0.0)}, "links": [("a", "b", 1.0)], "route_paths": {"f": ["a", "b"]}},
        {"time_s": 10.0, "positions": {"sat": (0.0, 7000.0, 0.0)}, "links": [("b", "c", 1.0)], "route_paths": {"f": ["b", "c"]}},
    ]
    state, index, fraction = snapshot_at(snaps, 5.0)
    assert index == 0 and fraction == pytest.approx(0.5)
    assert state["links"] == snaps[0]["links"]
    assert state["route_paths"] == snaps[0]["route_paths"]
    assert state["display_interpolated"] is True
    assert np.linalg.norm(state["positions"]["sat"]) == pytest.approx(7000.0)

