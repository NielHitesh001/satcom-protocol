"""Phase 4 model fidelity tests (opt-in constraints and future-snapshot oracle)."""

from __future__ import annotations

import copy
import math
from pathlib import Path

import numpy as np
import pytest

import links
from config import GroundSite, LinkParams, Scenario
from engine import Simulator, run_scenario
from links import LinkEdge, TopologySnapshot
from orbit import WGS84_A, ground_site_ecef
from routing.base import Packet, PacketType
from routing.predictive import PredictiveProtocol


def _base_scenario_dict(tle_path: str = "data/starlink_sample.tle") -> dict:
    return {
        "name": "phase4_test",
        "start_time_utc": "2026-01-01T00:00:00Z",
        "duration_s": 20.0,
        "time_step_s": 10.0,
        "tle_path": tle_path,
        "tle_snapshot_id": "phase4_test",
        "ground_sites": [],
        "traffic": [
            {
                "flow_id": "f1",
                "source": "SAT-1",
                "destination": "SAT-2",
                "start_s": 0.0,
                "duration_s": 5.0,
                "rate_pps": 1.0,
                "packet_size_bytes": 512,
            }
        ],
        "link": {
            "max_range_km": 5000.0,
            "min_elevation_deg": 10.0,
            "capacity_mbps": 100.0,
            "loss_prob": 0.0,
            "queue_limit": 64,
        },
        "protocol": "predictive",
        "seed": 42,
    }


def test_max_isl_degree_validation() -> None:
    for invalid in (-1, True, 1.5):
        data = _base_scenario_dict()
        data["link"]["max_isl_degree"] = invalid
        with pytest.raises(ValueError, match="max_isl_degree"):
            Scenario.from_dict(data)

    for valid in (None, 0, 4):
        data = _base_scenario_dict()
        data["link"]["max_isl_degree"] = valid
        assert Scenario.from_dict(data).link.max_isl_degree == valid


def test_min_grazing_altitude_gates_sat_sat_los_and_preserves_default() -> None:
    # Chord between p1 and p2 has closest approach at (r_min, 0, 0) -> 50 km above WGS84_A.
    r_min = WGS84_A + 50.0
    half_chord = 2000.0
    p1 = np.array([r_min, -half_chord, 0.0], dtype=float)
    p2 = np.array([r_min, half_chord, 0.0], dtype=float)
    assert math.hypot(r_min, half_chord) > WGS84_A + 300.0

    # Default min_altitude_km=0.0 allows the 50 km grazing path.
    assert links.los_clear(p1, p2) is True
    snap_default = links.compute_snapshot(
        0.0,
        {"S1": p1, "S2": p2},
        {},
        LinkParams(max_range_km=5000.0),
        use_spatial_index=False,
    )
    assert len(snap_default.edges) == 1

    # Requiring 80 km grazing altitude blocks the 50 km chord.
    assert links.los_clear(p1, p2, WGS84_A, 80.0) is False
    snap_blocked = links.compute_snapshot(
        0.0,
        {"S1": p1, "S2": p2},
        {},
        LinkParams(max_range_km=5000.0, min_grazing_altitude_km=80.0),
        use_spatial_index=False,
    )
    assert len(snap_blocked.edges) == 0

    # Higher pair with 120 km grazing altitude clears the 80 km threshold.
    r_high = WGS84_A + 120.0
    p3 = np.array([r_high, -half_chord, 0.0], dtype=float)
    p4 = np.array([r_high, half_chord, 0.0], dtype=float)
    snap_clear = links.compute_snapshot(
        0.0,
        {"S3": p3, "S4": p4},
        {},
        LinkParams(max_range_km=5000.0, min_grazing_altitude_km=80.0),
        use_spatial_index=False,
    )
    assert len(snap_clear.edges) == 1

    # Ground-satellite links are unaffected by min_grazing_altitude_km.
    gnd = ground_site_ecef(0.0, 0.0, 0.0)
    sat_over = ground_site_ecef(0.0, 0.0, 550_000.0)
    snap_gnd = links.compute_snapshot(
        0.0,
        {"S_OVER": sat_over},
        {"GND": gnd},
        LinkParams(max_range_km=5000.0, min_elevation_deg=10.0, min_grazing_altitude_km=200.0),
        use_spatial_index=False,
    )
    assert snap_gnd.adj["GND"] == {"S_OVER"}

    # Validation rejects negative or non-finite min_grazing_altitude_km.
    for invalid in (-5.0, float("nan"), float("inf")):
        data = _base_scenario_dict()
        data["link"]["min_grazing_altitude_km"] = invalid
        with pytest.raises(ValueError, match="min_grazing_altitude_km"):
            Scenario.from_dict(data)


