"""Animated Plotly globe over recorded topology and presentation-only orbits."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from time import perf_counter

import numpy as np
import plotly.graph_objects as go
import streamlit as st
from PIL import Image

from gui.orbits import snapshot_at, snapshot_time_grid
from gui.theme import COLORS, protocol_color


def _line_trace(edges: list[tuple[str, str, float]], positions: dict[str, tuple[float, ...]], color: str, name: str, width: float = 1.5, opacity: float = 0.55, dash: str = "solid") -> go.Scatter3d:
    """Build one 3D line trace with None-separated segments."""
    xs: list[float | None] = []
    ys: list[float | None] = []
    zs: list[float | None] = []
    for a, b, _distance in edges:
        if a not in positions or b not in positions:
            continue
        xs.extend([positions[a][0], positions[b][0], None])
        ys.extend([positions[a][1], positions[b][1], None])
        zs.extend([positions[a][2], positions[b][2], None])
    return go.Scatter3d(x=xs, y=ys, z=zs, mode="lines", line={"color": color, "width": width, "dash": dash}, opacity=opacity, name=name, hoverinfo="name")


@lru_cache(maxsize=2)
def _surface_texture(appearance: str, width: int, height: int) -> tuple[np.ndarray, list[list[Any]]]:
    """Load and sample an offline NASA texture onto an equirectangular mesh."""
    asset_name = "earth_black_marble_2016.jpg" if appearance == "Night lights" else "earth_blue_marble.jpg"
    image = Image.open(Path(__file__).resolve().parents[1] / "assets" / asset_name).convert("RGB")
    image = image.resize((width, height), Image.Resampling.BILINEAR)
    quantized = image.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
    palette = (quantized.getpalette() or [])[:768]
    colorscale = []
    for index in range(256):
        r, g, b = palette[index * 3:index * 3 + 3]
        colorscale.append([index / 255, f"rgb({r},{g},{b})"])
    return np.asarray(quantized, dtype=np.uint8).T, colorscale


@st.cache_resource(show_spinner=False)
def _earth_traces(appearance: str = "Day") -> list[go.BaseTraceType]:
    """Create the local textured Earth, fallback sphere, atmosphere, and stars."""
    theta = np.linspace(0, 2 * np.pi, 144)
    phi = np.linspace(0, np.pi, 72)
    x = 6378.137 * np.outer(np.cos(theta), np.sin(phi))
    y = 6378.137 * np.outer(np.sin(theta), np.sin(phi))
    z = 6378.137 * np.outer(np.ones_like(theta), np.cos(phi))
    try:
        if appearance == "Plain":
            surfacecolor = np.tile(np.linspace(0, 1, len(phi)), (len(theta), 1))
            colorscale = [[0, "#071927"], [.4, "#10334A"], [1, "#285C70"]]
            cmin, cmax = 0.0, 1.0
        else:
            texture, colorscale = _surface_texture(appearance, len(theta), len(phi))
            surfacecolor = texture
            cmin, cmax = 0, 255
    except (OSError, ValueError):
        surfacecolor = np.tile(np.linspace(0, 1, len(phi)), (len(theta), 1))
        colorscale = [[0, "#071927"], [.4, "#10334A"], [1, "#285C70"]]
        cmin, cmax = 0.0, 1.0
    earth = go.Surface(x=x, y=y, z=z, surfacecolor=surfacecolor, cmin=cmin, cmax=cmax, colorscale=colorscale, opacity=.99, showscale=False, name=f"Earth · {appearance}", hoverinfo="skip", lighting={"ambient": .72, "diffuse": .42, "specular": .12, "roughness": .95}, lightposition={"x": 10000, "y": 8000, "z": 12000})
    atmosphere = go.Surface(x=x * 1.025, y=y * 1.025, z=z * 1.025, colorscale=[[0, "#22D3EE"], [1, "#22D3EE"]], opacity=.055, showscale=False, hoverinfo="skip", name="Atmosphere")
    rng = np.random.default_rng(2401)
    stars = rng.normal(size=(240, 3))
    stars /= np.linalg.norm(stars, axis=1)[:, None]
    stars *= rng.uniform(7400, 7900, size=(240, 1))
    starfield = go.Scatter3d(x=stars[:, 0], y=stars[:, 1], z=stars[:, 2], mode="markers", marker={"size": rng.choice([1, 1.5, 2], size=len(stars), p=[.72, .23, .05]), "color": "#B9D4E6", "opacity": .62}, name="Starfield", hoverinfo="skip", showlegend=False)
    return [earth, atmosphere, starfield]


def _route_marker(path: list[str], positions: dict[str, tuple[float, ...]], fraction: float) -> tuple[float, float, float] | None:
    """Place a packet marker by distance along the selected current route."""
    points = [np.asarray(positions[node], dtype=float) for node in path if node in positions]
    if len(points) < 2:
        return None
    lengths = [float(np.linalg.norm(b - a)) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    remaining = float(np.clip(fraction, 0, 1)) * total
    for index, (a, b, length) in enumerate(zip(points, points[1:], lengths)):
        if remaining <= length or index == len(lengths) - 1:
            marker = a + (b - a) * (remaining / length if length else 0.0)
            return (float(marker[0]), float(marker[1]), float(marker[2]))
        remaining -= length
    return (float(points[-1][0]), float(points[-1][1]), float(points[-1][2]))


def _path_traces(path: list[str], positions: dict[str, tuple[float, ...]], protocol: str, fraction: float, ghost: bool = False) -> tuple[go.Scatter3d, go.Scatter3d, go.Scatter3d]:
    """Return traversed, remaining, and packet traces for an ordered route."""
    edges = [(a, b, 0.0) for a, b in zip(path, path[1:]) if a in positions and b in positions]
    if ghost:
        empty = _line_trace([], positions, COLORS["bad"], "Route broken", 4, .9, "dash")
        broken = _line_trace(edges, positions, COLORS["bad"], "Last known route · dashed ghost", 3, .52, "dash")
        return empty, broken, go.Scatter3d(x=[], y=[], z=[], mode="markers", name="No route at this step", hovertemplate="Route broken<extra></extra>")
    normalized = float(np.clip(fraction, 0, 1))
    passed = int(normalized * len(edges))
    passed_edges = edges[:passed]
    remaining_edges = edges[passed:]
    lit = _line_trace(passed_edges, positions, protocol_color(protocol), "Route segments traversed", 5, .98)
    dim = _line_trace(remaining_edges, positions, "#52647A", "Route segments remaining", 3, .62)
    point = _route_marker(path, positions, normalized)
    marker = go.Scatter3d(x=[point[0]] if point else [], y=[point[1]] if point else [], z=[point[2]] if point else [], mode="markers", marker={"size": 7, "color": protocol_color(protocol), "symbol": "diamond", "line": {"color": "#FFFFFF", "width": 1}}, name="Packet direction", hovertemplate="Packet moving along selected route<extra></extra>")
    return lit, dim, marker


def _sanitize_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Drop non-finite and decayed satellite positions from presentation data."""
    state = dict(snapshot)
    ground = set(snapshot.get("ground_sites", []))
    raw_positions = snapshot.get("positions", {})
    valid: dict[str, tuple[float, ...]] = {}
    skipped = 0
    for name, raw in raw_positions.items():
        point = np.asarray(raw, dtype=float)
        good = point.shape == (3,) and bool(np.all(np.isfinite(point)))
        if good and name not in ground:
            good = float(np.linalg.norm(point)) > WGS84_RADIUS_KM
        if good:
            valid[name] = tuple(float(value) for value in point)
        elif name not in ground:
            skipped += 1
    state["positions"] = valid
    state["skipped_satellites"] = skipped
    return state


