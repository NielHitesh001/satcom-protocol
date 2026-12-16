"""Protocol comparison charts and metric leader table."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gui.theme import format_number, protocol_color


_METRICS = {
    "Delivery ratio": ("delivery_ratio", "max"),
    "Mean latency · s": ("mean_latency_s", "min"),
    "p95 latency · s": ("p95_latency_s", "min"),
    "Control airtime · B": ("control_airtime_bytes", "min"),
    "Mean hops": ("mean_hops", "min"),
}


def _normalized(frame: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for label, (column, direction) in _METRICS.items():
        values = pd.to_numeric(frame.get(column), errors="coerce")
        finite = values.dropna()
        if finite.empty:
            continue
        low, high = finite.min(), finite.max()
        for index, value in values.items():
            if pd.isna(value):
                continue
            scaled = 1.0 if high == low else (value - low) / (high - low)
            score = scaled if direction == "max" else 1.0 - scaled
            rows.append({"protocol": frame.loc[index, "protocol"], "metric": label, "score": score, "value": value})
    return pd.DataFrame(rows)


def render_comparison(runs: list[dict[str, Any]]) -> None:
    """Show normalized KPI comparison, time series, and per-metric leaders."""
    st.markdown("## Protocol comparison")
    if len(runs) < 2:
        st.markdown("""<div class="satcom-empty"><div class="satcom-empty-orbit">⇄</div>
          <div class="satcom-empty-title">Comparison needs at least two runs</div>
          <p>Select “all three” in Scenario to evaluate the same workload and seed across protocols.</p></div>""", unsafe_allow_html=True)
        if st.button("Open Scenario editor", type="primary", on_click=lambda: st.session_state.update({"workspace_page": "◈  Scenario"}), key="compare_empty_cta"):
            st.rerun()
        return
    frame = pd.DataFrame([run["summary"] for run in runs])
    normalized = _normalized(frame)
    if normalized.empty:
        st.info("These runs do not contain comparable KPI observations.")
        return

    facts = []
    for label, (column, direction) in (("delivery ratio", ("delivery_ratio", "max")), ("p95 latency", ("p95_latency_s", "min"))):
        valid = frame.dropna(subset=[column]) if column in frame else pd.DataFrame()
        if not valid.empty:
            winner = valid.loc[valid[column].idxmax() if direction == "max" else valid[column].idxmin()]
            amount = f"{float(winner[column]):.3g}" if label == "delivery ratio" else f"{float(winner[column]) * 1000:.3g} ms"
            facts.append(f"{winner['protocol'].upper()}: {direction} {label} ({amount})")
    if facts:
        st.markdown("<div class='satcom-card satcom-comparison-summary'>" + " · ".join(facts) + "</div>", unsafe_allow_html=True)
    st.caption("Bars and radar use min–max normalized scores (1 is best within this comparison); raw values remain in hover details.")
    left, right = st.columns([1.25, 1], gap="large")
    with left:
        grouped = go.Figure()
        for protocol in frame["protocol"].astype(str).tolist():
            subset = normalized[normalized["protocol"] == protocol]
            grouped.add_trace(go.Bar(name=protocol.upper(), x=subset["metric"], y=subset["score"], marker_color=protocol_color(protocol), text=subset["value"].map(lambda x: f"{x:.3g}"), textposition="outside", customdata=subset["value"], hovertemplate="%{fullData.name}<br>%{x}<br>Score: %{y:.2f}<br>Raw: %{customdata:.4g}<extra></extra>"))
        grouped.update_layout(title="Protocol tradeoffs across key metrics", barmode="group", yaxis={"title": "Normalized score · 1 is best", "range": [0, 1.15]}, xaxis_title="Metric", height=390)
        st.plotly_chart(grouped, width="stretch", config={"displaylogo": False})
    with right:
        radar = go.Figure()
        for protocol in frame["protocol"].astype(str).tolist():
            subset = normalized[normalized["protocol"] == protocol]
            categories = subset["metric"].tolist()
            scores = subset["score"].tolist()
            radar.add_trace(go.Scatterpolar(r= scores + scores[:1], theta=categories + categories[:1], name=protocol.upper(), line={"color": protocol_color(protocol)}, fill="toself", opacity=0.6))
        radar.update_layout(title="Balanced performance profile", polar={"radialaxis": {"visible": True, "range": [0, 1], "gridcolor": "rgba(148,163,184,.18)"}, "bgcolor": "rgba(0,0,0,0)"}, height=390)
        st.plotly_chart(radar, width="stretch", config={"displaylogo": False})

    winners = []
    for label, (column, direction) in _METRICS.items():
        valid = frame.dropna(subset=[column]) if column in frame else pd.DataFrame()
        if valid.empty:
            winners.append({"Metric": label, "Best": "—", "Result": "No observation"})
            continue
        index = valid[column].idxmax() if direction == "max" else valid[column].idxmin()
        winner = valid.loc[index]
        winners.append({"Metric": label, "Best": f"✦ {winner['protocol'].upper()}", "Result": format_number(float(winner[column]))})
    st.markdown("### Best per metric")
    st.dataframe(pd.DataFrame(winners), width="stretch", hide_index=True, height=230)

    series_rows = []
    for run in runs:
        sent = delivered = 0
        for snap in run.get("snapshots", []):
            sent += sum(values["sent"] for values in snap.get("flow_counts", {}).values())
            delivered += sum(values["delivered"] for values in snap.get("flow_counts", {}).values())
            series_rows.append({"protocol": run["summary"]["protocol"], "time_s": snap["time_s"], "delivery_ratio": delivered / sent if sent else None, "active_links": len(snap["links"])})
    if series_rows:
        series = pd.DataFrame(series_rows)
        fig = go.Figure()
        for protocol in frame["protocol"].astype(str).tolist():
            subset = series[series["protocol"] == protocol]
            if subset.empty:
                continue
            fig.add_trace(go.Scatter(x=subset["time_s"], y=subset["delivery_ratio"], name=protocol.upper(), mode="lines+markers", line={"color": protocol_color(protocol), "width": 2}, marker={"size": 5}, customdata=subset["active_links"], hovertemplate="%{fullData.name}<br>t=%{x:.1f} s<br>delivery=%{y:.1%}<br>active links=%{customdata}<extra></extra>"))
        fig.update_layout(title="Delivery paths evolve over simulation time", xaxis_title="Simulation time · s", yaxis_title="Cumulative delivery ratio", yaxis={"range": [0, 1]}, hovermode="x unified", height=360)
        st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
    else:
        st.info("Comparison snapshots were not stored, so time-series overlays are unavailable.")
    st.caption("All routing models are simplified. Predictive/oracle uses future topology and remains a benchmark only.")