def test_separate_isl_and_ground_capacity_and_loss() -> None:
    # Snapshot test: G-S1 (ground) vs S1-S2 (ISL) receive separate capacity & loss_prob.
    gnd = ground_site_ecef(0.0, 0.0, 0.0)
    s1 = ground_site_ecef(0.0, 0.0, 550_000.0)
    s2 = ground_site_ecef(0.0, 5.0, 550_000.0)
    params = LinkParams(
        max_range_km=5000.0,
        min_elevation_deg=10.0,
        capacity_mbps=50.0,
        loss_prob=0.1,
        isl_capacity_mbps=200.0,
        ground_capacity_mbps=10.0,
        isl_loss_prob=0.0,
        ground_loss_prob=0.25,
    )
    snap = links.compute_snapshot(0.0, {"S1": s1, "S2": s2}, {"G": gnd}, params, use_spatial_index=False)
    e_isl = snap.edge_index[("S1", "S2")]
    e_gnd = snap.edge_index[("G", "S1")]
    assert e_isl.capacity_mbps == pytest.approx(200.0)
    assert e_isl.loss_prob == pytest.approx(0.0)
    assert e_gnd.capacity_mbps == pytest.approx(10.0)
    assert e_gnd.loss_prob == pytest.approx(0.25)

    # Validation checks on all 4 new optional fields.
    for field, bad_vals in (
        ("isl_capacity_mbps", (0.0, -10.0, float("nan"))),
        ("ground_capacity_mbps", (0.0, -5.0, float("inf"))),
        ("isl_loss_prob", (-0.1, 1.1, float("nan"))),
        ("ground_loss_prob", (-0.1, 1.5, float("inf"))),
    ):
        for val in bad_vals:
            data = _base_scenario_dict()
            data["link"][field] = val
            with pytest.raises(ValueError, match=field):
                Scenario.from_dict(data)

    # End-to-end Simulator check: separate capacity (serialization delay) and loss_prob.
    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"

    def _run_two_link(
        *,
        isl_cap: float,
        ground_cap: float,
        isl_loss: float,
        ground_loss: float,
    ):
        scn = Scenario.from_dict(
            {
                "name": "isl_ground_split",
                "start_time_utc": "2026-01-01T00:00:00Z",
                "duration_s": 5.0,
                "time_step_s": 5.0,
                "tle_path": str(tle),
                "max_sats": 2,
                "protocol": "predictive",
                "ground_sites": [{"name": "GND-1", "lat_deg": 0.0, "lon_deg": 0.0}],
                "link": {
                    "max_range_km": 5000.0,
                    "min_elevation_deg": 10.0,
                    "capacity_mbps": 50.0,
                    "loss_prob": 0.0,
                    "isl_capacity_mbps": isl_cap,
                    "ground_capacity_mbps": ground_cap,
                    "isl_loss_prob": isl_loss,
                    "ground_loss_prob": ground_loss,
                    "queue_limit": 16,
                },
                "traffic": [
                    {
                        "flow_id": "f_gnd",
                        "source": "GND-1",
                        "destination": "STARLINK-1007",
                        "start_s": 0.0,
                        "duration_s": 1.0,
                        "rate_pps": 1.0,
                        "packet_size_bytes": 1000,
                    },
                    {
                        "flow_id": "f_isl",
                        "source": "STARLINK-1007",
                        "destination": "STARLINK-1008",
                        "start_s": 0.0,
                        "duration_s": 1.0,
                        "rate_pps": 1.0,
                        "packet_size_bytes": 1000,
                    },
                    {
                        "flow_id": "f_e2e",
                        "source": "GND-1",
                        "destination": "STARLINK-1008",
                        "start_s": 0.5,
                        "duration_s": 1.0,
                        "rate_pps": 1.0,
                        "packet_size_bytes": 1000,
                    },
                ],
            }
        )
        sim = Simulator(scn)
        u, v = list(sim.satellites)[:2]
        sat_pos = {u: ground_site_ecef(0.0, 0.0, 550_000.0), v: ground_site_ecef(0.0, 20.0, 550_000.0)}
        snap0 = links.compute_snapshot(0.0, sat_pos, sim.ground_positions, scn.link, use_spatial_index=False)
        sim.snapshots = [snap0]
        sim.protocol.load_snapshots(sim.snapshots)
        sim._event_q.clear()
        sim._sequence = 0
        sim._push(0.0, "topology", payload=snap0)
        sim._push(
            0.1,
            "inject",
            packet=Packet(1, "GND-1", u, PacketType.DATA, 1000, 0.1, flow_id="f_gnd"),
            payload="f_gnd",
        )
        sim._push(
            0.2,
            "inject",
            packet=Packet(2, u, v, PacketType.DATA, 1000, 0.2, flow_id="f_isl"),
            payload="f_isl",
        )
        sim._push(
            0.5,
            "inject",
            packet=Packet(3, "GND-1", v, PacketType.DATA, 1000, 0.5, flow_id="f_e2e"),
            payload="f_e2e",
        )
        sim._push(5.0, "end")
        return sim.run(), snap0, u, v

    # 1. Capacity separation (ground 1 Mbps -> 8 ms ser; ISL 100 Mbps -> 0.08 ms ser)
    m_cap, snap0, u, v = _run_two_link(isl_cap=100.0, ground_cap=1.0, isl_loss=0.0, ground_loss=0.0)
    d_gnd = snap0.edge_index[tuple(sorted(("GND-1", u)))].delay_s
    d_isl = snap0.edge_index[tuple(sorted((u, v)))].delay_s
    assert m_cap.flows["f_gnd"].latencies_s[0] == pytest.approx(0.008 + d_gnd, abs=1e-9)
    assert m_cap.flows["f_isl"].latencies_s[0] == pytest.approx(0.00008 + d_isl, abs=1e-9)
    assert m_cap.flows["f_e2e"].latencies_s[0] == pytest.approx(0.008 + d_gnd + 0.00008 + d_isl, abs=1e-9)

    # 2. Ground loss = 1.0, ISL loss = 0.0 -> ground and e2e drop; ISL delivers.
    m_gdrop, _, _, _ = _run_two_link(isl_cap=100.0, ground_cap=1.0, isl_loss=0.0, ground_loss=1.0)
    assert m_gdrop.flows["f_gnd"].dropped == 1 and m_gdrop.flows["f_isl"].delivered == 1
    assert m_gdrop.flows["f_e2e"].dropped == 1

    # 3. Ground loss = 0.0, ISL loss = 1.0 -> ground delivers; ISL and e2e drop.
    m_idrop, _, _, _ = _run_two_link(isl_cap=100.0, ground_cap=1.0, isl_loss=1.0, ground_loss=0.0)
    assert m_idrop.flows["f_gnd"].delivered == 1 and m_idrop.flows["f_isl"].dropped == 1
    assert m_idrop.flows["f_e2e"].dropped == 1

    for m in (m_cap, m_gdrop, m_idrop):
        for f in m.flows.values():
            assert f.sent == f.delivered + f.dropped + f.residual


