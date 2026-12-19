# Repository Audit — satcom-protocol v0.1

**Date:** 2026-11-12  
**Scope:** Full source review prior to research-grade improvements.  
**Baseline:** 15 pytest tests pass; example scenario runs for AODV / OLSR / predictive.

---

## 1. Module map

| Module | LOC | Role |
|--------|-----|------|
| `config.py` | 107 | YAML/JSON scenario → `Scenario` dataclass |
| `orbit.py` | 202 | TLE load, SGP4, TEME→ECEF (GMST), geodetic helpers |
| `links.py` | 133 | LOS, elevation, range snapshots (O(N²) sat–sat) |
| `traffic.py` | 50 | Deterministic packet generation from flow rates |
| `engine.py` | 283 | Time-stepped loop, in-flight list, protocol hooks |
| `metrics.py` | 103 | Per-flow counters, CSV + JSON manifest |
| `analysis.py` | 71 | Basic matplotlib plots |
| `routing/base.py` | 91 | `Packet`, `RoutingProtocol` ABC |
| `routing/aodv.py` | 265 | Simplified AODV (buffer + RREQ/RREP) |
| `routing/olsr.py` | 249 | Simplified OLSR (HELLO/TC + greedy MPR) |
| `routing/predictive.py` | 115 | Instantaneous shortest path, zero control cost (not deployable) |
| `routing/oracle.py` | 125 | Future-snapshot minimum-delivery-time oracle (not deployable) |
| `tests/*` | ~350 | Geometry, static routing, engine smoke tests |

**Packet lifecycle (current):**

```
TrafficGenerator → inject at src
  → protocol.on_packet (route or buffer/discover)
  → engine._send → in_flight[(t, node, pkt)]
  → same-step delivery loop (delay forced to 0)
  → on_packet at next hop … until dst or drop
  → end-of-sim: remaining in_flight counted as dropped
```

**Orbital pipeline:**

```
TLE → Satrec → sgp4(jd,fr) TEME → teme_to_ecef(GMST) → ECEF km
  → compute_snapshot (LOS + range + elev) → TopologySnapshot
```

---

## 2. Critical correctness issues

### C1 — Engine is time-stepped, not discrete-event
- Advances only on `time_step_s` grid (topology epochs).
- Propagation delay is **forced to zero** so multi-hop control finishes in one step.
- No chronological priority queue; simultaneous events are ordered by list iteration only.
- **Impact:** Latency metrics understate path delay; control timing is unrealistic.

### C2 — Link capacity and queues unused
- `LinkEdge.capacity_mbps` is stored but never enforced.
- No transmission serialization delay (`size / bitrate`).
- No per-link queues, queue limits, or congestion drops.
- `loss_prob` in `LinkParams` is never applied.

### C3 — Packet fate categories collapsed
- Engine does not distinguish: delivered / network-drop / buffer-drop / expired / residual-at-end.
- Metrics treat “no observations” as 0.0 latency/jitter (misleading).

### C4 — Topology construction O(N²) every step
- All sat–sat pairs checked each snapshot; no spatial index.
- Scales poorly beyond tens of satellites.

### C5 — Predictive is only an oracle
- `PredictiveProtocol` has perfect future topology knowledge and zero control cost.
- Must not be compared as a deployable protocol; needs a separate practical predictor.

### C6 — AODV incompleteness
- No intermediate RREP; no RERR flooding on path break for buffered traffic.
- Route expiry is passive; no active keep-alive.
- Discovery latency reported as 0 under zero-delay same-step model.

### C7 — OLSR timing vs topology step
- HELLO/TC intervals (2s / 5s) vs typical `time_step_s` (15s) → at most one tick per topology epoch.
- MPR selector state depends on HELLO exchange; early DATA can miss routes (~10% in example).

### C8 — Metrics gaps
- Missing: median/p95/p99 latency, loss ratio, goodput, control bytes, hop-count distribution, queueing delay, residual packet counts.
- Zero used for “no data” (violates “never report missing as zero”).

