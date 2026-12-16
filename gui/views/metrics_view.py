"""Single-run KPI, chart, and per-flow results panel."""

from __future__ import annotations

from html import escape
from typing import Any

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import base64
from io import BytesIO
from st_aggrid import AgGrid, GridOptionsBuilder, JsCode

from gui.theme import COLORS, delivery_status, format_number, protocol_color


def _fmt(value: Any, suffix: str = "") -> str:
    """Format metrics with separators and three significant figures."""
    if value is None or pd.isna(value):
        return "—"
    number = float(value)
    if suffix == " s":
        if abs(number) < 1:
            return f"{format_number(number * 1000)} ms"
        return f"{format_number(number)} s"
    return f"{format_number(number)}{suffix}"


def _sparkline(values: list[float | None]) -> str:
    finite = [float(v) for v in values if v is not None and np.isfinite(v)]
    if len(finite) < 2:
        return ""
    low, high = min(finite), max(finite)
    span = high - low or 1.0
    points = []
    for i, value in enumerate(finite):
        x = 2 + i * (96 / (len(finite) - 1))
        y = 22 - ((value - low) / span) * 18
        points.append(f"{x:.1f},{y:.1f}")
    return f'<svg viewBox="0 0 100 26" aria-hidden="true"><polyline points="{" ".join(points)}" fill="none" stroke="{COLORS["accent"]}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'


def _kpi_card(label: str, value: str, unit: str, status: tuple[str, str] | None, delta: str, spark: str) -> str:
    label_html = escape(label)
    status_html = f'<span class="satcom-kpi-status" style="color:{status[1]}">{escape(status[0])}</span>' if status else ""
    delta_html = f'<div class="satcom-kpi-delta">{escape(delta)}</div>' if delta else ""
    return f'''<div class="satcom-card"><div class="satcom-kpi-top"><div class="satcom-kpi-label">{label_html}</div>{status_html}</div>
      <div class="satcom-kpi-value satcom-mono">{escape(value)}<span class="satcom-kpi-unit">{escape(unit)}</span></div>
      {delta_html}<div class="satcom-spark">{spark}</div></div>'''


def _delta(value: Any, baseline: Any, suffix: str = "") -> str:
    if value is None or baseline is None or pd.isna(value) or pd.isna(baseline):
        return ""
    difference = float(value) - float(baseline)
    return f"Δ {format_number(difference)}{suffix} vs. protocol mean"