def test_per_node_transmitter_limit_serializes_across_links() -> None:
    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"

    def _run_fanout(max_tx: int | None):
        scn = Scenario.from_dict(
            {
                "name": "tx_limit",
                "start_time_utc": "2026-01-01T00:00:00Z",
                "duration_s": 5.0,
                "time_step_s": 5.0,
                "tle_path": str(tle),
                "max_sats": 4,
                "protocol": "predictive",
                "ground_sites": [],
                "link": {
                    "max_range_km": 5000.0,
                    "capacity_mbps": 1.0,  # 12,500 B = 100,000 bits -> 0.100 s serialization
                    "loss_prob": 0.0,
                    "queue_limit": 16,
                    "max_transmitters_per_node": max_tx,
                },
                "traffic": [
                    {
                        "flow_id": f"f{i}",
                        "source": "STARLINK-1007",
                        "destination": dst,
                        "start_s": 0.0,
                        "duration_s": 1.0,
                        "rate_pps": 1.0,
                        "packet_size_bytes": 12500,
                    }
                    for i, dst in enumerate(("STARLINK-1008", "STARLINK-1009", "STARLINK-1010"), 1)
                ],
            }
        )
        sim = Simulator(scn)
        sats = list(sim.satellites)[:4]
        hub, d1, d2, d3 = sats
        prop_s = 0.01
        edges = [
            LinkEdge(hub, d, delay_s=prop_s, capacity_mbps=1.0, distance_km=prop_s * links.C_LIGHT_KM_S)
            for d in (d1, d2, d3)
        ]
        adj = {hub: {d1, d2, d3}, d1: {hub}, d2: {hub}, d3: {hub}}
        snap0 = TopologySnapshot(time_s=0.0, edges=edges, adj=adj)
        sim.snapshots = [snap0]
        sim.protocol.load_snapshots(sim.snapshots)
        sim._event_q.clear()
        sim._sequence = 0
        sim._push(0.0, "topology", payload=snap0)
        for pid, (fid, dst) in enumerate((("f1", d1), ("f2", d2), ("f3", d3)), 1):
            sim._push(
                0.0,
                "inject",
                packet=Packet(pid, hub, dst, PacketType.DATA, 12500, 0.0, flow_id=fid),
                payload=fid,
            )
        sim._push(5.0, "end")
        return sim.run()

    m_none = _run_fanout(None)
    lats_none = sorted(m_none.flows[f"f{i}"].latencies_s[0] for i in (1, 2, 3))
    assert lats_none == pytest.approx([0.11, 0.11, 0.11], abs=1e-9)

    m_one = _run_fanout(1)
    lats_one = sorted(m_one.flows[f"f{i}"].latencies_s[0] for i in (1, 2, 3))
    assert lats_one == pytest.approx([0.11, 0.21, 0.31], abs=1e-9)

    m_two = _run_fanout(2)
    lats_two = sorted(m_two.flows[f"f{i}"].latencies_s[0] for i in (1, 2, 3))
    assert lats_two == pytest.approx([0.11, 0.11, 0.21], abs=1e-9)

    for bad in (0, -1, True):
        data = _base_scenario_dict()
        data["link"]["max_transmitters_per_node"] = bad
        with pytest.raises(ValueError, match="max_transmitters_per_node"):
            Scenario.from_dict(data)


