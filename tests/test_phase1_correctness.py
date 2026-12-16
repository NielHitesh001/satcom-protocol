"""Phase 1 correctness regression tests."""

from __future__ import annotations

import numpy as np
import pytest

from config import LinkParams
from links import compute_snapshot, elevation_deg
from orbit import ground_site_ecef


# ---------------------------------------------------------------------------
# Items 1–3: Ground–satellite links & WGS-84 geodetic normal elevation
# ---------------------------------------------------------------------------


def test_elevation_uses_wgs84_geodetic_normal() -> None:
    """A satellite directly along the WGS-84 geodetic normal has 90° elevation."""
    lat_deg, lon_deg = 45.0, 20.0
    gnd = ground_site_ecef(lat_deg, lon_deg, 0.0)
    sat_overhead = ground_site_ecef(lat_deg, lon_deg, 550_000.0)
    assert elevation_deg(sat_overhead, gnd) == pytest.approx(90.0, abs=1e-6)

    # A vector orthogonal to the geodetic normal lies on the local horizon (0°).
    lat_rad, lon_rad = np.radians(lat_deg), np.radians(lon_deg)
    north = np.array(
        [
            -np.sin(lat_rad) * np.cos(lon_rad),
            -np.sin(lat_rad) * np.sin(lon_rad),
            np.cos(lat_rad),
        ],
        dtype=np.float64,
    )
    sat_horizon = gnd + 500.0 * north
    assert elevation_deg(sat_horizon, gnd) == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize("lat_deg", [0.0, 13.0, 29.0, 52.0, 70.0])
def test_ground_links_overhead_across_latitudes(lat_deg: float) -> None:
    """Overhead satellites at latitudes 0, 13, 29, 52, and 70 must all link."""
    lon_deg = 77.0
    gnd = ground_site_ecef(lat_deg, lon_deg, 0.0)
    sat = ground_site_ecef(lat_deg, lon_deg, 550_000.0)
    params = LinkParams(max_range_km=2000.0, min_elevation_deg=25.0)
    snap = compute_snapshot(0.0, {"SAT-1": sat}, {"GS-1": gnd}, params)
    assert "SAT-1" in snap.adj["GS-1"]
    assert "GS-1" in snap.adj["SAT-1"]
    assert len(snap.edges) == 1


@pytest.mark.parametrize("lat_deg", [0.0, 13.0, 29.0, 52.0, 70.0])
def test_ground_links_reject_below_horizon(lat_deg: float) -> None:
    """A satellite below the local horizon must not link, even if min_elevation_deg <= 0."""
    lon_deg = 77.0
    gnd = ground_site_ecef(lat_deg, lon_deg, 0.0)
    lat_rad, lon_rad = np.radians(lat_deg), np.radians(lon_deg)
    up = np.array(
        [
            np.cos(lat_rad) * np.cos(lon_rad),
            np.cos(lat_rad) * np.sin(lon_rad),
            np.sin(lat_rad),
        ],
        dtype=np.float64,
    )
    east = np.array([-np.sin(lon_rad), np.cos(lon_rad), 0.0], dtype=np.float64)

    sat_below = gnd + 800.0 * east - 50.0 * up
    sat_just_below = gnd + 800.0 * east - 0.01 * up
    assert elevation_deg(sat_below, gnd) < 0.0
    assert elevation_deg(sat_just_below, gnd) < 0.0

    # Even when configured min_elevation_deg is negative/zero, elevation > 0 is required.
    params = LinkParams(max_range_km=15000.0, min_elevation_deg=-10.0)
    snap = compute_snapshot(
        0.0,
        {"SAT-BELOW": sat_below, "SAT-JUST-BELOW": sat_just_below},
        {"GS-1": gnd},
        params,
        include_sat_sat=False,
    )
    assert snap.adj["GS-1"] == set()
    assert snap.edges == []


# ---------------------------------------------------------------------------
# Item 4: Carry flow_id from generator to metrics; remove (src, dst) lookup
# ---------------------------------------------------------------------------


