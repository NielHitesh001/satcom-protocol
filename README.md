# SATCOM Protocol Simulator

Discrete-event simulator and dual interactive consoles for **ad hoc multi-hop routing over LEO satellite constellations**, driven by SGP4 orbital propagation over TLE and OMM (CSV / JSON) ephemerides.

**Research & educational simulator — not flight software.** Routing protocols are simplified relative to full RFCs (`RFC 3561`, `RFC 3626`), link contention omits full RF/MAC framing, and results report those simplifications explicitly.

---

## Quick start

```bash
pip install -r requirements.txt
pytest tests -q
PYTHONPATH=. python run_example.py
```

Run a scenario from Python:

```python
from engine import run_scenario

metrics = run_scenario("scenarios/example.yaml", output_dir="outputs")
print(metrics.summary_dict())
```

Multi-seed comparison matrix with stochastic arrivals, workload fingerprinting, and confidence intervals:

```bash
PYTHONPATH=. python -m experiments.runner \
  --scenario scenarios/example.yaml \
  --protocols oracle,predictive,practical_predictive,aodv,olsr \
  --seeds 42,43,44 \
  --out outputs/exp1
```

Large-constellation scale profiling (`100`–`500+` satellites) and spatial-index benchmarks:

```bash
PYTHONPATH=. python -m experiments.scale_profile --sizes 50,100,200
PYTHONPATH=. python scripts/bench_topology.py
```

---

## Interactive GUIs

### 1. Mission Control (`server/` FastAPI + `web/` Next.js App Router)

Real-time WebGL globe (`cobe` with automated 2D orthographic Canvas fallback), UT → Satellite → GS multi-hop inspection, protocol telemetry, timeline scrubbing, CSV/manifest export, and **live GP OMM JSON satellite mode** (CelesTrak + Space-Track fallback):

```bash
# Terminal 1 — FastAPI backend
pip install -r server/requirements.txt
PYTHONPATH=. uvicorn server.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 2 — Next.js frontend
cd web
npm install
npm run dev
```

Open `http://localhost:3000` (or `/demo` for the standalone globe demo).

- **Same-origin API proxy (`web/next.config.ts`)**: Browser API calls use relative `/api/...` paths rewritten server-side to `BACKEND_URL` (default `http://127.0.0.1:8000`).
- **Real Satellite GP Data Mode (`gp_sources.py`)**:
  - Primary: CelesTrak OMM JSON (`FORMAT=json`, configurable `SAT_GROUP`, default `starlink`, 2-hour disk cache in `outputs/gp_cache/`).
  - Fallback: Space-Track.org `gp` class via cookie authentication (`SPACETRACK_USER`, `SPACETRACK_PASS` env vars only; 1-hour per-class cache).
  - Exponential backoff on `403`, `429`, and `5xx`; explicit error banners with no silent synthetic fallback.
  - Selectable simulation epoch (`start_time_utc: "epoch" | "now"`), catalog IDs `> 99999`, and `72h` element-age warnings.
- **Offline Mock Mode**: Available automatically when the Python backend is not running.

### 2. Streamlit Research Console (`gui/`)

Scenario YAML round-tripping, multi-protocol same-seed comparison, Plotly 3D Earth globe (`Starlink`, `oneweb`, `iridium-NEXT`, `planet`, `gps-ops`, `stations`, `active` live catalog browser with snapshot freezing), and manifest-backed Run History:

```bash
pip install -r requirements.txt
streamlit run gui/app.py
```

---

## Live Ephemeris & Coordinate Frames (`orbit.py`, `scripts/fetch_tles.py`, `gp_sources.py`)