def test_per_node_transmitter_limit_same_link_pipelining_and_teardown() -> None:
    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    # Case A: max_tx=2 -> two back-to-back packets on (hub, d1) chain onto 1 slot,
    # leaving the 2nd transmitter free at t=0.0 for (hub, d2).
    scn_a = Scenario.from_dict(
        {
            "name": "tx_pipeline",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 5.0,
            "time_step_s": 5.0,
            "tle_path": str(tle),
            "max_sats": 3,
            "protocol": "predictive",
            "ground_sites": [],
            "link": {
                "max_range_km": 5000.0,
                "capacity_mbps": 1.0,
                "queue_limit": 16,
                "max_transmitters_per_node": 2,
            },
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1008",
                    "start_s": 0.0,
                    "duration_s": 1.0,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 12500,
                },
                {
                    "flow_id": "f2",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1009",
                    "start_s": 0.0,
                    "duration_s": 1.0,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 12500,
                },
            ],
        }
    )
    sim_a = Simulator(scn_a)
    hub, d1, d2 = list(sim_a.satellites)[:3]
    prop_s = 0.01
    snap_a = TopologySnapshot(
        time_s=0.0,
        edges=[
            LinkEdge(hub, d1, prop_s, 1.0, prop_s * links.C_LIGHT_KM_S),
            LinkEdge(hub, d2, prop_s, 1.0, prop_s * links.C_LIGHT_KM_S),
        ],
        adj={hub: {d1, d2}, d1: {hub}, d2: {hub}},
    )
    sim_a.snapshots = [snap_a]
    sim_a.protocol.load_snapshots([snap_a])
    sim_a._event_q.clear()
    sim_a._sequence = 0
    sim_a._push(0.0, "topology", payload=snap_a)
    sim_a._push(0.0, "inject", packet=Packet(1, hub, d1, PacketType.DATA, 12500, 0.0, flow_id="f1"), payload="f1")
    sim_a._push(0.0, "inject", packet=Packet(2, hub, d1, PacketType.DATA, 12500, 0.0, flow_id="f1"), payload="f1")
    sim_a._push(0.0, "inject", packet=Packet(3, hub, d2, PacketType.DATA, 12500, 0.0, flow_id="f2"), payload="f2")
    sim_a._push(5.0, "end")
    m_a = sim_a.run()
    assert sorted(m_a.flows["f1"].latencies_s) == pytest.approx([0.11, 0.21], abs=1e-9)
    assert m_a.flows["f2"].latencies_s == pytest.approx([0.11], abs=1e-9)

    # Case B: max_tx=1 -> teardown of (hub, d1) at t=0.05 drops mid-TX pkt on d1 and
    # releases hub's transmitter slot immediately so a pkt injected on (hub, d2) at t=0.05 starts at 0.05.
    scn_b = copy.deepcopy(scn_a)
    scn_b.link.max_transmitters_per_node = 1
    sim_b = Simulator(scn_b)
    snap_b0 = TopologySnapshot(
        time_s=0.0,
        edges=[
            LinkEdge(hub, d1, prop_s, 1.0, prop_s * links.C_LIGHT_KM_S),
            LinkEdge(hub, d2, prop_s, 1.0, prop_s * links.C_LIGHT_KM_S),
        ],
        adj={hub: {d1, d2}, d1: {hub}, d2: {hub}},
    )
    snap_b1 = TopologySnapshot(
        time_s=0.05,
        edges=[LinkEdge(hub, d2, prop_s, 1.0, prop_s * links.C_LIGHT_KM_S)],
        adj={hub: {d2}, d1: set(), d2: {hub}},
    )
    sim_b.snapshots = [snap_b0, snap_b1]
    sim_b.protocol.load_snapshots([snap_b0, snap_b1])
    sim_b._event_q.clear()
    sim_b._sequence = 0
    sim_b._push(0.0, "topology", payload=snap_b0)
    sim_b._push(0.05, "topology", payload=snap_b1)
    sim_b._push(0.0, "inject", packet=Packet(1, hub, d1, PacketType.DATA, 12500, 0.0, flow_id="f1"), payload="f1")
    sim_b._push(0.05, "inject", packet=Packet(2, hub, d2, PacketType.DATA, 12500, 0.05, flow_id="f2"), payload="f2")
    sim_b._push(5.0, "end")
    m_b = sim_b.run()
    assert m_b.flows["f1"].dropped == 1
    assert m_b.flows["f2"].delivered == 1
    assert m_b.flows["f2"].latencies_s == pytest.approx([0.11], abs=1e-9)
    for f in m_b.flows.values():
        assert f.sent == f.delivered + f.dropped + f.residual