WGS84_RADIUS_KM = 6378.137


def _frame_traces(
    snapshot: dict[str, Any], selected_flow: str, protocol: str, color_mode: str,
    show_links: bool, show_ground: bool, show_labels: bool, trails: list[dict[str, Any]],
    packet_fraction: float = 0.0, ghost_path: list[str] | None = None,
) -> list[go.BaseTraceType]:
    """Create dynamic traces for a sampled topology and interpolated position."""
    positions = snapshot["positions"]
    ground = set(snapshot.get("ground_sites", []))
    sats = {name: pos for name, pos in positions.items() if name not in ground}
    sites = {name: pos for name, pos in positions.items() if name in ground}
    edges = snapshot["links"]
    actual_ground_edges = snapshot["ground_links"]
    ground_edges = actual_ground_edges if show_ground else []
    sat_edges = [edge for edge in edges if edge not in actual_ground_edges] if show_links else []
    route_nodes = snapshot.get("route_paths", {}).get(selected_flow, []) if selected_flow != "All flows" else []
    route_edges = {frozenset((a, b)) for a, b in zip(route_nodes, route_nodes[1:])}
    protocol = protocol.lower()
    if color_mode == "Traffic route" and route_edges:
        main_edges = [edge for edge in sat_edges if frozenset(edge[:2]) not in route_edges]
        traces: list[go.BaseTraceType] = [
            _line_trace(main_edges, positions, "#52647A", "Other ISLs", 1.2, .28),
            _line_trace([edge for edge in sat_edges if frozenset(edge[:2]) in route_edges], positions, protocol_color(protocol), "Route links", 2, .64),
            _line_trace([], positions, protocol_color(protocol), "Range view"),
        ]
    else:
        traces = [
            _line_trace([e for e in sat_edges if e[2] < 2000], positions, COLORS["accent"], "ISL · < 2,000 km", 1.5, .55),
            _line_trace([e for e in sat_edges if 2000 <= e[2] < 4000], positions, COLORS["olsr"], "ISL · 2,000–4,000 km", 1.5, .55),
            _line_trace([e for e in sat_edges if e[2] >= 4000], positions, COLORS["warning"], "ISL · ≥ 4,000 km", 1.5, .55),
        ]
    if trails:
        trail_positions: dict[str, list[tuple[float, ...]]] = {}
        for old in trails:
            for node, point in old["positions"].items():
                if node not in old.get("ground_sites", []):
                    trail_positions.setdefault(node, []).append(point)
        tx: list[float | None] = []
        ty: list[float | None] = []
        tz: list[float | None] = []
        for points in trail_positions.values():
            tx.extend([point[0] for point in points] + [None])
            ty.extend([point[1] for point in points] + [None])
            tz.extend([point[2] for point in points] + [None])
        traces.append(go.Scatter3d(x=tx, y=ty, z=tz, mode="lines", line={"color": COLORS["muted"], "width": 1}, opacity=.3, name="Orbit trails", hoverinfo="skip"))
    else:
        traces.append(_line_trace([], positions, COLORS["muted"], "Orbit trails"))

    degrees = {node: 0 for node in sats}
    for a, b, _ in sat_edges:
        if a in degrees:
            degrees[a] += 1
        if b in degrees:
            degrees[b] += 1
    sat_text = []
    state = snapshot.get("routing_state", {})
    for name, pos in sats.items():
        route_info = state.get(name, {})
        sat_text.append(f"{name}<br>Altitude: {max(0.0, float(np.linalg.norm(pos)) - 6371.0):,.0f} km<br>Neighbors: {degrees[name]}<br>Routing entries: {route_info.get('entries', '—')}<br>Routing state: {route_info.get('bytes', '—'):,} B" if isinstance(route_info.get("bytes"), int) else f"{name}<br>Altitude: {max(0.0, float(np.linalg.norm(pos)) - 6371.0):,.0f} km<br>Neighbors: {degrees[name]}<br>Routing entries: {route_info.get('entries', '—')}<br>Routing state: —")
    sat_markers = go.Scatter3d(x=[p[0] for p in sats.values()], y=[p[1] for p in sats.values()], z=[p[2] for p in sats.values()], mode="markers+text" if show_labels else "markers", marker={"size": [3 + min(4, degrees[n] * .45) for n in sats], "color": protocol_color(protocol), "opacity": .95, "line": {"color": "#D8F8FF", "width": .7}}, customdata=list(sats), text=list(sats) if show_labels else None, textposition="top center", textfont={"size": 8, "color": COLORS["text"]}, hovertext=sat_text, hovertemplate="%{hovertext}<extra></extra>", name="Satellites")
    traversed, remaining, packet = _path_traces(route_nodes, positions, protocol, packet_fraction) if len(route_nodes) > 1 else _path_traces(ghost_path or [], positions, protocol, packet_fraction, ghost=True)
    if ghost_path and len(route_nodes) < 2:
        traversed, remaining, packet = _path_traces(ghost_path, positions, protocol, packet_fraction, ghost=True)
    traces.extend([
        _line_trace(ground_edges, positions, COLORS["good"], "Ground links", 2.2, .85),
        sat_markers,
        go.Scatter3d(x=[p[0] for p in sites.values()], y=[p[1] for p in sites.values()], z=[p[2] for p in sites.values()], mode="markers+text", marker={"size": 7, "color": COLORS["warning"], "symbol": "diamond"}, text=list(sites), textposition="top center", name="Ground sites"),
        traversed, remaining, packet,
    ])
    return traces


