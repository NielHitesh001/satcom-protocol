"""Live, ad hoc constellation view backed by cached public GP snapshots."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
import plotly.graph_objects as go
import streamlit as st

from config import LinkParams, Scenario, dump_scenario, load_scenario
from gui.theme import COLORS
from gui.views.globe import _earth_traces, _line_trace
from orbit import WGS84_A, ground_site_ecef
from routing.practical_predictive import PracticalPredictiveProtocol
from satcom.catalog import CATALOG_DIR, GROUPS, build_live_topology, connected_components, fetch_group, load_catalog, propagate_vectorized, shortest_path

ROOT = Path(__file__).resolve().parents[2]
LIVE_GROUND_SITES = {
    "GS-BLR": (12.97, 77.59, 0.9),
    "GS-DEL": (28.61, 77.21, 0.22),
    "GS-MUM": (19.07, 72.87, 0.014),
}


@st.cache_resource(show_spinner=False, max_entries=8)
def _load_live_states(path: str, cap: int, altitude_low: float, altitude_high: float, inclination_low: float, inclination_high: float, name_pattern: str):
    return load_catalog(path, max_count=cap, altitude_km=(altitude_low, altitude_high), inclination_deg=(inclination_low, inclination_high), name_regex=name_pattern)


def _component_map(components: list[list[str]]) -> dict[str, int]:
    return {node: index for index, component in enumerate(components) for node in component}


def _live_figure(positions: dict[str, np.ndarray], snapshot, components: list[list[str]]) -> go.Figure:
    names = sorted(positions)
    sites_ecef = {name: ground_site_ecef(*coords) for name, coords in LIVE_GROUND_SITES.items()}
    component_id = _component_map(components)
    palette = ["#22D3EE", "#A78BFA", "#F59E0B", "#34D399", "#FB7185", "#60A5FA", "#F472B6", "#A3E635", "#F97316", "#2DD4BF"]
    edges = [(edge.u, edge.v, edge.distance_km) for edge in snapshot.edges]
    display_positions = {name: tuple(float(value) for value in point) for name, point in positions.items()}
    display_positions.update({name: tuple(float(value) for value in point) for name, point in sites_ecef.items()})
    fig = go.Figure(data=_earth_traces("Day") + [
        _line_trace(edges, display_positions, "#6B8298", "Active ISLs / ground links", 1.3, .45),
        go.Scatter3d(
            x=[float(positions[n][0]) for n in names], y=[float(positions[n][1]) for n in names], z=[float(positions[n][2]) for n in names],
            mode="markers", marker={"size": 4, "color": [palette[component_id.get(n, 0) % len(palette)] for n in names], "line": {"color": "#D8F8FF", "width": .5}},
            customdata=names, hovertemplate="%{customdata}<br>Altitude: %{text} km<extra></extra>",
            text=[f"{max(0.0, float(np.linalg.norm(positions[n])) - WGS84_A):,.1f}" for n in names], name="Live satellites",
        ),
        go.Scatter3d(
            x=[point[0] for point in sites_ecef.values()], y=[point[1] for point in sites_ecef.values()], z=[point[2] for point in sites_ecef.values()],
            mode="markers+text", marker={"size": 6, "color": "#F59E0B", "symbol": "diamond"}, text=list(sites_ecef), textposition="top center",
            name="Ground sites", hovertemplate="%{text}<extra>Ground site</extra>",
        ),
    ])
    fig.update_layout(
        height=680, margin={"l": 0, "r": 0, "t": 32, "b": 0}, title="Current ECEF positions · live catalog",
        scene={"aspectmode": "cube", "xaxis": {"visible": False, "range": [-8000, 8000]}, "yaxis": {"visible": False, "range": [-8000, 8000]}, "zaxis": {"visible": False, "range": [-8000, 8000]}, "bgcolor": COLORS["background"]},
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", uirevision="satcom-live", showlegend=False,
    )
    return fig


def _freeze_snapshot(group: str, path: Path, names: set[str], config: dict[str, Any]) -> Path:
    records = [row for row in json.loads(path.read_text(encoding="utf-8")) if row.get("OBJECT_NAME") in names]
    raw = json.dumps(records, indent=2).encode("utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshot_name = f"{group}_frozen_{stamp}.json"
    snapshot_path = CATALOG_DIR / snapshot_name
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_bytes(raw)
    manifest_path = CATALOG_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else []
    manifest.append({"group": group, "source_url": "local subset of " + path.name, "fetched_utc": datetime.now(timezone.utc).isoformat(), "count": len(records), "sha256": hashlib.sha256(raw).hexdigest(), "snapshot": snapshot_name})
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    scenario = dict(config)
    scenario.update({"name": f"live_frozen_{group}_{stamp}", "start_time_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "duration_s": 180.0, "time_step_s": 15.0, "tle_path": str(snapshot_path.relative_to(ROOT)), "tle_snapshot_id": snapshot_name, "max_sats": len(records), "sat_subset": sorted(names), "protocol": "aodv", "seed": 42, "traffic": []})
    checked = Scenario.from_dict(scenario)
    out = ROOT / "outputs" / "live_scenarios" / f"{checked.name}.yaml"
    dump_scenario(checked, out)
    return out


def _render_frame(group: str, path: str, cap: int, alt_low: float, alt_high: float, inc_low: float, inc_high: float, pattern: str, refresh_s: int) -> None:
    started = perf_counter()
    try:
        states = _load_live_states(path, cap, alt_low, alt_high, inc_low, inc_high, pattern)
        positions, failed = propagate_vectorized(states, datetime.now(timezone.utc))
        params = LinkParams(max_range_km=5000.0, min_elevation_deg=25.0)
        snapshot = build_live_topology(positions, params, LIVE_GROUND_SITES)
    except Exception as exc:
        st.error(f"Live catalog could not be propagated ({type(exc).__name__}). Check the selected local snapshot or fetch again.")
        return
    components = connected_components(snapshot)
    elapsed_ms = (perf_counter() - started) * 1000
    edges = len(snapshot.edges)
    largest = len(components[0]) if components else 0
    degrees = [len(snapshot.adj.get(node, ())) for node in snapshot.adj]
    isolated = sorted(node for node, neighbors in snapshot.adj.items() if not neighbors)
    ratio_time = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    c1, c2, c3, c4, c5 = st.columns(5, gap="small")
    c1.metric("LIVE UTC", ratio_time)
    c2.metric("Satellites", f"{len(positions):,}")
    c3.metric("Active links", f"{edges:,}")
    c4.metric("Components · largest", f"{len(components):,} · {largest:,}")
    c5.metric("Average degree", f"{float(np.mean(degrees)) if degrees else 0:.2f}")
    if failed:
        st.warning(f"{len(failed)} satellites skipped (propagation error).")
    snapshot_time = datetime.now(timezone.utc)
    epoch_ages = [(snapshot_time - state.epoch.replace(tzinfo=timezone.utc)).total_seconds() / 86400 for state in states]
    oldest_age = max(epoch_ages, default=0.0)
    if oldest_age > 3:
        st.warning(f"Selected elements are {oldest_age:.1f} days old; the preferred age is under 3 days.")
    if not positions:
        st.info("No catalog satellites passed the age and filter checks.")
        return
    top, bottom = st.columns([1.3, 1], gap="large")
    with top:
        fig = _live_figure(positions, snapshot, components)
        payload_bytes = len(fig.to_json().encode("utf-8"))
        st.plotly_chart(fig, width="stretch", key="live_constellation", config={"displaylogo": False, "scrollZoom": True})
        st.caption(f"Rendering {len(positions):,} satellites / {edges:,} links · {elapsed_ms:.1f} ms · {payload_bytes:,} B figure JSON · {refresh_s}s refresh")
    names = sorted(snapshot.adj)
    with bottom:
        st.markdown("### Current path what-if")
        source = st.selectbox("Source node", names, key="live_path_source")
        target_options = [name for name in names if name != source]
        if target_options:
            target = st.selectbox("Destination node", target_options, key="live_path_target")
            path_nodes = shortest_path(snapshot, source, target)
            practical = PracticalPredictiveProtocol(list(snapshot.adj), recompute_interval_s=refresh_s, max_range_km=params.max_range_km)
            practical.update_from_snapshot(snapshot, 0.0)
            routed = []
            node = source
            for _ in range(len(snapshot.adj)):
                routed.append(node)
                if node == target:
                    break
                hop = practical.next_hop(node, target, 0.0)
                if hop is None or hop not in snapshot.adj.get(node, set()):
                    routed = []
                    break
                node = hop
            st.caption("Read-only Practical Predictive estimate from current topology; simplified protocol model.")
            if routed and routed[-1] == target:
                st.code(" → ".join(routed))
            elif path_nodes:
                st.info("Connected by current shortest path; no Practical Predictive next-hop estimate is available.")
                st.code(" → ".join(path_nodes))
            else:
                st.warning("No current path between these nodes.")
        st.markdown("**Isolated nodes**")
        st.caption(", ".join(isolated[:30]) if isolated else "None")
        if len(isolated) > 30:
            st.caption(f"…and {len(isolated) - 30} more")
    if st.button("Freeze → Simulate", type="primary", help="Save these exact OMM records and open them in Scenario"):
        try:
            scenario_path = _freeze_snapshot(group, Path(path), set(positions), load_scenario(ROOT / "scenarios" / "example.yaml").to_dict())
            st.session_state["prefilled_scenario_path"] = str(scenario_path)
            st.session_state["workspace_page"] = "◈  Scenario"
            st.toast(f"Frozen catalog saved: {scenario_path.name}", icon="✅")
            st.rerun(scope="app")
        except Exception as exc:
            st.error(f"Could not freeze this snapshot ({type(exc).__name__}).")


def render_live() -> None:
    """Render catalog controls and a timer-refreshed live topology fragment."""
    st.markdown("## Live satellite catalog")
    st.caption("Live mode uses cached CelesTrak GP elements, separate from deterministic scenario runs. GP updates are fetched at most every two hours.")
    c1, c2, c3 = st.columns([1, 1, 1], gap="medium")
    with c1:
        group = st.selectbox("CelesTrak group", GROUPS, key="live_group")
        fetch = st.button("Fetch / load latest group", type="primary")
    with c2:
        cap = int(st.slider("Satellite cap", min_value=100, max_value=50000, value=500, step=50, help="A warning appears above 1,000 selected satellites. Increase to include a full group."))
        refresh_s = int(st.selectbox("Refresh interval", [1, 2, 5, 10], index=0, format_func=lambda value: f"{value} s"))
    with c3:
        alt_low, alt_high = st.slider("Perigee altitude band · km", 0, 60000, (0, 60000), step=50)
        inc_low, inc_high = st.slider("Inclination band · °", 0, 180, (0, 180))
    pattern = st.text_input("Satellite name regex", ".*", help="Case-insensitive filter applied to OMM OBJECT_NAME.")
    if cap > 1000:
        st.warning("Large live catalog: propagation and rendering can take several seconds per tick.")
    if fetch:
        try:
            snapshot_path = fetch_group(group)
            st.session_state["live_catalog_path"] = str(snapshot_path)
            st.toast(f"Loaded {snapshot_path.name}", icon="✅")
        except Exception as exc:
            st.error(f"Catalog fetch failed ({type(exc).__name__}); fetch again after network recovery or use an existing local snapshot.")
    path = st.session_state.get("live_catalog_path")
    if not path:
        existing = sorted(CATALOG_DIR.glob(f"{group}_*.json"), reverse=True)
        if existing:
            path = str(existing[0])
            st.session_state["live_catalog_path"] = path
    if not path:
        st.info("Load a group to begin. If CelesTrak is offline, an existing local snapshot is used automatically.")
        return
    if cap > 1000:
        st.warning("1,000+ satellites selected: live rendering may exceed the one-second refresh interval.")
    fragment = st.fragment(run_every=refresh_s)(_render_frame)
    fragment(group, path, cap, float(alt_low), float(alt_high), float(inc_low), float(inc_high), pattern, refresh_s)