def test_oracle_routes_over_future_snapshots_across_link_changes() -> None:
    from routing.oracle import OracleProtocol

    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": "oracle_future_link",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 0.1,
            "time_step_s": 0.008,
            "tle_path": str(tle),
            "max_sats": 5,
            "protocol": "oracle",
            "ground_sites": [],
            "link": {"max_range_km": 5000.0, "capacity_mbps": 100.0, "loss_prob": 0.0, "queue_limit": 16},
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1011",
                    "start_s": 0.0,
                    "duration_s": 0.01,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 512,
                }
            ],
        }
    )

    def _build_two_snap_sim(protocol_name: str):
        s_copy = copy.deepcopy(scn)
        s_copy.protocol = protocol_name
        sim = Simulator(s_copy)
        s, a, b, c, d = list(sim.satellites)[:5]
        nodes = sim.nodes

        def edge(u: str, v: str, km: float) -> LinkEdge:
            return LinkEdge(u, v, km / links.C_LIGHT_KM_S, 100.0, km)

        # Snapshot 0 (t=0.000): S-A-D is 2 hops (~10ms + 10ms), S-B-C is connected (C-D not yet up)
        snap0 = TopologySnapshot(
            time_s=0.0,
            edges=[edge(s, a, 3000.0), edge(a, d, 3000.0), edge(s, b, 1500.0), edge(b, c, 1500.0)],
            adj={s: {a, b}, a: {s, d}, b: {s, c}, c: {b}, d: {a}},
        )
        # Snapshot 1 (t=0.008): A's links go down at 8ms (before arrival at A ~10ms); C-D comes up at 8ms!
        snap1 = TopologySnapshot(
            time_s=0.008,
            edges=[edge(s, b, 1500.0), edge(b, c, 1500.0), edge(c, d, 1500.0)],
            adj={s: {b}, a: set(), b: {s, c}, c: {b, d}, d: {c}},
        )
        assert set(nodes) >= {s, a, b, c, d}
        sim.snapshots = [snap0, snap1]
        sim.protocol.load_snapshots(sim.snapshots)
        sim._event_q.clear()
        sim._sequence = 0
        sim._push(0.0, "topology", payload=snap0)
        sim._push(0.008, "topology", payload=snap1)
        sim._push(0.0, "inject", packet=Packet(1, s, d, PacketType.DATA, 512, 0.0, flow_id="f1"), payload="f1")
        sim._push(0.1, "end")
        return sim, s, a, b, d

    sim_pred, s, a, b, d = _build_two_snap_sim("predictive")
    assert sim_pred.protocol.next_hop(s, d, 0.0) == a
    m_pred = sim_pred.run()
    assert m_pred.flows["f1"].delivered == 0
    assert m_pred.flows["f1"].dropped == 1

    sim_ora, s, a, b, d = _build_two_snap_sim("oracle")
    assert isinstance(sim_ora.protocol, OracleProtocol)
    assert sim_ora.protocol.next_hop(s, d, 0.0) == b
    m_ora = sim_ora.run()
    assert m_ora.flows["f1"].delivered == 1
    assert m_ora.flows["f1"].dropped == 0
    assert m_ora.flows["f1"].residual == 0
    assert m_ora.control_messages_sent == 0


