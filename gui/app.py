"""Streamlit entry point for the SATCOM Protocol Lab GUI."""

from __future__ import annotations

import sys
import os
from pathlib import Path
from typing import Any
from html import escape

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = Path(os.environ.get("SATCOM_OUTPUT_DIR", ROOT / "outputs")).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import Scenario  # noqa: E402
from gui import theme  # noqa: E402
from gui.components.skeleton import render_run_skeleton  # noqa: E402
from gui.components.shortcuts import render_shortcuts  # noqa: E402
from gui.runner import run_gui_scenario  # noqa: E402
from gui.state import initialize_state, run_cache_key  # noqa: E402
from gui.views.compare import render_comparison  # noqa: E402
from gui.views.globe import render_globe  # noqa: E402
from gui.views.metrics_view import render_metrics  # noqa: E402
from gui.views.live import render_live  # noqa: E402
from gui.views.run_history import load_run_history, render_history  # noqa: E402
from gui.views.scenario_editor import render_scenario_editor  # noqa: E402


PAGES = ["◈  Scenario", "◎  Globe", "▦  Metrics", "⇄  Compare", "◷  History", "⌁  Live"]
PAGE_KEYS = {"Scenario": PAGES[0], "Globe": PAGES[1], "Metrics": PAGES[2], "Compare": PAGES[3], "History": PAGES[4], "Live": PAGES[5]}


def _safe_hash(value: str) -> str:
    return value[:8] if value else "—"


def _header(results: list[dict[str, Any]]) -> None:
    """Render title and compact run context chips."""
    run = results[-1] if results else None
    summary = run.get("summary", {}) if run else {}
    config = run.get("config", {}) if run else {}
    status_label = "SAVED RUN" if run and run.get("config_hash") == "historical run" else "RUN COMPLETE" if run else "READY"
    status_color = theme.COLORS["good"] if run else theme.COLORS["accent"]
    st.markdown(
        f"""<div class="satcom-header">
          <div><div class="satcom-eyebrow">SATCOM PROTOCOL LAB · RESEARCH CONSOLE</div>
          <div class="satcom-title">Mission control</div></div>
          <div class="satcom-context">
            <span class="satcom-chip" title="{escape(str(summary.get('scenario', config.get('name', 'No run selected'))))}">SCENARIO <b>{escape(str(summary.get('scenario', config.get('name', 'No run selected'))))}</b></span>
            <span class="satcom-chip">SEED <b>{escape(str(summary.get('seed', config.get('seed', '—'))))}</b></span>
            <span class="satcom-chip satcom-desktop-detail" title="{escape(str(summary.get('tle_id', config.get('tle_snapshot_id', '—'))))}">TLE <b>{escape(str(summary.get('tle_id', config.get('tle_snapshot_id', '—'))))}</b></span>
            <span class="satcom-chip satcom-desktop-detail" title="{escape(str(run.get('config_hash', '') if run else ''))}">CONFIG <b>{'HISTORICAL' if run and run.get('config_hash') == 'historical run' else _safe_hash(run.get('config_hash', '') if run else '')}</b></span>
            <span class="satcom-status" style="--status:{status_color}"><i></i>{status_label}</span>
          </div></div>""",
        unsafe_allow_html=True,
    )
    with st.container(key="satcom_details_popover"):
        with st.popover("ⓘ Details", help="Full TLE snapshot and configuration hash"):
            st.markdown(f"**TLE snapshot:** `{escape(str(summary.get('tle_id', config.get('tle_snapshot_id', '—'))))}`")
            st.markdown(f"**Config SHA-256:** `{escape(str(run.get('config_hash', '—') if run else '—'))}`")


def _go_scenario() -> None:
    st.session_state["workspace_page"] = PAGE_KEYS["Scenario"]


def _empty_state(title: str, body: str, cta: str = "Open Scenario editor") -> None:
    st.markdown(
        f"""<div class="satcom-empty"><div class="satcom-empty-orbit">◉</div>
        <div class="satcom-empty-title">{title}</div><p>{body}</p></div>""",
        unsafe_allow_html=True,
    )
    st.button(cta, type="primary", on_click=_go_scenario, key=f"empty_cta_{title}")