def render_metrics(run: dict[str, Any], compare_runs: list[dict[str, Any]] | None = None) -> None:
    """Render summary KPIs and charts for a completed simulator run."""
    summary = run["summary"]
    st.markdown(f"## {escape(str(summary['protocol']).upper())} run <span class='satcom-muted'>· seed {escape(str(summary['seed']))}</span>", unsafe_allow_html=True)
    st.markdown(f"<p class='satcom-muted'>TLE snapshot: {escape(str(summary['tle_id']))} · Config SHA-256: <span class='satcom-mono'>{escape(str(run.get('config_hash', 'historical run')))}</span></p>", unsafe_allow_html=True)

    comparable = [r["summary"] for r in (compare_runs or [run]) if r.get("summary", {}).get("protocol") != summary.get("protocol")]
    metric_specs = [
        ("Delivery ratio", "delivery_ratio", "", delivery_status(summary.get("delivery_ratio"))),
        ("Mean latency", "mean_latency_s", " s", None),
        ("p95 latency", "p95_latency_s", " s", None),
        ("Control airtime", "control_airtime_bytes", " B", None),
        ("Mean hops", "mean_hops", "", None),
        ("Goodput", "goodput_bps", " b/s", None),
        ("Routing state", "peak_state_bytes_total", " B", None),
        ("Sent · delivered", "packets_sent", "", None),
    ]
    snapshots = run.get("snapshots", [])
    sent_total = delivered_total = 0
    delivery_series: list[float | None] = []
    for snap in snapshots:
        sent_total += sum(v["sent"] for v in snap.get("flow_counts", {}).values())
        delivered_total += sum(v["delivered"] for v in snap.get("flow_counts", {}).values())
        delivery_series.append(delivered_total / sent_total if sent_total else None)
    if not delivery_series:
        delivery_series = [summary.get("delivery_ratio")]

    cols = st.columns(4, gap="small")
    for index, (label, metric, unit, status) in enumerate(metric_specs):
        value = summary.get(metric)
        if metric == "packets_sent":
            value = f"{int(summary.get('packets_sent', 0)):,} / {int(summary.get('packets_delivered', 0)):,}"
        baseline_values = [item.get(metric) for item in comparable if item.get(metric) is not None]
        baseline = float(np.mean(baseline_values)) if baseline_values and metric != "packets_sent" else None
        delta_text = _delta(summary.get(metric), baseline, unit) if baseline is not None else ""
        with cols[index % 4]:
            st.html(_kpi_card(label, _fmt(value, unit) if not isinstance(value, str) else value, "", status, delta_text, _sparkline(delivery_series)))

    flow_df = run.get("flows", pd.DataFrame())
    if not flow_df.empty:
        st.markdown("### Flow performance")
        left, right = st.columns(2, gap="large")
        latency = flow_df.dropna(subset=["mean_latency_s"])
        with left:
            if not latency.empty:
                fig = go.Figure()
                fig.add_trace(go.Box(x=latency["mean_latency_s"], y=["Flow mean"] * len(latency), name="Flow means", marker_color=protocol_color(summary["protocol"]), boxpoints="all", jitter=0.35, pointpos=0))
                fig.add_trace(go.Histogram(x=latency["mean_latency_s"], name="Distribution", marker_color=protocol_color(summary["protocol"]), opacity=0.75, nbinsx=18, yaxis="y2"))
                p50, p95 = latency["mean_latency_s"].quantile([0.5, 0.95])
                for value, label in [(p50, "p50"), (p95, "p95")]:
                    fig.add_vline(x=float(value), line_dash="dot", line_color=COLORS["warning"], annotation_text=label, annotation_position="top")
                fig.update_layout(title="Flow latency is concentrated near the median", xaxis_title="Mean flow latency · s", yaxis={"visible": False}, yaxis2={"overlaying": "y", "side": "right", "title": "Flow count", "showgrid": False}, barmode="overlay", height=330, showlegend=False)
                st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
            hops = flow_df.dropna(subset=["mean_hops"])
            if not hops.empty:
                fig = px.histogram(hops, x="mean_hops", nbins=12, title="Most flows use this many routing hops", labels={"mean_hops": "Mean hops per flow", "count": "Flow count"}, color_discrete_sequence=[protocol_color(summary["protocol"])])
                st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
        with right:
            if snapshots:
                time_rows = []
                cumulative_sent: dict[str, int] = {}
                cumulative_delivered: dict[str, int] = {}
                previous_links: set[tuple[str, str]] = set()
                for snap in snapshots:
                    for flow_id, counts in snap.get("flow_counts", {}).items():
                        cumulative_sent[flow_id] = cumulative_sent.get(flow_id, 0) + counts["sent"]
                        cumulative_delivered[flow_id] = cumulative_delivered.get(flow_id, 0) + counts["delivered"]
                    active = {tuple(sorted(edge[:2])) for edge in snap["links"]}
                    time_rows.append({"time_s": snap["time_s"], "delivery_ratio": sum(cumulative_delivered.values()) / sum(cumulative_sent.values()) if sum(cumulative_sent.values()) else np.nan, "active_links": len(active), "up": len(active - previous_links), "down": len(previous_links - active)})
                    previous_links = active
                times = pd.DataFrame(time_rows)
                fig = px.line(times, x="time_s", y="delivery_ratio", title="Delivery stabilizes as packets complete", labels={"time_s": "Simulation time · s", "delivery_ratio": "Cumulative delivery ratio"}, range_y=[0, 1], color_discrete_sequence=[protocol_color(summary["protocol"])])
                st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
                routing_rows = []
                for snap in snapshots:
                    states = snap.get("routing_state", {})
                    routing_rows.append({"time_s": snap["time_s"], "entries": sum(int(state.get("entries", 0)) for state in states.values()), "bytes": sum(int(state.get("bytes", 0)) for state in states.values())})
                if any(row["entries"] or row["bytes"] for row in routing_rows):
                    state_df = pd.DataFrame(routing_rows)
                    state_fig = go.Figure()
                    state_fig.add_trace(go.Scatter(x=state_df["time_s"], y=state_df["entries"], name="Entries", line={"color": protocol_color(summary["protocol"])}))
                    state_fig.update_layout(title="Routing state changes with topology", xaxis_title="Simulation time · s", yaxis_title="Routing entries", height=300)
                    st.plotly_chart(state_fig, width="stretch", config={"displaylogo": False})
                churn = go.Figure()
                churn.add_trace(go.Scatter(x=times["time_s"], y=times["up"], name="Links up", fill="tozeroy", line={"color": COLORS["good"]}))
                churn.add_trace(go.Scatter(x=times["time_s"], y=-times["down"], name="Links down", fill="tozeroy", line={"color": COLORS["bad"]}))
                churn.update_layout(title="Topology changes by epoch", xaxis_title="Simulation time · s", yaxis_title="Links up / down", height=310)
                st.plotly_chart(churn, width="stretch", config={"displaylogo": False})
            else:
                st.info("This historical run has no saved topology time series.")

        st.markdown("### Per-flow detail")
        query = st.text_input("Filter by flow ID, endpoint, or metric", key="flow_table_filter", help="Type to filter any visible column.").strip().lower()
        shown = flow_df
        if query:
            mask = flow_df.astype(str).apply(lambda column: column.str.lower().str.contains(query, regex=False)).any(axis=1)
            shown = flow_df[mask]
        satellite_filter = st.query_params.get("satellite")
        if satellite_filter and "route_paths" in flow_df.columns:
            shown = shown[shown["route_paths"].astype(str).str.contains(str(satellite_filter), regex=False)]
            st.caption(f"Filtered to flows through satellite {satellite_filter}.")
        elif satellite_filter:
            snapshot_routes = {flow_id: path for snap in snapshots for flow_id, path in snap.get("route_paths", {}).items()}
            if snapshot_routes:
                keep = [flow_id for flow_id in shown["flow_id"] if satellite_filter in snapshot_routes.get(flow_id, [])]
                shown = shown[shown["flow_id"].isin(keep)]
                st.caption(f"Filtered to flows through satellite {satellite_filter}.")
        gb = GridOptionsBuilder.from_dataframe(shown, sortable=True, filter=True, resizable=True, minWidth=110, flex=1)
        gb.configure_grid_options(
            domLayout="normal", enableCellTextSelection=True, ensureDomOrder=True,
            getRowStyle=JsCode("function(params) { return params.data.packets_dropped > 0 ? {backgroundColor:'rgba(251,113,133,.10)', borderLeft:'2px solid #FB7185'} : {}; }"),
        )
        for numeric_column in shown.select_dtypes(include=[np.number]).columns:
            gb.configure_column(numeric_column, valueFormatter=JsCode("function(p) { if (p.value == null || !Number.isFinite(Number(p.value))) return '—'; return Number(p.value).toLocaleString('en-US', {maximumSignificantDigits:3}); }"))
        if "flow_id" in shown:
            gb.configure_column("flow_id", pinned="left", minWidth=110, flex=0.8)
        if "packets_dropped" in shown:
            gb.configure_column("packets_dropped", header_name="Dropped", cellStyle=JsCode("function(params) { return Number(params.value) > 0 ? {color:'#FB7185', fontWeight:'600'} : {color:'#94A3B8'}; }"))
        if "mean_latency_s" in shown:
            gb.configure_column("mean_latency_s", header_name="Mean latency · s", cellStyle=JsCode("function(params) { if (params.value == null) return {}; const p = Math.max(0, Math.min(100, Number(params.value) * 100)); return {background:'linear-gradient(90deg, rgba(34,211,238,.24) '+p+'%, transparent '+p+'%)'}; }"))
        gb.configure_selection("single", use_checkbox=False)
        grid_response = AgGrid(
            shown, gridOptions=gb.build(), height=360, allow_unsafe_jscode=True, theme="streamlit",
            show_toolbar=True, show_search=True, show_download_button=True,
            custom_css={".ag-root-wrapper": {"border": "1px solid #1F2937", "border-radius": "8px"}, ".ag-header": {"background-color": "#111827", "color": "#94A3B8"}, ".ag-row": {"background-color": "#111827", "color": "#E5EDF7"}},
            key="per_flow_aggrid", update_mode="SELECTION_CHANGED",
        )
        selected_rows = grid_response.get("selected_rows")
        if selected_rows is not None and len(selected_rows):
            selected_flow = selected_rows.iloc[0] if isinstance(selected_rows, pd.DataFrame) else selected_rows[0]
            flow_config: dict[str, Any] = next((item for item in run.get("config", {}).get("traffic", []) if item.get("flow_id") == selected_flow.get("flow_id")), {})
            start_time = float(flow_config.get("start_s", selected_flow.get("start_time_s", 0.0)))
            st.query_params["page"] = "Globe"
            st.query_params["flow"] = str(selected_flow.get("flow_id", ""))
            st.query_params["time"] = f"{start_time:g}"
            st.session_state["workspace_page"] = "◎  Globe"
            st.rerun()
        st.download_button("Export filtered flows · CSV", shown.to_csv(index=False).encode(), file_name=f"{summary['scenario']}_{summary['protocol']}_flows.csv", mime="text/csv")
        report = _report_html(run, snapshots, flow_df)
        st.download_button("Export report · self-contained HTML", report, file_name=f"{summary['scenario']}_{summary['protocol']}_report.html", mime="text/html")
    else:
        st.info("No per-flow CSV rows are available for this run.")


