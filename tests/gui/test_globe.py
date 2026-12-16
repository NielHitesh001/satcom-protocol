from gui.views.globe import _sanitize_snapshot, _surface_texture, build_globe_figure


def test_globe_frames_advance_full_dynamic_trace_set_and_hover_routing_state():
    snapshots = []
    for epoch in range(2):
        snapshots.append({
            "time_s": epoch * 10.0,
            "positions": {"sat-a": (7000.0 - epoch * 10, epoch * 100.0, 0.0), "sat-b": (0.0, 7000.0, epoch * 20.0)},
            "ground_sites": [], "links": [("sat-a", "sat-b", 1000.0)], "ground_links": [],
            "route_paths": {"flow-1": ["sat-a", "sat-b"]},
            "routing_state": {"sat-a": {"entries": 2, "bytes": 128}, "sat-b": {"entries": 1, "bytes": 64}},
        })
    fig = build_globe_figure(snapshots, "aodv", "flow-1", "Traffic route", True, True, False, False, "Plain", 0, False, "2026-01-01T00:00:00Z", 1)
    assert len(fig.frames) == 5
    assert all(list(frame.traces) == list(range(3, 13)) for frame in fig.frames)
    sat_trace = fig.data[8]
    assert "Routing entries: 2" in sat_trace.hovertext[0]
    assert "Routing state: 128 B" in sat_trace.hovertext[0]


def test_earth_texture_grid_matches_surface_mesh():
    texture, colorscale = _surface_texture("Day", 144, 72)
    assert texture.shape == (144, 72)
    assert len(colorscale) == 256


def test_globe_skips_nonfinite_and_decayed_satellites():
    state = _sanitize_snapshot({
        "positions": {"valid": (7000.0, 0.0, 0.0), "nan": (float("nan"), 0.0, 0.0), "decayed": (6370.0, 0.0, 0.0)},
        "ground_sites": [],
    })
    assert list(state["positions"]) == ["valid"]
    assert state["skipped_satellites"] == 2


def test_empty_snapshot_still_renders_cached_earth():
    figure = build_globe_figure([{"time_s": 0.0, "positions": {}, "ground_sites": [], "links": [], "ground_links": [], "route_paths": {}}], "aodv", "All flows", "Link range", True, True, False, False, "Day", 0, True, "2026-01-01T00:00:00Z", 1)
    assert figure.data[0].type == "surface"
    assert figure.data[0].name == "Earth · Day"