def _render_css() -> None:
    css = theme.STYLES_PATH.read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def main() -> None:
    """Render the scenario workspace, globe, metrics, comparison, or history."""
    st.set_page_config(page_title="SATCOM Protocol Lab", page_icon="🛰️", layout="wide", initial_sidebar_state="collapsed")
    _render_css()
    initialize_state(st)
    st.session_state.setdefault("satcom_current_results", [])
    requested_page = st.query_params.get("page")
    if requested_page in PAGE_KEYS:
        st.session_state.setdefault("workspace_page", PAGE_KEYS[requested_page])
    else:
        st.session_state.setdefault("workspace_page", PAGE_KEYS["Scenario"])
    results = st.session_state.get("satcom_current_results", [])
    header_results = results
    if not results and st.session_state.get("workspace_page") == PAGE_KEYS["History"]:
        saved_runs = load_run_history(OUTPUT_DIR)
        header_results = saved_runs[:1]

    with st.sidebar:
        st.markdown("### 🛰 SATCOM LAB")
        st.caption("Simplified protocol models · research use")
        st.divider()
        st.markdown("**Workspace**")
        st.write("Scenario · Globe · Metrics · Compare · History")
        st.divider()
        st.caption("Predictive/oracle uses future topology and is a benchmark only.")

    _header(header_results)
    render_shortcuts()
    selected_page = st.segmented_control("Workspace", PAGES, key="workspace_page", label_visibility="collapsed", width="stretch")
    selected_page = selected_page or PAGE_KEYS["Scenario"]
    page_name = next((name for name, label in PAGE_KEYS.items() if label == selected_page), "Scenario")
    if st.query_params.get("page") != page_name:
        st.query_params["page"] = page_name
    run_output_placeholder = st.empty()

    config: dict[str, Any] = {}
    protocol_mode = "aodv"
    seed = 42
    run_clicked = False
    snapshot_every = 1
    if selected_page == PAGE_KEYS["Scenario"]:
        st.markdown("## Scenario configuration")
        st.caption("Configure the run, then review the resulting topology and metrics in the other workspaces.")
        config, protocol_mode, seed, run_clicked, snapshot_every = render_scenario_editor()

    if run_clicked:
        try:
            Scenario.from_dict(config)
        except Exception as exc:
            st.toast("Scenario validation failed", icon="⚠️")
            st.error(f"Scenario validation failed: {exc}")
        else:
            with run_output_placeholder.container():
                render_run_skeleton()
            protocols = ["aodv", "olsr", "predictive"] if protocol_mode == "all three" else [protocol_mode]
            completed: list[dict[str, Any]] = []
            try:
                with st.status("Preparing simulation…", expanded=True) as status:
                    st.write("Loading TLEs")
                    for position, protocol in enumerate(protocols):
                        st.write(f"{protocol.upper()} · Propagating and building links")
                        key = run_cache_key({**config, "protocol": protocol, "seed": seed}, protocol, seed)
                        cache = st.session_state["satcom_run_cache"]
                        if key in cache:
                            result = cache[key]
                        else:
                            def progress(fraction: float, label: str, base: int = position) -> None:
                                st.write(f"{protocol.upper()} · Routing · {label}")

                            result = run_gui_scenario(config, protocol, OUTPUT_DIR, snapshot_every, progress)
                            cache[key] = result
                        completed.append(result)
                    st.write("Writing outputs")
                    status.update(label="Simulation complete", state="complete", expanded=False)
                st.session_state["satcom_current_results"] = completed
                st.session_state["satcom_last_run"] = completed[-1] if completed else None
                st.toast(f"Completed {len(completed)} protocol run{'s' if len(completed) != 1 else ''}", icon="✅")
                run_output_placeholder.empty()
                results = completed
            except Exception as exc:
                run_output_placeholder.empty()
                st.toast("Simulation failed. Check the scenario and local data files.", icon="⚠️")
                st.error(f"Simulation failed ({type(exc).__name__}). Review the scenario inputs and local data files.")

    results = st.session_state.get("satcom_current_results", [])
    if selected_page == PAGE_KEYS["Scenario"]:
        if results:
            st.divider()
            st.markdown("### Latest run")
            render_metrics(results[-1], compare_runs=results)
        else:
            st.caption("No simulation has run in this session yet.")
    elif selected_page == PAGE_KEYS["Globe"]:
        if results:
            selected = st.selectbox("Run", range(len(results)), format_func=lambda i: f"{results[i]['summary']['protocol']} · seed {results[i]['summary']['seed']}") if len(results) > 1 else 0
            render_globe(results[selected])
        else:
            _empty_state("No topology loaded", "Run a scenario to inspect the constellation and recorded link snapshots.")
    elif selected_page == PAGE_KEYS["Metrics"]:
        if results:
            selected = st.selectbox("Run", range(len(results)), format_func=lambda i: f"{results[i]['summary']['protocol']} · seed {results[i]['summary']['seed']}") if len(results) > 1 else 0
            render_metrics(results[selected], compare_runs=results)
        else:
            history = load_run_history(OUTPUT_DIR)
            if history:
                st.info("No run is active in this session. Open a saved run from History.")
                if st.button("Open History", type="primary"):
                    _go_scenario()
                    st.session_state["workspace_page"] = PAGE_KEYS["History"]
                    st.rerun()
            else:
                _empty_state("No metrics yet", "Run a scenario to populate delivery, latency, control cost, and per-flow results.")
    elif selected_page == PAGE_KEYS["Compare"]:
        render_comparison(results if len(results) > 1 else [])
    elif selected_page == PAGE_KEYS["History"]:
        saved = render_history(OUTPUT_DIR)
        if saved:
            st.session_state["satcom_last_run"] = saved
            render_metrics(saved, compare_runs=[saved])
    elif selected_page == PAGES[5]:
        render_live()


if __name__ == "__main__":
    main()
