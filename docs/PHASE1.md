# Phase 1 — Correctness Fixes

**Date:** 2026-12-16  
**Branch:** `phase-1/correctness`  
**Tests:** 117 passed (`90` baseline + `2` Phase 0 + `25` Phase 1 tests in `tests/test_phase1_correctness.py`)

---

## 1. Fixed Bugs and Old vs New Behaviour

1. **Ground–satellite `los_clear` false negatives (`links.py`, `compute_snapshot`):**
   - *Old behaviour:* Ground–satellite candidates called `los_clear(gp, sp)` with spherical radius `WGS84_A` (`6378.137 km`). Because the WGS-84 ellipsoid radius is smaller than `WGS84_A - 1e-3` at non-equatorial latitudes, `los_clear` rejected valid overhead satellites at latitudes `13°, 29°, 52°, 70°` (including `GS-BLR`, `GS-DEL`, and `GS-MUM` in `scenarios/example.yaml`, which produced `0` ground links). Also allowed `elevation == 0°` when `min_elevation_deg <= 0`.
   - *New behaviour:* Ground–satellite links no longer call `los_clear`; they are gated strictly on `distance <= max_range_km`, `elevation > 0.0`, and `elevation >= min_elevation_deg`.
2. **Geocentric vs WGS-84 geodetic vertical (`links.py`, `elevation_deg`):**
   - *Old behaviour:* Used geocentric `ground_ecef / ||ground_ecef||` as "up", introducing up to `~0.19°` error at mid-latitudes (`89.808°` instead of `90.0°` at `45°` latitude).
   - *New behaviour:* Computes the outward unit normal to the WGS-84 ellipsoid at `ground_ecef`.
3. **Ambiguous `(src, dst)` flow lookup (`traffic.py`, `routing/base.py`, `engine.py`):**
   - *Old behaviour:* `Simulator._flow_id_for_packet` matched packets to the first configured flow sharing `(source, destination)`, collapsing multiple flows with identical endpoints into the first flow.
   - *New behaviour:* `flow_id` is carried directly on `GeneratedPacket` and `Packet` into `Simulator` metrics; `_flow_id_for_packet` is removed.
4. **Missing startup node validation (`engine.py`):**
   - *Old behaviour:* Unknown flow `source`/`destination` names and ground-site names colliding with loaded satellite names were accepted at startup, causing silent drops, node list duplication, or mid-run `KeyError`s.
   - *New behaviour:* `Simulator.__init__` raises `ValueError` immediately on satellite/ground-site name collisions or unknown flow endpoints.
5. **Zombie transmissions and stale busy time on link-down (`engine.py`):**
   - *Old behaviour:* When a link went down at `time_s`, DATA packets still serializing or queued on that link remained scheduled to arrive, and `_data_queue_depth` / `_link_free_at` were retained.
   - *New behaviour:* On link-down, both directed channels `(u, v)` and `(v, u)` drop any DATA whose serialization completion `tx_end > time_s`, cancel their pending `tx_done`/`arrival` events, and clear `_data_queue_depth` and `_link_free_at` (while DATA whose serialization already finished `tx_end <= time_s` continues propagating).
6. **Over-broad AODV RERR invalidation (`routing/aodv.py`, `_handle_rerr`):**
   - *Old behaviour:* Invalidated any local route to `dest` with `entry.seq_no <= seq` even when `entry.next_hop` was a completely different neighbour than the RERR sender.
   - *New behaviour:* Invalidates a route only when `entry.next_hop == sender`.
7. **AODV RREP sequence regression and equal-hop churn (`routing/aodv.py`, `_handle_rrep`):**
   - *Old behaviour:* Replaced an active route whenever `hop <= existing.hop_count`, ignoring `dest_seq` (allowing older sequence numbers with fewer hops to overwrite fresher routes, rejecting newer sequence numbers with more hops, and flapping on equal hop counts).
   - *New behaviour:* Replaces an active unexpired route only when `incoming_seq > existing.seq_no` or `(incoming_seq == existing.seq_no and hop < existing.hop_count)`; missing or expired routes may always be replaced.