### C9 — Orbital validation thin
- GMST TEME→ECEF is a valid first-order model; polar motion/nutation omitted (documented).
- No TLE age warning; SGP4 error codes only yield NaN positions.
- Sample TLE file is synthetic/small; ground links rare with current sample.

### C10 — Experiment framework absent
- No multi-seed / multi-size runner; no confidence intervals; results are single-run tables in README.

---

## 3. What works (preserve)

- Modular protocol interface (`RoutingProtocol`).
- TLE → SGP4 → GMST ECEF path is coherent for topology *trends*.
- AODV DATA buffering + RREQ/RREP flood delivers on connected graphs.
- OLSR MPR + TC duplicate suppression bounds control cost.
- Oracle predictive gives a true lower-bound reference.
- Geometry unit tests (LOS, elevation, TEME/ECEF).
- Seed reproducibility for traffic injection.
- Packet conservation test (sent = delivered + dropped after end-of-sim accounting).

---

## 4. Implementation plan (ordered)

| Phase | Focus | Priority |
|-------|--------|----------|
| **P0** | True event queue + real propagation delay + packet fate enum | Critical |
| **P0** | Apply `loss_prob`; serialization delay; optional simple link queue | Critical |
| **P1** | Metrics: percentiles, loss ratio, residual, NaN for missing | High |
| **P1** | Experiment runner (seeds × protocols × sizes) | High |
| **P2** | Practical predictive routing (horizon + schedule cost) | High |
| **P2** | AODV intermediate RREP + basic RERR | Medium |
| **P2** | OLSR topology expiry + tick independent of topology step | Medium |
| **P3** | Spatial hash for sat–sat links; vectorized propagation | Medium |
| **P3** | Expanded tests; docs; AUDIT residual limitations | Ongoing |

---

## 5. Non-goals for this improvement cycle

- Full RFC 3561 / 3626 compliance.
- PHY-layer modulation / coding.
- 3D visualization (architecture hooks only).
- Claiming “flight software” or physical realism beyond stated assumptions.

---

## 6. Assumptions that remain after fixes

- SGP4 + GMST ECEF is adequate for relative topology; not for cm-level geodesy.
- Capacity model is bit-rate only (no MAC contention beyond FIFO queue).
- Predictive *oracle* remains a benchmark only.
- Batch runs preferred over GUI.


## Phase 1 status (2026-11-12)

**Completed**
- Chronological event-queue engine validated (propagation, serialization, queues, loss, accounting, termination, ordering).
- Metrics: null latency, residual vs drop, percentiles documented.
- Test suite expanded: 46 tests passing.
- Docs: `docs/ENGINE.md` event model and metric definitions.

**Git synchronization**
- Local workspace remains source of truth until `engine.py` / `metrics.py` push succeeds.


## Phase 2 status (2026-11-12)

**Routing improvements**
- AODV: intermediate RREP, RERR with precursor notification and propagation, route expiry cleanup, buffer residual accounting at sim end.
- OLSR: topology and neighbor entry expiry via `hold_time_s`, seen_tc bound, recompute after expire.
- Practical predictive: range-rate residual lifetime estimation, horizon-based edge weighting, skip near-dead links.

**Validation**
- 52 tests passing (6 new Phase-2 routing tests).
- Packet conservation holds for all protocols including buffered AODV residual.

**Observed behaviour**
- AODV on `scenarios/example.yaml` (seed 42) delivers 39/39 after reverse routes follow a newer origin sequence. The old ~0.69 delivery / 12 residual figure was a stranded RREP, not RERR. The example run records no `route_fail` events. OLSR control on that scenario is 15016 and does not depend on `PYTHONHASHSEED`.


## Phase 3 status (2026-11-12)

**Scalability**
- Spatial hash grid for sat–sat candidate pairs (identical topology to brute force).
- Vectorized JD/GMST for the time grid in `propagate_positions`.
- Benchmark: ~7× faster topology at N=100–400 vs O(N²).
- 56 tests passing including spatial equivalence suite.


## Phase 4 status (2026-11-12)

