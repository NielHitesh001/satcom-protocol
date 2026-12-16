"""
predictive.py – Instantaneous shortest-path baseline, zero control cost.

Pre-computes unweighted minimum-hop shortest paths within each individual
topology snapshot, incurring zero control overhead. Unlike `OracleProtocol`
(`oracle`), it does not optimize across future snapshot transitions or
serialization/propagation delays — it routes strictly on the instantaneous
graph of the current snapshot. Kept under the `predictive` name as an alias
for `instantaneous_shortest_path`; benchmark only, not a deployable protocol.
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple

import heapq

from .base import Packet, PacketType, RoutingProtocol
from links import TopologySnapshot


class PredictiveProtocol(RoutingProtocol):
    """
    Pre-computes shortest-path next hops from a sequence of topology snapshots.
    The engine supplies the snapshots before the run starts.
    """

    def __init__(self, nodes: List[str]):
        super().__init__(nodes)
        # time_s -> node -> dest -> next_hop
        self.schedules: Dict[float, Dict[str, Dict[str, str]]] = {}
        self._schedule_times: List[float] = []
        self.neighbors: Dict[str, Set[str]] = {n: set() for n in nodes}
        self._current_time = 0.0

    def load_snapshots(self, snapshots: List[TopologySnapshot]) -> None:
        """Pre-compute routes for every snapshot."""
        self.schedules.clear()
        for snap in snapshots:
            self.schedules[snap.time_s] = self._compute_all_pairs(snap)
        self._schedule_times = sorted(self.schedules)

    def _compute_all_pairs(self, snap: TopologySnapshot) -> Dict[str, Dict[str, str]]:
        # Build adjacency
        graph: Dict[str, Set[str]] = defaultdict(set)
        for e in snap.edges:
            graph[e.u].add(e.v)
            graph[e.v].add(e.u)

        result: Dict[str, Dict[str, str]] = {}
        for src in self.nodes:
            result[src] = self._dijkstra_next(src, graph)
        return result

    def _dijkstra_next(self, src: str, graph: Dict[str, Set[str]]) -> Dict[str, str]:
        dist = {src: 0}
        prev: Dict[str, str] = {}
        pq = [(0, src)]
        visited: Set[str] = set()
        while pq:
            d, u = heapq.heappop(pq)
            if u in visited:
                continue
            visited.add(u)
            for v in sorted(graph.get(u, [])):
                nd = d + 1
                if v not in dist or nd < dist[v]:
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))

        table: Dict[str, str] = {}
        for dest in dist:
            if dest == src:
                continue
            cur = dest
            while prev.get(cur) != src and cur in prev:
                cur = prev[cur]
            if prev.get(cur) == src:
                table[dest] = cur
        return table

    def on_link_change(self, time_s: float, u: str, v: str, up: bool) -> None:
        if up:
            self.neighbors[u].add(v)
            self.neighbors[v].add(u)
        else:
            self.neighbors[u].discard(v)
            self.neighbors[v].discard(u)
        self._current_time = time_s

    def next_hop(self, node: str, destination: str, time_s: float) -> Optional[str]:
        # Find the most recent schedule at or before time_s via binary search
        if len(self._schedule_times) != len(self.schedules):
            self._schedule_times = sorted(self.schedules)
        idx = bisect.bisect_right(self._schedule_times, time_s) - 1
        if idx < 0:
            return None
        sched = self.schedules[self._schedule_times[idx]]
        return sched.get(node, {}).get(destination)

    def on_packet(self, time_s: float, node: str, packet: Packet) -> Optional[str]:
        if packet.type != PacketType.DATA:
            return None
        if node == packet.dst:
            return None
        return self.next_hop(node, packet.dst, time_s)

    def state_size(self, node: str) -> int:
        # Predictive node only needs the current next-hop table
        # (in a real system this would be uploaded from the ground)
        return 256  # fixed small table

    def routing_state(self, node: str, time_s: Optional[float] = None) -> Dict[str, int]:
        """Expose the current oracle schedule row without changing routing state."""
        query_time = self._current_time if time_s is None else time_s
        times = [scheduled_time for scheduled_time in self.schedules if scheduled_time <= query_time]
        if not times and self.schedules:
            times = [min(self.schedules)]
        table = self.schedules[times[-1]].get(node, {}) if times else {}
        return {"entries": len(table), "bytes": int(self.state_size(node))}
