"""Background simulation runner, real-data preview, and session registry for FastAPI."""

from __future__ import annotations

import asyncio
import csv
import json
import math
import tempfile
import threading
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

from config import Scenario
from constellation import write_walker_tle_file
from engine import Simulator
from gp_sources import (
    GPCatalogResult,
    get_default_sat_group,
    get_gp_catalog,
)
from links import TopologySnapshot, build_ground_positions, compute_snapshot
from orbit import (
    SatelliteState,
    element_age_hours,
    load_tles,
    propagate_positions,
)
from server.serializer import (
    build_display_id_map,
    build_terminal_list,
    serialize_satellite_node,
    serialize_step_frame,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIOS_DIR = REPO_ROOT / "scenarios"
OUTPUTS_DIR = REPO_ROOT / "outputs" / "gui_runs"

DEFAULT_COMPARE_PROTOCOLS = ["aodv", "olsr", "practical_predictive", "predictive"]


def _validate_scenario_filename(name: str) -> Path:
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError(f"Invalid scenario name: {name!r}")
    candidate = SCENARIOS_DIR / name
    if not candidate.exists() and not name.endswith((".yaml", ".yml")):
        for ext in (".yaml", ".yml"):
            alt = SCENARIOS_DIR / f"{name}{ext}"
            if alt.exists():
                candidate = alt
                break
    resolved = candidate.resolve()
    if resolved.parent != SCENARIOS_DIR.resolve():
        raise ValueError(f"Invalid scenario path: {name!r}")
    if not resolved.exists():
        raise FileNotFoundError(f"Scenario not found: {name!r}")
    return resolved


def list_scenarios() -> List[Dict[str, Any]]:
    """List YAML scenario files in scenarios/ ordered with mission_control first."""
    if not SCENARIOS_DIR.exists():
        return []
    files = sorted(
        list(SCENARIOS_DIR.glob("*.yaml")) + list(SCENARIOS_DIR.glob("*.yml")),
        key=lambda p: (0 if p.name == "mission_control.yaml" else 1, p.name),
    )
    items: List[Dict[str, Any]] = []
    for path in files:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        items.append(
            {
                "filename": path.name,
                "name": raw.get("name", path.stem),
                "protocol": raw.get("protocol", "aodv"),
                "duration_s": raw.get("duration_s", 60),
                "time_step_s": raw.get("time_step_s", 10),
                "max_sats": raw.get("max_sats", 50),
                "has_constellation": bool(raw.get("constellation")),
            }
        )
    return items


def load_raw_scenario(name: str) -> Tuple[Path, Dict[str, Any]]:
    path = _validate_scenario_filename(name)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Scenario {name!r} must be a YAML mapping")
    return path, raw


def _build_display_ids_from_sats(
    sats: Dict[str, SatelliteState], ground_names: Set[str]
) -> Dict[str, str]:
    mapping: Dict[str, str] = {name: name for name in ground_names}
    label_counts: Dict[str, int] = defaultdict(int)
    for state in sats.values():
        label_counts[state.name] += 1
    for sat_id, state in sats.items():
        if label_counts[state.name] == 1 and state.name not in ground_names:
            mapping[sat_id] = state.name
        else:
            mapping[sat_id] = f"{state.name}-{sat_id}"
    return mapping


def _remap_missing_sat_endpoints(
    data: Dict[str, Any], sats: Dict[str, SatelliteState]
) -> None:
    """When running a sat-to-sat scenario against live elements, map missing sat IDs deterministically."""
    ground_names = {str(site.get("name", "")) for site in data.get("ground_sites", [])}
    sat_ids = list(sats.keys())
    if not sat_ids:
        return
    label_to_ids: Dict[str, List[str]] = defaultdict(list)
    for sat_id, state in sats.items():
        label_to_ids[state.name].append(sat_id)

    def resolves(token: str) -> bool:
        if token in ground_names or token in sats:
            return True
        if len(label_to_ids.get(token, [])) == 1:
            return True
        return False

    remapped_flows: List[Dict[str, Any]] = []
    cursor = 0
    for flow in data.get("traffic", []):
        fcopy = dict(flow)
        src = str(fcopy.get("source", ""))
        dst = str(fcopy.get("destination", ""))
        if not resolves(src):
            src = sat_ids[cursor % len(sat_ids)]
            cursor += 1
        if not resolves(dst) or dst == src:
            candidate = sat_ids[cursor % len(sat_ids)]
            cursor += 1
            if candidate == src and len(sat_ids) > 1:
                candidate = sat_ids[cursor % len(sat_ids)]
                cursor += 1
            dst = candidate
        fcopy["source"] = src
        fcopy["destination"] = dst
        remapped_flows.append(fcopy)
    data["traffic"] = remapped_flows


def _normalize_data_source(raw_source: Optional[str]) -> str:
    src = str(raw_source or "synthetic").strip().lower()
    if src not in {"synthetic", "celestrak", "spacetrack"}:
        raise ValueError(f"Unsupported data_source: {raw_source!r}")
    return src


def _normalize_time_mode(raw_mode: Optional[str]) -> Optional[str]:
    if raw_mode is None or not str(raw_mode).strip():
        return None
    mode = str(raw_mode).strip().lower()
    if mode in {"live", "now"}:
        return "now"
    if mode == "epoch":
        return "epoch"
    raise ValueError(f"Unsupported time_mode: {raw_mode!r} (expected 'epoch' or 'now')")


def prepare_scenario_with_source(
    raw: Dict[str, Any],
    *,
    protocol: Optional[str] = None,
    max_sats: Optional[int] = None,
    duration_s: Optional[float] = None,
    time_step_s: Optional[float] = None,
    seed: Optional[int] = None,
    data_source: Optional[str] = None,
    sat_group: Optional[str] = None,
    time_mode: Optional[str] = None,
    temp_dir: Optional[Path] = None,
) -> Tuple[Scenario, Optional[GPCatalogResult]]:
    """Build a Scenario using synthetic (default) or live GP OMM JSON satellite elements."""
    data = dict(raw)
    if protocol is not None:
        data["protocol"] = protocol
    if max_sats is not None:
        data["max_sats"] = int(max_sats)
    if duration_s is not None:
        data["duration_s"] = float(duration_s)
    if time_step_s is not None:
        data["time_step_s"] = float(time_step_s)
    if seed is not None:
        data["seed"] = int(seed)

    source = _normalize_data_source(data_source or str(data.get("data_source", "synthetic")))
    norm_time_mode = _normalize_time_mode(time_mode)
    catalog: Optional[GPCatalogResult] = None

    if source in {"celestrak", "spacetrack"}:
        target_group = (sat_group or get_default_sat_group()).strip()
        catalog = get_gp_catalog(source, group=target_group)
        data.pop("constellation", None)
        data["tle_path"] = str(catalog.data_path)
        data["tle_snapshot_id"] = f"{catalog.source}-{catalog.group}"
        data["data_source"] = catalog.source
        data["sample_evenly"] = True
        data["sat_subset"] = None
        if norm_time_mode == "epoch":
            data["start_time_utc"] = "epoch"
            data["live"] = False
        else:
            data["start_time_utc"] = "now"
            data["live"] = True

        # Ensure any satellite-endpoint flows resolve cleanly against the sampled live set
        loaded = load_tles(
            catalog.data_path,
            max_sats=data.get("max_sats"),
            source=catalog.source,
            sample_evenly=True,
        )
        _remap_missing_sat_endpoints(data, loaded)
    else:
        data["data_source"] = "synthetic"
        if norm_time_mode == "epoch":
            data["start_time_utc"] = "epoch"
            data["live"] = False
        elif norm_time_mode == "now":
            data["start_time_utc"] = "now"
            data["live"] = True

        const_cfg = data.get("constellation")
        if isinstance(const_cfg, dict) and str(const_cfg.get("type", "")).lower() == "walker":
            if temp_dir is None:
                raise RuntimeError("temp_dir required when scenario uses synthetic walker constellation")
            req_sats = int(data.get("max_sats") or const_cfg.get("n_sats") or 50)
            n_sats = max(req_sats, int(const_cfg.get("n_sats") or req_sats))
            n_planes = int(const_cfg.get("n_planes") or max(1, min(10, n_sats // 5 or 1)))
            per_plane = max(1, math.ceil(n_sats / max(1, n_planes)))
            n_sats_gen = per_plane * n_planes
            tle_file = temp_dir / f"walker_{n_sats_gen}.tle"
            write_walker_tle_file(
                tle_file,
                n_sats=n_sats_gen,
                n_planes=n_planes,
                inclination_deg=float(const_cfg.get("inclination_deg", 53.0)),
                altitude_km=float(const_cfg.get("altitude_km", 550.0)),
            )
            data["tle_path"] = str(tle_file)
        else:
            tle_path = Path(str(data["tle_path"]))
            if not tle_path.is_absolute():
                candidate = (REPO_ROOT / tle_path).resolve()
                if candidate.exists():
                    data["tle_path"] = str(candidate)

    return Scenario.from_dict(data), catalog


def build_scenario_with_overrides(
    raw: Dict[str, Any],
    *,
    protocol: Optional[str] = None,
    max_sats: Optional[int] = None,
    duration_s: Optional[float] = None,
    time_step_s: Optional[float] = None,
    seed: Optional[int] = None,
    data_source: Optional[str] = None,
    sat_group: Optional[str] = None,
    time_mode: Optional[str] = None,
    temp_dir: Optional[Path] = None,
) -> Scenario:
    """Backward-compatible wrapper returning only the constructed Scenario."""
    scenario, _ = prepare_scenario_with_source(
        raw,
        protocol=protocol,
        max_sats=max_sats,
        duration_s=duration_s,
        time_step_s=time_step_s,
        seed=seed,
        data_source=data_source,
        sat_group=sat_group,
        time_mode=time_mode,
        temp_dir=temp_dir,
    )
    return scenario


def _parse_utc_iso(raw: str) -> datetime:
    dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def preview_orbital_elements(
    scenario_file: str,
    *,
    data_source: str = "synthetic",
    sat_group: Optional[str] = None,
    max_sats: Optional[int] = None,
    time_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Propagate t=0 preview satellites & links using the same SGP4 path as Simulator."""
    _, raw = load_raw_scenario(scenario_file)
    norm_source = _normalize_data_source(data_source)
    norm_time_mode = _normalize_time_mode(time_mode) or (
        "now" if norm_source != "synthetic" else "epoch"
    )

    with tempfile.TemporaryDirectory(prefix="satcom_preview_") as td:
        scenario, catalog = prepare_scenario_with_source(
            raw,
            max_sats=max_sats,
            data_source=norm_source,
            sat_group=sat_group,
            time_mode=norm_time_mode,
            temp_dir=Path(td),
        )
        sats = load_tles(
            scenario.tle_path,
            max_sats=scenario.max_sats,
            name_filter=scenario.sat_subset,
            source=scenario.data_source,
            sample_evenly=scenario.sample_evenly,
        )
        if not sats:
            raise ValueError(f"No usable satellites loaded from {scenario.tle_path}")

        epochs_utc = [
            (
                st.epoch.replace(tzinfo=timezone.utc)
                if st.epoch.tzinfo is None
                else st.epoch.astimezone(timezone.utc)
            )
            for st in sats.values()
        ]
        epochs_sorted = sorted(epochs_utc)
        median_epoch = epochs_sorted[len(epochs_sorted) // 2]

        now_utc = datetime.now(timezone.utc)
        if scenario.start_time_utc.strip().lower() == "epoch":
            start_utc = median_epoch
        else:
            start_utc = _parse_utc_iso(scenario.start_time_utc)

        age_ref = now_utc if scenario.data_source != "synthetic" else start_utc
        age_hours = round(element_age_hours(median_epoch, age_ref), 2)
        is_stale = age_hours > 72.0

        positions = propagate_positions(
            sats,
            [start_utc],
            proper_frame=(scenario.data_source != "synthetic"),
        )
        ground_positions = build_ground_positions(scenario.ground_sites)
        snapshot = compute_snapshot(
            0.0,
            {sid: arr[0] for sid, arr in positions.items()},
            ground_positions,
            scenario.link,
        )
        display_ids = _build_display_ids_from_sats(sats, set(ground_positions))
        sats_payload: List[Dict[str, Any]] = []
        for sat_id, state in sats.items():
            node = serialize_satellite_node(
                sat_id,
                display_ids.get(sat_id, sat_id),
                state,
                positions[sat_id][0],
                age_ref,
            )
            if node is not None:
                sats_payload.append(node)

        sorted_edges = sorted(snapshot.edges, key=lambda e: e.distance_km)
        links_payload = [
            [display_ids.get(edge.u, edge.u), display_ids.get(edge.v, edge.v)]
            for edge in sorted_edges
        ]
        terminals = build_terminal_list(scenario)

        group_label = (
            catalog.group
            if catalog is not None
            else (
                "walker"
                if isinstance(raw.get("constellation"), dict)
                else Path(str(raw.get("tle_path", "sample"))).stem
            )
        )

        return {
            "source": scenario.data_source,
            "requested_source": norm_source,
            "group": group_label,
            "count": len(sats_payload),
            "start_time_utc": start_utc.isoformat().replace("+00:00", "Z"),
            "time_mode": norm_time_mode,
            "element_epoch_utc": median_epoch.isoformat().replace("+00:00", "Z"),
            "fetched_utc": catalog.fetched_utc if catalog is not None else None,
            "age_hours": age_hours,
            "is_stale": is_stale,
            "cache_hit": catalog.cache_hit if catalog is not None else False,
            "fallback_used": catalog.fallback_used if catalog is not None else False,
            "fallback_notice": catalog.fallback_notice if catalog is not None else None,
            "sats": sats_payload,
            "links": links_payload,
            "terminals": terminals,
        }


@dataclass
class RunSession:
    run_id: str
    scenario_name: str
    protocol: str
    seed: int
    data_source: str = "synthetic"
    requested_source: str = "synthetic"
    sat_group: Optional[str] = None
    time_mode: Optional[str] = None
    fallback_used: bool = False
    fallback_notice: Optional[str] = None
    element_epoch_utc: Optional[str] = None
    fetched_utc: Optional[str] = None
    age_hours: Optional[float] = None
    is_stale: bool = False
    status: str = "running"  # "running" | "completed" | "error"
    error: Optional[str] = None
    frames: List[Dict[str, Any]] = field(default_factory=list)
    csv_path: Optional[Path] = None
    manifest_path: Optional[Path] = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _subscribers: List[Tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = field(default_factory=list)

    def add_subscriber(
        self, loop: asyncio.AbstractEventLoop
    ) -> Tuple[List[Dict[str, Any]], asyncio.Queue, str, Optional[str]]:
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            backlog = list(self.frames)
            status = self.status
            err = self.error
            if status == "running":
                self._subscribers.append((loop, q))
        return backlog, q, status, err

    def remove_subscriber(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers = [(lp, sq) for lp, sq in self._subscribers if sq is not q]

    def get_frames_since(self, after_index: int) -> Tuple[List[Dict[str, Any]], int, str, Optional[str]]:
        with self._lock:
            start = max(0, int(after_index))
            sliced = self.frames[start:]
            return list(sliced), len(self.frames), self.status, self.error

    def publish_frame(self, frame: Dict[str, Any]) -> None:
        with self._lock:
            self.frames.append(frame)
            subs = list(self._subscribers)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, ("frame", frame))
            except RuntimeError:
                pass

    def finish(self, csv_path: Path, manifest_path: Path) -> None:
        with self._lock:
            self.status = "completed"
            self.csv_path = csv_path
            self.manifest_path = manifest_path
            subs = list(self._subscribers)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, ("done", None))
            except RuntimeError:
                pass

    def fail(self, message: str) -> None:
        with self._lock:
            self.status = "error"
            self.error = message
            subs = list(self._subscribers)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, ("error", message))
            except RuntimeError:
                pass


class SimulationManager:
    """Manage background simulation runs and results."""

    def __init__(self) -> None:
        self._runs: Dict[str, RunSession] = {}
        self._lock = threading.Lock()

    def get_run(self, run_id: str) -> Optional[RunSession]:
        with self._lock:
            return self._runs.get(run_id)

    def start_run(
        self,
        scenario_file: str,
        *,
        protocol: Optional[str] = None,
        max_sats: Optional[int] = None,
        duration_s: Optional[float] = None,
        time_step_s: Optional[float] = None,
        seed: Optional[int] = None,
        data_source: str = "synthetic",
        sat_group: Optional[str] = None,
        time_mode: Optional[str] = None,
    ) -> RunSession:
        _, raw = load_raw_scenario(scenario_file)
        norm_source = _normalize_data_source(data_source)
        norm_time_mode = _normalize_time_mode(time_mode)

        # Fetch/validate live catalog synchronously so upstream fetch errors return HTTP errors cleanly
        catalog: Optional[GPCatalogResult] = None
        if norm_source in {"celestrak", "spacetrack"}:
            catalog = get_gp_catalog(norm_source, group=sat_group or get_default_sat_group())

        run_id = uuid.uuid4().hex[:12]
        session = RunSession(
            run_id=run_id,
            scenario_name=str(raw.get("name", scenario_file)),
            protocol=str(protocol or raw.get("protocol", "aodv")).lower(),
            seed=int(seed if seed is not None else raw.get("seed", 42)),
            data_source=catalog.source if catalog is not None else "synthetic",
            requested_source=norm_source,
            sat_group=catalog.group if catalog is not None else None,
            time_mode=norm_time_mode,
            fallback_used=catalog.fallback_used if catalog is not None else False,
            fallback_notice=catalog.fallback_notice if catalog is not None else None,
            element_epoch_utc=catalog.median_epoch_utc if catalog is not None else None,
            fetched_utc=catalog.fetched_utc if catalog is not None else None,
            age_hours=catalog.age_hours if catalog is not None else None,
            is_stale=catalog.is_stale if catalog is not None else False,
        )
        with self._lock:
            self._runs[run_id] = session

        thread = threading.Thread(
            target=self._execute_run,
            args=(
                session,
                raw,
                protocol,
                max_sats,
                duration_s,
                time_step_s,
                seed,
                norm_source,
                sat_group,
                norm_time_mode,
            ),
            daemon=True,
            name=f"sim-run-{run_id}",
        )
        thread.start()
        return session

    def _execute_run(
        self,
        session: RunSession,
        raw: Dict[str, Any],
        protocol: Optional[str],
        max_sats: Optional[int],
        duration_s: Optional[float],
        time_step_s: Optional[float],
        seed: Optional[int],
        data_source: str,
        sat_group: Optional[str],
        time_mode: Optional[str],
    ) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix=f"satcom_run_{session.run_id}_") as td:
                scenario, catalog = prepare_scenario_with_source(
                    raw,
                    protocol=protocol,
                    max_sats=max_sats,
                    duration_s=duration_s,
                    time_step_s=time_step_s,
                    seed=seed,
                    data_source=data_source,
                    sat_group=sat_group,
                    time_mode=time_mode,
                    temp_dir=Path(td),
                )
                terminal_list = build_terminal_list(scenario)
                prev_flow_counts: Dict[str, Tuple[int, int]] = {}
                display_ids: Dict[str, str] = {}

                def on_step(sim: Simulator, step_index: int, snapshot: TopologySnapshot) -> None:
                    nonlocal display_ids
                    if not display_ids:
                        display_ids = build_display_id_map(sim)
                    frame = serialize_step_frame(
                        sim,
                        step_index,
                        snapshot,
                        display_ids,
                        terminal_list,
                        prev_flow_counts,
                    )
                    frame["source"] = sim.scenario.data_source
                    frame["group"] = catalog.group if catalog is not None else None
                    frame["element_epoch_utc"] = session.element_epoch_utc
                    frame["age_hours"] = session.age_hours
                    frame["is_stale"] = session.is_stale
                    session.publish_frame(frame)

                sim = Simulator(scenario, on_step=on_step)
                display_ids = build_display_id_map(sim)
                metrics = sim.run()

                out_dir = OUTPUTS_DIR / session.run_id
                out_dir.mkdir(parents=True, exist_ok=True)
                stem = f"{scenario.name}_{scenario.protocol}_{scenario.seed}"
                csv_path = out_dir / f"{stem}_flows.csv"
                manifest_path = out_dir / f"{stem}_manifest.json"
                metrics.to_csv(csv_path)
                metrics.write_manifest(manifest_path)
                session.finish(csv_path, manifest_path)
        except Exception as exc:
            session.fail(str(exc))


def parse_results_files(csv_path: Path, manifest_path: Path) -> Dict[str, Any]:
    """Parse *_flows.csv and *_manifest.json into JSON-safe Python dicts."""
    csv_text = csv_path.read_text(encoding="utf-8")
    manifest_text = manifest_path.read_text(encoding="utf-8")
    manifest = json.loads(manifest_text)

    int_cols = {"sent", "delivered", "dropped", "residual"}
    float_cols = {
        "delivery_ratio",
        "loss_ratio",
        "mean_latency_s",
        "median_latency_s",
        "p95_latency_s",
        "p99_latency_s",
        "jitter_s",
        "mean_hops",
    }

    rows: List[Dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for raw_row in reader:
            parsed: Dict[str, Any] = {}
            for k, v in raw_row.items():
                if v is None or v == "" or str(v).lower() == "nan":
                    parsed[k] = None
                elif k in int_cols:
                    parsed[k] = int(float(v))
                elif k in float_cols:
                    val = float(v)
                    parsed[k] = val if math.isfinite(val) else None
                else:
                    parsed[k] = v
            rows.append(parsed)

    return {
        "flows": rows,
        "manifest": manifest,
        "csv_text": csv_text,
        "manifest_text": manifest_text,
    }


def run_protocol_comparison(
    scenario_file: str,
    *,
    max_sats: Optional[int] = None,
    duration_s: Optional[float] = None,
    time_step_s: Optional[float] = None,
    seed: Optional[int] = None,
    protocols: Optional[List[str]] = None,
    data_source: str = "synthetic",
    sat_group: Optional[str] = None,
    time_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Run multiple protocols on the exact same scenario & seed for fair comparison."""
    _, raw = load_raw_scenario(scenario_file)
    proto_list = protocols or list(DEFAULT_COMPARE_PROTOCOLS)
    results: List[Dict[str, Any]] = []
    catalog: Optional[GPCatalogResult] = None

    with tempfile.TemporaryDirectory(prefix="satcom_compare_") as td:
        for proto in proto_list:
            scenario, cat = prepare_scenario_with_source(
                raw,
                protocol=proto,
                max_sats=max_sats,
                duration_s=duration_s,
                time_step_s=time_step_s,
                seed=seed,
                data_source=data_source,
                sat_group=sat_group,
                time_mode=time_mode,
                temp_dir=Path(td),
            )
            if cat is not None:
                catalog = cat
            metrics = Simulator(scenario).run()
            summary = metrics.summary_dict()
            clean_summary = {
                k: (None if isinstance(v, float) and not math.isfinite(v) else v)
                for k, v in summary.items()
            }
            results.append(
                {
                    "protocol": proto,
                    "is_benchmark": proto in {"predictive", "instantaneous_shortest_path", "oracle", "predictive_oracle"},
                    "summary": clean_summary,
                }
            )

    return {
        "scenario": raw.get("name", scenario_file),
        "seed": int(seed if seed is not None else raw.get("seed", 42)),
        "data_source": catalog.source if catalog is not None else "synthetic",
        "sat_group": catalog.group if catalog is not None else None,
        "fallback_used": catalog.fallback_used if catalog is not None else False,
        "fallback_notice": catalog.fallback_notice if catalog is not None else None,
        "results": results,
    }


manager = SimulationManager()