def test_oracle_minimises_delivery_time_over_hops_and_avoids_mid_tx_teardown() -> None:
    from routing.oracle import OracleProtocol

    nodes = ["S", "X", "P", "Q", "D", "FastDown", "Stable"]

    # 1. Static graph: S->X->D (2 long hops = 9000 km) vs S->P->Q->D (3 short hops = 3600 km)
    snap_static = TopologySnapshot(
        time_s=0.0,
        edges=[
            LinkEdge("S", "X", 4500.0 / links.C_LIGHT_KM_S, 100.0, 4500.0),
            LinkEdge("X", "D", 4500.0 / links.C_LIGHT_KM_S, 100.0, 4500.0),
            LinkEdge("S", "P", 1200.0 / links.C_LIGHT_KM_S, 100.0, 1200.0),
            LinkEdge("P", "Q", 1200.0 / links.C_LIGHT_KM_S, 100.0, 1200.0),
            LinkEdge("Q", "D", 1200.0 / links.C_LIGHT_KM_S, 100.0, 1200.0),
        ],
        adj={"S": {"X", "P"}, "X": {"S", "D"}, "P": {"S", "Q"}, "Q": {"P", "D"}, "D": {"X", "Q"}},
    )
    pred = PredictiveProtocol(nodes)
    pred.load_snapshots([snap_static])
    ora = OracleProtocol(nodes)
    ora.load_snapshots([snap_static])
    assert pred.next_hop("S", "D", 0.0) == "X"  # fewer hops
    assert ora.next_hop("S", "D", 0.0) == "P"   # earlier delivery time

    # 2. Mid-TX teardown avoidance: S-FastDown (0.5 Mbps -> 8.192 ms TX for 512 B) breaks at t=5 ms.
    snap_t0 = TopologySnapshot(
        time_s=0.0,
        edges=[
            LinkEdge("S", "FastDown", 500.0 / links.C_LIGHT_KM_S, 0.5, 500.0),
            LinkEdge("FastDown", "D", 500.0 / links.C_LIGHT_KM_S, 100.0, 500.0),
            LinkEdge("S", "Stable", 3000.0 / links.C_LIGHT_KM_S, 100.0, 3000.0),
            LinkEdge("Stable", "D", 3000.0 / links.C_LIGHT_KM_S, 100.0, 3000.0),
        ],
        adj={
            "S": {"FastDown", "Stable"},
            "FastDown": {"S", "D"},
            "Stable": {"S", "D"},
            "D": {"FastDown", "Stable"},
        },
    )
    snap_t1 = TopologySnapshot(
        time_s=0.005,
        edges=[
            LinkEdge("FastDown", "D", 500.0 / links.C_LIGHT_KM_S, 100.0, 500.0),
            LinkEdge("S", "Stable", 3000.0 / links.C_LIGHT_KM_S, 100.0, 3000.0),
            LinkEdge("Stable", "D", 3000.0 / links.C_LIGHT_KM_S, 100.0, 3000.0),
        ],
        adj={"S": {"Stable"}, "FastDown": {"D"}, "Stable": {"S", "D"}, "D": {"FastDown", "Stable"}},
    )
    ora2 = OracleProtocol(nodes)
    ora2.load_snapshots([snap_t0, snap_t1])
    assert ora2.next_hop("S", "D", 0.0, packet_size_bytes=512) == "Stable"