- Synthetic Walker constellation generator (`constellation.py`) — labeled synthetic only.
- Scale profiling to N=2000 topology snapshots on 2-CPU / 1.3GB host.
- Full routing multi-seed at N=50 (predictive, AODV).
- 59 tests; see `docs/PHASE4.md` for measured tables and methodology.


## Phase 5 status (2026-11-12)

- Connectivity-aware endpoint selection (`connectivity.py`); fixed mode unchanged.
- Fair matrix runner with workload fingerprints across protocols.
- Student-t CIs with explicit zero-variance / small-n flags.
- OLSR overhead measured (~1.3k msg/s at N=50 dense synthetic); not artificially reduced.
- 67 tests; see `docs/PHASE5.md`.

## Phase 6 status (2026-11-12)

- Control PDU size model (`routing/control_sizes.py`); defaults match previous hardcoded sizes.
- Generation bytes vs scheduled airtime bytes vs non-airtime estimates are separate metrics.
- Queue policy unchanged (DATA only). OLSR not throttled.
- One-factor sensitivity harness. 73 tests. See `docs/PHASE6.md`.

## Phase 7 status (2026-11-18)

- `data_bytes_delivered` and `goodput_bps` in run summaries; mean hops already tracked.
- Practical predictive: range-rate clamp (±50 km/s) and milder preference for closing links.
- `scenarios/walker_compare.yaml` for multi-protocol comparisons (synthetic).
- See `docs/PHASE7.md`.

## Phase 1 correctness pass (2026-12-16)

- `links.py`: `elevation_deg` now uses the WGS-84 geodetic surface normal instead of the geocentric vector; `compute_snapshot` gates ground–satellite links on range, `elevation > 0`, and `elevation >= min_elevation_deg` without calling spherical `los_clear` (which previously blocked non-equatorial ground sites whose WGS-84 radius is below `WGS84_A`).
- `traffic.py`, `engine.py`: `flow_id` is carried directly from `TrafficGenerator` to `RunMetrics` (removing `_flow_id_for_packet` `(src, dst)` lookup); `Simulator` validates unknown flow endpoints and satellite/ground-site name collisions with `ValueError` at startup.
- `engine.py`: link-down events drop DATA whose serialization has not finished (`tx_end > time_s`, including queued packets), cancel their pending arrivals, and clear queue depth and link busy time.
- `routing/aodv.py`: `_handle_rerr` only invalidates routes whose `next_hop` is the RERR sender; `_handle_rrep` replaces active routes only on newer `dest_seq` or equal `dest_seq` with fewer hops; DATA forwarding refreshes active route lifetimes and direct neighbour routes remain valid while the link stays up; `_handle_rreq` no longer adds `prev_hop` as a precursor of the reverse route.
- `routing/*`, `engine.py`: control-message and byte counts match engine-scheduled control transmissions 1:1, including flood forwards. See `docs/PHASE1.md`.

## Phase 2 performance pass (2026-12-16)

- `engine.py`: removed per-event `_record_protocol_metrics()` calls from the event loop; `state_size(node)` is sampled at topology events and in `_finalize()`.
- `routing/practical_predictive.py`: removed eager all-pairs Dijkstra from `on_link_change` and `update_from_snapshot`; routes are marked dirty and computed lazily per queried source on `next_hop` (`N=200` wall time reduced from `>60 s` timeout to `0.086 s`).
- `routing/olsr.py`: deferred route and MPR recomputation until neighbour or topology sets actually change, evaluated lazily on `next_hop`; replaced `len(seen_tc) > 5000` bulk `.clear()` with per-entry `hold_time_s` expiry (`N=50` reduced from `3.674 s` to `0.349 s`; `N=100` `1.864 s`; `N=200` `10.551 s`).
- `routing/predictive.py`: replaced per-packet `sorted(...)` schedule lookup with `bisect` over pre-sorted snapshot timestamps.
- Routing outputs on `scenarios/example.yaml` verified identical before and after sparse metric sampling and `bisect` lookup. See `docs/PHASE2.md`.

## Phase 3 live satellite data pass (2026-12-17)