def test_two_flows_with_identical_endpoints_tracked_separately() -> None:
    """Two flows sharing identical (source, destination) must record distinct metrics."""
    from pathlib import Path
    from config import Scenario
    from engine import Simulator

    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": "identical_endpoints",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 30.0,
            "time_step_s": 10.0,
            "tle_path": str(tle),
            "tle_snapshot_id": "sample",
            "max_sats": 8,
            "protocol": "predictive",
            "seed": 42,
            "ground_sites": [],
            "link": {"max_range_km": 8000.0, "capacity_mbps": 100.0, "loss_prob": 0.0},
            "traffic": [
                {
                    "flow_id": "flow_a",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1010",
                    "start_s": 1.0,
                    "duration_s": 10.0,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 512,
                },
                {
                    "flow_id": "flow_b",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1010",
                    "start_s": 1.0,
                    "duration_s": 10.0,
                    "rate_pps": 0.5,
                    "packet_size_bytes": 256,
                },
            ],
        }
    )
    assert not hasattr(Simulator, "_flow_id_for_packet")
    metrics = Simulator(scn).run()
    fa = metrics.flows["flow_a"]
    fb = metrics.flows["flow_b"]
    assert fa.sent == 10
    assert fb.sent == 5
    assert fa.sent == fa.delivered + fa.dropped + fa.residual
    assert fb.sent == fb.delivered + fb.dropped + fb.residual
    assert fa.delivered > 0 and fb.delivered > 0


# ---------------------------------------------------------------------------
# Item 5: Startup validation for unknown flow endpoints & name collisions
# ---------------------------------------------------------------------------


def test_startup_rejects_unknown_flow_endpoints() -> None:
    """Simulator must raise ValueError at startup for unknown flow source or destination."""
    from pathlib import Path
    from config import Scenario
    from engine import Simulator

    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    base = {
        "name": "bad_endpoint",
        "start_time_utc": "2026-01-01T00:00:00Z",
        "duration_s": 20.0,
        "time_step_s": 10.0,
        "tle_path": str(tle),
        "max_sats": 8,
        "protocol": "aodv",
        "ground_sites": [],
    }
    bad_src = Scenario.from_dict(
        {
            **base,
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "NO-SUCH-NODE",
                    "destination": "STARLINK-1010",
                    "start_s": 1.0,
                    "duration_s": 5.0,
                    "rate_pps": 1.0,
                }
            ],
        }
    )
    with pytest.raises(ValueError, match="NO-SUCH-NODE"):
        Simulator(bad_src)

    bad_dst = Scenario.from_dict(
        {
            **base,
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1007",
                    "destination": "MISSING-DST",
                    "start_s": 1.0,
                    "duration_s": 5.0,
                    "rate_pps": 1.0,
                }
            ],
        }
    )
    with pytest.raises(ValueError, match="MISSING-DST"):
        Simulator(bad_dst)


def test_startup_rejects_ground_site_colliding_with_satellite_name() -> None:
    """Simulator must raise ValueError at startup when a ground site collides with a satellite."""
    from pathlib import Path
    from config import Scenario
    from engine import Simulator

    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": "collision",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 20.0,
            "time_step_s": 10.0,
            "tle_path": str(tle),
            "max_sats": 8,
            "protocol": "predictive",
            "ground_sites": [{"name": "STARLINK-1007", "lat_deg": 12.97, "lon_deg": 77.59}],
            "traffic": [],
        }
    )
    with pytest.raises(ValueError, match="STARLINK-1007"):
        Simulator(scn)


# ---------------------------------------------------------------------------
# Item 6: Link down drops untransmitted/queued DATA & clears queue/busy time
# ---------------------------------------------------------------------------


