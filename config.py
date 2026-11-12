"""
config.py – Load and validate scenario files (YAML / JSON).

Inputs
------
Path to a scenario file describing:
  - simulation time window and step
  - ground sites
  - traffic flows
  - link parameters
  - protocol choice
  - random seed
  - TLE snapshot path / identifier

Outputs
-------
A validated Scenario dataclass used by the rest of the simulator.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class GroundSite:
    name: str
    lat_deg: float
    lon_deg: float
    alt_m: float = 0.0


@dataclass
class TrafficFlow:
    flow_id: str
    source: str          # node name (sat or ground)
    destination: str
    start_s: float       # relative to sim start
    duration_s: float
    rate_pps: float      # packets per second
    packet_size_bytes: int = 512


@dataclass
class LinkParams:
    max_range_km: float = 5000.0
    min_elevation_deg: float = 25.0
    capacity_mbps: float = 100.0
    loss_prob: float = 0.0          # Bernoulli drop on each transmission
    queue_limit: int = 64           # max DATA packets waiting per directed link
    max_isl_degree: Optional[int] = None


@dataclass
class Scenario:
    name: str
    start_time_utc: str              # ISO-8601 or epoch string
    duration_s: float
    time_step_s: float
    tle_path: str
    tle_snapshot_id: str
    ground_sites: List[GroundSite]
    traffic: List[TrafficFlow]
    link: LinkParams
    protocol: str                    # "aodv" | "olsr" | "predictive"
    seed: int = 42
    # Optional subset of satellites to keep runtime small
    sat_subset: Optional[List[str]] = None
    max_sats: Optional[int] = 50
    # Optional override of ControlSizeModel fields. Absent → built-in defaults.
    control_sizes: Optional[Dict[str, Any]] = None
    # Live mode defaults start_time_utc to current UTC when omitted or set to "live"/"now".
    live: bool = False

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Scenario":
        if not isinstance(d, dict):
            raise ValueError("Scenario root must be a mapping")
        sites = [GroundSite(**s) for s in d.get("ground_sites", [])]
        flows = [TrafficFlow(**f) for f in d.get("traffic", [])]
        link = LinkParams(**d.get("link", {}))
        live = bool(d.get("live", False))
        raw_start = d.get("start_time_utc")
        if isinstance(raw_start, str) and raw_start.strip().lower() in {"live", "now"}:
            live = True
            start_time_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        elif live and (raw_start is None or (isinstance(raw_start, str) and not raw_start.strip())):
            start_time_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        else:
            start_time_utc = d["start_time_utc"]
        scenario = cls(
            name=d.get("name", "unnamed"),
            start_time_utc=start_time_utc,
            duration_s=float(d["duration_s"]),
            time_step_s=float(d.get("time_step_s", 10.0)),
            tle_path=d["tle_path"],
            tle_snapshot_id=d.get("tle_snapshot_id", "unknown"),
            ground_sites=sites,
            traffic=flows,
            link=link,
            protocol=d.get("protocol", "aodv").lower(),
            seed=int(d.get("seed", 42)),
            sat_subset=d.get("sat_subset"),
            max_sats=d.get("max_sats", 50),
            control_sizes=d.get("control_sizes"),
            live=live,
        )
        scenario.validate()
        return scenario

    def validate(self) -> None:
        """Reject values that would make event timing or metrics ambiguous."""
        if not self.name.strip():
            raise ValueError("name must be non-empty")
        if self.live and (not self.start_time_utc.strip() or self.start_time_utc.strip().lower() in {"live", "now"}):
            self.start_time_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        elif isinstance(self.start_time_utc, str) and self.start_time_utc.strip().lower() in {"live", "now"}:
            self.live = True
            self.start_time_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        if not self.start_time_utc.strip():
            raise ValueError("start_time_utc must be non-empty")
        if not self.tle_path.strip():
            raise ValueError("tle_path must be non-empty")
        if not math.isfinite(self.duration_s) or self.duration_s < 0:
            raise ValueError("duration_s must be finite and non-negative")
        if not math.isfinite(self.time_step_s) or self.time_step_s <= 0:
            raise ValueError("time_step_s must be finite and positive")
        if self.protocol not in {"aodv", "olsr", "predictive", "oracle", "practical_predictive"}:
            raise ValueError(f"Unsupported protocol: {self.protocol!r}")
        if self.max_sats is not None and self.max_sats <= 0:
            raise ValueError("max_sats must be positive when provided")

        if not math.isfinite(self.link.max_range_km) or self.link.max_range_km <= 0:
            raise ValueError("link.max_range_km must be finite and positive")
        if not math.isfinite(self.link.min_elevation_deg) or not -90 <= self.link.min_elevation_deg <= 90:
            raise ValueError("link.min_elevation_deg must be finite and within [-90, 90]")
        if not math.isfinite(self.link.capacity_mbps) or self.link.capacity_mbps <= 0:
            raise ValueError("link.capacity_mbps must be finite and positive")
        if not math.isfinite(self.link.loss_prob) or not 0 <= self.link.loss_prob <= 1:
            raise ValueError("link.loss_prob must be finite and within [0, 1]")
        if self.link.queue_limit < 0:
            raise ValueError("link.queue_limit must be non-negative")

        site_names = [site.name for site in self.ground_sites]
        if any(not name.strip() for name in site_names) or len(site_names) != len(set(site_names)):
            raise ValueError("ground site names must be non-empty and unique")
        flow_ids = [flow.flow_id for flow in self.traffic]
        if any(not flow_id.strip() for flow_id in flow_ids) or len(flow_ids) != len(set(flow_ids)):
            raise ValueError("traffic flow_id values must be non-empty and unique")
        for flow in self.traffic:
            if not flow.source.strip() or not flow.destination.strip():
                raise ValueError(f"flow {flow.flow_id!r} requires non-empty source and destination")
            if flow.source == flow.destination:
                raise ValueError(f"flow {flow.flow_id!r} source and destination must differ")
            if not math.isfinite(flow.start_s) or flow.start_s < 0:
                raise ValueError(f"flow {flow.flow_id!r} start_s must be finite and non-negative")
            if not math.isfinite(flow.duration_s) or flow.duration_s < 0:
                raise ValueError(f"flow {flow.flow_id!r} duration_s must be finite and non-negative")
            if not math.isfinite(flow.rate_pps) or flow.rate_pps <= 0:
                raise ValueError(f"flow {flow.flow_id!r} rate_pps must be finite and positive")
            if flow.packet_size_bytes <= 0:
                raise ValueError(f"flow {flow.flow_id!r} packet_size_bytes must be positive")


def load_scenario(path: str | Path) -> Scenario:
    """Load a YAML or JSON scenario file and return a Scenario object."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        data = yaml.safe_load(text)
    elif path.suffix.lower() == ".json":
        data = json.loads(text)
    else:
        raise ValueError(f"Unsupported scenario format: {path.suffix}")
    return Scenario.from_dict(data)