- `scripts/fetch_tles.py`: switched from `FORMAT=tle` to CelesTrak OMM `FORMAT=csv` with `--group`, a 2-hour temporary cache, `.meta.json` fetch metadata, and immediate failure on HTTP errors without retry loops.
- `orbit.py`, `engine.py`: added `load_omm_csv` (`sgp4.omm`), keyed satellites by canonical NORAD catalog ID (preserving `SatelliteState.name` as a label), added Alpha-5 and 6-digit NORAD ID parsing (`parse_norad_id`), and resolved flow endpoints by NORAD ID, Alpha-5 ID, or unambiguous label.
- `config.py`, `metrics.py`, `engine.py`: recorded `fetched_utc` and `element_epoch_utc` in run manifests, added a `> 7` days element-epoch age warning, and defaulted `live: true` / `start_time_utc: "live"` runs to current UTC.
- `constellation.py`, `tests/test_phase4_constellation.py`: stopped writing generated synthetic TLEs into `data/` (using temporary directories instead). See `docs/PHASE3.md`.

## Phase 4 model fidelity pass (2026-12-17)

- `config.py`, `links.py`, `tests/test_isl_degree_limit.py`: cherry-picked opt-in `max_isl_degree` cap (keeping default snapshot order unchanged when unset) and added non-negative integer validation in `Scenario.validate()`.
- `config.py`, `links.py`: added opt-in `min_grazing_altitude_km` (default `0.0`) checking chord closest-approach altitude above `WGS84_A` for sat–sat line of sight (`ground ↔ sat` links remain gated by range and elevation only).
- `config.py`, `links.py`, `engine.py`: added opt-in `isl_capacity_mbps`, `ground_capacity_mbps`, `isl_loss_prob`, and `ground_loss_prob` overrides on `LinkParams` and per-edge propagation in `TopologySnapshot` / `Simulator._send`.
- `config.py`, `engine.py`: added opt-in `max_transmitters_per_node` (default `None`) limiting concurrent outgoing transmissions per node while pipelining back-to-back packets on the same directed link and releasing torn-down DATA reservations.
- `routing/oracle.py`, `routing/predictive.py`, `engine.py`, `docs/*`: renamed `predictive` behaviour in docs to **"instantaneous shortest path, zero control cost"** (alias `instantaneous_shortest_path`) and added a separate `OracleProtocol` (`oracle` / `predictive_oracle`) that plans earliest-arrival paths across future snapshots (accounting for serialization, propagation, and teardown deadlines). See `docs/PHASE4.md`.

## GUI integration status (2026-12-10)

- Added a Streamlit UI over the existing config, engine, metrics, and protocol
  modules; simulator routing/physics remain outside `gui/`.
- `run_scenario()` now accepts a config mapping or `Scenario`, and has an
  optional per-topology observer for positions, links, flow deltas, and
  per-configured-flow routes. With no observer, the callback path is inactive.
- Added scenario YAML round-tripping, run caching and progress, 3D globe,
  single-run metrics, protocol comparison, and manifest-backed run history.
- The GUI reports simplified model limitations. The oracle remains clearly
  labeled as a future-informed benchmark, and missing metrics remain null.
- See `docs/GUI_INTEGRATION_NOTES.md` for the config schema and engine state
  boundary. The globe uses sampled topology; it does not interpolate motion.

## Mission Control GUI integration (2026-12-18)

- `engine.py`: added an opt-in `on_step` callback (`Simulator(scenario, on_step=...)`), retained propagated `sat_positions`, and tracked `last_delivered_paths` per flow without changing event order or metrics (`Simulator(..., on_step=...).run().summary_dict() == Simulator(...).run().summary_dict()`).
- `scenarios/mission_control.yaml`: added a 150-sat synthetic Walker UT-to-GS scenario (without modifying `scenarios/example.yaml` or `scenarios/walker_compare.yaml`).
- `server/`: added FastAPI REST + WebSocket streaming backend (`server/main.py`, `server/runner.py`, `server/serializer.py`) with non-mutating protocol route reconstruction and WGS-84 geodetic conversion (`orbit.ecef_to_geodetic`).
- `web/`: added Next.js App Router + TypeScript + Tailwind + shadcn/ui Mission Control GUI, extended `web/components/ui/cobe-globe-satellites.tsx` (single WebGL init, `getFrameData` 60fps ref updates, UT/GS icons, active flow arcs + top-N ISL cap, focus lerp, tap selection, dark palette), `/demo` route, and offline mock mode.

