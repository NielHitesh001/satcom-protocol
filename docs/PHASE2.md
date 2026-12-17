# Phase 2 — Routing Improvements

## AODV
- Intermediate RREP when a node has a fresh route to the destination
- RERR on link break with precursor notification and limited propagation
- Expired routes removed on access
- DATA still buffered at end-of-sim counted as **residual** (not drop)

## OLSR
- Topology entries stored as `(neighbor_set, timestamp)`
- Entries older than `hold_time_s` expire on tick / recompute
- Neighbor soft-state expiry via `neighbor_time`
- `seen_tc` uses time-based expiry (`hold_time_s`) rather than bulk `.clear()`
- Routing table recomputation is deferred lazily to `next_hop` and triggered only when neighbour or topology sets actually change

## Practical predictive (non-oracle)
- Residual link lifetime from range-rate between topology snapshots
- Edge weight = 1 + distance penalty + lifetime penalty
- Links with residual lifetime < 0.5 s are skipped in Dijkstra
- Horizon (`horizon_s`) controls soft preference for stable links

## Example results (seed 42, 15 sats, 180 s)

| Protocol | Delivery | Residual | Control |
|----------|----------|----------|--------|
| `predictive` *(instantaneous shortest path, zero control cost)* | 1.000 | 0 | 0 |
| practical_predictive | 1.000 | 0 | 288 |
| aodv | 1.000 | 0 | 179 |
| olsr | 0.974 | 0 | 15016 |

The earlier AODV row (delivery 0.692, residual 12, control 174) was not RERR behaviour. Reverse-route install kept a shorter entry when the origin sequence was newer, so the RREP after expiry never reached the source. Sequence-aware reverse routes deliver all 39 example packets. OLSR control is 15016 with a lexical MPR tie-break (it used to follow set hash order).

Conservation `sent = delivered + dropped + residual` holds.

## Tests
`tests/test_routing_phase2.py` — intermediate RREP, RERR, OLSR expiry, lifetime weighting.

---

## Phase 2 Performance Pass (2026-12-16)

### Optimizations Implemented
1. **`engine.py` sparse state-size sampling:** Stopped calling `_record_protocol_metrics()` after every event in `Simulator.run()`. `state_size(node)` is now sampled once per topology event and once in `_finalize()`.
2. **`routing/practical_predictive.py` dirty-flag lazy recomputation:** Removed `_recompute_all()` from `on_link_change` and `update_from_snapshot`; sources are marked dirty (`_dirty_sources`) and single-source Dijkstra runs lazily on `next_hop`.
3. **`routing/olsr.py` change-driven lazy recomputation:** Removed eager `_recompute` and `_select_mpr` from `on_link_change`, `HELLO`/`TC` arrivals, and `tick`. Routes are marked dirty only when neighbour or topology sets actually change (timestamp-only refreshes do not mark routes dirty) and recomputed lazily on `next_hop`.
4. **`routing/olsr.py` time-based `seen_tc` expiry:** Replaced the `len(seen_tc) > 5000` bulk `.clear()` (which wiped active in-flight `(origin, seq)` entries) with per-entry timestamp expiry (`time_s - t0 > hold_time_s`).
5. **`routing/predictive.py` `bisect` lookup:** Pre-sorted schedule keys on `load_snapshots` and replaced per-packet `sorted(...)` filtering with `bisect.bisect_right`.
6. **Routing invariance confirmed:** `tests/test_phase2_performance.py` asserts identical routing summaries across all four protocols on `scenarios/example.yaml`.

### Before vs After Benchmark (`scripts/bench_protocols.py`, synthetic Walker, 30 s simulated, 60 s timeout)

> `predictive` is an instantaneous shortest-path, zero control cost benchmark, not a deployable protocol. Artefacts saved in `outputs/phase2_performance/`.

| Protocol | N | Phase 0 Wall (s) | Phase 2 Wall (s) | Target | Delivery Ratio | `control_sent` | Events |
|----------|---|-----------------:|-----------------:|--------|---------------:|---------------:|-------:|
| `predictive` *(benchmark)* | 50 | 0.012 | **0.012** | — | 1.000 | 0 | 70 |
| `practical_predictive` | 50 | 0.218 | **0.007** | — | 1.000 | 357 | 70 |
| `aodv` | 50 | 0.019 | **0.009** | — | 1.000 | 336 | 385 |
| `olsr` | 50 | 3.674 | **0.349** | **< 2.0 s** | 1.000 | 43,657 | 43,947 |
| `predictive` *(benchmark)* | 100 | 0.048 | **0.048** | — | 1.000 | 0 | 78 |
| `practical_predictive` | 100 | 5.531 | **0.023** | — | 1.000 | 1,049 | 78 |
| `aodv` | 100 | 0.124 | **0.030** | — | 1.000 | 1,503 | 1,485 |
| `olsr` | 100 | timeout (>60.0) | **1.864** | report | 0.769 | 204,529 | 203,675 |
| `predictive` *(benchmark)* | 200 | 0.246 | **0.240** | — | 1.000 | 0 | 70 |
| `practical_predictive` | 200 | timeout (>60.0) | **0.086** | **< 5.0 s** | 1.000 | 3,502 | 70 |
| `aodv` | 200 | 2.250 | **0.128** | **< 2.0 s** | 1.000 | 7,577 | 6,783 |
| `olsr` | 200 | timeout (>60.0) | **10.551** | report | 1.000 | 824,797 | 817,659 |

Packet conservation (`sent == delivered + dropped + residual`) holds on every row.
