"""
practical_predictive.py – Deployable-style predictive routing (NOT an oracle).

Uses only information available at the current time:
  - Current topology and link ranges
  - Estimated residual link lifetime from range-rate between snapshots
  - Configurable prediction horizon

Unlike `predictive` (instantaneous shortest path, zero control cost) or
`oracle` (future-snapshot minimum-delivery-time benchmark), this does not use
precomputed snapshot tables. Schedule distribution cost is modelled as periodic
control messages.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple

import heapq

from .base import Packet, PacketType, RoutingProtocol
from links import TopologySnapshot


class PracticalPredictiveProtocol(RoutingProtocol):
    """
    Dijkstra on the live graph with range-rate lifetime weighting.

    Edge weight ≈ 1 + distance_penalty + lifetime_penalty
    where links expected to die before `horizon_s` are heavily penalized.
    """

    def __init__(
        self,
        nodes: List[str],
        horizon_s: float = 30.0,
        recompute_interval_s: float = 10.0,
        max_range_km: float = 5000.0,
        size_model=None,
    ):
        super().__init__(nodes, size_model=size_model)
        self.horizon_s = horizon_s
        self.recompute_interval_s = recompute_interval_s
        self.max_range_km = max_range_km
        self.neighbors: Dict[str, Set[str]] = {n: set() for n in nodes}
        self.routing_table: Dict[str, Dict[str, str]] = {n: {} for n in nodes}
        self._edge_weight: Dict[Tuple[str, str], float] = {}
        self._edge_lifetime: Dict[Tuple[str, str], float] = {}
        self._prev_range: Dict[Tuple[str, str], float] = {}
        self._prev_time: float = -1.0
        self._last_recompute = -1e9
        self._graph: Dict[str, Set[str]] = defaultdict(set)
        self._dirty_sources: Set[str] = set()

    def _mark_all_dirty(self) -> None:
        self._dirty_sources = set(self.nodes)

    def on_link_change(self, time_s: float, u: str, v: str, up: bool) -> None:
        if up:
            self.neighbors[u].add(v)
            self.neighbors[v].add(u)
            self._graph[u].add(v)
            self._graph[v].add(u)
            self._edge_weight[(u, v)] = 1.0
            self._edge_weight[(v, u)] = 1.0
            self._edge_lifetime[(u, v)] = self.horizon_s
            self._edge_lifetime[(v, u)] = self.horizon_s
        else:
            self.neighbors[u].discard(v)
            self.neighbors[v].discard(u)
            self._graph[u].discard(v)
            self._graph[v].discard(u)
            for key in ((u, v), (v, u)):
                self._edge_weight.pop(key, None)
                self._edge_lifetime.pop(key, None)
                self._prev_range.pop(key, None)
        self._mark_all_dirty()
        self.account_control("LINK_NOTIFY", 1, 0, airtime=False)

    def update_from_snapshot(self, snap: TopologySnapshot, time_s: float) -> None:
        """Rebuild graph and estimate residual lifetimes from range rate."""
        dt = time_s - self._prev_time if self._prev_time >= 0 else 0.0
        new_ranges: Dict[Tuple[str, str], float] = {}

        self._graph = defaultdict(set)
        self.neighbors = {n: set() for n in self.nodes}
        for e in snap.edges:
            self._graph[e.u].add(e.v)
            self._graph[e.v].add(e.u)
            self.neighbors[e.u].add(e.v)
            self.neighbors[e.v].add(e.u)
            for a, b in ((e.u, e.v), (e.v, e.u)):
                new_ranges[(a, b)] = e.distance_km

        for key, dist in new_ranges.items():
            lifetime = self.horizon_s  # default: assume stable
            if dt > 1e-6 and key in self._prev_range:
                # Positive range-rate → opening; estimate time to max_range.
                # Clamp rate so a single noisy snapshot cannot drive lifetime to 0.
                dr = dist - self._prev_range[key]
                rate = dr / dt  # km/s
                rate = max(-50.0, min(50.0, rate))  # ~50 km/s is extreme for LEO ISL
                if rate > 1e-6:
                    remaining_km = max(0.0, self.max_range_km - dist)
                    lifetime = remaining_km / rate
                elif rate < -1e-6:
                    # Closing: still usable; give mild preference over opening links
                    lifetime = self.horizon_s * 1.5
                else:
                    lifetime = self.horizon_s

            # Weight: hop cost + soft penalty if lifetime < horizon
            dist_pen = dist / 10000.0
            if lifetime < self.horizon_s:
                life_pen = (self.horizon_s - lifetime) / max(self.horizon_s, 1.0) * 5.0
            else:
                life_pen = 0.0
            # Extremely short residual → effectively unusable
            if lifetime < 1.0:
                life_pen += 100.0

            self._edge_weight[key] = 1.0 + dist_pen + life_pen
            self._edge_lifetime[key] = lifetime

        self._prev_range = new_ranges
        self._prev_time = time_s

        if time_s - self._last_recompute >= self.recompute_interval_s:
            self._mark_all_dirty()
            self._last_recompute = time_s
            self.account_control(
                "REFRESH",
                len(self.nodes),
                self.size_model.practical_refresh_per_node,
                airtime=False,
            )

    def _recompute_all(self) -> None:
        for src in self.nodes:
            self.routing_table[src] = self._dijkstra(src)
        self._dirty_sources.clear()

    def _dijkstra(self, src: str) -> Dict[str, str]:
        dist = {src: 0.0}
        prev: Dict[str, str] = {}
        pq = [(0.0, src)]
        visited: Set[str] = set()
        while pq:
            d, u = heapq.heappop(pq)
            if u in visited:
                continue
            visited.add(u)
            for v in sorted(self._graph.get(u, [])):
                # Skip edges with near-zero residual lifetime
                if self._edge_lifetime.get((u, v), self.horizon_s) < 0.5:
                    continue
                w = self._edge_weight.get((u, v), 1.0)
                nd = d + w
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

    def next_hop(self, node: str, destination: str, time_s: float) -> Optional[str]:
        if node == destination:
            return None
        if node in self._dirty_sources:
            self.routing_table[node] = self._dijkstra(node)
            self._dirty_sources.discard(node)
        return self.routing_table.get(node, {}).get(destination)

    def on_packet(self, time_s: float, node: str, packet: Packet) -> Optional[str]:
        if packet.type != PacketType.DATA:
            return None
        if node == packet.dst:
            return None
        return self.next_hop(node, packet.dst, time_s)

    def state_size(self, node: str) -> int:
        return len(self.routing_table.get(node, {})) * 24 + 128

    def routing_state(self, node: str, time_s: Optional[float] = None) -> Dict[str, int]:
        """Expose current route count and existing state-size estimate read-only."""
        return {"entries": len(self.routing_table.get(node, {})), "bytes": int(self.state_size(node))}
