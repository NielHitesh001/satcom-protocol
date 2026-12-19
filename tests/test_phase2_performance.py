"""Phase 2 performance and invariance regression tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from config import Scenario, load_scenario
from engine import Simulator
from links import LinkEdge, TopologySnapshot
from routing.predictive import PredictiveProtocol


ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Item 1: Sample state_size only at topology events and at finalize
# ---------------------------------------------------------------------------


def test_engine_samples_state_size_only_at_topology_events_and_end() -> None:
    """state_size must be sampled only on topology events and once at simulation end."""
    tle = ROOT / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": "state_sampling",
            "start_time_utc": "2026-01-01T00:00:00Z",
            "duration_s": 30.0,
            "time_step_s": 10.0,
            "tle_path": str(tle),
            "max_sats": 10,
            "protocol": "aodv",
            "seed": 42,
            "ground_sites": [],
            "link": {"max_range_km": 5000.0, "capacity_mbps": 100.0},
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1008",
                    "destination": "STARLINK-1020",
                    "start_s": 1.0,
                    "duration_s": 25.0,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 256,
                }
            ],
        }
    )
    sim = Simulator(scn)
    calls = 0
    orig_state_size = sim.protocol.state_size

    def counted_state_size(node: str) -> int:
        nonlocal calls
        calls += 1
        return orig_state_size(node)

    sim.protocol.state_size = counted_state_size  # type: ignore[method-assign]
    metrics = sim.run()

    # 4 topology snapshots (0, 10, 20, 30) + 1 final sample = 5 samples * len(nodes)
    expected_calls = (len(sim.snapshots) + 1) * len(sim.nodes)
    assert metrics.events_processed > len(sim.snapshots) + 20
    assert calls == expected_calls
    assert metrics.summary_dict()["peak_state_bytes_total"] > 0


# ---------------------------------------------------------------------------
# Item 5: PredictiveProtocol uses bisect on pre-sorted schedule timestamps
# ---------------------------------------------------------------------------


def test_predictive_next_hop_uses_bisect_without_per_packet_sort(monkeypatch: pytest.MonkeyPatch) -> None:
    """PredictiveProtocol must pre-sort schedule keys and look up current snapshot via bisect."""
    import routing.predictive as pred_mod

    s0 = TopologySnapshot(
        0.0,
        [LinkEdge("A", "B", 0.01, 100.0, 1000.0)],
        {"A": {"B"}, "B": {"A"}, "C": set()},
    )
    s10 = TopologySnapshot(
        10.0,
        [LinkEdge("A", "C", 0.01, 100.0, 1000.0)],
        {"A": {"C"}, "B": set(), "C": {"A"}},
    )
    proto = PredictiveProtocol(["A", "B", "C"])
    # Load out-of-order snapshots to verify pre-sorting
    proto.load_snapshots([s10, s0])
    assert getattr(proto, "_schedule_times", None) == [0.0, 10.0]

    bisect_calls = 0
    real_bisect_right = pred_mod.bisect.bisect_right  # type: ignore[attr-defined]

    def spy_bisect_right(a, x, *args, **kwargs):
        nonlocal bisect_calls
        bisect_calls += 1
        return real_bisect_right(a, x, *args, **kwargs)

    monkeypatch.setattr(pred_mod.bisect, "bisect_right", spy_bisect_right)

    assert proto.next_hop("A", "B", -1.0) is None
    assert proto.next_hop("A", "B", 0.0) == "B"
    assert proto.next_hop("A", "B", 9.99) == "B"
    assert proto.next_hop("A", "C", 10.0) == "C"
    assert proto.next_hop("A", "C", 25.0) == "C"
    assert bisect_calls == 5


# ---------------------------------------------------------------------------
# Item 7: Confirm routing results are unchanged by Items 1 and 5
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("protocol", "expected"),
    [
        (
            "predictive",
            {
                "packets_sent": 39,
                "packets_delivered": 39,
                "packets_dropped": 0,
                "packets_residual": 0,
                "mean_latency_s": 0.024393816991298112,
                "p95_latency_s": 0.030953371742498348,
                "mean_hops": 2.3846153846153846,
                "control_sent": 0,
                "events_processed": 239,
            },
        ),
        (
            "practical_predictive",
            {
                "packets_sent": 39,
                "packets_delivered": 39,
                "packets_dropped": 0,
                "packets_residual": 0,
                "mean_latency_s": 0.02364700449210962,
                "p95_latency_s": 0.029822082831454287,
                "mean_hops": 2.3846153846153846,
                "control_sent": 252,
                "events_processed": 239,
            },
        ),
        (
            "aodv",
            {
                "packets_sent": 39,
                "packets_delivered": 39,
                "packets_dropped": 0,
                "packets_residual": 0,
                "mean_latency_s": 0.02526743802666131,
                "p95_latency_s": 0.03125720143727193,
                "mean_hops": 2.3846153846153846,
                "control_sent": 95,
                "events_processed": 336,
            },
        ),
        (
            "olsr",
            {
                "packets_sent": 39,
                "packets_delivered": 38,
                "packets_dropped": 1,
                "packets_residual": 0,
                "mean_latency_s": 0.02423901208675476,
                "p95_latency_s": 0.03095394774249911,
                "mean_hops": 2.3684210526315788,
                "control_sent": 8770,
                "events_processed": 10458,
            },
        ),
    ],
)
def test_routing_results_unchanged_by_items_1_and_5(protocol: str, expected: dict) -> None:
    """Routing outcomes on scenarios/example.yaml must match pre-Phase-2 baselines exactly."""
    scn = load_scenario(ROOT / "scenarios" / "example.yaml")
    scn.protocol = protocol
    scn.tle_path = str(ROOT / scn.tle_path)
    summary = Simulator(scn).run().summary_dict()
    for key, val in expected.items():
        if isinstance(val, float):
            assert summary[key] == pytest.approx(val, rel=0, abs=1e-12)
        else:
            assert summary[key] == val


# ---------------------------------------------------------------------------
# Item 2: PracticalPredictiveProtocol dirty-flag lazy recomputation
# ---------------------------------------------------------------------------


def test_practical_predictive_defers_recompute_out_of_on_link_change() -> None:
    """on_link_change must not recompute all pairs; routes recompute lazily per queried source."""
    from routing.practical_predictive import PracticalPredictiveProtocol

    nodes = [f"N{i}" for i in range(12)]
    proto = PracticalPredictiveProtocol(nodes, horizon_s=30.0)
    dijkstra_sources: list[str] = []
    orig_dijkstra = proto._dijkstra

    def spy_dijkstra(src: str):
        dijkstra_sources.append(src)
        return orig_dijkstra(src)

    proto._dijkstra = spy_dijkstra  # type: ignore[method-assign]

    for i in range(len(nodes) - 1):
        proto.on_link_change(0.0, nodes[i], nodes[i + 1], up=True)

    # Zero Dijkstra runs during batch link-up notifications
    assert dijkstra_sources == []

    # First query from N0 computes only N0's routing table
    assert proto.next_hop("N0", "N5", 0.0) == "N1"
    assert dijkstra_sources == ["N0"]

    # Second query from N0 uses cached table without recomputing
    assert proto.next_hop("N0", "N11", 0.0) == "N1"
    assert dijkstra_sources == ["N0"]

    # Link break marks routes dirty again without immediate all-pairs recompute
    proto.on_link_change(5.0, "N3", "N4", up=False)
    assert dijkstra_sources == ["N0"]
    assert proto.next_hop("N0", "N5", 5.0) is None
    assert dijkstra_sources == ["N0", "N0"]


# ---------------------------------------------------------------------------
# Items 3 & 4: OLSR change-only lazy recomputation & time-based seen_tc expiry
# ---------------------------------------------------------------------------


def test_olsr_recomputes_lazily_and_only_when_neighbour_or_topology_changed() -> None:
    """OLSR must recompute lazily on next_hop and skip recomputing when neighbour/topology sets are unchanged."""
    from routing.base import Packet, PacketType
    from routing.olsr import OLSRProtocol

    proto = OLSRProtocol(["A", "B", "C", "D"], hello_interval_s=1.0, tc_interval_s=2.0, hold_time_s=15.0)
    recomputes: list[str] = []
    orig_recompute = proto._recompute

    def spy_recompute(node: str, time_s: float = 0.0) -> None:
        recomputes.append(node)
        orig_recompute(node, time_s)

    proto._recompute = spy_recompute  # type: ignore[method-assign]

    proto.on_link_change(0.0, "A", "B", up=True)
    proto.on_link_change(0.0, "B", "C", up=True)
    hello_b = Packet(
        pkt_id=1,
        src="B",
        dst="*",
        type=PacketType.HELLO,
        size_bytes=48,
        creation_time_s=0.0,
        ttl=1,
        path=["B"],
        payload={"neighbors": ["A", "C"], "mpr": []},
    )
    tc_c1 = Packet(
        pkt_id=2,
        src="C",
        dst="*",
        type=PacketType.TC,
        size_bytes=64,
        creation_time_s=0.0,
        ttl=8,
        path=["C", "B"],
        payload={"origin": "C", "seq": 1, "neighbors": ["B", "D"]},
    )
    proto.on_packet(0.1, "A", hello_b)
    proto.on_packet(0.2, "A", tc_c1)
    proto.tick(0.3, "A")

    # No recomputation until next_hop is queried
    assert recomputes == []

    assert proto.next_hop("A", "D", 0.5) == "B"
    assert recomputes == ["A"]

    # Refresh HELLO and new-seq TC with IDENTICAL neighbor sets -> timestamps update, no recompute needed
    hello_b_repeat = Packet(
        pkt_id=3,
        src="B",
        dst="*",
        type=PacketType.HELLO,
        size_bytes=48,
        creation_time_s=1.0,
        ttl=1,
        path=["B"],
        payload={"neighbors": ["A", "C"], "mpr": []},
    )
    tc_c2_same = Packet(
        pkt_id=4,
        src="C",
        dst="*",
        type=PacketType.TC,
        size_bytes=64,
        creation_time_s=2.0,
        ttl=8,
        path=["C", "B"],
        payload={"origin": "C", "seq": 2, "neighbors": ["B", "D"]},
    )
    proto.on_packet(1.0, "A", hello_b_repeat)
    proto.on_packet(2.0, "A", tc_c2_same)
    proto.tick(2.0, "A")
    assert proto.next_hop("A", "D", 2.5) == "B"
    assert recomputes == ["A"]

    # Topology change in TC marks dirty, recomputed lazily on next_hop
    tc_c3_changed = Packet(
        pkt_id=5,
        src="C",
        dst="*",
        type=PacketType.TC,
        size_bytes=64,
        creation_time_s=3.0,
        ttl=8,
        path=["C", "B"],
        payload={"origin": "C", "seq": 3, "neighbors": ["B"]},
    )
    proto.on_packet(3.0, "A", tc_c3_changed)
    assert recomputes == ["A"]
    assert proto.next_hop("A", "D", 3.5) is None
    assert recomputes == ["A", "A"]


def test_olsr_seen_tc_uses_time_based_expiry_not_bulk_clear() -> None:
    """seen_tc must expire entries older than hold_time_s without clearing recent entries above 5000."""
    from routing.base import Packet, PacketType
    from routing.olsr import OLSRProtocol

    proto = OLSRProtocol(["A", "B"], hold_time_s=10.0)

    def send_tc(seq: int, t: float) -> None:
        pkt = Packet(
            pkt_id=seq,
            src="B",
            dst="*",
            type=PacketType.TC,
            size_bytes=64,
            creation_time_s=t,
            ttl=2,
            path=["B"],
            payload={"origin": "B", "seq": seq, "neighbors": []},
        )
        proto.on_packet(t, "A", pkt)

    for s in range(1, 11):
        send_tc(s, 0.0)
    for s in range(11, 5016):
        send_tc(s, 8.0)

    # At t=8.5, >5000 entries exist, all within hold_time_s=10.0 -> none should be cleared
    proto.tick(8.5, "A")
    assert len(proto.seen_tc["A"]) == 5015
    assert ("B", 1) in proto.seen_tc["A"]
    assert ("B", 5015) in proto.seen_tc["A"]

    # At t=12.0, t=0.0 entries (age 12s > 10s) expire, while t=8.0 entries (age 4s <= 10s) survive
    proto.tick(12.0, "A")
    assert len(proto.seen_tc["A"]) == 5005
    assert ("B", 1) not in proto.seen_tc["A"]
    assert ("B", 11) in proto.seen_tc["A"]
    assert ("B", 5015) in proto.seen_tc["A"]

    # At t=20.0, t=8.0 entries (age 12s > 10s) expire too
    proto.tick(20.0, "A")
    assert len(proto.seen_tc["A"]) == 0