8. **AODV active route expiry and neighbour route timeout (`routing/aodv.py`):**
   - *Old behaviour:* `_handle_data` never extended `entry.expiry_s`, and 1-hop neighbour routes installed by `on_link_change(..., up=True)` expired after `route_timeout_s` (`60 s`) even while the link stayed continuously up.
   - *New behaviour:* DATA usage refreshes forward and next-hop route lifetimes (`max(expiry_s, time_s + route_timeout_s)`), and direct 1-hop neighbour routes stay valid (`expiry_s = inf`) until `on_link_change(..., up=False)` invalidates them.
9. **Bogus AODV reverse-route precursor (`routing/aodv.py`, `_handle_rreq`):**
   - *Old behaviour:* When an RREQ did not replace the reverse route to `origin`, `prev_hop` was added to `existing.precursors`.
   - *New behaviour:* `_handle_rreq` no longer adds `prev_hop` to reverse-route precursors.
10. **Control message and byte count mismatch (`routing/base.py`, `routing/aodv.py`, `routing/olsr.py`, `engine.py`):**
    - *Old behaviour:* Protocols pre-estimated control counts using `max(1, degree)` (overcounting isolated nodes) and `degree - 1` on flood forwards (undercounting `"__broadcast__"` transmissions) and counted transmissions later dropped by `loss_prob` before scheduling.
    - *New behaviour:* In `Simulator` runs, airtime control counts (`control_sent`, `control_bytes_sent`, `control_msgs_by_type`, `control_bytes_by_type`) are recorded directly when `engine._send` schedules each control transmission, matching `control_airtime_tx` and `control_airtime_bytes` 1:1 (including flood forwards). Standalone protocol fanout formulas were also corrected (`degree` instead of `max(1, degree)` or `degree - 1`).

---

## 2. Before vs After (`scenarios/example.yaml`, seed 42, 180 s)

> `predictive` is a zero-control instantaneous-shortest-path benchmark, not a deployable protocol.

| Protocol | Metric | Phase 0 (Before) | Phase 1 (After) | Reason for Change |
|----------|--------|-----------------:|----------------:|-------------------|
| All | Ground–sat edges across snapshots | 0 | **6** | Non-equatorial ground sites (`12.97°–28.61°`) no longer blocked by spherical `los_clear` |
| `predictive` *(instantaneous shortest path, zero control cost)* | Delivery / Mean Lat / p95 Lat | 39/39 · 0.0595 s · 0.0781 s | 39/39 · 0.0595 s · 0.0781 s | Unchanged sat–sat shortest paths for `f1`, `f2` |
| `practical_predictive` | Delivery / `LINK_NOTIFY` / Peak State | 39/39 · 27 · 7,344 B | 39/39 · **28** · **8,064 B** | Newly valid ground–satellite link notifications and routes |
| `aodv` | Delivery / Mean Lat / p95 Lat | 39/39 · 0.0693 s · 0.1509 s | 39/39 · **0.0638 s** · **0.0781 s** | Active DATA routes & neighbour links no longer expire mid-flow at `t=60/120 s` |
| `aodv` | `control_sent` vs `control_airtime_tx` | 179 vs 230 | **84 vs 84** | Exact scheduled-tx accounting + fewer rediscoveries and no equal-hop RREP churn |
| `aodv` | `control_bytes_sent` vs `control_airtime_bytes` | 11,456 vs 14,720 | **5,376 vs 5,376** | Exact byte parity with scheduled transmissions |
| `olsr` | `control_sent` vs `control_airtime_tx` | 15,016 vs 17,405 | **18,863 vs 18,863** | Exact scheduled-tx accounting (including TC flood forwards) + active ground link |
| `olsr` | `control_bytes_sent` vs `control_airtime_bytes` | 878,032 vs 1,035,296 | **1,127,392 vs 1,127,392** | Exact byte parity with scheduled transmissions |

Packet conservation (`sent == delivered + dropped + residual`) holds across all runs and all 117 tests.
