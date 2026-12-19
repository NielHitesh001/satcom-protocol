"""
oracle.py – Future-snapshot minimum-delivery-time benchmark oracle.

Uses complete knowledge of all precomputed future topology snapshots to route
along the earliest-arrival (minimum-delivery-time) path across snapshot
transitions with zero control overhead.

Non-deployable benchmark only; not a realistic or deployable routing protocol.
"""

from __future__ import annotations

import bisect
import heapq
import math
from typing import Dict, List, Optional, Set, Tuple

from links import TopologySnapshot

from .base import Packet, PacketType, RoutingProtocol
from .control_sizes import serialization_s


class OracleProtocol(RoutingProtocol):
    """
    Time-dependent shortest-delivery-time oracle over precomputed snapshots.

    Computes the earliest-arrival route from `node` to `destination` starting at
    `time_s`, accounting for hop serialization delay, propagation delay, link
    teardown deadlines (`tx_end <= link_down_time`), and links that open in
    future snapshots before the packet arrives at an intermediate node.
    """

    def __init__(self, nodes: List[str], default_packet_size_bytes: int = 512):
        super().__init__(nodes)
        self.neighbors: Dict[str, Set[str]] = {n: set() for n in nodes}
        self._current_time: float = 0.0
        self._default_packet_size_bytes = max(1, int(default_packet_size_bytes))
        self._snapshots: List[TopologySnapshot] = []
        self._snap_times: List[float] = []
        self._edge_down_time: List[Dict[Tuple[str, str], float]] = []

    def load_snapshots(self, snapshots: List[TopologySnapshot]) -> None:
        """Store future topology snapshots and precompute per-snapshot teardown times."""
        self._snapshots = sorted(snapshots, key=lambda snap: snap.time_s)
        self._snap_times = [snap.time_s for snap in self._snapshots]
        count = len(self._snapshots)
        self._edge_down_time = [{} for _ in range(count)]
        if count == 0:
            return
        last = self._snapshots[-1]
        self._edge_down_time[-1] = {ek: math.inf for ek in last.edge_index}
        for idx in range(count - 2, -1, -1):
            snap = self._snapshots[idx]
            next_down = self._edge_down_time[idx + 1]
            next_t = self._snap_times[idx + 1]
            down_map: Dict[Tuple[str, str], float] = {}
            for ek in snap.edge_index:
                down_map[ek] = next_down[ek] if ek in next_down else next_t
            self._edge_down_time[idx] = down_map

    def on_link_change(self, time_s: float, u: str, v: str, up: bool) -> None:
        if up:
            self.neighbors.setdefault(u, set()).add(v)
            self.neighbors.setdefault(v, set()).add(u)
        else:
            self.neighbors.get(u, set()).discard(v)
            self.neighbors.get(v, set()).discard(u)
        self._current_time = time_s

    def next_hop(
        self,
        node: str,
        destination: str,
        time_s: float,
        *,
        packet_size_bytes: Optional[int] = None,
        max_hops: int = 32,
    ) -> Optional[str]:
        if node == destination or not self._snapshots or max_hops <= 0:
            return None
        k0 = bisect.bisect_right(self._snap_times, time_s) - 1
        if k0 < 0:
            return None
        size_bytes = (
            self._default_packet_size_bytes
            if packet_size_bytes is None
            else max(1, int(packet_size_bytes))
        )

        # State: (arrival_time_s, hops, first_hop, current_node)
        pq: List[Tuple[float, int, str, str]] = [(time_s, 0, "", node)]
        sentinel = (math.inf, max_hops + 1, "~")
        best: Dict[Tuple[str, int], Tuple[float, int, str]] = {(node, k0): (time_s, 0, "")}

        while pq:
            t_u, hops, first_hop, u = heapq.heappop(pq)
            if u == destination:
                return first_hop or None
            ku = bisect.bisect_right(self._snap_times, t_u) - 1
            if ku < 0:
                continue
            if (t_u, hops, first_hop) > best.get((u, ku), sentinel):
                continue
            if hops >= max_hops:
                continue

            snap = self._snapshots[ku]
            down_map = self._edge_down_time[ku]
            for v in sorted(snap.adj.get(u, ())):
                ek = (u, v) if u < v else (v, u)
                edge = snap.edge_index.get(ek)
                if edge is None or edge.capacity_mbps <= 0:
                    continue
                ser = serialization_s(size_bytes, edge.capacity_mbps)
                tx_end = t_u + ser
                if tx_end > down_map.get(ek, math.inf):
                    continue
                t_v = tx_end + edge.delay_s
                kv = bisect.bisect_right(self._snap_times, t_v) - 1
                if kv < 0:
                    continue
                nh = v if hops == 0 else first_hop
                cand = (t_v, hops + 1, nh)
                if cand < best.get((v, kv), sentinel):
                    best[(v, kv)] = cand
                    heapq.heappush(pq, (t_v, hops + 1, nh, v))
        return None

    def on_packet(self, time_s: float, node: str, packet: Packet) -> Optional[str]:
        if packet.type != PacketType.DATA:
            return None
        if node == packet.dst or packet.ttl <= 0:
            return None
        return self.next_hop(
            node,
            packet.dst,
            time_s,
            packet_size_bytes=packet.size_bytes,
            max_hops=packet.ttl,
        )

    def state_size(self, node: str) -> int:
        return 256