def test_link_down_drops_untransmitted_and_queued_data_and_clears_link_state() -> None:
    """When a link goes down, mid-TX and queued DATA drop; post-TX in-flight DATA survives; busy/queue clear."""
    import heapq
    from pathlib import Path
    from config import Scenario
    from engine import Simulator
    from links import LinkEdge, TopologySnapshot
    from routing.base import Packet, PacketType

    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": "link_down_drop",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 10.0,
            "time_step_s": 10.0,
            "tle_path": str(tle),
            "max_sats": 2,
            "protocol": "predictive",
            "ground_sites": [],
            "link": {"max_range_km": 5000.0, "capacity_mbps": 0.008, "queue_limit": 16},
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1008",
                    "start_s": 99.0,  # disable auto-generated traffic; we inject controlled times
                    "duration_s": 1.0,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 1000,
                }
            ],
        }
    )
    sim = Simulator(scn)
    u, v = "STARLINK-1007", "STARLINK-1008"
    # 1000 bytes = 8000 bits; at 0.008 Mbps (8000 bps), serialization = 1.0 s; delay = 0.2 s.
    edge = LinkEdge(u=u, v=v, delay_s=0.2, capacity_mbps=0.008, distance_km=59958.4916)
    snap_up_0 = TopologySnapshot(time_s=0.0, edges=[edge], adj={u: {v}, v: {u}})
    snap_down = TopologySnapshot(time_s=2.5, edges=[], adj={u: set(), v: set()})
    snap_up_3 = TopologySnapshot(time_s=3.0, edges=[edge], adj={u: {v}, v: {u}})

    sim._event_q.clear()
    sim._sequence = 0
    sim.snapshots = [snap_up_0, snap_down, snap_up_3]
    sim.protocol.load_snapshots(sim.snapshots)
    for snap in sim.snapshots:
        sim._push(snap.time_s, "topology", payload=snap)

    # Inject 4 packets at t=0.45 -> ser=1.0s each:
    # pkt 1: [0.45, 1.45], arrives 1.65 (delivered before link down)
    # pkt 2: [1.45, 2.45], arrives 2.65 (finished TX at 2.45 < 2.5, in propagation when link goes down -> survives!)
    # pkt 3: [2.45, 3.45] (mid-TX at t=2.5 -> must drop!)
    # pkt 4: [3.45, 4.45] (queued at t=2.5 -> must drop!)
    # pkt 5: [4.45, 5.45] (queued at t=2.5 -> must drop!)
    for pid in range(1, 6):
        pkt = Packet(
            pkt_id=pid,
            src=u,
            dst=v,
            type=PacketType.DATA,
            size_bytes=1000,
            creation_time_s=0.45,
            path=[u],
            flow_id="f1",
        )
        sim._push(0.45, "inject", packet=pkt, payload="f1")

    # Inject pkt 6 at t=3.0 after link comes back up:
    # Since busy time from pkts 3-5 must be cleared at t=2.5, pkt 6 starts TX immediately at 3.0 -> arrives 4.2.
    pkt6 = Packet(
        pkt_id=6,
        src=u,
        dst=v,
        type=PacketType.DATA,
        size_bytes=1000,
        creation_time_s=3.0,
        path=[u],
        flow_id="f1",
    )
    sim._push(3.0, "inject", packet=pkt6, payload="f1")
    sim._push(10.0, "end")

    # Step manually up to just after t=2.5 topology down event to inspect internal queue/busy state
    while sim._event_q and sim._event_q[0].time <= 2.5:
        ev = heapq.heappop(sim._event_q)
        sim.metrics.events_processed += 1
        if ev.kind == "topology":
            sim._apply_topology(ev.time, ev.payload)
        elif ev.kind == "tx_done":
            sim._handle_tx_done(ev.payload) if hasattr(sim, "_handle_tx_done") else None
        elif ev.kind == "inject":
            sim._handle_inject(ev.time, ev.packet, ev.payload)
        elif ev.kind == "arrival":
            sim._handle_arrival(ev.time, ev.node, ev.packet)

    assert sim._data_queue_depth.get((u, v), 0) == 0
    assert (u, v) not in sim._link_free_at

    # Finish running the remaining events
    metrics = sim.run()
    flow = metrics.flows["f1"]
    assert flow.sent == 6
    assert flow.delivered == 3  # pkts 1, 2, and 6
    assert flow.dropped == 3    # pkts 3, 4, and 5
    assert flow.residual == 0
    # pkt 6 latency must be ~1.2 s (1.0 s ser + 0.2 s prop), NOT delayed behind cancelled 5.45 s busy time
    assert flow.latencies_s[-1] == pytest.approx(1.2, abs=1e-9)


# ---------------------------------------------------------------------------
# Items 7–10: AODV RERR, RREP, route refresh, neighbour validity, RREQ precursor
# ---------------------------------------------------------------------------


def test_aodv_rerr_invalidates_only_if_next_hop_is_rerr_sender() -> None:
    """Item 7: RERR from B must not invalidate A's route to D when A's next_hop is C."""
    from routing.aodv import AODVProtocol, RouteEntry
    from routing.base import Packet, PacketType

    proto = AODVProtocol(["A", "B", "C", "D"])
    proto.on_link_change(0.0, "A", "B", up=True)
    proto.on_link_change(0.0, "A", "C", up=True)
    proto.routing_table["A"]["D"] = RouteEntry(
        dest="D", next_hop="C", seq_no=2, hop_count=2, expiry_s=100.0
    )

    rerr_from_b = Packet(
        pkt_id=10,
        src="B",
        dst="*",
        type=PacketType.RERR,
        size_bytes=56,
        creation_time_s=1.0,
        ttl=5,
        path=["B"],
        payload={"unreachable": [{"dest": "D", "seq": 5}]},
    )
    proto.on_packet(1.0, "A", rerr_from_b)
    assert proto.next_hop("A", "D", 1.0) == "C"

    rerr_from_c = Packet(
        pkt_id=11,
        src="C",
        dst="*",
        type=PacketType.RERR,
        size_bytes=56,
        creation_time_s=2.0,
        ttl=5,
        path=["C"],
        payload={"unreachable": [{"dest": "D", "seq": 5}]},
    )
    proto.on_packet(2.0, "A", rerr_from_c)
    assert proto.next_hop("A", "D", 2.0) is None


