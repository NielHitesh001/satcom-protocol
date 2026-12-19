"""Pure, side-effect-free serialization of Simulator state into GUI frames."""

from __future__ import annotations

import heapq
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

from config import Scenario
from engine import Simulator
from links import TopologySnapshot, elevation_deg
from orbit import (
    SatelliteState,
    ecef_to_geodetic,
    element_age_hours,
    element_freshness,
)
from routing.aodv import AODVProtocol
from routing.control_sizes import serialization_s
from routing.olsr import OLSRProtocol
from routing.oracle import OracleProtocol
from routing.practical_predictive import PracticalPredictiveProtocol
from routing.predictive import PredictiveProtocol


def build_display_id_map(sim: Simulator) -> Dict[str, str]:
    """Map internal node IDs (NORAD IDs / site names) to unique display IDs."""
    mapping: Dict[str, str] = {name: name for name in sim.ground_positions}
    label_counts: Dict[str, int] = defaultdict(int)
    for state in sim.satellites.values():
        label_counts[state.name] += 1

    ground_names = set(sim.ground_positions)
    for sat_id, state in sim.satellites.items():
        if label_counts[state.name] == 1 and state.name not in ground_names:
            mapping[sat_id] = state.name
        else:
            mapping[sat_id] = f"{state.name}-{sat_id}"
    return mapping


def infer_terminal_role(site_name: str, scenario: Scenario) -> str:
    """Classify a ground site as 'user_terminal' or 'ground_station'."""
    upper = site_name.strip().upper()
    if upper.startswith(("UT-", "UT_", "USER")):
        return "user_terminal"
    if upper.startswith(("GS-", "GS_", "GW-", "GATEWAY")):
        return "ground_station"

    has_explicit_ut = any(
        s.name.strip().upper().startswith(("UT-", "UT_", "USER"))
        for s in scenario.ground_sites
    )
    if not has_explicit_ut:
        sources = {f.source for f in scenario.traffic}
        destinations = {f.destination for f in scenario.traffic}
        if site_name in sources and site_name not in destinations:
            return "user_terminal"
    return "ground_station"


def build_terminal_list(scenario: Scenario) -> List[Dict[str, Any]]:
    """Serialize ground sites with inferred roles."""
    return [
        {
            "id": site.name,
            "role": infer_terminal_role(site.name, scenario),
            "lat": round(float(site.lat_deg), 4),
            "lon": round(float(site.lon_deg), 4),
            "alt_m": float(site.alt_m),
        }
        for site in scenario.ground_sites
    ]


def _olsr_readonly_next_hop(
    proto: OLSRProtocol, node: str, destination: str, query_time_s: float
) -> Optional[str]:
    """Compute OLSR next hop without mutating routing tables or dirty flags."""
    if not proto._routes_dirty.get(node, False) and query_time_s <= proto._last_expire.get(node, -1e9):
        return proto.routing_table.get(node, {}).get(destination)

    graph: Dict[str, Set[str]] = defaultdict(set)
    hold = proto.hold_time_s
    for n in proto.neighbors.get(node, set()):
        t0 = proto.neighbor_time.get(node, {}).get(n, -1e9)
        if query_time_s - t0 <= hold:
            graph[node].add(n)
            graph[n].add(node)
    for origin, (neighs, t0) in proto.topology.get(node, {}).items():
        if query_time_s - t0 <= hold:
            for m in neighs:
                graph[origin].add(m)
                graph[m].add(origin)

    if destination not in graph and destination not in graph.get(node, set()):
        return None

    parent: Dict[str, str] = {}
    visited: Set[str] = {node}
    q: deque[str] = deque([node])
    found = False
    while q:
        u = q.popleft()
        if u == destination:
            found = True
            break
        for v in sorted(graph.get(u, ())):
            if v not in visited:
                visited.add(v)
                parent[v] = u
                q.append(v)
    if not found:
        return None
    cur = destination
    while parent.get(cur) != node and cur in parent:
        cur = parent[cur]
    return cur if parent.get(cur) == node else None


def _practical_predictive_readonly_next_hop(
    proto: PracticalPredictiveProtocol, node: str, destination: str
) -> Optional[str]:
    """Compute PracticalPredictive next hop without mutating _dirty_sources or tables."""
    if node not in proto._dirty_sources:
        return proto.routing_table.get(node, {}).get(destination)

    dist: Dict[str, float] = {node: 0.0}
    prev: Dict[str, str] = {}
    pq: List[Tuple[float, str]] = [(0.0, node)]
    visited: Set[str] = set()
    while pq:
        d, u = heapq.heappop(pq)
        if u == destination:
            break
        if u in visited:
            continue
        visited.add(u)
        for v in proto._graph.get(u, ()):
            if proto._edge_lifetime.get((u, v), proto.horizon_s) < 0.5:
                continue
            w = proto._edge_weight.get((u, v), 1.0)
            nd = d + w
            if v not in dist or nd < dist[v]:
                dist[v] = nd
                prev[v] = u
                heapq.heappush(pq, (nd, v))
    if destination not in dist:
        return None
    cur = destination
    while prev.get(cur) != node and cur in prev:
        cur = prev[cur]
    return cur if prev.get(cur) == node else None


