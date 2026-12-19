<div align="center">

# SATCOM Protocol Simulator

**Orbital-mechanics-driven discrete-event routing simulator and dual interactive consoles for LEO satellite mesh networks.**

[![License: MIT](https://img.shields.io/badge/License-MIT-22d3ee.svg?style=flat-square)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3b82f6.svg?style=flat-square)](requirements.txt)
[![Tests](https://img.shields.io/badge/Tests-183%20passing-10b981.svg?style=flat-square)](#tests)
[![Orbital Engine](https://img.shields.io/badge/Propagator-SGP4%20%2B%20OMM-a78bfa.svg?style=flat-square)](#live-ephemeris--coordinate-frames)
[![Consoles](https://img.shields.io/badge/UI-Next.js%20%7C%20Streamlit-f59e0b.svg?style=flat-square)](#dual-interactive-consoles)

[About](#about) · [Architecture](#architecture--event-pipeline) · [Benchmarks](#routing-protocols--measured-benchmarks) · [Consoles](#dual-interactive-consoles) · [Quick Start](#quick-start) · [Tests](#tests)

<br />

<img src="docs/assets/mission-control.png" alt="SATCOM Mission Control Dashboard" width="95%" />

</div>

---

## About

**SATCOM Protocol Simulator** studies how **ad hoc routing protocols behave when network topology changes deterministically under orbital mechanics**. Unlike terrestrial mobile ad hoc networks where node mobility is random, Low-Earth-Orbit (LEO) satellite links form and tear down along predictable SGP4 trajectories governed by Earth line-of-sight geometry, elevation masks, slant-range limits, and ISL degree caps.

The simulator provides a reproducible testbed to measure **where proactive (`OLSR`), reactive (`AODV`), and geometry-aware (`Practical Predictive`) protocols pay control overhead, buffering delay, or packet loss** against idealized benchmarks (`Oracle`, `Predictive`).

### Core Design Guarantees

- **Strict Packet Conservation Invariant:** Every simulation enforces `sent == delivered + dropped + residual` at termination, where `residual` tracks packets still in flight or buffered in AODV queues rather than silently collapsing them into drops.
- **Honest Separation of Ideal vs. Practical Routing:** `oracle` (`predictive_oracle`) and `predictive` (`instantaneous_shortest_path`) are explicitly labeled **benchmark-only**. `practical_predictive` uses only live topology and current range-rate link lifetimes — never future snapshots.
- **Physical Time Modeling:** Every hop accounts for speed-of-light propagation (`distance / c`) plus bit-rate FIFO serialization (`bits / capacity`) on a chronological `heapq` event queue.
- **Multi-Source Ephemeris Pipeline:** Supports synthetic Walker constellations, 2-line/3-line TLEs, CelesTrak OMM CSV, and live CelesTrak / Space-Track GP OMM JSON (including NORAD IDs `> 99999`).
- **Research Disclaimer:** *Protocols are simplified relative to full RFCs (`RFC 3561`, `RFC 3626`) and link contention omits full RF/MAC framing. This repository is a research and educational simulator, not flight software.*

---

## Architecture & Event Pipeline

<div align="center">
  <img src="docs/assets/architecture.png" alt="SATCOM Protocol Simulator Architecture" width="95%" />
</div>

### Chronological Event Priority

Events at identical timestamps execute in deterministic priority order inside [`engine.py`](engine.py):

```mermaid
flowchart LR
    A["1 · topology / tx_done<br/>(link up/down + queue release)"] --> B["2 · tick / aodv_retry<br/>(OLSR HELLO/TC & AODV RREQ timers)"]
    B --> C["3 · inject<br/>(deterministic or Poisson packet arrivals)"]
    C --> D["4 · arrival<br/>(hop forwarding or sink delivery)"]
    D --> E["5 · end<br/>(finalize residual & metrics)"]
```

| Module | Responsibility |
|--------|----------------|
| [`engine.py`](engine.py) | `heapq` discrete-event loop, directed-link busy queues, TTL/loss handling, conservation verification, read-only GUI observer hooks |
| [`orbit.py`](orbit.py) | SGP4 vectorized propagation, TLE / OMM CSV / OMM JSON loaders, GMST ECEF & Vallado/IAU TEME→ITRS transforms, WGS-84 geodetic conversion |
| [`links.py`](links.py) | Earth line-of-sight clearance, ground elevation mask, ISL degree caps, per-link capacity/loss overrides, 3D spatial hash with `edge_index` lookup |
| [`traffic.py`](traffic.py) | Deterministic & Poisson (`arrival_model: "poisson"`) traffic generators + SHA-256 `workload_fingerprint` for fair multi-protocol comparison |
| [`routing/`](routing) | `oracle.py`, `predictive.py`, `practical_predictive.py`, `aodv.py`, `olsr.py`, and configurable `control_sizes.py` |
| [`metrics.py`](metrics.py) | Delivery/drop/residual ratios, p50/p95/p99 latency & mean 95% CIs (`None` when undefined), goodput, airtime vs. estimated control bytes |
| [`gp_sources.py`](gp_sources.py) | CelesTrak OMM JSON & Space-Track cookie-session client with disk TTL caching (`outputs/gp_cache/`) and exponential backoff on `403`/`429`/`5xx` |
| [`server/`](server) & [`web/`](web) | FastAPI REST + WebSocket runner and Next.js / Tailwind / `cobe` WebGL Mission Control frontend |
| [`gui/`](gui) & [`satcom/`](satcom) | Streamlit 6-view research console and live CelesTrak catalog explorer |

---

## Routing Protocols & Measured Benchmarks

<div align="center">
  <img src="docs/assets/protocol-benchmark.png" alt="Measured Simulator Benchmarks and Spatial Index Scaling" width="95%" />
</div>

### Scenario Comparison (`scenarios/example.yaml`, 14 CelesTrak Satellites, 180 s, seed `42`, `39` Packets Sent)

| Protocol | Type | Delivery | Mean / p95 Latency | Mean Hops | Control Overhead | Peak Routing State | Key Mechanism |
|----------|------|----------|--------------------|-----------|------------------|--------------------|---------------|
| `oracle` *(alias `predictive_oracle`)* | Benchmark only | `100.0%` (`39/39`) | `23.6 ms` / `29.8 ms` | `2.38` | `0 B` airtime (`0` msgs) | `4,352 B` | Earliest-arrival path planning over future topology snapshots |
| `predictive` *(alias `instantaneous_shortest_path`)* | Benchmark only | `100.0%` (`39/39`) | `24.4 ms` / `31.0 ms` | `2.38` | `0 B` airtime (`0` msgs) | `4,352 B` | Instantaneous shortest path on current snapshot, zero control cost |
| `practical_predictive` | Practical deployable | `100.0%` (`39/39`) | `23.6 ms` / `29.8 ms` | `2.38` | `0 B` airtime (`6.9 KiB` modeled `REFRESH`, `252` msgs) | `3,136 B` | Current topology + range-rate residual-lifetime link weighting |
| `aodv` | Practical reactive | `100.0%` (`39/39`) | `25.3 ms` / `31.3 ms` | `2.38` | `5.7 KiB` airtime (`95` msgs: `RREQ`/`RREP`/`RERR`) | `4,016 B` | On-demand RREQ/RREP, intermediate RREP, precursor list, RERR, DATA buffer |
| `olsr` | Practical proactive | `97.4%` (`38/39`, `1` dropped) | `24.2 ms` / `31.0 ms` | `2.37` | `476.1 KiB` airtime (`8,770` msgs: `HELLO`/`TC`) | `7,688 B` | Periodic `HELLO`/`TC`, deterministic greedy MPRs, `hold_time_s` expiry |

### Spatial-Hash Topology Speedup (`links.compute_snapshot`, `max_range_km = 3500`)

| Constellation Size (`N`) | Brute Force O(N²) | 3D Spatial Hash | Measured Speedup |
|--------------------------:|------------------:|----------------:|-----------------:|
| `50` satellites | `3.01 ms` | `0.60 ms` | **`4.98x`** |
| `100` satellites | `12.64 ms` | `2.27 ms` | **`5.58x`** |
| `200` satellites | `51.55 ms` | `8.95 ms` | **`5.76x`** |
| `400` satellites | `207.92 ms` | `35.41 ms` | **`5.87x`** |

---

## Dual Interactive Consoles

### 1. Mission Control (`server/` FastAPI + `web/` Next.js App Router)

Interactive real-time globe (`cobe` WebGL + automatic 2D orthographic Canvas fallback), per-flow UT → Satellite → GS multi-hop inspection, RF link-budget breakdown, timeline playback (`1×`–`60×`), CSV/manifest export, and **Live Satellite GP Data Mode**.

```bash
# Terminal 1 — FastAPI backend (0.0.0.0 binds localhost + LAN)
pip install -r server/requirements.txt
PYTHONPATH=. uvicorn server.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 2 — Next.js frontend
cd web && npm install && npm run dev
```

Open `http://localhost:3000` (or `/demo` for the standalone globe component).

- **Same-origin API proxy ([`web/next.config.ts`](web/next.config.ts)):** Browser requests use relative `/api/...` paths rewritten server-side to `BACKEND_URL` (default `http://127.0.0.1:8000`).
- **Live GP Data Sources ([`gp_sources.py`](gp_sources.py)):**
  - *Primary:* CelesTrak OMM JSON (`FORMAT=json`, configurable `SAT_GROUP`, default `starlink`, 2-hour disk cache in `outputs/gp_cache/`).
  - *Fallback:* Space-Track.org `gp` class via cookie authentication (`SPACETRACK_USER`, `SPACETRACK_PASS` env vars only; 1-hour per-class cache).
  - *Resilience:* Exponential backoff on HTTP `403`/`429`/`5xx`, explicit UI error banners (never silent synthetic fallback), `72h` element-age warnings, selectable `Data epoch` vs `Now (UTC)` start time, and Offline Mock Mode when the backend is stopped.

### 2. Streamlit Research Console (`gui/`)

Six-tab workspace covering **Scenario Editor**, **3D Earth Globe**, **Metrics**, **Protocol Comparison**, **Run History**, and **1,000+ Satellite Live CelesTrak Catalog** with snapshot freezing to deterministic YAML.

```bash
pip install -r requirements.txt
streamlit run gui/app.py
```

<div align="center">
<table>
  <tr>
    <td align="center" width="33%">
      <img src="docs/gui_after_pass3/globe-example-1280.png" alt="3D Orbital Network Globe" width="100%" /><br />
      <sub><b>3D Network Globe</b><br/>Time-scrubbed ISLs &amp; ground links</sub>
    </td>
    <td align="center" width="33%">
      <img src="docs/gui_after_pass3/live-1000.png" alt="Live 1000-Satellite CelesTrak Catalog" width="100%" /><br />
      <sub><b>Live CelesTrak Catalog (~1,000 sats)</b><br/>Vectorized SGP4 + connected mesh</sub>
    </td>
    <td align="center" width="33%">
      <img src="docs/gui_after_pass3/1440/post-run-compare.png" alt="Multi-Protocol Comparison Charts" width="100%" /><br />
      <sub><b>Same-Seed Protocol Compare</b><br/>Latency, delivery &amp; control radar</sub>
    </td>
  </tr>
</table>
</div>

---

## Live Ephemeris & Coordinate Frames

- **Supported Formats:** 3-line / 2-line TLEs (`.tle`), OMM CSV ([`scripts/fetch_tles.py`](scripts/fetch_tles.py) → `orbit.load_omm_csv`), and OMM JSON ([`gp_sources.py`](gp_sources.py) / [`satcom/catalog.py`](satcom/catalog.py) → `orbit.load_omm_json`), keyed by canonical NORAD ID (including temporary/Alpha-5 IDs `> 99999`).
- **Sourced Offline Sample:** [`data/starlink_sample.tle`](data/starlink_sample.tle) contains 14 CelesTrak Starlink satellites from epoch `2026-11-09` (provenance in [`data/STARLINK_SAMPLE_PROVENANCE.md`](data/STARLINK_SAMPLE_PROVENANCE.md)).
- **TEME → ECEF / ITRS Frame Rotation:**
  - `orbit.teme_to_ecef` rotates SGP4 TEME vectors through Greenwich Mean Sidereal Time (`gmst_rad`) into Earth-fixed coordinates (`_teme_to_ecef_grid` vectorizes this across time steps).
  - Real-data mode in Mission Control (`proper_frame=True`) upgrades to Vallado (2006) / IAU TEME → ITRS (`orbit._teme_to_itrs_matrices`) via ERFA / Astropy (`auto_download=False` offline, with ERFA GMST82 fallback).

---

## Quick Start

```bash
# Install dependencies & verify full suite
pip install -r requirements.txt
pytest tests -q

# Run default 3-protocol scenario (predictive, olsr, aodv)
PYTHONPATH=. python run_example.py
```

### Python API & Multi-Seed Experiments

```python
from engine import run_scenario

metrics = run_scenario("scenarios/example.yaml", output_dir="outputs")
print(metrics.summary_dict())
```

```bash
# Fair multi-seed comparison with confidence intervals
PYTHONPATH=. python -m experiments.runner \
  --scenario scenarios/example.yaml \
  --protocols oracle,predictive,practical_predictive,aodv,olsr \
  --seeds 42,43,44 \
  --out outputs/exp1

# Full-scale synthetic Walker sweep
PYTHONPATH=. python -m experiments.scale_profile --sizes 50,100,200
```

---

## Tests

```bash
pytest tests -q
```

- **Coverage (`183` tests):** SGP4 / GMST / TEME→ITRS & LOS geometry, discrete-event priority & propagation/serialization timing, strict `sent == delivered + dropped + residual` conservation, queue/TTL/Bernoulli drop accounting, AODV intermediate RREP / precursor / RERR, OLSR hold-time expiry & deterministic MPR selection, spatial-hash equivalence, FastAPI endpoints/WebSocket serializer, live CelesTrak/Space-Track caching & backoff (`tests/test_real_satellite_data.py`), and Streamlit responsive + Playwright visual/axe accessibility checks (`tests/gui/`).
- **CI Workflow:** Ready in [`.github/workflows/ci.yml`](.github/workflows/ci.yml); Playwright browser checks automatically skip on headless runners lacking Google Chrome.

---

## Documentation

| Document | Topic |
|----------|-------|
| [`docs/AUDIT.md`](docs/AUDIT.md) | Repository audit & chronological engineering log |
| [`docs/ENGINE.md`](docs/ENGINE.md) | Discrete-event execution semantics & delay model |
| [`docs/PHASE0.md`](docs/PHASE0.md) – [`docs/PHASE7.md`](docs/PHASE7.md) | Correctness, performance, spatial indexing, link fidelity, goodput & sensitivity studies |
| [`docs/GUI_INTEGRATION_NOTES.md`](docs/GUI_INTEGRATION_NOTES.md) | Scenario config schema & read-only observer boundary |

---

## License

Released under the [MIT License](LICENSE).