def test_protocol_aliases_and_example_yaml_default_invariance() -> None:
    from routing.oracle import OracleProtocol

    ex_path = Path(__file__).resolve().parent.parent / "scenarios" / "example.yaml"
    m_pred = run_scenario(ex_path)

    raw = __import__("yaml").safe_load(ex_path.read_text())
    raw_pred = copy.deepcopy(raw)
    raw_pred["tle_path"] = str((ex_path.parent.parent / raw_pred["tle_path"]).resolve())
    raw_pred["protocol"] = "predictive"
    s_pred = Simulator(Scenario.from_dict(raw_pred))
    assert isinstance(s_pred.protocol, PredictiveProtocol)
    res_pred = s_pred.run().summary_dict()

    raw_isp = copy.deepcopy(raw_pred)
    raw_isp["protocol"] = "instantaneous_shortest_path"
    s_isp = Simulator(Scenario.from_dict(raw_isp))
    assert isinstance(s_isp.protocol, PredictiveProtocol)
    res_isp = s_isp.run().summary_dict()

    for key in ("packets_sent", "packets_delivered", "packets_dropped", "packets_residual", "mean_latency_s", "control_sent"):
        assert res_pred[key] == res_isp[key]

    for ora_name in ("oracle", "predictive_oracle"):
        raw_ora = copy.deepcopy(raw_pred)
        raw_ora["protocol"] = ora_name
        s_ora = Simulator(Scenario.from_dict(raw_ora))
        assert isinstance(s_ora.protocol, OracleProtocol)
        m_ora = s_ora.run()
        s_dict = m_ora.summary_dict()
        assert s_dict["packets_sent"] == (
            s_dict["packets_delivered"] + s_dict["packets_dropped"] + s_dict["packets_residual"]
        )
        assert s_dict["delivery_ratio"] == pytest.approx(1.0)
        assert s_dict["control_sent"] == 0
        assert s_dict["mean_latency_s"] <= res_pred["mean_latency_s"] + 1e-12
    assert m_pred.summary_dict()["packets_sent"] > 0