def _readonly_next_hop(
    sim: Simulator, cur: str, dst: str, query_time_s: float
) -> Optional[str]:
    proto = sim.protocol
    if cur == dst:
        return None
    if isinstance(proto, (PredictiveProtocol, OracleProtocol)):
        return proto.next_hop(cur, dst, query_time_s)
    if isinstance(proto, AODVProtocol):
        entry = proto.routing_table.get(cur, {}).get(dst)
        if entry is None or entry.expiry_s < query_time_s:
            return None
        return entry.next_hop
    if isinstance(proto, OLSRProtocol):
        return _olsr_readonly_next_hop(proto, cur, dst, query_time_s)
    if isinstance(proto, PracticalPredictiveProtocol):
        return _practical_predictive_readonly_next_hop(proto, cur, dst)
    return None


def extract_flow_path(
    sim: Simulator,
    snapshot: TopologySnapshot,
    src: str,
    dst: str,
    query_time_s: float,
    flow_id: str,
    max_hops: int = 32,
) -> List[str]:
    """Reconstruct active internal node path from src to dst without mutating protocol state."""
    path: List[str] = [src]
    seen: Set[str] = {src}
    cur = src
    for _ in range(max_hops):
        nh = _readonly_next_hop(sim, cur, dst, query_time_s)
        if not nh or nh in seen:
            break
        ek = sim._edge_key(cur, nh)
        if ek not in snapshot.edge_index:
            break
        path.append(nh)
        seen.add(nh)
        cur = nh
        if cur == dst:
            return path

    last_path = sim.last_delivered_paths.get(flow_id)
    if last_path and len(last_path) >= 2 and last_path[0] == src and last_path[-1] == dst:
        if all(sim._edge_key(a, b) in snapshot.edge_index for a, b in zip(last_path, last_path[1:])):
            return list(last_path)
    return []


def build_hop_details(
    sim: Simulator,
    snapshot: TopologySnapshot,
    internal_path: List[str],
    sat_pos_step: Dict[str, np.ndarray],
    display_ids: Dict[str, str],
    packet_size_bytes: int,
) -> List[Dict[str, Any]]:
    """Build per-hop telemetry (range_km, elevation_deg on ground ends, delay_ms)."""
    if len(internal_path) < 2:
        return []
    hops: List[Dict[str, Any]] = []
    for u, v in zip(internal_path, internal_path[1:]):
        edge = snapshot.edge_index.get(sim._edge_key(u, v))
        if edge is None:
            continue
        elev: Optional[float] = None
        if u in sim.ground_positions and v in sat_pos_step:
            sp = sat_pos_step[v]
            if not np.any(np.isnan(sp)):
                elev = round(float(elevation_deg(sp, sim.ground_positions[u])), 2)
        elif v in sim.ground_positions and u in sat_pos_step:
            sp = sat_pos_step[u]
            if not np.any(np.isnan(sp)):
                elev = round(float(elevation_deg(sp, sim.ground_positions[v])), 2)

        ser = serialization_s(packet_size_bytes, edge.capacity_mbps)
        delay_ms = round((edge.delay_s + ser) * 1000.0, 3)
        hops.append(
            {
                "from": display_ids.get(u, u),
                "to": display_ids.get(v, v),
                "range_km": round(float(edge.distance_km), 2),
                "elevation_deg": elev,
                "delay_ms": delay_ms,
            }
        )
    return hops


def serialize_satellite_node(
    sat_id: str,
    display_id: str,
    state: SatelliteState,
    ecef: np.ndarray,
    age_reference_utc: datetime,
) -> Optional[Dict[str, Any]]:
    """Serialize one satellite position and provenance/freshness metadata."""
    if np.any(np.isnan(ecef)):
        return None
    lat, lon, alt_km = ecef_to_geodetic(float(ecef[0]), float(ecef[1]), float(ecef[2]))
    epoch_utc = (
        state.epoch.replace(tzinfo=timezone.utc)
        if state.epoch.tzinfo is None
        else state.epoch.astimezone(timezone.utc)
    )
    age_hours = round(element_age_hours(epoch_utc, age_reference_utc), 2)
    freshness = element_freshness(age_hours)
    return {
        "id": display_id,
        "norad_id": sat_id,
        "NORAD_CAT_ID": state.norad_id,
        "OBJECT_NAME": state.name,
        "EPOCH": epoch_utc.isoformat().replace("+00:00", "Z"),
        "source": state.source,
        "age_hours": age_hours,
        "freshness": freshness,
        "is_stale": freshness == "stale",
        "lat": round(lat, 4),
        "lon": round(lon, 4),
        "alt_km": round(alt_km, 2),
    }