def test_aodv_rrep_replacement_rules() -> None:
    """Item 8: Replace route only on newer seq_no, equal seq_no with fewer hops, or expired/missing."""
    from routing.aodv import AODVProtocol, RouteEntry
    from routing.base import Packet, PacketType

    def make_rrep(pkt_id: int, sender: str, dest_seq: int, hop_count: int, lifetime: float = 50.0) -> Packet:
        return Packet(
            pkt_id=pkt_id,
            src=sender,
            dst="A",
            type=PacketType.RREP,
            size_bytes=64,
            creation_time_s=1.0,
            ttl=10,
            path=[sender],
            payload={
                "dest": "Z",
                "dest_seq": dest_seq,
                "origin": "A",
                "hop_count": hop_count,
                "lifetime": lifetime,
            },
        )

    proto = AODVProtocol(["A", "B", "C", "D", "Z"])

    # 1. Missing route -> replaced (hop becomes hop_count + 1 = 3)
    proto.on_packet(1.0, "A", make_rrep(1, "B", dest_seq=5, hop_count=2))
    assert proto.routing_table["A"]["Z"].next_hop == "B"
    assert proto.routing_table["A"]["Z"].seq_no == 5
    assert proto.routing_table["A"]["Z"].hop_count == 3

    # 2. Older dest_seq with fewer hops (dest_seq=4, hop=1 < 3) -> MUST NOT replace
    proto.on_packet(2.0, "A", make_rrep(2, "C", dest_seq=4, hop_count=0))
    assert proto.routing_table["A"]["Z"].next_hop == "B"
    assert proto.routing_table["A"]["Z"].seq_no == 5
    assert proto.routing_table["A"]["Z"].hop_count == 3

    # 3. Equal dest_seq with equal hops (dest_seq=5, hop=3 == 3) -> MUST NOT replace
    proto.on_packet(3.0, "A", make_rrep(3, "C", dest_seq=5, hop_count=2))
    assert proto.routing_table["A"]["Z"].next_hop == "B"
    assert proto.routing_table["A"]["Z"].hop_count == 3

    # 4. Equal dest_seq with fewer hops (dest_seq=5, hop=2 < 3) -> MUST replace
    proto.on_packet(4.0, "A", make_rrep(4, "C", dest_seq=5, hop_count=1))
    assert proto.routing_table["A"]["Z"].next_hop == "C"
    assert proto.routing_table["A"]["Z"].seq_no == 5
    assert proto.routing_table["A"]["Z"].hop_count == 2

    # 5. Newer dest_seq with MORE hops (dest_seq=6, hop=5 > 2) -> MUST replace
    proto.on_packet(5.0, "A", make_rrep(5, "D", dest_seq=6, hop_count=4))
    assert proto.routing_table["A"]["Z"].next_hop == "D"
    assert proto.routing_table["A"]["Z"].seq_no == 6
    assert proto.routing_table["A"]["Z"].hop_count == 5

    # 6. Expired route -> may always be replaced even by lower seq_no and more hops
    proto.routing_table["A"]["Z"] = RouteEntry(
        dest="Z", next_hop="D", seq_no=10, hop_count=2, expiry_s=9.0
    )
    proto.on_packet(10.0, "A", make_rrep(6, "B", dest_seq=3, hop_count=4))
    assert proto.routing_table["A"]["Z"].next_hop == "B"
    assert proto.routing_table["A"]["Z"].seq_no == 3
    assert proto.routing_table["A"]["Z"].hop_count == 5


def test_aodv_refreshes_route_lifetime_on_data_and_keeps_neighbour_routes_valid() -> None:
    """Item 9: DATA usage extends route expiry; direct neighbour routes remain valid while link is up."""
    from routing.aodv import AODVProtocol, RouteEntry
    from routing.base import Packet, PacketType

    proto = AODVProtocol(["A", "B", "C"], route_timeout_s=10.0)
    proto.on_link_change(0.0, "A", "B", up=True)

    # 1. Neighbour route A->B stays valid past route_timeout_s=10.0 without any traffic while link is up
    assert proto.next_hop("A", "B", 25.0) == "B"
    assert proto.next_hop("B", "A", 25.0) == "A"

    # 2. Multi-hop route A->C via B installed at t=0 with expiry=10.0
    proto.routing_table["A"]["C"] = RouteEntry(
        dest="C", next_hop="B", seq_no=1, hop_count=2, expiry_s=10.0
    )
    data_pkt = Packet(
        pkt_id=1,
        src="A",
        dst="C",
        type=PacketType.DATA,
        size_bytes=256,
        creation_time_s=8.0,
        path=["A"],
    )
    assert proto.on_packet(8.0, "A", data_pkt) == "B"
    # Lifetime refreshed at t=8.0 to 8.0 + 10.0 = 18.0 -> valid at t=15.0, expires after t=18.0
    assert proto.next_hop("A", "C", 15.0) == "B"
    assert proto.next_hop("A", "C", 19.0) is None

    # 3. Link down immediately invalidates neighbour route
    proto.on_link_change(26.0, "A", "B", up=False)
    assert proto.next_hop("A", "B", 26.0) is None


