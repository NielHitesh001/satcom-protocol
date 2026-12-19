"""Chronological discrete-event execution engine for SATCOM routing scenarios."""

from __future__ import annotations

import copy
import heapq
import inspect
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from config import Scenario, TrafficFlow, load_scenario
from links import TopologySnapshot, build_ground_positions, compute_snapshot
from metrics import FlowMetrics, RunMetrics
from orbit import (
    canonical_norad_id,
    load_tles,
    propagate_positions,
    read_fetch_time_utc,
    warn_stale_epochs,
)
from routing.aodv import AODVProtocol
from routing.base import Packet, PacketType, RoutingProtocol
from routing.control_sizes import ControlSizeModel, serialization_s
from routing.olsr import OLSRProtocol
from routing.oracle import OracleProtocol
from routing.practical_predictive import PracticalPredictiveProtocol
from routing.predictive import PredictiveProtocol
from traffic import TrafficGenerator


_KIND_ORDER = {
    "topology": 0,
    "tx_done": 0,
    "tick": 1,
    "aodv_retry": 1,
    "inject": 2,
    "arrival": 3,
    "end": 9,
}
_MAX_EVENTS = 5_000_000


@dataclass(order=True)
class Event:
    """An event ordered deterministically by time, kind priority, and sequence."""

    time: float
    order: int
    seq: int
    kind: str = field(compare=False)
    node: Optional[str] = field(default=None, compare=False)
    packet: Optional[Packet] = field(default=None, compare=False)
    payload: Any = field(default=None, compare=False)