def serialize_step_frame(
    sim: Simulator,
    step_index: int,
    snapshot: TopologySnapshot,
    display_ids: Dict[str, str],
    terminal_list: List[Dict[str, Any]],
    prev_flow_counts: Dict[str, Tuple[int, int]],
) -> Dict[str, Any]:
    """Serialize one simulation step into the WebSocket/REST JSON frame."""
    sat_pos_step: Dict[str, np.ndarray] = {}
    sats_payload: List[Dict[str, Any]] = []
    age_ref = (
        datetime.now(timezone.utc)
        if sim.scenario.data_source != "synthetic"
        else sim.start_utc
    )

    for sat_id, state in sim.satellites.items():
        pos_arr = sim.sat_positions.get(sat_id)
        if pos_arr is None or step_index >= len(pos_arr):
            continue
        ecef = pos_arr[step_index]
        sat_pos_step[sat_id] = ecef
        node = serialize_satellite_node(
            sat_id,
            display_ids.get(sat_id, sat_id),
            state,
            ecef,
            age_ref,
        )
        if node is not None:
            sats_payload.append(node)

    # Sort links by shortest range first so client-side WebGL capping keeps tightest ISLs
    sorted_edges = sorted(snapshot.edges, key=lambda e: e.distance_km)
    links_payload = [
        [display_ids.get(edge.u, edge.u), display_ids.get(edge.v, edge.v)]
        for edge in sorted_edges
    ]

    if step_index + 1 < len(sim.times_s):
        query_time_s = max(float(snapshot.time_s), float(sim.times_s[step_index + 1]) - 1e-6)
    else:
        query_time_s = float(snapshot.time_s)

    flows_payload: List[Dict[str, Any]] = []
    for flow in sim._resolved_traffic:
        fm = sim.metrics.flows[flow.flow_id]
        prev_del, prev_drop = prev_flow_counts.get(flow.flow_id, (0, 0))
        d_del = fm.delivered - prev_del
        d_drop = fm.dropped - prev_drop
        prev_flow_counts[flow.flow_id] = (fm.delivered, fm.dropped)

        internal_path = extract_flow_path(
            sim, snapshot, flow.source, flow.destination, query_time_s, flow.flow_id
        )
        hop_details = build_hop_details(
            sim, snapshot, internal_path, sat_pos_step, display_ids, flow.packet_size_bytes
        )
        mapped_path = [display_ids.get(node, node) for node in internal_path]

        if mapped_path:
            hops_count = max(0, len(mapped_path) - 1)
        elif fm.mean_hops is not None:
            hops_count = round(fm.mean_hops)
        else:
            hops_count = 0

        if fm.latencies_s:
            latency_ms: Optional[float] = round(fm.latencies_s[-1] * 1000.0, 2)
        elif hop_details:
            latency_ms = round(sum(h["delay_ms"] for h in hop_details), 2)
        else:
            latency_ms = None

        flow_end_s = flow.start_s + flow.duration_s
        if snapshot.time_s >= flow_end_s:
            if fm.delivered > 0:
                status = "delivered"
            elif fm.dropped > 0:
                status = "dropped"
            else:
                status = "active"
        elif snapshot.time_s >= flow.start_s:
            if d_drop > 0 and d_del == 0 and not mapped_path:
                status = "dropped"
            else:
                status = "active"
        else:
            status = "active"

        flows_payload.append(
            {
                "id": flow.flow_id,
                "src": display_ids.get(flow.source, flow.source),
                "dst": display_ids.get(flow.destination, flow.destination),
                "path": mapped_path,
                "hop_details": hop_details,
                "status": status,
                "latency_ms": latency_ms,
                "hops": hops_count,
                "sent": fm.sent,
                "delivered": fm.delivered,
                "dropped": fm.dropped,
                "residual": fm.residual,
            }
        )

    all_flows = list(sim.metrics.flows.values())
    total_sent = sum(f.sent for f in all_flows)
    total_del = sum(f.delivered for f in all_flows)
    total_drop = sum(f.dropped for f in all_flows)
    total_res = sum(f.residual for f in all_flows)
    all_lat = [lat for f in all_flows for lat in f.latencies_s]

    delivery_ratio = round(total_del / total_sent, 4) if total_sent > 0 else 0.0
    avg_latency_ms = (
        round((sum(all_lat) / len(all_lat)) * 1000.0, 3) if all_lat else None
    )
    control_overhead = int(sim.protocol.control_messages_sent())
    control_bytes = int(
        sim.protocol.control_bytes_generated
        + sim.protocol.control_bytes_estimated_not_airtime
    )
    routing_state_bytes = int(sum(sim.metrics.peak_state_bytes.values()))

    return {
        "t": round(float(snapshot.time_s), 3),
        "step_index": step_index,
        "total_steps": len(sim.snapshots),
        "done": step_index == len(sim.snapshots) - 1,
        "sats": sats_payload,
        "links": links_payload,
        "terminals": terminal_list,
        "flows": flows_payload,
        "metrics": {
            "delivery_ratio": delivery_ratio,
            "avg_latency_ms": avg_latency_ms,
            "control_overhead": control_overhead,
            "control_bytes": control_bytes,
            "routing_state_bytes": routing_state_bytes,
            "packets_sent": total_sent,
            "packets_delivered": total_del,
            "packets_dropped": total_drop,
            "packets_residual": total_res,
        },
    }