## Real satellite orbital data & Mission Control fixes (2026-12-19)

- **Same-origin proxy & globe canvas fixes (`web/next.config.ts`, `web/lib/api.ts`, `web/hooks/use-simulation-stream.ts`, `web/components/ui/cobe-globe-satellites.tsx`):**
  - Added Next.js `/api/:path*` rewrite proxy (`BACKEND_URL`, defaulting server-side to `http://127.0.0.1:8000`) and switched browser API calls to relative `/api/...` paths; added `GET /api/run/{run_id}/frames` polling alongside optional direct `ws://` streaming.
  - Fixed globe container sizing (`w-full aspect-square min-h-[300px]` + `absolute inset-0` host), moved WebGL probing to a throwaway offscreen canvas so `createGlobe` receives an untouched context with `preserveDrawingBuffer: true`, increased dark-palette Earth/rim contrast, oriented initial `phi` toward Europe + India (`~35°E`), and added an interactive 2D Canvas orthographic globe fallback.
- **Backend GP JSON ingestion, caching & backoff (`gp_sources.py`, `.gitignore`):**
  - Primary source: CelesTrak GP JSON (`FORMAT=json`) with descriptive `User-Agent`, configurable `SAT_GROUP` (default `starlink`), 2-hour disk cache under `outputs/gp_cache/` (gitignored; never writes to `data/`), and startup warm-load via `warm_cache_on_startup()`.
  - Fallback source: Space-Track.org GP class authenticated via cookie session using `SPACETRACK_USER` and `SPACETRACK_PASS` env vars only, with 1-hour per-class (`gp`) rate limiting.
  - Exponential backoff and persisted cooldown on HTTP `403`, `429`, and `5xx`; structured logs recording `source`, `group`, `count`, and `http_status`.
- **OMM JSON loading & real-mode frame transform (`orbit.py`, `config.py`, `engine.py`):**
  - Added `load_omm_json()` supporting > `99999` NORAD catalog IDs and optional even sampling (`sample_evenly=True`), plus `element_age_hours()` / `element_freshness()` (`stale` when > `72` h).
  - Kept `data_source="synthetic"` and first-order GMST `teme_to_ecef` unchanged as the default. Real mode (`proper_frame=True`) applies Vallado (2006) / IAU TEME → ITRS via `erfa.gmst82` + polar motion (`astropy`/`erfa` offline with `auto_download=False`; ERFA GMST82 fallback if Astropy unavailable).
  - Added selectable scenario start time mode (`start_time_utc: "epoch" | "now"`).
- **Mission Control API & UI (`server/`, `web/`):**
  - Added `GET /api/elements` preview (reusing the exact same SGP4 propagator and WGS-84 output as simulation frames), satellite provenance/freshness fields (`NORAD_CAT_ID`, `OBJECT_NAME`, `EPOCH`, `source`, `age_hours`, `freshness`, `is_stale`), and structured `GPFetchError` HTTP details without silent fallback.
  - Added Data source selector (`Synthetic | Real (CelesTrak) | Real (Space-Track)`), Satellite group input/presets, Start time selector (`Data epoch | Now (UTC)`), source/group/age badge with amber `>72h` warning, explicit error banner with manual `Fall back to Synthetic`, loading-state disabled Run button, and selected-satellite metadata strip.
- **Validation:** `tests/test_real_satellite_data.py` + `tests/fixtures/celestrak_omm_sample.json` (offline JSON parsing, >99999 IDs, 2h/1h cache, Space-Track cookie auth mocked, exponential backoff on 403/429/503, live ISS `25544` altitude & motion, FastAPI real-mode & error handling). Note: live Space-Track login was not verified because `SPACETRACK_USER`/`SPACETRACK_PASS` are unset in this environment.
