"""Tests for the Mission Control FastAPI backend and frame serializer."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from config import Scenario
from constellation import write_walker_tle_file
from engine import Simulator
from orbit import ecef_to_geodetic
from server.main import app
from server.runner import build_scenario_with_overrides, load_raw_scenario
from server.serializer import (
    build_display_id_map,
    build_terminal_list,
    infer_terminal_role,
    serialize_step_frame,
)


def _walker_scenario(tmp_path: Path, protocol: str = "predictive", *, rate_pps: float = 0.5, n_sats: int = 60, n_planes: int = 6) -> Scenario:
    tle_path = write_walker_tle_file(
        tmp_path / "walker.tle",
        n_sats=n_sats,
        n_planes=n_planes,
        altitude_km=550.0,
        inclination_deg=53.0,
    )
    return Scenario.from_dict(
        {
            "name": f"test_mc_{protocol}",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 30.0,
            "time_step_s": 5.0,
            "tle_path": str(tle_path),
            "tle_snapshot_id": f"test-walker-{n_sats}",
            "max_sats": n_sats,
            "protocol": protocol,
            "seed": 42,
            "ground_sites": [
                {"name": "UT-PUNE", "lat_deg": 16.80, "lon_deg": 75.70, "alt_m": 560.0},
                {"name": "GS-DEL", "lat_deg": 28.61, "lon_deg": 77.21, "alt_m": 220.0},
            ],
            "link": {
                "max_range_km": 4200.0,
                "min_elevation_deg": 12.0,
                "capacity_mbps": 100.0,
                "loss_prob": 0.0,
                "queue_limit": 64,
                "max_isl_degree": 4,
            },
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "UT-PUNE",
                    "destination": "GS-DEL",
                    "start_s": 2.0,
                    "duration_s": 26.0,
                    "rate_pps": rate_pps,
                    "packet_size_bytes": 512,
                }
            ],
        }
    )


def test_frame_serializer_geodetic_nan_and_role_mapping(tmp_path: Path) -> None:
    sc = _walker_scenario(tmp_path, protocol="predictive", n_sats=150, n_planes=10)
    sim = Simulator(sc)
    display_ids = build_display_id_map(sim)
    terminals = build_terminal_list(sc)

    assert infer_terminal_role("UT-PUNE", sc) == "user_terminal"
    assert infer_terminal_role("GS-DEL", sc) == "ground_station"

    # Inject one NaN position to verify serializer skips invalid propagation rows cleanly
    first_sat = next(iter(sim.satellites))
    sim.sat_positions[first_sat][0] = np.array([np.nan, np.nan, np.nan])

    prev_counts: dict[str, tuple[int, int]] = {}
    sim._apply_topology(sim.snapshots[0].time_s, sim.snapshots[0])
    frame = serialize_step_frame(sim, 0, sim.snapshots[0], display_ids, terminals, prev_counts)

    sat_ids = {s["id"] for s in frame["sats"]}
    assert len(frame["sats"]) == len(sim.satellites) - 1
    assert display_ids[first_sat] not in sat_ids

    # Check geodetic coordinates for a valid satellite match orbit.ecef_to_geodetic
    second_sat = [k for k in sim.satellites if k != first_sat][0]
    ecef = sim.sat_positions[second_sat][0]
    exp_lat, exp_lon, exp_alt = ecef_to_geodetic(float(ecef[0]), float(ecef[1]), float(ecef[2]))
    rec = next(s for s in frame["sats"] if s["id"] == display_ids[second_sat])
    assert abs(rec["lat"] - round(exp_lat, 4)) < 1e-4
    assert abs(rec["lon"] - round(exp_lon, 4)) < 1e-4
    assert abs(rec["alt_km"] - round(exp_alt, 2)) < 0.05

    # Check UT -> SAT -> ... -> GS path mapping and hop details
    flow = frame["flows"][0]
    assert flow["src"] == "UT-PUNE"
    assert flow["dst"] == "GS-DEL"
    assert len(flow["path"]) >= 3
    assert flow["path"][0] == "UT-PUNE"
    assert flow["path"][-1] == "GS-DEL"
    for hop_node in flow["path"][1:-1]:
        assert hop_node in sat_ids or hop_node == display_ids[first_sat]

    hop_details = flow["hop_details"]
    assert len(hop_details) == len(flow["path"]) - 1
    assert hop_details[0]["elevation_deg"] is not None
    assert hop_details[-1]["elevation_deg"] is not None
    if len(hop_details) > 2:
        for mid in hop_details[1:-1]:
            assert mid["elevation_deg"] is None
    for h in hop_details:
        assert h["range_km"] > 0
        assert h["delay_ms"] > 0

    # At t=0 before any delivery, avg_latency_ms must be None, never 0.0
    assert frame["metrics"]["avg_latency_ms"] is None


@pytest.mark.parametrize("protocol", ["aodv", "olsr", "practical_predictive", "predictive"])
def test_on_step_observer_has_zero_side_effects(tmp_path: Path, protocol: str) -> None:
    sc_ref = _walker_scenario(tmp_path, protocol=protocol)
    ref_summary = Simulator(sc_ref).run().summary_dict()

    sc_obs = _walker_scenario(tmp_path, protocol=protocol)
    frames = []
    display_ids: dict[str, str] = {}
    terminals = build_terminal_list(sc_obs)
    prev_counts: dict[str, tuple[int, int]] = {}

    def on_step(sim, step_index, snapshot):
        if not display_ids:
            display_ids.update(build_display_id_map(sim))
        frames.append(
            serialize_step_frame(sim, step_index, snapshot, display_ids, terminals, prev_counts)
        )

    sim_obs = Simulator(sc_obs, on_step=on_step)
    obs_summary = sim_obs.run().summary_dict()
    assert obs_summary == ref_summary
    assert len(frames) == len(sim_obs.snapshots)
    assert frames[-1]["done"] is True
    assert [f["step_index"] for f in frames] == list(range(len(sim_obs.snapshots)))
    assert (
        obs_summary["packets_sent"]
        == obs_summary["packets_delivered"] + obs_summary["packets_dropped"] + obs_summary["packets_residual"]
    )


def test_fastapi_endpoints_and_websocket_stream(tmp_path: Path) -> None:
    client = TestClient(app)

    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["status"] == "ok"

    health = client.get("/api/health", headers={"Origin": "http://10.22.67.122:3000"})
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert health.headers.get("access-control-allow-origin") == "http://10.22.67.122:3000"

    scens = client.get("/api/scenarios")
    assert scens.status_code == 200
    names = [s["filename"] for s in scens.json()["scenarios"]]
    assert "mission_control.yaml" in names
    assert "example.yaml" in names

    detail = client.get("/api/scenarios/mission_control.yaml")
    assert detail.status_code == 200
    assert len(detail.json()["terminals"]) == 5

    # Reject path traversal
    bad = client.get("/api/scenarios/..%2Fengine.py")
    assert bad.status_code in (400, 404)

    # Run mission_control.yaml and stream via WebSocket
    run_resp = client.post(
        "/api/run",
        json={
            "scenario": "mission_control.yaml",
            "protocol": "aodv",
            "max_sats": 60,
            "duration_s": 20,
            "time_step_s": 5,
            "seed": 42,
        },
    )
    assert run_resp.status_code == 200
    run_id = run_resp.json()["run_id"]

    frames = []
    with client.websocket_connect(f"/ws/run/{run_id}") as ws:
        while True:
            try:
                frames.append(ws.receive_json())
            except Exception:
                break

    assert len(frames) == 5
    assert frames[0]["t"] == 0.0
    assert frames[-1]["t"] == 20.0
    assert frames[-1]["done"] is True
    assert frames[0]["metrics"]["avg_latency_ms"] is None or frames[0]["metrics"]["avg_latency_ms"] > 0

    results_resp = client.get(f"/api/run/{run_id}/results")
    assert results_resp.status_code == 200
    res_json = results_resp.json()
    assert res_json["manifest"]["protocol"] == "aodv"
    assert len(res_json["flows"]) == 3
    for row in res_json["flows"]:
        assert row["sent"] == row["delivered"] + row["dropped"] + row["residual"]
        if row["mean_latency_s"] is not None:
            assert math.isfinite(row["mean_latency_s"])

    # Protocol comparison endpoint
    cmp_resp = client.post(
        "/api/compare",
        json={
            "scenario": "mission_control.yaml",
            "max_sats": 40,
            "duration_s": 15,
            "time_step_s": 5,
            "seed": 42,
            "protocols": ["aodv", "predictive"],
        },
    )
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    assert [r["protocol"] for r in cmp_data["results"]] == ["aodv", "predictive"]
    assert cmp_data["results"][0]["is_benchmark"] is False
    assert cmp_data["results"][1]["is_benchmark"] is True