def _last_route(snapshots: list[dict[str, Any]], snapshot_index: int, flow_id: str) -> list[str]:
    for snapshot in reversed(snapshots[:snapshot_index]):
        route = snapshot.get("route_paths", {}).get(flow_id)
        if route:
            return list(route)
    return []


def _utc_label(start: str, offset_s: float) -> str:
    try:
        value = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(timezone.utc) + timedelta(seconds=offset_s)
        return value.strftime("%Y-%m-%d %H:%M:%S UTC")
    except (ValueError, TypeError):
        return f"t + {offset_s:g} s"


@st.cache_data(show_spinner=False, max_entries=16)
def build_globe_figure(
    snapshots: list[dict[str, Any]], protocol: str, selected_flow: str, color_mode: str,
    show_links: bool, show_ground: bool, show_labels: bool, show_trails: bool,
    earth_appearance: str, selected_time_index: int, reduced_motion: bool, start_utc: str, speed_multiplier: int,
) -> go.Figure:
    """Cache static earth/figure work and update small position-only frame traces."""
    times = snapshot_time_grid(snapshots, subdivisions=4)
    selected_time_index = max(0, min(selected_time_index, len(times) - 1))
    current_time = times[selected_time_index]
    current_snapshot, actual_index, fraction = snapshot_at(snapshots, current_time)
    current_snapshot = _sanitize_snapshot(current_snapshot)
    ghost = _last_route(snapshots, actual_index, selected_flow) if selected_flow != "All flows" and selected_flow not in current_snapshot.get("route_paths", {}) else []
    trails = snapshots[max(0, actual_index - 8):actual_index] if show_trails else []
    current_traces = _frame_traces(current_snapshot, selected_flow, protocol, color_mode, show_links, show_ground, show_labels, trails, fraction, ghost)
    fig = go.Figure(data=_earth_traces(earth_appearance) + current_traces)

    if not reduced_motion:
        frames = []
        for frame_index, frame_time in enumerate(times):
            frame_snapshot, frame_actual, frame_fraction = snapshot_at(snapshots, frame_time)
            frame_snapshot = _sanitize_snapshot(frame_snapshot)
            frame_ghost = _last_route(snapshots, frame_actual, selected_flow) if selected_flow != "All flows" and selected_flow not in frame_snapshot.get("route_paths", {}) else []
            frame_trails = snapshots[max(0, frame_actual - 8):frame_actual] if show_trails else []
            dynamic = _frame_traces(frame_snapshot, selected_flow, protocol, color_mode, show_links, show_ground, show_labels, frame_trails, frame_fraction, frame_ghost)
            frames.append(go.Frame(name=str(frame_index), data=dynamic, traces=list(range(3, 3 + len(dynamic))), layout={"title": f"{_utc_label(start_utc, frame_time)} · {len(frame_snapshot['links']):,} active links"}))
        fig.frames = frames

    title = f"{_utc_label(start_utc, current_time)} · {len(current_snapshot['links']):,} active links"
    if selected_flow != "All flows" and selected_flow not in current_snapshot.get("route_paths", {}):
        title += " · ROUTE BROKEN"
    frame_options = {"frame": {"duration": max(12, int(140 / max(1, speed_multiplier))), "redraw": True}, "fromcurrent": True, "transition": {"duration": 0}}
    fig.update_layout(
        title=title, height=680, margin={"l": 0, "r": 0, "t": 52, "b": 0},
        scene={"aspectmode": "cube", "xaxis": {"visible": False, "range": [-8000, 8000]}, "yaxis": {"visible": False, "range": [-8000, 8000]}, "zaxis": {"visible": False, "range": [-8000, 8000]}, "bgcolor": COLORS["background"], "camera": {"eye": {"x": 1.65, "y": 1.65, "z": .95}}},
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", hovermode="closest",
        uirevision="satcom-globe",
        updatemenus=[] if reduced_motion else [{"type": "buttons", "showactive": False, "x": .02, "y": 1.08, "buttons": [
            {"label": f"▶ Play · {speed_multiplier}×", "method": "animate", "args": [None, frame_options]},
            {"label": "Ⅱ Pause", "method": "animate", "args": [[None], {"frame": {"duration": 0, "redraw": False}, "mode": "immediate", "transition": {"duration": 0}}]},
        ]}],
    )
    return fig


