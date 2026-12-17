# Simulation Engine Architecture

## Event model

The simulator uses a chronological priority queue (`heapq`) of `Event` objects.

**Fields:** `time`, `order` (kind priority), `seq` (monotonic tie-break), `kind`, payload.

### Same-time priority (lower runs first)

| Kind | Order | Role |
|------|------:|------|
| `topology` | 0 | Apply link up/down for a topology snapshot |
| `tx_done` | 0 | Release one DATA queue slot when serialization finishes |
| `tick` | 1 | OLSR HELLO/TC generation |
| `inject` | 2 | Application packet injection |
| `arrival` | 3 | Packet arrives at a node after TX + propagation |
| `end` | 9 | Simulation cutoff |

Within the same `(time, order)`, events are ordered by insertion sequence `seq`. Topology snapshots are scheduled at start, so they run before a `tx_done` at the same timestamp. `tx_done` still runs before `tick`, `inject`, and `arrival`.

## Delay, link fidelity, and transmitter model

For a unicast transmission on directed link `src → nh`:

```
serialization_s = (packet_size_bytes * 8) / (capacity_mbps * 1e6)
prop_s          = distance_km / c          # c = 299792.458 km/s
start_tx        = max(now, link_free_at[src,nh], tx_slot_free_at[src])
arrival_time    = start_tx + serialization_s + prop_s
link_free_at[src,nh] = start_tx + serialization_s
```

Opposite directions `(u,v)` and `(v,u)` are independent channels.

Broadcast expands to one unicast-like transmission per neighbour.

### Opt-in Phase 4 fidelity parameters (`LinkParams`)

All defaults leave baseline scenario behaviour unchanged:

- `max_isl_degree` (`Optional[int] = None`): when set, retains the shortest feasible sat–sat links up to this per-satellite degree cap.
- `min_grazing_altitude_km` (`float = 0.0`): minimum chord closest-approach altitude above `WGS84_A` required for sat–sat line of sight (`ground ↔ sat` links remain gated by range and elevation only).
- `isl_capacity_mbps` / `ground_capacity_mbps` (`Optional[float] = None`): optional overrides of `capacity_mbps` for ISL vs ground–satellite links.
- `isl_loss_prob` / `ground_loss_prob` (`Optional[float] = None`): optional overrides of `loss_prob` for ISL vs ground–satellite links.
- `max_transmitters_per_node` (`Optional[int] = None`): when set, limits concurrent outgoing transmissions across all links at a node to `K` transmitter slots (back-to-back DATA on the same link chains onto one slot without blocking idle transmitters, and link-down teardown releases cancelled DATA reservations).

## Queue, TTL, and loss

- `queue_limit`: max DATA packets accepted on a directed link whose serialization has not finished. A further DATA packet is **dropped** when the link is still busy (`start > now`) and that count is already at the limit. The slot is taken in `_send` and released by a `tx_done` event at `start + serialization`. Control packets are not counted against the limit, but they do occupy link busy time.
- Link-down teardown: when an undirected link `(u, v)` goes down at `time_s`, any DATA packet on `(u, v)` or `(v, u)` whose serialization has not completed (`tx_end > time_s`, including queued packets) is immediately dropped and its pending `tx_done`/`arrival` events are cancelled. Queue depth and link busy time for both directions are cleared. DATA whose serialization finished by `time_s` (`tx_end <= time_s`) continues propagating.
- Flow attribution: `TrafficGenerator` attaches `flow_id` directly to each generated `Packet` and `GeneratedPacket`, allowing multiple flows with identical `(source, destination)` endpoints to be tracked independently. At startup, `Simulator` raises `ValueError` for unknown flow endpoints or satellite/ground-site name collisions.
- Control accounting: airtime control message and byte counters (`control_sent`, `control_bytes_sent`, `control_msgs_by_type`, `control_bytes_by_type`) are recorded when `_send` schedules each control transmission onto a link, matching `control_airtime_tx` and `control_airtime_bytes` (including flood forwards).
- DATA TTL starts at 32 (see `Packet`). Each hop that forwards DATA decrements TTL on the forwarded copy. TTL 0 is dropped and is not transmitted. The destination still accepts a packet that arrives with TTL 0; the check happens on the next send, not on delivery.
- `loss_prob`: Bernoulli drop applied at send time (per hop).
- Forwarded packets are copies. Fan-out of one control PDU (for example RERR to several precursors) does not share a path list.

## Packet fates

Every injected DATA packet ends in exactly one of:

| Fate | Meaning |
|------|---------|
| **delivered** | Arrived at destination |
| **dropped** | Loss, queue overflow, TTL exhausted, no route, or link missing at send |
| **residual** | Still in flight, or still in an AODV buffer, when simulation ends |

Invariant: `sent = delivered + dropped + residual`.

Residual is **not** counted as a network drop.

## Topology

Topology snapshots are precomputed on a `time_step_s` grid. Packet events use the latest snapshot with `time_s <= event.time`.

## Metrics conventions

- Latency percentiles: linear interpolation, index `k = (n-1) * p/100`.
- Undefined latency (no deliveries) → JSON `null`, never `0.0`.
- `loss_ratio = dropped / sent` (residual excluded).
- `delivery_ratio = delivered / sent`.

## Known limitations

- No continuous orbital updates between topology steps.
- No MAC contention beyond per-link FIFO busy-time.
- OLSR tick density is tied to `min(time_step_s, hello_interval_s)`.
- Maximum 5e6 events per run (safety against infinite loops).