def _static_chart(title: str, xlabel: str, ylabel: str, draw: Any) -> str:
    """Render a report chart as a self-contained static PNG data URI."""
    figure = Figure(figsize=(8, 3.3), facecolor="#0A0E17", dpi=110)
    axis = figure.add_subplot(111)
    axis.set_facecolor("#111827")
    axis.tick_params(colors="#CBD5E1")
    for spine in axis.spines.values():
        spine.set_color("#334155")
    axis.grid(color="#334155", alpha=.45)
    axis.set_title(title, color="#E5EDF7", loc="left")
    axis.set_xlabel(xlabel, color="#94A3B8")
    axis.set_ylabel(ylabel, color="#94A3B8")
    draw(axis)
    output = BytesIO()
    FigureCanvasAgg(figure).print_png(output)
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def _report_html(run: dict[str, Any], snapshots: list[dict[str, Any]], flow_df: pd.DataFrame) -> str:
    """Build a self-contained report with inline static charts and run context."""
    summary = run["summary"]
    protocol = str(summary.get("protocol", "aodv"))
    color = protocol_color(protocol)
    charts: list[tuple[str, str]] = []
    if not flow_df.empty and "mean_latency_s" in flow_df:
        latency = pd.to_numeric(flow_df["mean_latency_s"], errors="coerce").dropna() * 1000
        if len(latency):
            def latency_plot(axis: Any) -> None:
                axis.boxplot(latency, orientation="horizontal", positions=[.6], widths=.25, patch_artist=True, boxprops={"facecolor": color})
                axis.hist(latency, bins=18, color=color, alpha=.68)
            charts.append(("Flow latency distribution", _static_chart("Latency · box and distribution", "Mean latency · ms", "Flow count", latency_plot)))
    if not flow_df.empty and "mean_hops" in flow_df:
        hops = pd.to_numeric(flow_df["mean_hops"], errors="coerce").dropna()
        if len(hops):
            charts.append(("Flow hop distribution", _static_chart("Mean routing hops per flow", "Mean hops", "Flow count", lambda ax: ax.hist(hops, bins=12, color=color, alpha=.82))))
    if snapshots:
        times = [float(snap["time_s"]) for snap in snapshots]
        def routing_plot(ax: Any) -> None:
            entries = [sum(int(item.get("entries", 0)) for item in snap.get("routing_state", {}).values()) for snap in snapshots]
            ax.plot(times, entries, color=color, marker="o", markersize=3, label="Entries")
        charts.append(("Routing state", _static_chart("Routing entries over simulation time", "Simulation time · s", "Routing entries", routing_plot)))
        def delivery_plot(ax: Any) -> None:
            sent = delivered = 0
            ratios = []
            for snap in snapshots:
                sent += sum(item["sent"] for item in snap.get("flow_counts", {}).values())
                delivered += sum(item["delivered"] for item in snap.get("flow_counts", {}).values())
                ratios.append(delivered / sent if sent else 0.0)
            ax.plot(times, ratios, color=color, marker="o", markersize=3)
            ax.set_ylim(0, 1)
        charts.append(("Delivery over time", _static_chart("Cumulative delivery ratio", "Simulation time · s", "Delivery ratio", delivery_plot)))
        def churn_plot(ax: Any) -> None:
            previous: set[tuple[str, str]] = set()
            ups: list[int] = []
            downs: list[int] = []
            for snap in snapshots:
                current = {tuple(sorted(edge[:2])) for edge in snap.get("links", [])}
                ups.append(len(current - previous))
                downs.append(-len(previous - current))
                previous = current
            ax.fill_between(times, ups, color="#34D399", alpha=.55, label="Links up")
            ax.fill_between(times, downs, color="#FB7185", alpha=.55, label="Links down")
            ax.legend(facecolor="#111827", labelcolor="#E5EDF7")
        charts.append(("Topology churn", _static_chart("Links up and down by epoch", "Simulation time · s", "Link changes", churn_plot)))
    chart_html = "".join(f"<section><h2>{escape(title)}</h2><img alt='{escape(title)}' src='{image}'></section>" for title, image in charts)
    config = escape(str(run.get("config", {})))
    cards = "".join(f"<article><small>{escape(label)}</small><strong>{escape(_fmt(summary.get(metric), unit))}</strong></article>" for label, metric, unit in [("Delivery ratio", "delivery_ratio", ""), ("Mean latency", "mean_latency_s", " s"), ("p95 latency", "p95_latency_s", " s"), ("Control airtime", "control_airtime_bytes", " B")])
    table = flow_df.to_html(index=False, escape=True, classes="flows")
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>SATCOM run report</title><style>body{{background:#0A0E17;color:#E5EDF7;font:14px Inter,Arial,sans-serif;margin:32px}}h1{{font-size:24px}}.cards{{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:12px}}article{{background:#111827;border:1px solid #1F2937;border-radius:10px;padding:16px}}small{{display:block;color:#94A3B8;text-transform:uppercase}}strong{{display:block;margin-top:8px;font:600 22px 'Courier New',monospace}}section{{margin:28px 0}}section img{{width:min(100%,960px);height:auto;border:1px solid #1F2937;border-radius:8px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#111827;padding:16px;border-radius:8px}}table{{width:100%;border-collapse:collapse}}th,td{{padding:8px;border-bottom:1px solid #1F2937;text-align:left}}</style></head><body><h1>SATCOM Protocol Lab · {escape(str(summary['scenario']))}</h1><p>Protocol {escape(protocol)} · Seed {escape(str(summary['seed']))} · TLE {escape(str(summary.get('tle_id','—')))} · Config SHA-256 {escape(str(run.get('config_hash','—')))}</p><section class='cards'>{cards}</section>{chart_html}<h2>Scenario configuration</h2><pre>{config}</pre><h2>Per-flow results</h2>{table}</body></html>"""
