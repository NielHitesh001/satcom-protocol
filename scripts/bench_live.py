"""Measure current cached real GP catalog propagation, topology, and figure build."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from time import perf_counter

from config import LinkParams
from gui.views.live import LIVE_GROUND_SITES, _live_figure
from satcom.catalog import build_live_topology, connected_components, fetch_group, load_catalog, propagate_vectorized


def main() -> None:
    path = fetch_group("starlink")
    report = {"snapshot": path.name, "snapshot_bytes": path.stat().st_size, "benchmarks": []}
    for count in (100, 500, 1000, 3000):
        states = load_catalog(path, max_count=count)
        t0 = perf_counter()
        positions, failed = propagate_vectorized(states, datetime.now(timezone.utc))
        propagation_ms = (perf_counter() - t0) * 1000
        t0 = perf_counter()
        topology = build_live_topology(positions, LinkParams(max_range_km=5000.0, min_elevation_deg=25.0), LIVE_GROUND_SITES)
        topology_ms = (perf_counter() - t0) * 1000
        t0 = perf_counter()
        figure = _live_figure(positions, topology, connected_components(topology))
        figure_json = figure.to_json()
        figure_ms = (perf_counter() - t0) * 1000
        report["benchmarks"].append({
            "requested": count, "propagated": len(positions), "skipped": len(failed), "links": len(topology.edges),
            "propagation_ms": round(propagation_ms, 1), "link_build_ms": round(topology_ms, 1),
            "figure_build_and_json_ms": round(figure_ms, 1), "figure_json_bytes": len(figure_json.encode("utf-8")),
        })
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
