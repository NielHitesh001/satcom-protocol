# Phase 3 — Performance & Scalability

## Spatial index for sat–sat topology

`links.compute_snapshot` builds candidate pairs with a 3-D hash grid:

- Cell size = `max_range_km`
- Each satellite is matched only against others in its cell and 26 neighbours
- **No false negatives** for Euclidean range ≤ max_range
- Auto-enabled when N > 20; override with `use_spatial_index=True/False`

Ground–sat links remain O(G · N) (G is small).

## Vectorized orbital time grid

`orbit.propagate_positions` precomputes Julian dates and GMST angles once
for the entire time grid (vectorized NumPy), then applies TEME→ECEF per
satellite. SGP4 itself remains sequential (library constraint).

## Benchmark (synthetic LEO positions, max_range=3000 km)

| N | Brute (ms) | Spatial (ms) | Speedup |
|--:|-----------:|-------------:|--------:|
| 20 | 1.4 | 0.5 | 2.6× |
| 50 | 8.3 | 1.8 | 4.7× |
| 100 | 36.9 | 5.2 | 7.1× |
| 200 | 144.8 | 20.6 | 7.0× |
| 400 | 578.8 | 86.9 | 6.7× |

Run: `PYTHONPATH=. python scripts/bench_topology.py`

## Correctness

`tests/test_spatial_links.py` asserts edge sets and distances are identical
between spatial and brute-force modes for N ∈ {25, 40, 80}.

## Remaining limits

- Propagation is still O(N · T) SGP4 calls (no native vector SGP4).
- Full Starlink (~7k sats) topology still benefits from further work
  (e.g. finer multi-level grids, sparse CSR adjacency).
- Event queue is heapq (O(log M)); priority-queue alternatives not yet profiled at scale.

---

## Phase 3 Live Satellite Data Pass (2026-12-17)

### Summary of Changes
1. **CelesTrak OMM CSV fetcher (`scripts/fetch_tles.py`):**
   - Requests `https://celestrak.org/NORAD/elements/gp.php?GROUP=<group>&FORMAT=csv` instead of `FORMAT=tle`, and adds `--group` (default `starlink`).
   - Caches downloads in a temporary directory (`<tempdir>/satcom_celestrak_cache`) for at least 2 hours (`CACHE_TTL_SECONDS = 7200`) with `.meta.json` sidecar timestamps.
   - Stops immediately on HTTP errors without retry loops.
2. **OMM CSV & NORAD ID Keying (`orbit.py`, `engine.py`):**
   - Added `load_omm_csv()` using `sgp4.omm.parse_csv` and `sgp4.omm.initialize`; `load_tles()` auto-detects OMM CSV files while keeping full support for 2-line and 3-line TLEs.
   - Satellites are keyed by canonical NORAD catalog ID (`str(norad_id)`) with `SatelliteState.name` retained as a display label.
   - Added `parse_norad_id()` and `canonical_norad_id()` accepting 1–5 digit, Alpha-5 (`A0000`–`Z9999`), and 6-digit (`100000`–`999999`) catalog IDs.
   - `Simulator` resolves configured flow endpoints by NORAD ID, Alpha-5 ID, or unambiguous satellite label (and rejects duplicate/ambiguous labels and ground-site collisions).
3. **Manifest Provenance, Staleness Warning, and Live UTC Default (`config.py`, `metrics.py`, `engine.py`):**
   - Run summaries/manifests now include `fetched_utc` (from sidecar `.meta.json` or TLE `# fetched_utc:` comments) and `element_epoch_utc` (oldest loaded element epoch).
   - Emits a `UserWarning` when any loaded element epoch is older than 7 days relative to simulation start.
   - Scenarios with `live: true` or `start_time_utc: "live"` / `"now"` default `start_time_utc` to the current UTC time.
4. **Temporary Directory Hygiene (`constellation.py`, `tests/test_phase4_constellation.py`):**
   - `constellation.load_profile()` writes synthetic Walker TLEs to `tempfile.TemporaryDirectory` instead of `data/`.
   - `tests/test_phase4_constellation.py` writes temporary TLEs to `tmp_path` instead of `data/_eq80.tle` / `data/_sc200.tle`.
5. **Offline Fixture Testing (`tests/test_phase3_live_data.py`, `tests/fixtures/celestrak_omm_sample.csv`):**
   - All 11 new tests use saved fixtures and monkeypatched `urllib.request.urlopen` with zero network access.

### Verification
- `PYTHONPATH=. pytest tests/ -q` → `137 passed` (90 baseline + 2 Phase 0 + 25 Phase 1 + 9 Phase 2 + 11 Phase 3).
- `scenarios/example.yaml` metrics (`predictive`, `practical_predictive`, `aodv`, `olsr`) and `N = 50` benchmark results remain identical to Phase 2, with `element_epoch_utc: "2026-01-01T00:00:00+00:00"` recorded in summaries and `sent == delivered + dropped + residual` preserved.
