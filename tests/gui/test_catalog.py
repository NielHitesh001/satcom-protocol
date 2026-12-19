import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from config import LinkParams, Scenario, load_scenario
from engine import run_scenario
from links import build_ground_positions, compute_snapshot
from satcom.catalog import build_live_topology, fetch_group, load_catalog, propagate_vectorized

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "omm_small.json"


def test_catalog_load_filters_age_inclination_regex_and_count():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    with warnings.catch_warnings(record=True) as seen:
        sats = load_catalog(FIXTURE, now_utc=now, max_age_days=14, inclination_deg=(40, 60), name_regex="sat-1")
    assert [sat.name for sat in sats] == ["TEST-SAT-1"]
    assert any("days old" in str(item.message) for item in seen)
    assert load_catalog(FIXTURE, now_utc=now, max_age_days=.5) == []


def test_catalog_cache_avoids_network_until_two_hour_refresh(tmp_path):
    fresh_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = tmp_path / f"starlink_{fresh_stamp}.json"
    path.write_text(FIXTURE.read_text())
    assert fetch_group("starlink", tmp_path) == path


def test_vectorized_sgp4_and_error_filter_uses_existing_ecef_conversion():
    states = load_catalog(FIXTURE, now_utc=datetime(2026, 12, 10, tzinfo=timezone.utc))
    positions, failed = propagate_vectorized(states, datetime(2026, 12, 10, tzinfo=timezone.utc))
    assert len(positions) + len(failed) == len(states)
    assert all(np.all(np.isfinite(pos)) for pos in positions.values())


def test_kdtree_live_builder_matches_brute_force_on_200_satellites():
    rng = np.random.default_rng(17)
    points = rng.normal(size=(200, 3))
    points /= np.linalg.norm(points, axis=1)[:, None]
    points *= rng.uniform(6800, 7200, size=(200, 1))
    positions = {f"S{i:03}": points[i] for i in range(len(points))}
    params = LinkParams(max_range_km=1600, min_elevation_deg=0)
    sites = {"GS-BLR": (12.97, 77.59, 0.9), "GS-DEL": (28.61, 77.21, 0.22)}
    live = build_live_topology(positions, params, sites)
    from config import GroundSite
    ground_positions = build_ground_positions([GroundSite(name=n, lat_deg=v[0], lon_deg=v[1], alt_m=v[2] * 1000) for n, v in sites.items()])
    brute = compute_snapshot(0.0, positions, ground_positions, params, use_spatial_index=False)
    live_edges = {tuple(sorted((e.u, e.v))) for e in live.edges}
    brute_edges = {tuple(sorted((e.u, e.v))) for e in brute.edges}
    assert live_edges == brute_edges


def test_saved_omm_snapshot_runs_through_existing_sgp4_scenario(tmp_path):
    data = load_scenario(ROOT / "scenarios" / "example.yaml").to_dict()
    data.update({"name": "omm_freeze_test", "tle_path": str(FIXTURE), "tle_snapshot_id": "fixture-omm", "start_time_utc": "2026-12-10T00:00:00Z", "duration_s": 0, "time_step_s": 1, "max_sats": 2, "sat_subset": None, "traffic": [], "ground_sites": []})
    scenario = Scenario.from_dict(data)
    result = run_scenario(scenario, output_dir=tmp_path)
    assert result.summary_dict()["scenario"] == "omm_freeze_test"
    assert result.summary_dict()["packets_sent"] == 0


def test_freeze_live_catalog_writes_and_runs_reproducible_scenario(tmp_path, monkeypatch):
    import gui.views.live as live

    monkeypatch.setattr(live, "ROOT", tmp_path)
    monkeypatch.setattr(live, "CATALOG_DIR", tmp_path / "data" / "tle")
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "source.json"
    source.write_text(FIXTURE.read_text())
    config = load_scenario(ROOT / "scenarios" / "example.yaml").to_dict()
    frozen_yaml = live._freeze_snapshot("starlink", source, {"TEST-SAT-1", "TEST-SAT-2"}, config)
    frozen = load_scenario(frozen_yaml)
    assert Path(tmp_path / frozen.tle_path).exists()
    result = run_scenario(frozen, output_dir=tmp_path / "results")
    assert result.summary_dict()["scenario"] == frozen.name