def test_aodv_rreq_does_not_add_prev_hop_as_reverse_route_precursor() -> None:
    """Item 10: _handle_rreq must not add previous hop as a precursor of the reverse route."""
    from routing.aodv import AODVProtocol, RouteEntry
    from routing.base import Packet, PacketType

    proto = AODVProtocol(["A", "B", "C", "D"])
    proto.routing_table["B"]["A"] = RouteEntry(
        dest="A", next_hop="A", seq_no=2, hop_count=1, expiry_s=100.0
    )
    rreq = Packet(
        pkt_id=1,
        src="A",
        dst="C",
        type=PacketType.RREQ,
        size_bytes=64,
        creation_time_s=1.0,
        ttl=8,
        path=["D"],
        payload={
            "origin": "A",
            "orig_seq": 2,
            "rreq_id": 1,
            "dest": "C",
            "dest_seq": 0,
            "hop_count": 2,
        },
    )
    proto.on_packet(1.0, "B", rreq)
    assert proto.routing_table["B"]["A"].next_hop == "A"
    assert "D" not in proto.routing_table["B"]["A"].precursors


# ---------------------------------------------------------------------------
# Item 11: Control-message & byte counts match engine-scheduled transmissions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("protocol", ["aodv", "olsr"])
@pytest.mark.parametrize("loss_prob", [0.0, 0.25])
def test_control_counts_match_scheduled_transmissions(protocol: str, loss_prob: float) -> None:
    """control_sent / control_bytes_sent must match engine-scheduled transmissions including flood forwards."""
    from pathlib import Path
    from config import Scenario
    from engine import Simulator

    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": f"ctrl_{protocol}_{loss_prob}",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 40.0,
            "time_step_s": 10.0,
            "tle_path": str(tle),
            "max_sats": 15,
            "protocol": protocol,
            "seed": 42,
            "ground_sites": [],
            "link": {"max_range_km": 5000.0, "capacity_mbps": 100.0, "loss_prob": loss_prob},
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1020",
                    "start_s": 2.0,
                    "duration_s": 30.0,
                    "rate_pps": 0.3,
                    "packet_size_bytes": 512,
                }
            ],
        }
    )
    summary = Simulator(scn).run().summary_dict()
    assert summary["packets_sent"] == (
        summary["packets_delivered"] + summary["packets_dropped"] + summary["packets_residual"]
    )
    assert summary["control_airtime_tx"] > 0
    assert summary["control_sent"] == summary["control_airtime_tx"]
    assert summary["control_bytes_sent"] == summary["control_airtime_bytes"]
    assert sum(summary["control_msgs_by_type"].values()) == summary["control_airtime_tx"]
    assert sum(summary["control_bytes_by_type"].values()) == summary["control_airtime_bytes"]


@pytest.mark.parametrize("protocol", ["aodv", "olsr"])
def test_control_counts_zero_when_no_transmissions_scheduled(protocol: str) -> None:
    """Isolated nodes with 0 active links schedule 0 transmissions, so control counts must be 0."""
    from pathlib import Path
    from config import Scenario
    from engine import Simulator

    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": f"isolated_{protocol}",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 15.0,
            "time_step_s": 5.0,
            "tle_path": str(tle),
            "max_sats": 4,
            "protocol": protocol,
            "seed": 42,
            "ground_sites": [],
            "link": {"max_range_km": 1.0, "capacity_mbps": 100.0, "loss_prob": 0.0},
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1007",
                    "destination": "STARLINK-1008",
                    "start_s": 1.0,
                    "duration_s": 2.0,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 256,
                }
            ],
        }
    )
    summary = Simulator(scn).run().summary_dict()
    assert summary["control_airtime_tx"] == 0
    assert summary["control_sent"] == 0
    assert summary["control_bytes_sent"] == 0
    assert summary["control_airtime_bytes"] == 0
    assert sum(summary["control_msgs_by_type"].values()) == 0
    assert sum(summary["control_bytes_by_type"].values()) == 0
