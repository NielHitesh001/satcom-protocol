# Phase 0 — Baseline

**Date:** 2026-12-16  
**Host:** macOS arm64 (`macOS-27.2.1-arm64-arm-64bit-Mach-O`), Python 3.13.9, 10 CPUs  
**Base commit:** `27177be` (`main`)  
**GUI WIP snapshot:** `gui/local-wip` (`ac4e6e0`, pushed separately)  
**Tests:** 92 passed (`90` baseline + `2` new tests in `tests/test_bench_protocols.py`)

---

## 1. Example Scenario Summaries (`scenarios/example.yaml`)

Saved artefacts under `outputs/phase0_baseline/`:
- `example_summaries.json`
- `example_small_<protocol>_42_manifest.json`
- `example_small_<protocol>_42_flows.csv`

> **Note:** `predictive` is a zero-control benchmark (simplified instantaneous shortest-path schedule), not a deployable routing protocol. All protocols are simplified research models.

| Protocol | Role | Sent | Delivered | Dropped | Residual | Delivery Ratio | Mean Latency (s) | p95 Latency (s) | Mean Hops | `control_sent` | `control_airtime_tx` | `control_bytes_sent` | `control_airtime_bytes` | Peak State (B) | Events |
|----------|------|-----:|----------:|--------:|---------:|---------------:|-----------------:|----------------:|----------:|---------------:|---------------------:|---------------------:|------------------------:|---------------:|-------:|
| `predictive` | benchmark only | 39 | 39 | 0 | 0 | 1.000 | 0.0595 | 0.0781 | 5.46 | 0 | 0 | 0 | 0 | 4,608 | 479 |
| `practical_predictive` | candidate | 39 | 39 | 0 | 0 | 1.000 | 0.0595 | 0.0781 | 5.46 | 261 | 0 | 0 | 0 | 7,344 | 479 |
| `aodv` | candidate | 39 | 39 | 0 | 0 | 1.000 | 0.0693 | 0.1509 | 5.46 | 179 | 230 | 11,456 | 14,720 | 6,048 | 714 |
| `olsr` | candidate | 39 | 38 | 1 | 0 | 0.974 | 0.0590 | 0.0781 | 5.42 | 15,016 | 17,405 | 878,032 | 1,035,296 | 15,072 | 19,400 |

Packet conservation (`sent == delivered + dropped + residual`) holds on all four runs (`39 == 39 + 0 + 0` and `39 == 38 + 1 + 0`).

---

## 2. Synthetic Walker Protocol Benchmark (`scripts/bench_protocols.py`)

Command:
```bash
PYTHONPATH=. python scripts/bench_protocols.py --out outputs/phase0_baseline
```

Settings: synthetic Walker constellation (`n_planes = 10`, altitude 550 km, inclination 53°), `duration_s = 30.0`, `time_step_s = 10.0`, `max_range_km = 5000.0`, `rate_pps = 0.5`, `seed = 42`, per-case subprocess timeout `60.0 s`. Saved in `outputs/phase0_baseline/bench_protocols.json` and `outputs/phase0_baseline/bench_protocols.csv`.

| Protocol | Role | N | Status | Wall Time (s) | Delivery Ratio | Sent | `control_sent` | Events | Conservation |
|----------|------|--:|--------|--------------:|---------------:|-----:|---------------:|-------:|--------------|
| `predictive` | benchmark only | 50 | ok | 0.012 | 1.000 | 13 | 0 | 70 | ok |
| `practical_predictive` | candidate | 50 | ok | 0.218 | 1.000 | 13 | 357 | 70 | ok |
| `aodv` | candidate | 50 | ok | 0.019 | 1.000 | 13 | 678 | 769 | ok |
| `olsr` | candidate | 50 | ok | 3.674 | 1.000 | 13 | 37,550 | 43,947 | ok |
| `predictive` | benchmark only | 100 | ok | 0.048 | 1.000 | 13 | 0 | 78 | ok |
| `practical_predictive` | candidate | 100 | ok | 5.531 | 1.000 | 13 | 1,049 | 78 | ok |
| `aodv` | candidate | 100 | ok | 0.124 | 1.000 | 13 | 3,870 | 3,968 | ok |
| `olsr` | candidate | 100 | timeout | >60.0 (60.006) | — | — | — | — | — |
| `predictive` | benchmark only | 200 | ok | 0.246 | 1.000 | 13 | 0 | 70 | ok |
| `practical_predictive` | candidate | 200 | timeout | >60.0 (60.005) | — | — | — | — | — |
| `aodv` | candidate | 200 | ok | 2.250 | 1.000 | 13 | 42,046 | 41,415 | ok |
| `olsr` | candidate | 200 | timeout | >60.0 (60.007) | — | — | — | — | — |

---

## 3. Baseline Observations & Open Issues for Phases 1–2

1. **Control accounting mismatch (Phase 1):** `control_sent` / `control_bytes_sent` diverge from `control_airtime_tx` / `control_airtime_bytes` (`179` vs `230` for AODV; `15,016` vs `17,405` for OLSR on `example.yaml`).
2. **Performance bottlenecks (Phase 2):**
   - `olsr` at `N=50` takes `3.674 s` (target `< 2 s`) and times out at `60 s` for `N=100` and `N=200` due to per-message routing table recomputation and per-event `_record_protocol_metrics` polling.
   - `practical_predictive` at `N=200` times out at `60 s` (target `< 5 s`) due to full all-pairs recomputation inside every `on_link_change` call.
   - `aodv` at `N=200` takes `2.250 s` (target `< 2 s`) due to per-event state-size sampling across all 200 nodes.
3. **Test hygiene (Phase 3):** `tests/test_phase4_constellation.py` currently writes `data/_eq80.tle` and `data/_sc200.tle` into `data/` during pytest runs instead of `tmp_path`.
