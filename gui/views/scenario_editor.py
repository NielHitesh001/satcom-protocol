"""Mission configuration editor built from simulator dataclass definitions."""

from __future__ import annotations

from dataclasses import fields
import hashlib
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st
import yaml

from config import GroundSite, LinkParams, Scenario, SUPPORTED_PROTOCOLS, TrafficFlow, dump_scenario, load_scenario
from gui.theme import COLORS


ROOT = Path(__file__).resolve().parents[2]


def _records(values: list[dict[str, Any]], model: type) -> pd.DataFrame:
    """Create a table with columns derived from a config dataclass."""
    return pd.DataFrame(values, columns=[item.name for item in fields(model)])


def _field_help(name: str, unit: str | None = None) -> str:
    explanations = {
        "start_time_utc": "UTC epoch used to evaluate the TLE snapshot.",
        "duration_s": "Total simulated duration. This does not include wall-clock runtime.",
        "time_step_s": "Interval between topology snapshots; events still use the discrete-event queue.",
        "tle_path": "Local TLE file used by the existing propagation model.",
        "tle_snapshot_id": "Human-readable identifier recorded with this run.",
        "max_sats": "Upper bound on satellites loaded from the selected TLE file.",
        "sat_subset": "Optional comma-separated satellite IDs to include.",
        "max_range_km": "Maximum modeled inter-satellite link range.",
        "min_elevation_deg": "Minimum ground-site elevation angle for a ground link.",
        "capacity_mbps": "Modeled link bitrate used for serialization delay.",
        "loss_prob": "Independent per-transmission loss probability.",
        "queue_limit": "Maximum queued DATA packets per link.",
        "snapshot_every": "Keep every Nth topology snapshot to reduce GUI memory use.",
        "seed": "Seed for deterministic traffic generation and link loss.",
    }
    help_text = explanations.get(name, f"Scenario value for {name.replace('_', ' ')}.")
    return f"{help_text} Unit: {unit}." if unit else help_text


def _ground_preview(site_df: pd.DataFrame) -> None:
    sites = site_df.dropna(subset=["lat_deg", "lon_deg"])
    if sites.empty:
        st.caption("Add a site to preview its location.")
        return
    fig = px.scatter_geo(sites, lat="lat_deg", lon="lon_deg", text="name", color_discrete_sequence=[COLORS["accent"]])
    fig.update_traces(marker={"size": 10, "symbol": "diamond", "line": {"color": COLORS["background"], "width": 1}}, textposition="top center", hovertemplate="%{text}<br>%{lat:.2f}°, %{lon:.2f}°<extra></extra>")
    fig.update_geos(showland=True, landcolor="#152033", showocean=True, oceancolor="#0A1524", showcountries=True, countrycolor="#273548", showcoastlines=True, coastlinecolor="#3A5068", bgcolor="rgba(0,0,0,0)", projection_type="natural earth")
    fig.update_layout(height=240, margin={"l": 0, "r": 0, "t": 4, "b": 0}, showlegend=False)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False}, key="ground_site_preview")