- **Formats supported**: 3-line / 2-line TLEs (`.tle`), OMM CSV (`scripts/fetch_tles.py` -> `orbit.load_omm_csv`), and OMM JSON (`gp_sources.py` / `satcom/catalog.py` -> `orbit.load_omm_json`), keyed by canonical NORAD catalog ID (including `> 99999` temporary/Alpha-5 IDs).
- **Sourced offline sample**: [data/starlink_sample.tle](data/starlink_sample.tle) (14 CelesTrak Starlink objects, epoch `2026-11-09`; see [data/STARLINK_SAMPLE_PROVENANCE.md](data/STARLINK_SAMPLE_PROVENANCE.md)).
- **TEME → ECEF / ITRS transformation**:
  - `orbit.teme_to_ecef` rotates SGP4 TEME coordinates through Greenwich Mean Sidereal Time (`gmst_rad`) into Earth-fixed coordinates (not raw TEME). Vectorized time-grid evaluation is used for fast multi-satellite propagation.
  - In Mission Control real-data mode (`proper_frame=True`), `orbit._teme_to_itrs_matrices` applies the higher-fidelity Vallado (2006) / IAU TEME → ITRS transformation via ERFA/Astropy (offline, `auto_download=False`, with an ERFA GMST82 fallback).

---

## Architecture

| Module | Role |
|--------|------|
| `engine.py` | Chronological `heapq` event engine (`topology`, `tx_done`, `tick`, `aodv_retry`, `inject`, `arrival`, `end`), strict `sent == delivered + dropped + residual` accounting |
| `orbit.py` | SGP4 propagation, TLE / OMM CSV / OMM JSON loaders, GMST & ITRS transforms, WGS-84 geodetic conversions |
| `links.py` | Line-of-sight, ground elevation mask, ISL degree caps, per-link capacity/loss overrides, 3-D spatial hash (`edge_index` lookup) |
| `traffic.py` | Deterministic & Poisson (`arrival_model: "poisson"`) workloads + SHA-256 workload fingerprinting for fair multi-protocol comparison |
| `routing/` | `oracle`, `predictive`, `practical_predictive`, `aodv`, `olsr`, and `control_sizes.py` |
| `metrics.py` | Delivery/drop/residual ratios, p50/p95/p99 latency & mean + 95% CIs (`None` when empty, never `0.0`), hop/goodput/control accounting |
| `gp_sources.py` | CelesTrak GP JSON & Space-Track cookie-session client with disk TTL caches and exponential backoff |
| `server/` & `web/` | FastAPI + WebSocket simulation runner & Next.js/Tailwind/WebGL Mission Control dashboard |
| `gui/` & `satcom/` | Streamlit workspace and live OMM catalog viewer |

---

## Routing Protocols

| Protocol | Type | Key Behaviour |
|----------|------|---------------|
| `oracle` (`predictive_oracle`) | Future-informed benchmark | Earliest-arrival path planning over future topology snapshots (propagation + serialization + link teardown deadlines); **benchmark only** |
| `predictive` (`instantaneous_shortest_path`) | Idealized zero-cost baseline | Instantaneous shortest path on current snapshot, zero control overhead; **benchmark only** |
| `practical_predictive` | Practical deployable | Current topology + range-rate link residual-lifetime weighting; periodic recomputation control cost |
| `aodv` | Practical reactive | On-demand RREQ/RREP, intermediate RREP, sequence-numbered routes, precursor tracking, RERR, bounded DATA buffer |
| `olsr` | Practical proactive | HELLO/TC flooding, deterministic greedy MPR selection, `hold_time_s` neighbor/topology expiry, bounded `seen_tc` |

---

## Repository Milestones & Documentation

- **Phases 0–4 (`docs/AUDIT.md`, `docs/ENGINE.md`, `docs/PHASE2.md`–`docs/PHASE7.md`)**:
  - Chronological discrete-event engine, real propagation + serialization timing, strict packet conservation (`sent == delivered + dropped + residual`), control-byte accounting, Spatial Hash O(1) edge indexing, link fidelity (per-link capacity/loss, ISL degree caps, transmitter concurrency), OMM live data, stochastic workloads + confidence intervals, and interactive GUIs.

---

## Tests

```bash
# Run full suite (core + codex + FastAPI backend + real GP data + Streamlit GUI)
pytest tests -q
```

GitHub Actions CI runs `pytest tests -q` on every push and pull request (see [.github/workflows/ci.yml](.github/workflows/ci.yml)). Playwright visual regression checks run automatically when Google Chrome is present and skip cleanly on headless CI runners without Chrome.

For Mission Control frontend verification:

```bash
cd web && npm run build
```

---

## License

Released under the [MIT License](LICENSE).
