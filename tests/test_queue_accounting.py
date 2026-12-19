"""Regression tests for packet fate and service-queue accounting."""

from __future__ import annotations

from pathlib import Path

from config import Scenario
from engine import Simulator
from links import LinkEdge, TopologySnapshot
from routing.base import Packet, PacketType


def _data_packet(pkt_id: int, src: str, dst: str, creation_time_s: float) -> Packet:
    return Packet(
        pkt_id=pkt_id,
        src=src,
        dst=dst,
        type=PacketType.DATA,
        size_bytes=125_000,  # 1,000,000 bits -> 1.0 s at 1.0 Mbps
        creation_time_s=creation_time_s,
        flow_id="f1",
    )


def test_queue_limit_tracks_serialization_until_service_completes() -> None:
    tle = Path(__file__).resolve().parent.parent / "data" / "starlink_sample.tle"
    scn = Scenario.from_dict(
        {
            "name": "queue_accounting",
            "start_time_utc": "2026-11-09T17:00:00Z",
            "duration_s": 10.0,
            "time_step_s": 10.0,
            "tle_path": str(tle),
            "max_sats": 2,
            "protocol": "predictive",
            "ground_sites": [],
            "link": {"max_range_km": 5000.0, "capacity_mbps": 1.0, "queue_limit": 2},
            "traffic": [
                {
                    "flow_id": "f1",
                    "source": "STARLINK-1008",
                    "destination": "STARLINK-1012",
                    "start_s": 99.0,
                    "duration_s": 1.0,
                    "rate_pps": 1.0,
                    "packet_size_bytes": 125_000,
                }
            ],
        }
    )
    sim = Simulator(scn)
    a, b = list(sim.satellites)[:2]
    snap0 = TopologySnapshot(
        time_s=0.0,
        edges=[LinkEdge(a, b, delay_s=0.01, capacity_mbps=1.0, distance_km=2997.92458)],
        adj={a: {b}, b: {a}},
    )
    sim.snapshots = [snap0]
    sim.protocol.load_snapshots([snap0])
    sim._event_q.clear()
    sim._sequence = 0
    sim._push(0.0, "topology", payload=snap0)
    sim._push(0.0, "inject", packet=_data_packet(1, a, b, 0.0), payload="f1")
    sim._push(0.1, "inject", packet=_data_packet(2, a, b, 0.1), payload="f1")
    sim._push(0.2, "inject", packet=_data_packet(3, a, b, 0.2), payload="f1")
    # Packet 1 finishes serialization at t=1.0s, freeing queue space for packet 4 at t=1.01s.
    sim._push(1.01, "inject", packet=_data_packet(4, a, b, 1.01), payload="f1")
    sim._push(10.0, "end")

    metrics = sim.run()
    flow = metrics.flows["f1"]
    assert flow.sent == 4
    assert flow.delivered == 3
    assert flow.dropped == 1
    assert flow.residual == 0
    assert flow.sent == flow.delivered + flow.dropped + flow.residual