def render_scenario_editor() -> tuple[dict[str, Any], str, int, bool, int]:
    """Render the grouped scenario editor and return config, mode, seed, run, stride."""
    scenario_paths = sorted((ROOT / "scenarios").glob("*.yaml")) + sorted((ROOT / "scenarios").glob("*.yml"))
    prefilled_path = Path(st.session_state.get("prefilled_scenario_path", ""))
    if prefilled_path.is_file() and prefilled_path not in scenario_paths:
        scenario_paths.append(prefilled_path)
    scenario_labels = [path.name for path in scenario_paths]
    if not scenario_labels:
        st.error("No scenario YAML files were found under scenarios/.")
        return {}, "aodv", 42, False, 1

    selector, upload_col = st.columns([1, 1], gap="large")
    with selector:
        default_index = scenario_labels.index(prefilled_path.name) if prefilled_path in scenario_paths else 0
        selected_label = st.selectbox("Load scenario", scenario_labels, index=default_index, help="Start from a checked-in or frozen live scenario YAML.")
    with upload_col:
        uploaded = st.file_uploader("Or load a YAML", type=("yaml", "yml"), help="Uploaded scenario values are validated before a run.")
    if prefilled_path.is_file() and selected_label == prefilled_path.name:
        st.session_state.pop("prefilled_scenario_path", None)
    editor_id = hashlib.sha256(uploaded.getvalue()).hexdigest()[:12] if uploaded else selected_label
    prefix = f"scenario_{editor_id}"
    try:
        base = Scenario.from_dict(yaml.safe_load(uploaded.getvalue()) or {}).to_dict() if uploaded else load_scenario(ROOT / "scenarios" / selected_label).to_dict()
    except Exception as exc:
        st.error(f"Could not load the selected scenario. Check the YAML structure and required fields. ({type(exc).__name__})")
        base = load_scenario(ROOT / "scenarios" / scenario_labels[0]).to_dict()

    with st.expander("Time and run identity", expanded=True):
        c1, c2, c3 = st.columns([1.4, 1, 1], gap="medium")
        with c1:
            name = st.text_input("Scenario name", str(base.get("name", "unnamed")), key=f"{prefix}_name", help="Used in saved output filenames.")
        with c2:
            seed = int(st.number_input("Seed", min_value=0, value=int(base.get("seed", 42)), step=1, key=f"{prefix}_seed", help=_field_help("seed")))
        with c3:
            snapshot_every = int(st.number_input("Capture every N steps", min_value=1, value=1, step=1, key=f"{prefix}_snapshot_every", help=_field_help("snapshot_every")))
        c1, c2, c3 = st.columns([1.4, 1, 1], gap="medium")
        with c1:
            start_utc = st.text_input("Start time (UTC)", str(base.get("start_time_utc", "")), key=f"{prefix}_start_time_utc", help=_field_help("start_time_utc"))
        with c2:
            duration_s = st.number_input("Duration · s", min_value=0.0, value=float(base.get("duration_s", 180.0)), step=10.0, key=f"{prefix}_duration_s", help=_field_help("duration_s", "s"))
        with c3:
            time_step_s = st.number_input("Topology step · s", min_value=0.01, value=float(base.get("time_step_s", 10.0)), step=1.0, key=f"{prefix}_time_step_s", help=_field_help("time_step_s", "s"))

    with st.expander("Constellation and TLE", expanded=True):
        tle_files = sorted((ROOT / "data").glob("*.tle"))
        tle_options = [str(p.relative_to(ROOT)) for p in tle_files]
        current_tle = str(base.get("tle_path", "data/starlink_sample.tle"))
        if current_tle not in tle_options:
            tle_options.append(current_tle)
        c1, c2, c3 = st.columns([1.5, 1, 1], gap="medium")
        with c1:
            tle_path = st.selectbox("TLE source", tle_options, index=tle_options.index(current_tle), key=f"{prefix}_tle_path", help=_field_help("tle_path"))
        with c2:
            tle_id = st.text_input("TLE snapshot ID", str(base.get("tle_snapshot_id", "unknown")), key=f"{prefix}_tle_snapshot_id", help=_field_help("tle_snapshot_id"))
        with c3:
            max_sats = int(st.number_input("Satellite limit", min_value=1, max_value=10000, value=int(base.get("max_sats", 50) or 50), step=1, key=f"{prefix}_max_sats", help=_field_help("max_sats")))
        sat_subset = base.get("sat_subset")
        subset_text = st.text_input("Satellite IDs (optional)", ", ".join(sat_subset or []), key=f"{prefix}_sat_subset", help=_field_help("sat_subset"))
        if max_sats > 200:
            st.warning("Runs above about 200 satellites can take noticeably longer.")

    with st.expander("Ground sites", expanded=True):
        left, right = st.columns([1.15, 1], gap="large", vertical_alignment="center")
        with left:
            site_df = st.data_editor(
                _records(base.get("ground_sites", []), GroundSite), num_rows="dynamic", width="stretch", key=f"{prefix}_ground_sites",
                column_config={
                    "name": st.column_config.TextColumn("Site", help="Short ground-site identifier."),
                    "lat_deg": st.column_config.NumberColumn("Latitude · °", min_value=-90, max_value=90, format="%.3f", help="Geodetic latitude."),
                    "lon_deg": st.column_config.NumberColumn("Longitude · °", min_value=-180, max_value=180, format="%.3f", help="Longitude."),
                    "alt_m": st.column_config.NumberColumn("Altitude · m", help="Site altitude above mean sea level."),
                },
            )
        with right:
            _ground_preview(site_df)

    with st.expander("Links", expanded=False):
        link_source = base.get("link", {})
        link_data: dict[str, Any] = {}
        link_units = {"max_range_km": "km", "min_elevation_deg": "°", "capacity_mbps": "Mbps"}
        cols = st.columns(3, gap="medium")
        editable_fields = [
            f for f in fields(LinkParams)
            if f.name in {"max_range_km", "min_elevation_deg", "capacity_mbps", "loss_prob", "queue_limit"}
            or link_source.get(f.name) is not None
        ]
        for index, field in enumerate(editable_fields):
            value = link_source.get(field.name, field.default)
            if value is None:
                continue
            label = field.name.replace("_", " ").title()
            help_text = _field_help(field.name, link_units.get(field.name))
            with cols[index % len(cols)]:
                if field.name == "loss_prob":
                    link_data[field.name] = st.slider("Packet loss probability", 0.0, 1.0, float(value), 0.01, key=f"{prefix}_link_{field.name}", help=help_text)
                elif field.name in {"queue_limit", "max_isl_degree", "max_transmitters_per_node"}:
                    link_data[field.name] = int(st.number_input(f"{label}{' · packets' if field.name == 'queue_limit' else ''}", min_value=0, value=int(value), step=1, key=f"{prefix}_link_{field.name}", help=help_text))
                else:
                    link_data[field.name] = st.number_input(f"{label}{' · ' + link_units[field.name] if field.name in link_units else ''}", min_value=0.0, value=float(value), step=100.0 if field.name == "max_range_km" else 1.0, key=f"{prefix}_link_{field.name}", help=help_text)

    with st.expander("Traffic", expanded=False):
        st.caption("Edit each configured flow ID, source, destination, and packet-rate setting.")
        flow_df = st.data_editor(_records(base.get("traffic", []), TrafficFlow), num_rows="dynamic", width="stretch", key=f"{prefix}_traffic")

    with st.expander("Routing protocol", expanded=True):
        configured_protocol = str(base.get("protocol", "aodv"))
        if configured_protocol not in SUPPORTED_PROTOCOLS or configured_protocol == "oracle":
            configured_protocol = "predictive"
        protocol_options = ["all three", *[item for item in SUPPORTED_PROTOCOLS if item != "oracle"]]
        if configured_protocol not in protocol_options:
            configured_protocol = "aodv"
        protocol_mode = st.segmented_control("Protocol set", protocol_options, default=configured_protocol, key=f"{prefix}_protocol", help="Compare runs use the same scenario and seed. Predictive is a future-informed benchmark.")
        protocol_mode = protocol_mode or configured_protocol
        st.caption("Simplified research models. Predictive uses future topology and is shown as a benchmark only.")

    scenario_field_names = {item.name for item in fields(Scenario)}
    config = dict(base)
    config.update({
        "name": name, "start_time_utc": start_utc, "duration_s": duration_s, "time_step_s": time_step_s,
        "tle_path": tle_path, "tle_snapshot_id": tle_id, "protocol": configured_protocol, "seed": seed,
        "sat_subset": [part.strip() for part in subset_text.split(",") if part.strip()] or None, "max_sats": max_sats,
        "ground_sites": site_df.dropna(how="all").to_dict(orient="records"),
        "traffic": flow_df.dropna(how="all").to_dict(orient="records"), "link": link_data,
    })
    config = {key: value for key, value in config.items() if key in scenario_field_names}

    run_col, save_col = st.columns([1, 1], gap="small")
    with run_col:
        run_clicked = st.button("▶  Run simulation", type="primary", width="stretch", help="Validate this scenario, then run the selected protocol set.")
    with save_col:
        save_clicked = st.button("Save scenario YAML", width="stretch", help="Write this validated configuration to scenarios/.")
    if save_clicked:
        try:
            checked = Scenario.from_dict(config)
            safe_name = "".join(ch for ch in checked.name if ch.isalnum() or ch in "-_ ").strip().replace(" ", "_")
            if not safe_name:
                raise ValueError("Scenario name must contain letters or numbers")
            target = ROOT / "scenarios" / f"{safe_name}.yaml"
            dump_scenario(checked, target)
            st.toast(f"Saved {target.name}", icon="✅")
        except Exception as exc:
            st.error(f"Scenario was not saved: {exc}")
    return config, protocol_mode, seed, run_clicked, snapshot_every
