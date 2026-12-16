"""Adapter from validated scenarios to the simulator and GUI snapshots."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from config import Scenario
from engine import run_scenario
from gui.state import config_hash, run_cache_key


def run_gui_scenario(
    config: dict[str, Any],
    protocol: str,
    output_dir: str | Path,
    snapshot_every: int = 1,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Run one protocol and collect downsampled topology and metrics data."""
    run_config = copy.deepcopy(config)
    run_config["protocol"] = protocol
    run_config["seed"] = int(run_config.get("seed", 42))
    checked = Scenario.from_dict(run_config)
    fingerprint = config_hash(checked.to_dict())
    snapshots: list[dict[str, Any]] = []
    last_state: dict[str, Any] | None = None
    stride = max(1, int(snapshot_every))
    total = max(1, int(checked.duration_s / checked.time_step_s) + 1)
    seen = 0

    def observe(time_s: float, state: dict[str, Any]) -> None:
        nonlocal seen, last_state
        last_state = {"time_s": time_s, **state}
        if seen % stride == 0:
            snapshots.append(last_state)
        seen += 1
        if on_progress:
            on_progress(min(1.0, seen / total), f"Topology epoch {seen} of {total} · t={time_s:g}s")

    metrics = run_scenario(run_config, output_dir=output_dir, on_step=observe)
    if last_state is not None and snapshots and snapshots[-1]["time_s"] != last_state["time_s"]:
        snapshots.append(last_state)
    root = Path(output_dir)
    stem = f"{checked.name}_{protocol}_{checked.seed}"
    flow_path = root / f"{stem}_flows.csv"
    try:
        flow_df = pd.read_csv(flow_path) if flow_path.exists() else pd.DataFrame()
    except pd.errors.EmptyDataError:
        flow_df = pd.DataFrame()
    summary = metrics.summary_dict()
    return {
        "summary": summary,
        "flows": flow_df,
        "snapshots": snapshots,
        "config": checked.to_dict(),
        "config_hash": fingerprint,
        "cache_key": run_cache_key(checked.to_dict(), protocol, checked.seed),
        "flow_csv": str(flow_path),
        "manifest": str(root / f"{stem}_manifest.json"),
    }