def render_globe(run: dict[str, Any]) -> None:
    """Render the globe, interpolated scrubber, and current snapshot route controls."""
    snapshots = run.get("snapshots", [])
    st.markdown("## Network globe")
    if not snapshots:
        st.info("This run has no stored topology snapshots. Increase capture frequency and run again to view the globe.")
        return
    flow_ids = [row.get("flow_id", "") for row in run.get("config", {}).get("traffic", [])]
    flow_options = ["All flows"] + flow_ids
    site_names = list(snapshots[0].get("ground_sites", []))
    camera_options = ["Global", *[f"Over {site}" for site in site_names], "Follow route source"]
    c1, c2, c3, c4 = st.columns([1.2, 1.2, .8, 1], gap="small")
    flow_from_url = st.query_params.get("flow")
    if flow_from_url in flow_options:
        st.session_state.setdefault("globe_flow", flow_from_url)
    with c1:
        selected_flow = st.selectbox("Route overlay", flow_options, key="globe_flow")
    with c2:
        color_mode = st.selectbox("Link coloring", ["By range", "Traffic route"], key="globe_color")
    with c3:
        speed = st.selectbox("Playback speed", ["1×", "5×", "20×"], key="globe_speed")
    with c4:
        camera = st.selectbox("Camera", camera_options, key="globe_camera")
    c1, c2, c3 = st.columns([1.5, 1, 1], gap="small")
    display_times = snapshot_time_grid(snapshots, subdivisions=4)
    query_time = st.query_params.get("time")
    if query_time is not None and "globe_time" not in st.session_state:
        try:
            nearest = min(range(len(display_times)), key=lambda i: abs(display_times[i] - float(query_time)))
            st.session_state["globe_time"] = nearest
        except ValueError:
            pass
    with c1:
        index = int(st.slider("Time scrubber · interpolated positions", 0, len(display_times) - 1, 0, key="globe_time"))
        st.caption("Positions interpolated on a spherical arc. Links and routes update only at captured topology epochs.")
    with c2:
        show_links = st.toggle("Satellite links", value=True, key="globe_show_links")
        show_ground = st.toggle("Ground links", value=True, key="globe_show_ground")
    with c3:
        show_labels = st.toggle("Satellite labels", value=False, key="globe_show_labels")
        show_trails = st.toggle("Orbit trails", value=False, key="globe_show_trails")
        reduced_motion = st.toggle("Reduced motion", value=False, key="globe_reduced_motion", help="Use a static route arrow and disable Plotly playback.")
    earth_appearance = st.selectbox("Earth appearance", ["Day", "Night lights", "Plain"], key="globe_earth_appearance")

    appearance_asset = "earth_black_marble_2016.jpg" if earth_appearance == "Night lights" else "earth_blue_marble.jpg"
    texture_path = Path(__file__).resolve().parents[1] / "assets" / appearance_asset
    texture_fallback = False
    if earth_appearance != "Plain":
        try:
            with Image.open(texture_path) as texture_probe:
                texture_probe.verify()
        except (OSError, ValueError):
            texture_fallback = True
            st.warning("Earth texture unavailable; using the built-in shaded sphere fallback.")

    figure_placeholder = st.empty()
    with figure_placeholder.container():
        from gui.components.skeleton import render_skeleton
        render_skeleton("globe")
    build_started = perf_counter()
    with st.status("Building globe view…", expanded=False):
        fig = build_globe_figure(
            snapshots, str(run["summary"].get("protocol", "aodv")), str(selected_flow or "All flows"), color_mode,
            show_links, show_ground, show_labels, show_trails, earth_appearance,
            index, reduced_motion, run.get("config", {}).get("start_time_utc", ""), int(speed[:-1]),
        )
    build_ms = (perf_counter() - build_started) * 1000
    figure_bytes = len(fig.to_json().encode("utf-8"))
    figure_placeholder.empty()
    selected_time = display_times[index]
    camera_state, _, _ = snapshot_at(snapshots, selected_time)
    focus_node = camera.removeprefix("Over ") if camera.startswith("Over ") else None
    if camera == "Follow route source" and selected_flow != "All flows":
        flow_config: dict[str, Any] = next((flow for flow in run.get("config", {}).get("traffic", []) if flow.get("flow_id") == selected_flow), {})
        focus_node = flow_config.get("source")
    if focus_node in camera_state["positions"]:
        vector = np.asarray(camera_state["positions"][focus_node], dtype=float)
        vector /= max(float(np.linalg.norm(vector)), 1e-9)
        fig.update_layout(scene_camera={"eye": {"x": float(vector[0] * 1.8), "y": float(vector[1] * 1.8), "z": float(vector[2] * 1.8)}})
    current_state, _, _ = snapshot_at(snapshots, selected_time)
    current_state = _sanitize_snapshot(current_state)
    rendered_count = sum(name not in current_state.get("ground_sites", []) for name in current_state["positions"])
    skipped = int(current_state.get("skipped_satellites", 0))
    if skipped:
        st.warning(f"{skipped} satellites skipped (propagation error).")
    st.caption(f"Rendering {rendered_count:,} satellites / {sum(1 for edge in current_state.get("links", []) if edge[0] in current_state["positions"] and edge[1] in current_state["positions"]):,} links · {build_ms:.1f} ms · {figure_bytes:,} B figure JSON" + (" · shaded Earth fallback" if texture_fallback else ""))
    st.caption(f"Positions interpolated; topology updates every Δt {np.median(np.diff([float(s['time_s']) for s in snapshots])):g} s." if len(snapshots) > 1 else "Positions interpolated; topology updates at captured epochs.")
    st.markdown(f"<span class='satcom-mono satcom-muted'>{_utc_label(run.get('config', {}).get('start_time_utc', ''), selected_time)}</span>", unsafe_allow_html=True)
    st.query_params["time"] = f"{selected_time:g}"
    event = st.plotly_chart(fig, width="stretch", key="topology_globe", config={"displaylogo": False, "scrollZoom": True}, on_select="rerun", selection_mode="points")
    try:
        points = getattr(getattr(event, "selection", None), "points", [])
        if points:
            point = points[0]
            satellite = point.get("customdata")
            if satellite:
                st.query_params["satellite"] = str(satellite)
                st.query_params["page"] = "Metrics"
                st.session_state["workspace_page"] = "▦  Metrics"
                st.rerun()
    except (AttributeError, KeyError, TypeError):
        pass
