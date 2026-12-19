"""Read, reload, and confirm deletion of saved simulator run artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st


def load_run_history(output_dir: str | Path) -> list[dict[str, Any]]:
    """Parse manifests under an output directory and associate flow CSV files."""
    root = Path(output_dir)
    runs = []
    for manifest in sorted(root.glob("*_manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            summary = json.loads(manifest.read_text(encoding="utf-8"))
            stem = manifest.name.removesuffix("_manifest.json")
            flow_path = root / f"{stem}_flows.csv"
            try:
                flows = pd.read_csv(flow_path) if flow_path.exists() else pd.DataFrame()
            except pd.errors.EmptyDataError:
                flows = pd.DataFrame()
            runs.append({"summary": summary, "flows": flows, "snapshots": [], "config": {}, "manifest": str(manifest), "flow_csv": str(root / f"{stem}_flows.csv"), "config_hash": "historical run"})
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return runs


def render_history(output_dir: str | Path) -> dict[str, Any] | None:
    """Render saved runs, return a selected run, and support confirmed deletion."""
    st.subheader("Run history")
    runs = load_run_history(output_dir)
    if not runs:
        st.markdown("""<div class="satcom-empty"><div class="satcom-empty-orbit">◷</div>
          <div class="satcom-empty-title">No saved runs yet</div>
          <p>Run the example scenario and its manifest will appear here automatically.</p></div>""", unsafe_allow_html=True)
        if st.button("Open Scenario editor", type="primary", key="history_empty_cta"):
            st.session_state["workspace_page"] = "◈  Scenario"
            st.rerun()
        return None
    labels = [f"{r['summary'].get('scenario', '?')} · {r['summary'].get('protocol', '?')} · seed {r['summary'].get('seed', '?')} · {Path(r['manifest']).name}" for r in runs]
    selected = st.selectbox("Saved run", range(len(runs)), format_func=lambda i: labels[i])
    run = runs[selected]
    if st.checkbox("Confirm deleting this run and its flow CSV", key="confirm_delete_run", help="This permanently removes the manifest and CSV from outputs/."):
        if st.button("Delete selected run", type="secondary"):
            for path in (Path(run["manifest"]), Path(run["flow_csv"])):
                if path.exists():
                    path.unlink()
            st.success("Run files deleted.")
            st.toast("Saved run deleted", icon="🗑️")
            st.rerun()
    return run