class Simulator:
    """Execute one scenario using a time-ordered, single-threaded event queue."""

    def __init__(
        self,
        scenario: Scenario,
        on_step: Optional[Callable[..., None]] = None,
        on_snapshot: Optional[Callable[["Simulator", int, TopologySnapshot], None]] = None,
    ):
        self.scenario = scenario
        self.on_step: Optional[Callable[[float, Dict[str, Any]], None]] = None
        self._on_step: Optional[Callable[["Simulator", int, TopologySnapshot], None]] = on_snapshot
        if on_step is not None:
            if on_snapshot is not None:
                self.on_step = on_step
            else:
                params = [
                    p
                    for p in inspect.signature(on_step).parameters.values()
                    if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if len(params) >= 3:
                    self._on_step = on_step
                else:
                    self.on_step = on_step
        self._step_index = 0
        self.last_delivered_paths: Dict[str, List[str]] = {}
        self._rng = random.Random(scenario.seed)
        self._event_q: List[Event] = []
        self._sequence = 0
        self._active_edges: Set[Tuple[str, str]] = set()
        self._current_snapshot: Optional[TopologySnapshot] = None
        self._link_free_at: Dict[Tuple[str, str], float] = {}
        self._data_queue_depth: Dict[Tuple[str, str], int] = {}
        self._tx_seq = 0
        self._link_tx_data: Dict[Tuple[str, str], Dict[int, Tuple[float, Packet]]] = {}
        self._cancelled_tx: Set[int] = set()
        self._link_epoch: Dict[Tuple[str, str], int] = {}
        self.queue_limit = max(0, int(scenario.link.queue_limit))
        self.max_transmitters_per_node: Optional[int] = scenario.link.max_transmitters_per_node
        self._node_tx_slots: Dict[str, List[List[Tuple[float, float, Tuple[str, str], bool]]]] = {}
        self._packet_flow: Dict[int, str] = {}
        self._packet_status: Dict[int, str] = {}

        self.times_s = self._snapshot_times()
        tle_path = self._resolve_tle_path(scenario.tle_path)
        self.satellites = load_tles(
            tle_path,
            max_sats=scenario.max_sats,
            name_filter=scenario.sat_subset,
            source=scenario.data_source,
            sample_evenly=scenario.sample_evenly,
        )
        if not self.satellites:
            raise ValueError(f"No usable satellites loaded from {tle_path}")
        epochs_utc = [
            (
                state.epoch.replace(tzinfo=timezone.utc)
                if state.epoch.tzinfo is None
                else state.epoch.astimezone(timezone.utc)
            )
            for state in self.satellites.values()
        ]
        if scenario.start_time_utc.strip().lower() == "epoch":
            epochs_sorted = sorted(epochs_utc)
            self.start_utc = epochs_sorted[len(epochs_sorted) // 2]
        else:
            self.start_utc = self._parse_time(scenario.start_time_utc)
        warn_stale_epochs(self.satellites, self.start_utc, max_age_days=7.0)
        fetched_utc = read_fetch_time_utc(tle_path)
        element_epoch_utc = min(epochs_utc).isoformat() if epochs_utc else None
        self.satellite_labels: Dict[str, str] = {
            sat_id: state.name for sat_id, state in self.satellites.items()
        }
        self._label_to_ids: Dict[str, List[str]] = {}
        for sat_id, state in self.satellites.items():
            self._label_to_ids.setdefault(state.name, []).append(sat_id)

        self.ground_positions = build_ground_positions(scenario.ground_sites)
        sat_names_and_ids = set(self.satellites) | set(self._label_to_ids)
        collisions = sorted(sat_names_and_ids & set(self.ground_positions))
        if collisions:
            raise ValueError(
                f"Ground-site name(s) collide with satellite name(s): {', '.join(collisions)}"
            )
        self._resolved_traffic: List[TrafficFlow] = []
        for flow in scenario.traffic:
            src_id = self._resolve_endpoint(flow.source, flow.flow_id, "source")
            dst_id = self._resolve_endpoint(flow.destination, flow.flow_id, "destination")
            if src_id == dst_id:
                raise ValueError(
                    f"Flow {flow.flow_id!r} resolved source and destination to the same node: {src_id!r}"
                )
            self._resolved_traffic.append(
                TrafficFlow(
                    flow_id=flow.flow_id,
                    source=src_id,
                    destination=dst_id,
                    start_s=flow.start_s,
                    duration_s=flow.duration_s,
                    rate_pps=flow.rate_pps,
                    packet_size_bytes=flow.packet_size_bytes,
                    arrival_model=flow.arrival_model,
                )
            )
        positions = propagate_positions(
            self.satellites,
            [self.start_utc + timedelta(seconds=t) for t in self.times_s],
            proper_frame=(scenario.data_source != "synthetic"),
        )
        self.sat_positions = positions
        self.snapshots = [
            compute_snapshot(
                t,
                {name: pos[index] for name, pos in positions.items()},
                self.ground_positions,
                scenario.link,
            )
            for index, t in enumerate(self.times_s)
        ]
        self._observer_position_series = positions if self.on_step is not None else {}
        self._observer_snapshot_index = {time_s: i for i, time_s in enumerate(self.times_s)} if self.on_step is not None else {}
        self._observer_previous: Dict[str, Tuple[int, int, int]] = {}
        self.nodes = list(self.satellites) + list(self.ground_positions)
        self.size_model = ControlSizeModel.from_dict(scenario.control_sizes)
        self.protocol = self._make_protocol()
        self.protocol.engine_accounts_airtime = True
        self.metrics = RunMetrics(
            scenario_name=scenario.name,
            protocol=scenario.protocol,
            seed=scenario.seed,
            tle_snapshot_id=scenario.tle_snapshot_id,
            duration_s=scenario.duration_s,
            control_size_model=self.size_model.as_dict(),
            fetched_utc=fetched_utc,
            element_epoch_utc=element_epoch_utc,
        )
        for flow in self._resolved_traffic:
            self.metrics.flows[flow.flow_id] = FlowMetrics(flow.flow_id, flow.source, flow.destination)
        self._schedule_initial_events()

    def _resolve_endpoint(self, endpoint: str, flow_id: str, role: str) -> str:
        if endpoint in self.ground_positions or endpoint in self.satellites:
            return endpoint
        try:
            canon = canonical_norad_id(endpoint)
        except ValueError:
            canon = None
        if canon is not None and canon in self.satellites:
            return canon
        matches = self._label_to_ids.get(endpoint, [])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(
                f"Flow {flow_id!r} references ambiguous satellite label {endpoint!r} "
                f"(matches NORAD IDs {', '.join(matches)})"
            )
        raise ValueError(
            f"Flow {flow_id!r} references unknown {role} endpoint: {endpoint!r}"
        )

    @staticmethod
    def _parse_time(value: str) -> datetime:
        if value.strip().lower() in {"live", "now"}:
            return datetime.now(timezone.utc)
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"Invalid start_time_utc: {value!r}") from exc
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc)

    @staticmethod
    def _resolve_tle_path(value: str) -> Path:
        path = Path(value)
        if path.is_absolute():
            return path
        candidates = (Path.cwd() / path, Path(__file__).resolve().parent / path)
        for candidate in candidates:
            if candidate.exists():
                return candidate.resolve()
        return candidates[0]

    def _snapshot_times(self) -> List[float]:
        if self.scenario.duration_s < 0 or self.scenario.time_step_s <= 0:
            raise ValueError("duration_s must be non-negative and time_step_s must be positive")
        step = self.scenario.time_step_s
        count = int(self.scenario.duration_s / step)
        return [i * step for i in range(count + 1)]

    def _make_protocol(self) -> RoutingProtocol:
        name = self.scenario.protocol.lower()
        if name in {"predictive", "instantaneous_shortest_path"}:
            protocol = PredictiveProtocol(self.nodes)
            protocol.load_snapshots(self.snapshots)
            return protocol
        if name in {"oracle", "predictive_oracle"}:
            protocol = OracleProtocol(self.nodes)
            protocol.load_snapshots(self.snapshots)
            return protocol
        if name == "practical_predictive":
            return PracticalPredictiveProtocol(
                self.nodes,
                recompute_interval_s=self.scenario.time_step_s,
                max_range_km=self.scenario.link.max_range_km,
                size_model=self.size_model,
            )
        if name == "aodv":
            return AODVProtocol(self.nodes, size_model=self.size_model)
        if name == "olsr":
            return OLSRProtocol(self.nodes, size_model=self.size_model)
        raise ValueError(f"Unsupported routing protocol: {self.scenario.protocol!r}")

    def _push(self, time_s: float, kind: str, *, node: Optional[str] = None,
              packet: Optional[Packet] = None, payload: Any = None) -> None:
        if kind not in _KIND_ORDER:
            raise ValueError(f"Unknown event kind: {kind}")
        self._sequence += 1
        heapq.heappush(self._event_q, Event(time_s, _KIND_ORDER[kind], self._sequence, kind, node, packet, payload))

    def _schedule_initial_events(self) -> None:
        for snapshot in self.snapshots:
            self._push(snapshot.time_s, "topology", payload=snapshot)
        traffic_gen = TrafficGenerator(self._resolved_traffic, self.scenario.seed)
        generated_events = traffic_gen.generate(self.scenario.duration_s)
        self.metrics.workload_fingerprint = traffic_gen.fingerprint(generated_events)
        for generated in generated_events:
            self._packet_flow[generated.packet.pkt_id] = generated.flow_id
            self._push(generated.time_s, "inject", packet=generated.packet, payload=generated.flow_id)
        if isinstance(self.protocol, OLSRProtocol):
            interval = min(self.scenario.time_step_s, self.protocol.hello_interval_s)
            tick = 0.0
            while tick <= self.scenario.duration_s + 1e-9:
                for node in self.nodes:
                    self._push(tick, "tick", node=node)
                tick += interval
        self._push(self.scenario.duration_s, "end")

    @staticmethod
    def _edge_key(u: str, v: str) -> Tuple[str, str]:
        return (u, v) if u < v else (v, u)

    def _edge_params(self, snapshot: TopologySnapshot, u: str, v: str) -> Tuple[float, float]:
        edge = snapshot.edge_index.get(self._edge_key(u, v))
        if edge is None:
            raise KeyError(f"No active link {u}->{v} at t={snapshot.time_s}")
        return edge.delay_s, edge.capacity_mbps

    def _edge_loss_prob(self, snapshot: TopologySnapshot, u: str, v: str) -> float:
        edge = snapshot.edge_index.get(self._edge_key(u, v))
        if edge is not None and edge.loss_prob is not None:
            return edge.loss_prob
        if u in self.ground_positions or v in self.ground_positions:
            return self.scenario.link.effective_ground_loss_prob()
        return self.scenario.link.effective_isl_loss_prob()

    def _select_tx_slot(
        self, time_s: float, source: str, link_ready: float
    ) -> Tuple[Optional[int], float]:
        """Select a transmitter slot on `source` and return (slot_idx, start_tx)."""
        if self.max_transmitters_per_node is None:
            return None, link_ready
        slots = self._node_tx_slots.setdefault(
            source, [[] for _ in range(self.max_transmitters_per_node)]
        )
        slot_free: List[float] = []
        for idx in range(len(slots)):
            active = [entry for entry in slots[idx] if entry[1] > time_s]
            slots[idx] = active
            slot_free.append(max((entry[1] for entry in active), default=time_s))
        ready_indices = [idx for idx, free_at in enumerate(slot_free) if free_at <= link_ready]
        if ready_indices:
            chosen = max(ready_indices, key=lambda idx: (slot_free[idx], -idx))
            return chosen, link_ready
        chosen = min(range(len(slots)), key=lambda idx: (slot_free[idx], idx))
        return chosen, slot_free[chosen]

    def _teardown_directed_link(self, time_s: float, key: Tuple[str, str]) -> None:
        """Drop mid-transmission and queued DATA on a link that went down, and clear link state."""
        self._link_epoch[key] = self._link_epoch.get(key, 0) + 1
        pending_tx = self._link_tx_data.pop(key, {})
        for tx_id, (tx_end, pkt) in pending_tx.items():
            if tx_end > time_s:
                self._cancelled_tx.add(tx_id)
                self._drop_data(pkt)
        self._data_queue_depth.pop(key, None)
        self._link_free_at.pop(key, None)
        if self.max_transmitters_per_node is not None and key[0] in self._node_tx_slots:
            slots = self._node_tx_slots[key[0]]
            for idx in range(len(slots)):
                slots[idx] = [
                    (st, en, k, is_d)
                    for st, en, k, is_d in slots[idx]
                    if en > time_s and not (k == key and is_d)
                ]

    def _handle_tx_done(self, payload: Any) -> None:
        if isinstance(payload, tuple) and len(payload) == 3 and isinstance(payload[0], tuple):
            key, tx_id, epoch = payload
            link_map = self._link_tx_data.get(key)
            if link_map is not None:
                link_map.pop(tx_id, None)
                if not link_map:
                    self._link_tx_data.pop(key, None)
            if tx_id in self._cancelled_tx or epoch != self._link_epoch.get(key, 0):
                return
        else:
            key = payload
        depth = max(0, self._data_queue_depth.get(key, 0) - 1)
        if depth == 0:
            self._data_queue_depth.pop(key, None)
        else:
            self._data_queue_depth[key] = depth

    def _apply_topology(self, time_s: float, snapshot: TopologySnapshot) -> None:
        new_edges = {self._edge_key(edge.u, edge.v) for edge in snapshot.edges}
        for u, v in sorted(self._active_edges - new_edges):
            self._teardown_directed_link(time_s, (u, v))
            self._teardown_directed_link(time_s, (v, u))
            self.protocol.on_link_change(time_s, u, v, False)
        for u, v in sorted(new_edges - self._active_edges):
            self.protocol.on_link_change(time_s, u, v, True)
        self._active_edges = new_edges
        self._current_snapshot = snapshot
        if isinstance(self.protocol, PracticalPredictiveProtocol):
            self.protocol.update_from_snapshot(snapshot, time_s)
        self._drain_protocol_outbound(time_s, snapshot)
        self._sample_state_size()
        if self.on_step is not None:
            self._notify_observer(time_s, snapshot)

    def _notify_observer(self, time_s: float, snapshot: TopologySnapshot) -> None:
        """Publish a topology epoch and metrics accumulated since the prior epoch."""
        index = self._observer_snapshot_index[time_s]
        flow_counts: Dict[str, Dict[str, int]] = {}
        for flow_id, flow in self.metrics.flows.items():
            old_sent, old_delivered, old_dropped = self._observer_previous.get(flow_id, (0, 0, 0))
            flow_counts[flow_id] = {
                "sent": flow.sent - old_sent,
                "delivered": flow.delivered - old_delivered,
                "dropped": flow.dropped - old_dropped,
            }
            self._observer_previous[flow_id] = (flow.sent, flow.delivered, flow.dropped)
        ground_names = set(self.ground_positions)
        links = [(e.u, e.v, float(e.distance_km)) for e in snapshot.edges]
        ground_links = [(u, v, distance) for u, v, distance in links if u in ground_names or v in ground_names]
        routes: Dict[str, List[str]] = {}
        for flow in self._resolved_traffic:
            path = [flow.source]
            seen = {flow.source}
            node = flow.source
            for _ in range(len(self.nodes)):
                if isinstance(self.protocol, AODVProtocol):
                    # AODV.next_hop lazily deletes expired entries. Read its
                    # table directly here so observing a route cannot mutate a run.
                    entry = self.protocol.routing_table.get(node, {}).get(flow.destination)
                    hop = entry.next_hop if entry is not None and entry.expiry_s >= time_s else None
                else:
                    hop = self.protocol.next_hop(node, flow.destination, time_s)
                if hop is None or hop in seen or hop not in snapshot.adj.get(node, set()):
                    break
                path.append(hop)
                if hop == flow.destination:
                    routes[flow.flow_id] = path
                    break
                seen.add(hop)
                node = hop
        state = {
            "positions": {
                **{name: tuple(float(x) for x in series[index]) for name, series in self._observer_position_series.items()},
                **{name: tuple(float(x) for x in position) for name, position in self.ground_positions.items()},
            },
            "ground_sites": sorted(ground_names),
            "links": links,
            "ground_links": ground_links,
            "flow_counts": flow_counts,
            "route_paths": routes,
            "routing_state": {
                node: self.protocol.routing_state(node, time_s)
                for node in sorted(self.nodes)
            },
        }
        self.on_step(time_s, state)

    def _copy_for_hop(self, packet: Packet, source: str) -> Packet:
        forwarded = copy.deepcopy(packet)
        forwarded.path.append(source)
        if forwarded.type == PacketType.DATA:
            forwarded.ttl -= 1
        return forwarded

    def _send(self, time_s: float, source: str, next_hop: Optional[str], packet: Packet,
              snapshot: TopologySnapshot) -> None:
        if next_hop is None:
            if packet.type == PacketType.DATA:
                self._drop_data(packet)
            return
        if next_hop == "__broadcast__":
            for neighbour in sorted(snapshot.adj.get(source, ())):
                self._send(time_s, source, neighbour, packet, snapshot)
            return
        if next_hop not in snapshot.adj.get(source, set()):
            if packet.type == PacketType.DATA:
                self._drop_data(packet)
            return
        if packet.type == PacketType.DATA and packet.ttl <= 0:
            self._drop_data(packet)
            return

        try:
            propagation, capacity = self._edge_params(snapshot, source, next_hop)
        except KeyError:
            if packet.type == PacketType.DATA:
                self._drop_data(packet)
            return
        if capacity <= 0:
            if packet.type == PacketType.DATA:
                self._drop_data(packet)
            return

        key = (source, next_hop)
        link_ready = max(time_s, self._link_free_at.get(key, time_s))
        slot_idx, start_tx = self._select_tx_slot(time_s, source, link_ready)
        is_data = packet.type == PacketType.DATA
        if is_data and start_tx > time_s and self._data_queue_depth.get(key, 0) >= self.queue_limit:
            self._drop_data(packet)
            return

        edge_loss_prob = self._edge_loss_prob(snapshot, source, next_hop)
        if self._rng.random() < edge_loss_prob:
            if is_data:
                self._drop_data(packet)
            else:
                self.metrics.control_loss_tx += 1
            return
        ser = serialization_s(packet.size_bytes, capacity)
        tx_end = start_tx + ser
        self._link_free_at[key] = tx_end
        if slot_idx is not None:
            self._node_tx_slots[source][slot_idx].append((start_tx, tx_end, key, is_data))
        forwarded = self._copy_for_hop(packet, source)
        if is_data:
            self._tx_seq += 1
            tx_id = self._tx_seq
            epoch = self._link_epoch.get(key, 0)
            self._data_queue_depth[key] = self._data_queue_depth.get(key, 0) + 1
            self._link_tx_data.setdefault(key, {})[tx_id] = (tx_end, forwarded)
            self._push(tx_end, "tx_done", payload=(key, tx_id, epoch))
            self._push(tx_end + propagation, "arrival", node=next_hop,
                       packet=forwarded, payload=tx_id)
        else:
            self.metrics.control_airtime_bytes += packet.size_bytes
            self.metrics.control_airtime_tx += 1
            self.metrics.control_serialization_s += ser
            self.protocol.account_control(
                packet.type.name,
                1,
                packet.size_bytes,
                airtime=True,
                engine_scheduled=True,
            )
            self._push(tx_end + propagation, "arrival", node=next_hop,
                       packet=forwarded)

    def _drain_protocol_outbound(self, time_s: float, snapshot: TopologySnapshot) -> None:
        if not isinstance(self.protocol, AODVProtocol):
            return
        while True:
            outbound = self.protocol.pop_outbound()
            if not outbound:
                return
            for item in outbound:
                self._send(time_s, item.node, item.next_hop, item.packet, snapshot)

    def _schedule_new_aodv_retries(self, time_s: float, node: str,
                                   pending_before: Set[str]) -> None:
        """Schedule one timeout for each discovery created by this event."""
        if not isinstance(self.protocol, AODVProtocol):
            return
        for dest in set(self.protocol.pending[node]) - pending_before:
            self._push(
                time_s + self.protocol.rreq_retry_timeout_s,
                "aodv_retry",
                node=node,
                payload=dest,
            )

    def _is_buffered(self, packet: Packet) -> bool:
        if not isinstance(self.protocol, AODVProtocol):
            return False
        return any(packet in queue for destinations in self.protocol.buffer.values() for queue in destinations.values())

    def _flow_for(self, packet: Packet) -> Optional[FlowMetrics]:
        flow_id = packet.flow_id or self._packet_flow.get(packet.pkt_id)
        return self.metrics.flows.get(flow_id) if flow_id else None

    def _drop_data(self, packet: Packet) -> None:
        if self._packet_status.get(packet.pkt_id) in {"delivered", "dropped", "residual"}:
            return
        flow = self._flow_for(packet)
        if flow is not None:
            flow.dropped += 1
        self._packet_status[packet.pkt_id] = "dropped"

    def _deliver_data(self, time_s: float, packet: Packet) -> None:
        if self._packet_status.get(packet.pkt_id) in {"delivered", "dropped", "residual"}:
            return
        flow = self._flow_for(packet)
        if flow is not None:
            flow.delivered += 1
            flow.latencies_s.append(max(0.0, time_s - packet.creation_time_s))
            flow.hop_counts.append(max(0, len(packet.path) - 1))
            self.metrics.data_bytes_delivered += packet.size_bytes
            clean_path: List[str] = []
            for hop in [*packet.path, packet.dst]:
                if not clean_path or clean_path[-1] != hop:
                    clean_path.append(hop)
            self.last_delivered_paths[flow.flow_id] = clean_path
        self._packet_status[packet.pkt_id] = "delivered"

    def _handle_inject(self, time_s: float, packet: Packet, flow_id: Optional[str]) -> None:
        resolved_flow_id = flow_id or packet.flow_id
        if resolved_flow_id is None or resolved_flow_id not in self.metrics.flows:
            return
        packet.flow_id = resolved_flow_id
        self._packet_flow[packet.pkt_id] = resolved_flow_id
        self._packet_status[packet.pkt_id] = "pending"
        self.metrics.flows[resolved_flow_id].sent += 1
        self.metrics.data_bytes_injected += packet.size_bytes
        if packet.src == packet.dst:
            self._deliver_data(time_s, packet)
            return
        if self._current_snapshot is None:
            self._drop_data(packet)
            return
        pending_before = set(self.protocol.pending[packet.src]) if isinstance(self.protocol, AODVProtocol) else set()
        next_hop = self.protocol.on_packet(time_s, packet.src, packet)
        self._drain_protocol_outbound(time_s, self._current_snapshot)
        self._schedule_new_aodv_retries(time_s, packet.src, pending_before)
        if next_hop is not None:
            self._send(time_s, packet.src, next_hop, packet, self._current_snapshot)
        elif not self._is_buffered(packet):
            self._drop_data(packet)

    def _handle_arrival(self, time_s: float, node: str, packet: Packet,
                        tx_id: Optional[int] = None) -> None:
        if tx_id is not None and tx_id in self._cancelled_tx:
            self._cancelled_tx.discard(tx_id)
            return
        if packet.type == PacketType.DATA and self._packet_status.get(packet.pkt_id) == "dropped":
            return
        if packet.type == PacketType.DATA and node == packet.dst:
            self._deliver_data(time_s, packet)
            return
        if self._current_snapshot is None:
            if packet.type == PacketType.DATA:
                self._drop_data(packet)
            return
        pending_before = set(self.protocol.pending[node]) if isinstance(self.protocol, AODVProtocol) else set()
        next_hop = self.protocol.on_packet(time_s, node, packet)
        self._drain_protocol_outbound(time_s, self._current_snapshot)
        self._schedule_new_aodv_retries(time_s, node, pending_before)
        if next_hop is not None:
            self._send(time_s, node, next_hop, packet, self._current_snapshot)
        elif packet.type == PacketType.DATA and not self._is_buffered(packet):
            self._drop_data(packet)

    def _sample_state_size(self) -> None:
        for node in self.nodes:
            self.metrics.peak_state_bytes[node] = max(
                self.metrics.peak_state_bytes.get(node, 0), self.protocol.state_size(node)
            )

    def _record_protocol_metrics(self, *, final: bool = False) -> None:
        self.metrics.control_messages_sent = self.protocol.control_messages_sent()
        self.metrics.control_messages_recv = self.protocol.control_messages_received()
        self.metrics.control_bytes_sent = self.protocol.control_bytes_generated
        self.metrics.control_bytes_estimated_not_airtime = self.protocol.control_bytes_estimated_not_airtime
        self.metrics.control_msgs_by_type = dict(self.protocol.control_msgs_by_type)
        self.metrics.control_bytes_by_type = dict(self.protocol.control_bytes_by_type)
        self.metrics.route_changes = sum(1 for event in self.protocol.route_events if event.event_type == "route_change")
        if final:
            starts: Dict[Tuple[str, str], float] = {}
            for event in self.protocol.route_events:
                key = (event.node, event.destination)
                if event.event_type == "discovery_start":
                    starts[key] = event.time_s
                elif event.event_type == "discovery_end" and key in starts:
                    self.metrics.discovery_times_s.append(event.time_s - starts[key])
        self._sample_state_size()

    def _finalize(self) -> None:
        for packet_id, status in list(self._packet_status.items()):
            if status != "pending":
                continue
            flow_id = self._packet_flow.get(packet_id)
            flow = self.metrics.flows.get(flow_id) if flow_id else None
            if flow is not None:
                flow.residual += 1
            self._packet_status[packet_id] = "residual"
        self._record_protocol_metrics(final=True)
        for flow in self.metrics.flows.values():
            if flow.sent != flow.delivered + flow.dropped + flow.residual:
                raise RuntimeError(f"Packet accounting invariant failed for flow {flow.flow_id}")

    def run(self) -> RunMetrics:
        while self._event_q:
            event = heapq.heappop(self._event_q)
            if event.time > self.scenario.duration_s + 1e-9:
                break
            self.metrics.events_processed += 1
            if self.metrics.events_processed > _MAX_EVENTS:
                raise RuntimeError(f"Exceeded {_MAX_EVENTS:,} events")
            if event.kind == "topology":
                if self._on_step is not None and self._current_snapshot is not None:
                    self._on_step(self, self._step_index, self._current_snapshot)
                    self._step_index += 1
                self._apply_topology(event.time, event.payload)
            elif event.kind == "tx_done":
                self._handle_tx_done(event.payload)
            elif event.kind == "tick" and isinstance(self.protocol, OLSRProtocol):
                for packet in self.protocol.tick(event.time, event.node):
                    self._send(event.time, event.node, "__broadcast__", packet, self._current_snapshot)
            elif event.kind == "aodv_retry" and isinstance(self.protocol, AODVProtocol):
                failed = self.protocol.retry_discovery(event.time, event.node, event.payload)
                self._drain_protocol_outbound(event.time, self._current_snapshot)
                if event.payload in self.protocol.pending[event.node]:
                    self._push(
                        event.time + self.protocol.rreq_retry_timeout_s,
                        "aodv_retry",
                        node=event.node,
                        payload=event.payload,
                    )
                for packet in failed:
                    self._drop_data(packet)
            elif event.kind == "inject":
                self._handle_inject(event.time, event.packet, event.payload)
            elif event.kind == "arrival":
                self._handle_arrival(event.time, event.node, event.packet, event.payload)
            elif event.kind == "end":
                break
        self._finalize()
        if self._on_step is not None and self._current_snapshot is not None:
            self._on_step(self, self._step_index, self._current_snapshot)
            self._step_index += 1
        return self.metrics


def run_scenario(
    path: str | Path | Dict[str, Any] | Scenario,
    output_dir: str | Path | None = None,
    on_step: Optional[Callable[[float, Dict[str, Any]], None]] = None,
) -> RunMetrics:
    """Execute a YAML path, config mapping, or Scenario and optionally observe topology epochs."""
    source_path: Optional[Path] = None
    if isinstance(path, Scenario):
        scenario = path
    elif isinstance(path, dict):
        scenario = Scenario.from_dict(path)
    else:
        source_path = Path(path)
        scenario = load_scenario(source_path)
    if source_path is not None and not Path(scenario.tle_path).is_absolute():
        candidate = source_path.resolve().parent / scenario.tle_path
        if candidate.exists():
            scenario.tle_path = str(candidate)
    metrics = Simulator(scenario, on_step=on_step).run()
    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        stem = f"{scenario.name}_{scenario.protocol}_{scenario.seed}"
        metrics.to_csv(out / f"{stem}_flows.csv")
        metrics.write_manifest(out / f"{stem}_manifest.json")
    return metrics
